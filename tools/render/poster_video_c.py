"""SMENA — видеоафиша, вариант C (1080×1920, 30 с). Раскадровка B (poster_video_b.py, не меняется) с правками:
  — без «штампа» W в начале;
  — ut2 на показе меньше;
  — фото радара повёрнуто: дуга радара в правом нижнем углу, до середины кадра по высоте;
  — финальная карточка на чёрном — как в B (та же функция), но без ухода в чёрное перед ней и без затемнения в конце.
"""
import argparse
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import poster_video as pv     # noqa: E402
import poster_video_b as pb   # noqa: E402
import render_demo as rd      # noqa: E402

VW, VH, FPS, DUR = pv.VW, pv.VH, pv.FPS, 30.0
LINE_T0, LINE_STEP, LINE_FLICK = pb.LINE_T0, pb.LINE_STEP, pb.LINE_FLICK
UT2_T, UT2_FLICK, UT2_HOLD, UT2_OUT = pb.UT2_T, pb.UT2_FLICK, pb.UT2_HOLD, pb.UT2_OUT
UT2_W, UT2_H, UT2_Y = 300, 290, 410           # ut2 на показе — меньше (в B 560×540)
TITLE_T, TITLE_IN = pb.TITLE_T, pb.TITLE_IN
XF_T, XF_D = 22.5, 2.0                         # переход афиша → карточка (в B был уход в чёрное 22–24.5)

# поворот фото: точка ANCHOR фото (доли кадра фото) → точка DEST кадра видео, поворот ROT° (против часовой), масштаб SCALE
ROT, SCALE = 25.0, 1.9
ANCHOR = (0.62, 0.72)
DEST = (760, 1560)
FEATHER = 60                                   # мягкий край фото поверх фона


