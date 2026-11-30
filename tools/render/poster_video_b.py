"""SMENA — видеоафиша, вариант B «сборка» (1080×1920, 30 с). Первый вариант — poster_video.py (не меняется).

Раскадровка:
  0–3 с       из темноты — пустое небо, элементы радара въезжают по лучам на долях;
  3.5–5.5 с   «штамп» на сильной доле: чёрный логотип W, мерцание → растворение;
  6–9.5 с     строки списка проявляются по одной на такт, с мерцанием;
  10.5–13 с   мерцание ut2 на месте будущего «6/12», растворение;
  13–22 с     «6/12» + логотипы — полная афиша на живом радаре;
  22–24.5 с   уход в чёрное;
  24.5–30 с   финальная карточка на чёрном: белый W, «6/12» и список белым, логотипы внизу.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
import poster_video as pv   # noqa: E402
import render_demo as rd    # noqa: E402

VW, VH, FPS, DUR = pv.VW, pv.VH, pv.FPS, 30.0
STAMP_T, STAMP_FLICK, STAMP_HOLD, STAMP_OUT = 3.5, 0.6, 0.8, 0.6
LINE_T0, LINE_STEP, LINE_FLICK = 6.0, 1.0, 0.35
UT2_T, UT2_FLICK, UT2_HOLD, UT2_OUT = 10.5, 0.7, 1.1, 0.7
TITLE_T, TITLE_IN = 13.0, 0.8
OUT_T, OUT_D = 22.0, 2.5
CARD_T, CARD_IN = 24.5, 1.0


def flicker_in(t, start, flick, beat):
    """0 до начала; мерцание по 1/8 доли; затем 1."""
    if t < start:
        return 0.0
    if t < start + flick:
        return 1.0 if int((t - start) / (beat / 8)) % 2 == 0 else 0.0
    return 1.0


def layer(items):
    """items: [(центр, текст, шрифт, разрядка, длина тени, сила)] → (shade, overlay) — стиль как в v1."""
    shade = np.zeros((VH, VW), np.float32)
    ink = Image.new("L", (VW, VH), 0)
    for c, text, font, tr, sl, st in items:
        pv.add_text(shade, ink, c, text, font, tr, sl, st)
    overlay = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
    overlay.paste(Image.new("RGBA", (VW, VH), pv.INK + (255,)), (0, 0), ink)
    return shade, overlay


def logos_row(paths, y, lh=96, maxw=170, gap=54, invert_dark=False):
    out = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
    logos = []
    for p in paths:
        l = pv.fit_size(pv.load_rgba(p, height=lh), height=lh, width=maxw)
        if invert_dark:                                      # чёрный логотип на чёрном фоне → белый
            rgb = np.array(l)[..., :3].astype(np.float32)
            if rgb[np.array(l)[..., 3] > 30].mean() < 70:
                l = Image.merge("RGBA", (*ImageOps.invert(l.convert("RGB")).split(), l.getchannel("A")))
        logos.append(l)
    total = sum(l.width for l in logos) + gap * (len(logos) - 1)
    x = (VW - total) / 2
    for l in logos:
        out.alpha_composite(l, (int(x), int(y + (lh - l.height) / 2)))
        x += l.width + gap
    return out


def final_card(font_path, w_path, logo_paths):
    card = Image.new("RGBA", (VW, VH), (0, 0, 0, 255))
    w = pv.load_rgba(w_path, width=360)
    card.alpha_composite(w, (int(VW / 2 - w.width / 2), 300))
    d = ImageDraw.Draw(card)
    size = 360
    while ImageFont.truetype(font_path, size).getlength("6/12") > VW * 0.7:
        size -= 10
    d.text((VW / 2, 900), "6/12", font=ImageFont.truetype(font_path, size), fill=(236, 232, 224), anchor="mm")
    small = ImageFont.truetype(font_path, 54)
    y = 1170
    for line in pv.LINES:
        m = pv.text_mask(line.upper(), small, 9)
        card.paste(Image.new("RGBA", m.size, (236, 232, 224, 255)), (int(VW / 2 - m.width / 2), int(y - m.height / 2)), m)
        y += 80
    card.alpha_composite(logos_row(logo_paths, VH - 260, invert_dark=True))
    return card


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--track", required=True)
    ap.add_argument("--start", type=float, default=28.0)
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--w", required=True)
    ap.add_argument("--ut2", required=True)
    ap.add_argument("--logos", required=True)
    ap.add_argument("--font", required=True)
    a = ap.parse_args()

    print("звук, сцена, слои…", flush=True)
    scene = pv.Scene(a.cache, a.track, a.start, a.bpm)
    for i, e in enumerate(sorted(scene.ph["els"], key=lambda e: e["angle"])):   # въезд с самого начала, на долях
        e["t_in"] = scene.tr.snap(a.start + 0.6 + i * 2 * scene.beat) - a.start
    beat = scene.beat
    wl = pv.load_rgba(a.w, width=640)                         # «штамп»: чёрный W
    stamp = Image.merge("RGBA", (*Image.new("RGB", wl.size, (14, 12, 12)).split(), wl.getchannel("A")))
    ut2 = pv.load_rgba(a.ut2, width=560, height=540)
    size = 520
    while ImageFont.truetype(a.font, size).getlength("6/12") > VW * 0.86:
        size -= 10
    title = layer([((VW / 2, 410), "6/12", ImageFont.truetype(a.font, size), 0, 170, 0.42)])
    small = ImageFont.truetype(a.font, 62)
    lines = [layer([((VW / 2, 690 + 88 * i), s.upper(), small, 10, 44, 0.38)]) for i, s in enumerate(pv.LINES)]
    logos = logos_row(a.logos.split(","), 90)
    card = final_card(a.font, a.w, a.logos.split(","))
    black = Image.new("RGBA", (VW, VH), (0, 0, 0, 255))

    ff = subprocess.Popen(
        [rd.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}", "-r", str(FPS),
         "-i", "-", "-ss", f"{a.start:.3f}", "-t", f"{DUR:.3f}", "-i", a.track,
         "-af", f"afade=t=in:st=0:d=0.5,afade=t=out:st={DUR - 1.5}:d=1.5",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    dt, n = 1 / FPS, int(DUR * FPS)
    still = None
    for fi in range(n):
        t = fi * dt
        if t < CARD_T + CARD_IN:
            fr = scene.frame(t, dt)
            for i, (sh, ov) in enumerate(lines):             # строки по одной на такт
                amt = flicker_in(t, LINE_T0 + i * LINE_STEP, LINE_FLICK, beat)
                fr = pv.apply_poster(fr, sh, ov, amt)
            amt = pv.smooth((t - TITLE_T) / TITLE_IN) if t >= TITLE_T else 0.0   # «6/12» и логотипы
            if amt > 0:
                fr = pv.apply_poster(fr, *title, amt)
                lg = logos if amt >= 1 else Image.fromarray(
                    (np.array(logos).astype(np.float32) * [1, 1, 1, amt]).astype(np.uint8), "RGBA")
                fr.alpha_composite(lg)
            ts = t - STAMP_T                                  # «штамп» W
            if 0 <= ts < STAMP_FLICK + STAMP_HOLD + STAMP_OUT:
                al = flicker_in(t, STAMP_T, STAMP_FLICK, beat) if ts < STAMP_FLICK else (
                    1.0 if ts < STAMP_FLICK + STAMP_HOLD else 1 - pv.smooth((ts - STAMP_FLICK - STAMP_HOLD) / STAMP_OUT))
                pv.paste_center(fr, stamp, VW / 2, 560, al)
            tu = t - UT2_T                                    # ut2 на месте будущего «6/12»
            if 0 <= tu < UT2_FLICK + UT2_HOLD + UT2_OUT:
                al = flicker_in(t, UT2_T, UT2_FLICK, beat) if tu < UT2_FLICK else (
                    1.0 if tu < UT2_FLICK + UT2_HOLD else 1 - pv.smooth((tu - UT2_FLICK - UT2_HOLD) / UT2_OUT))
                pv.paste_center(fr, ut2, VW / 2, 400, al)
            if t < 0.8:                                       # из темноты
                fr = Image.blend(black, fr, pv.smooth(t / 0.8))
            if t >= OUT_T:                                    # уход в чёрное
                fr = Image.blend(fr, black, pv.smooth((t - OUT_T) / OUT_D))
            if t >= CARD_T:                                   # проявление финальной карточки
                fr = Image.blend(fr, card, pv.smooth((t - CARD_T) / CARD_IN))
        else:
            fr = card
        if t > DUR - 0.8:
            fr = Image.blend(fr, black, pv.smooth((t - (DUR - 0.8)) / 0.8))
        if abs(t - 18.0) < dt / 2:
            still = fr.convert("RGB")
        ff.stdin.write(np.array(fr.convert("RGB")).tobytes())
        if fi % 150 == 0:
            print(f"  кадр {fi}/{n}", flush=True)
    ff.stdin.close()
    ff.wait()
    still.save(Path(a.out).with_suffix(".png"))
    card.convert("RGB").save(Path(a.out).with_name(Path(a.out).stem + "_card.png"))
    print("готово:", a.out)


if __name__ == "__main__":
    main()