class RotScene(pv.Scene):
    """Та же сцена (элементы, триггеры), но кадр — повёрнутое фото поверх чистого неба."""

    def __init__(self, *a, rot=ROT, scale=SCALE, anchor=ANCHOR, dest=DEST, **k):
        super().__init__(*a, **k)
        ax, ay = anchor[0] * rd.W, anchor[1] * rd.H
        M = cv2.getRotationMatrix2D((ax, ay), rot, scale)
        M[0, 2] += dest[0] - ax
        M[1, 2] += dest[1] - ay
        self.M = M
        m = np.zeros((rd.H, rd.W), np.float32)                 # маска фото с мягким краем
        m[FEATHER:-FEATHER or None, FEATHER:-FEATHER or None] = 1
        m = cv2.GaussianBlur(m, (0, 0), FEATHER / 2)
        self.mask = cv2.warpAffine(m, M, (VW, VH), flags=cv2.INTER_LINEAR, borderValue=0)[..., None]
        sky = self.ph["bg"].astype(np.float32)                 # фон: чистое небо (без элементов), отражённое за край
        self.sky_rot = cv2.warpAffine(sky, M, (VW, VH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)

    def compose(self, canvas):
        ph = cv2.warpAffine(canvas.astype(np.float32), self.M, (VW, VH), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REFLECT_101)
        out = ph * self.mask + self.sky_rot * (1 - self.mask)
        return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).convert("RGBA")

    def frame(self, t, dt):
        # перехват холста: временно подменяем cover → берём canvas, дальше своя компоновка
        grab = {}
        orig_cover = pv.cover

        def fake_cover(im, w, h, cx=0.5, cy=0.5):
            grab["land"] = im
            return Image.new("RGB", (w, h))
        pv.cover = fake_cover
        try:
            pv.Scene.frame(self, t, dt)
        finally:
            pv.cover = orig_cover
        return self.compose(np.array(grab["land"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--track", required=True)
    ap.add_argument("--start", type=float, default=28.0)
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--ut2", required=True)
    ap.add_argument("--w", required=True)
    ap.add_argument("--logos", required=True)
    ap.add_argument("--font", required=True)
    ap.add_argument("--rot", type=float, default=ROT)
    ap.add_argument("--scale", type=float, default=SCALE)
    ap.add_argument("--dest", default=f"{DEST[0]},{DEST[1]}")
    ap.add_argument("--test", action="store_true", help="только кадр 18 с в PNG")
    ap.add_argument("--no-text", action="store_true", help="без надписей и логотипов на радаре (только карточка в конце)")
    ap.add_argument("--ut2-bw", action="store_true", help="ut2 на показе — чёрно-белый")
    ap.add_argument("--no-ut2", action="store_true", help="без появления ut2")
    ap.add_argument("--ut2-size", type=int, default=UT2_W)
    ap.add_argument("--ut2-y", type=float, default=UT2_Y)
    ap.add_argument("--xf-t", type=float, default=XF_T, help="начало перехода в карточку, с")
    ap.add_argument("--xf-d", type=float, default=XF_D, help="длительность перехода в карточку, с")
    ap.add_argument("--logos-seq", action="store_true", help="логотипы наверху появляются по одному слева направо")
    a = ap.parse_args()

    print("звук, сцена, слои…", flush=True)
    dest = tuple(float(v) for v in a.dest.split(","))
    scene = RotScene(a.cache, a.track, a.start, a.bpm, rot=a.rot, scale=a.scale, dest=dest)
    for i, e in enumerate(sorted(scene.ph["els"], key=lambda e: e["angle"])):   # въезд с самого начала, на долях
        e["t_in"] = scene.tr.snap(a.start + 0.6 + i * 2 * scene.beat) - a.start
    beat = scene.beat
    ut2 = pv.load_rgba(a.ut2, width=a.ut2_size, height=a.ut2_size)
    if a.ut2_bw:                                              # чёрно-белый ut2
        g = ut2.convert("L")
        ut2 = Image.merge("RGBA", (g, g, g, ut2.getchannel("A")))
    size = 520
    while ImageFont.truetype(a.font, size).getlength("6/12") > VW * 0.86:
        size -= 10
    title = pb.layer([((VW / 2, 410), "6/12", ImageFont.truetype(a.font, size), 0, 170, 0.42)])
    small = ImageFont.truetype(a.font, 62)
    lines = [pb.layer([((VW / 2, 690 + 88 * i), s.upper(), small, 10, 44, 0.38)]) for i, s in enumerate(pv.LINES)]
    logos = pb.logos_row(a.logos.split(","), 90)
    # по одному логотипу на слой: разрезаем ряд по пустым промежуткам между логотипами
    cols = np.where(np.array(logos.getchannel("A")).max(axis=0) > 0)[0]
    starts = [cols[0]] + [c for p, c in zip(cols[:-1], cols[1:]) if c - p > 20]
    ends = [p + 1 for p, c in zip(cols[:-1], cols[1:]) if c - p > 20] + [cols[-1] + 1]
    logo_layers = []
    for x0, x1 in zip(starts, ends):
        m = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
        m.paste(logos.crop((x0, 0, x1, VH)), (int(x0), 0))
        logo_layers.append(m)
    print("логотипов в ряду:", len(logo_layers), flush=True)
    card = pb.final_card(a.font, a.w, a.logos.split(","))     # карточка на чёрном — без изменений
    black = Image.new("RGBA", (VW, VH), (0, 0, 0, 255))

    if a.no_text:
        lines, title = [], None

    def poster(fr, t):
        k = 1 - pv.smooth((t - a.xf_t) / 1.2) if a.logos_seq else 1.0   # перед карточкой надписи уходят первыми
        for i, (sh, ov) in enumerate(lines):                 # строки по одной на такт
            fr = pv.apply_poster(fr, sh, ov, k * pb.flicker_in(t, LINE_T0 + i * LINE_STEP, LINE_FLICK, beat))
        amt = k * pv.smooth((t - TITLE_T) / TITLE_IN) if t >= TITLE_T else 0.0
        if amt > 0 and title is not None:
            fr = pv.apply_poster(fr, *title, amt)
            if a.logos_seq:                                   # логотипы по одному слева направо, по 2 доли
                todo = [(l, k * pv.smooth((t - TITLE_T - i * 2 * beat) / 0.6)) for i, l in enumerate(logo_layers)]
            else:
                todo = [(logos, amt)]
            for l, al in todo:
                if al <= 0:
                    continue
                fr.alpha_composite(l if al >= 1 else Image.fromarray(
                    (np.array(l).astype(np.float32) * [1, 1, 1, al]).astype(np.uint8), "RGBA"))
        tu = t - UT2_T                                        # ut2 (меньше) на месте будущего «6/12»
        if not a.no_ut2 and 0 <= tu < UT2_FLICK + UT2_HOLD + UT2_OUT:
            al = pb.flicker_in(t, UT2_T, UT2_FLICK, beat) if tu < UT2_FLICK else (
                1.0 if tu < UT2_FLICK + UT2_HOLD else 1 - pv.smooth((tu - UT2_FLICK - UT2_HOLD) / UT2_OUT))
            pv.paste_center(fr, ut2, VW / 2, a.ut2_y, al)
        return fr

    if a.test:
        dt = 1 / FPS
        for fi in range(int(18 * FPS)):
            fr = scene.frame(fi * dt, dt)
        poster(fr, 18.0).convert("RGB").save(a.out)
        print("тест:", a.out)
        return

    ff = subprocess.Popen(
        [rd.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}", "-r", str(FPS),
         "-i", "-", "-ss", f"{a.start:.3f}", "-t", f"{DUR:.3f}", "-i", a.track,
         "-af", f"afade=t=in:st=0:d=0.5,afade=t=out:st={DUR - 1.5}:d=1.5",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    dt, n = 1 / FPS, int(DUR * FPS)
    stills = {}
    for fi in range(n):
        t = fi * dt
        if t < a.xf_t + a.xf_d:
            fr = poster(scene.frame(t, dt), t)
            if t < 0.8:                                       # из темноты
                fr = Image.blend(black, fr, pv.smooth(t / 0.8))
            x0 = a.xf_t + (0.8 if a.logos_seq else 0.0)      # в новом режиме карточка — после ухода надписей
            if t >= x0:                                       # афиша перетекает в карточку (плавная S-кривая)
                u = min(1.0, (t - x0) / (a.xf_t + a.xf_d - x0))
                fr = Image.blend(fr, card, u * u * u * (u * (6 * u - 15) + 10))
        else:
            fr = card                                         # карточка до самого конца, без затемнения
        for st in (11.0, 14.2, 18.0, 23.0):
            if abs(t - st) < dt / 2:
                stills[st] = fr.convert("RGB")
        ff.stdin.write(np.array(fr.convert("RGB")).tobytes())
        if fi % 150 == 0:
            print(f"  кадр {fi}/{n}", flush=True)
    ff.stdin.close()
    ff.wait()
    stills[18.0].save(Path(a.out).with_suffix(".png"))
    stills[11.0].save(Path(a.out).with_name(Path(a.out).stem + "_ut2.png"))
    for st in (14.2, 23.0):                                   # контрольные кадры: логотипы, переход
        stills[st].save(Path(a.out).with_name(f"{Path(a.out).stem}_{st:g}s.png"))
    print("готово:", a.out)


if __name__ == "__main__":
    main()
