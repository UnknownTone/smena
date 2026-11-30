"""SMENA — вертикальная видеоафиша (1080×1920, 30 с) для презентации нойз-альбома и алгоритма.

Раскадровка (v2):
  1) крупно чёрно-белый логотип W;
  2) W растворяется в сцене радара (на всю высоту), элементы проявляются и двигаются по алгоритму;
  3) дальше попеременно: сцена радара ↔ афиша (та же живая сцена + «6/12», список, логотипы сверху),
     переходы растворением; в одном из участков радара — мерцание логотипа ut2; конец — афиша.

Запуск (.venv-prep):
    .venv-prep\\Scripts\\python.exe tools\\render\\poster_video.py ВЫХОД.mp4 --track ТРЕК --cache КЕШ_ФОТО
        --w w.png --ut2 ut2.webp --logos a.svg,b.webp,c.png --font PoiretOne-Regular.ttf
"""
import argparse
import math
import re
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_demo as rd   # noqa: E402

VW, VH, FPS, DUR = 1080, 1920, 30, 30.0
W_IN, W_HOLD_END, W_DISSOLVE_END = 0.4, 3.0, 4.6
XFADE = 0.9                                     # растворение радар ↔ афиша
# участки после вступления: (начало, вид); вид «radar» или «poster»
SEGMENTS = [(4.6, "radar"), (9.0, "poster"), (13.0, "radar"), (17.0, "poster"), (21.0, "radar"), (25.0, "poster")]
UT2_START, UT2_FLICKER, UT2_HOLD, UT2_OUT = 13.6, 0.7, 1.2, 0.7   # мерцание ut2 — в участке радара 13–17 с
ENTRY_FADE = 2.0                                 # элементы проявляются растворением, с
SHAKE_SOFT = 0.6                                 # встряска мягче для афиши
STRIP_BOOST = 1.5                                # полосы содержимого заметнее, чем в живом режиме
CYCLE_BEATS, AWAY_BEATS = 8, 3                   # круговая замена (отключена для этой афиши: элемент в кадре один)
CYCLES_ON = False
SCENE_SHIFT = 800                                # радар ниже в кадре, верх — продолжение неба
LINES = ["Frøya", "Unknown Tone", "Darya Spivakova", "SMENA"]
INK = (52, 14, 10)                               # тёмно-бордовый (Poiret One на образце)


# ------------------------------------------------------------------ картинки
def fit_size(im, height=None, width=None):
    if height and width:
        k = min(height / im.height, width / im.width)
    elif height:
        k = height / im.height
    elif width:
        k = width / im.width
    else:
        return im
    return im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)


def svg_to_rgba(path, height):
    """Простой SVG из путей M/L/H/V/Z → RGBA."""
    s = path.read_text(encoding="utf-8")
    vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', s).group(1).split()]
    k, ss = height / vb[3], 4
    img = Image.new("RGBA", (round(vb[2] * k * ss), round(height * ss)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for path_d, fill in re.findall(r'<path d="([^"]+)" fill="([^"]+)"', s):
        pts, x, y = [], 0.0, 0.0
        for cmd, args in re.findall(r"([MLHVZ])([^MLHVZ]*)", path_d):
            nums = [float(v) for v in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", args)]
            if cmd in "ML":
                x, y = nums[0], nums[1]
            elif cmd == "H":
                x = nums[0]
            elif cmd == "V":
                y = nums[0]
            if cmd != "Z":
                pts.append(((x - vb[0]) * k * ss, (y - vb[1]) * k * ss))
        d.polygon(pts, fill=fill)
    return img.resize((img.width // ss, img.height // ss), Image.LANCZOS)


def load_rgba(path, height=None, width=None):
    p = Path(path)
    if p.suffix.lower() == ".svg":
        return fit_size(svg_to_rgba(p, height or 600), height, width)
    return fit_size(Image.open(p).convert("RGBA"), height, width)


def cover(im, w, h, cx=0.5, cy=0.5):
    k = max(w / im.width, h / im.height)
    im = im.resize((math.ceil(im.width * k), math.ceil(im.height * k)), Image.LANCZOS)
    x0 = int(np.clip(cx * im.width - w / 2, 0, im.width - w))
    y0 = int(np.clip(cy * im.height - h / 2, 0, im.height - h))
    return im.crop((x0, y0, x0 + w, y0 + h))


def paste_center(canvas, im, cx, cy, alpha=1.0):
    if alpha <= 0:
        return
    if alpha < 1:
        im = im.copy()
        im.putalpha(Image.eval(im.getchannel("A"), lambda a: int(a * alpha)))
    canvas.alpha_composite(im, (int(cx - im.width / 2), int(cy - im.height / 2)))


def smooth(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


# ------------------------------------------------------------------ сцена радара (на всю высоту)
class Scene:
    def __init__(self, cache_dir, track, t0, bpm):
        audio = rd.load_audio(track)
        self.F = rd.features(audio)
        L = len(audio) / rd.SR
        self.beat0, self.beat = rd.beat_grid(self.F, bpm, L)
        ev = rd.detect_events(self.F, self.beat)
        self.tr = rd.Triggers(self.F, ev, t0, DUR, self.beat0, self.beat)
        self.t0 = t0
        self.ph = rd.fit_photo(Path(cache_dir))
        els = sorted(self.ph["els"], key=lambda e: e["angle"])
        for i, e in enumerate(els):                         # проявляются после растворения W, по одному
            e["t_in"] = self.tr.snap(t0 + W_HOLD_END + 0.2 + i * 4 * self.beat) - t0
            e["f"] = e["f"] * STRIP_BOOST
            # круговая замена: каждые CYCLE_BEATS долей элемент уходит по лучу и возвращается (сдвиг по кругу)
            first = e["t_in"] + 6 * self.beat + i * (CYCLE_BEATS / max(1, len(els))) * self.beat
            big = e["a"].shape[0] * e["a"].shape[1] > 0.15 * rd.W * rd.H   # крупный элемент не уходит (иначе видна дорисовка)
            e["cycles"] = [] if (big or not CYCLES_ON) else [first + k * CYCLE_BEATS * self.beat for k in range(40)]
        self.bass_s = self.side_s = self.cent_s = 0.5
        self.prev_step = -1
        bg_full = cover(Image.fromarray(self.ph["bg"].astype(np.uint8)), VW, VH, 0.5)
        self.sky = bg_full.crop((0, 0, VW, SCENE_SHIFT + 40)).transpose(Image.FLIP_TOP_BOTTOM)   # чистое небо без элементов
        main = max(els, key=lambda e: e["a"].shape[0] * e["a"].shape[1]) if els else None   # кадр — по главному элементу
        self.cx = float((main["home"][0] + main["a"].shape[1] / 2) / rd.W) if main else 0.5

    def frame(self, t, dt):
        tr, ta, rng = self.tr, self.t0 + t, rd.RNG
        stepped = tr.level(6, ta) > 0.55
        step_idx = int((ta - self.beat0) / (self.beat / 4))
        step_tick = step_idx != self.prev_step
        self.prev_step = step_idx
        self.bass_s += (tr.level(2, ta) - self.bass_s) * dt / 0.8
        self.side_s += (tr.level(5, ta) - self.side_s) * dt / 1.8
        self.cent_s += (tr.level(3, ta) - self.cent_s) * dt / 1.0
        pal = dict(ks=tr.ks(ta), phase=tr.phase(ta), stepped=stepped, step_tick=step_tick, step_dt=self.beat / 4,
                   bass_s=self.bass_s, side_s=self.side_s, cent_s=self.cent_s)
        els = self.ph["els"]
        for _, z in tr.recent(tr.accents, ta, dt):           # №4 встряска (мягче)
            for e in (els if z > 12 else [e for e in els if rng.random() < 0.6]):
                a = rng.uniform(0, 2 * math.pi)
                e["shake"] = (t, math.cos(a), math.sin(a), SHAKE_SOFT * (4 + min(10.0, z - 6)))
        if tr.recent(tr.himid_on, ta, dt):                   # №18 отскок
            for e in els:
                if e["half"] == "top":
                    e["bounce"] = t
        canvas = self.ph["bg"].copy()
        b = self.beat
        for e in els:
            # круговая замена: уход по лучу с растворением → пауза → возврат по лучу с проявлением
            for c in e["cycles"]:
                if c <= t < c + AWAY_BEATS * b:
                    e["t_out"], e["t_in"] = c, c + AWAY_BEATS * b
                    break
            if e["t_in"] is not None and t < e["t_in"] and (e["t_out"] is None or t > e["t_out"] + b):
                continue
            x, y, ang = rd.element_frame(e, t, tr, ta, dt, stepped, pal)
            vib = 3 * tr.level(8, ta) if e["half"] == "bottom" else 0.0
            if e["t_out"] is not None and e["t_out"] <= t < e["t_in"]:
                fade = 1 - smooth((t - e["t_out"]) / b)       # растворяется на уходе
            else:
                fade = smooth((t - e["t_in"]) / ENTRY_FADE) if e["t_in"] is not None else 1.0
                if fade >= 1:
                    e["t_out"] = None
            if fade <= 0:
                continue
            a0 = e["a"]
            if fade < 1:
                e["a"] = a0 * fade
            rd.draw_element(canvas, e, x, y, ang, vib)
            e["a"] = a0
        land = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8))
        full = cover(land, VW, VH, self.cx)                   # на всю высоту
        # радар ниже: сдвиг вниз, сверху — зеркальное продолжение неба
        out = Image.new("RGB", (VW, VH))
        out.paste(self.sky, (0, 0))
        body = full.crop((0, 0, VW, VH - SCENE_SHIFT))
        seam = np.linspace(0, 1, 40, dtype=np.float32)[:, None] * np.ones((1, VW), np.float32)
        mask = np.ones((VH - SCENE_SHIFT, VW), np.float32)
        mask[:40] = seam                                       # мягкий шов неба и сцены
        out.paste(body, (0, SCENE_SHIFT), Image.fromarray((mask * 255).astype(np.uint8)))
        return out.convert("RGBA")


# ------------------------------------------------------------------ слой афиши (считается один раз)
def text_mask(text, font, tracking):
    widths = [font.getlength(ch) for ch in text]
    w = int(sum(widths) + tracking * (len(text) - 1)) + 4
    asc, desc = font.getmetrics()
    m = Image.new("L", (w, asc + desc + 4), 0)
    d = ImageDraw.Draw(m)
    x = 2
    for ch, cw in zip(text, widths):
        d.text((x, 2), ch, font=font, fill=255)
        x += cw + tracking
    return m


def add_text(shade, ink, center, text, font, tracking, shadow_len, strength):
    """Длинная мягкая тень вниз-вправо (затухает) + контактная тень → в карту shade; буквы → в маску ink."""
    m = text_mask(text, font, tracking)
    pad = shadow_len + 40
    big = np.zeros((m.height + 2 * pad, m.width + 2 * pad), np.float32)
    big[pad:pad + m.height, pad:pad + m.width] = np.asarray(m, np.float32) / 255
    acc = np.zeros_like(big)
    for i in range(1, shadow_len + 1):
        w = (1 - i / shadow_len) ** 1.6
        sx, sy = int(round(i * 0.62)), int(round(i * 0.78))
        sh = np.zeros_like(big)
        sh[sy:, sx:] = big[:big.shape[0] - sy, :big.shape[1] - sx]
        acc = np.maximum(acc, sh * w)
    acc = cv2.GaussianBlur(acc, (0, 0), 2.5 + shadow_len * 0.045)
    contact = cv2.GaussianBlur(np.roll(np.roll(big, 3, 0), 2, 1), (0, 0), 2.0)
    s = np.clip(acc * strength + contact * 0.25, 0, 0.85)
    x0, y0 = int(center[0] - m.width / 2) - pad, int(center[1] - m.height / 2) - pad
    H, W = shade.shape
    ax, ay = max(0, -x0), max(0, -y0)
    bx, by = min(big.shape[1], W - x0), min(big.shape[0], H - y0)
    region = shade[y0 + ay:y0 + by, x0 + ax:x0 + bx]
    np.maximum(region, s[ay:by, ax:bx], out=region)
    ink.paste(255, (x0 + pad, y0 + pad), m)


def make_poster_layer(font_path, logo_paths):
    """Возвращает (shade HxW float, overlay RGBA): кадр афиши = сцена × (1 − shade) + overlay."""
    shade = np.zeros((VH, VW), np.float32)
    ink = Image.new("L", (VW, VH), 0)
    size = 520
    while ImageFont.truetype(font_path, size).getlength("6/12") > VW * 0.86:
        size -= 10
    add_text(shade, ink, (VW / 2, 410), "6/12", ImageFont.truetype(font_path, size), 0, 170, 0.42)
    small = ImageFont.truetype(font_path, 62)
    y = 690
    for line in LINES:                                       # заглавные с разрядкой, как на образце
        add_text(shade, ink, (VW / 2, y), line.upper(), small, 10, 44, 0.38)
        y += 88
    overlay = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
    overlay.paste(Image.new("RGBA", (VW, VH), INK + (255,)), (0, 0), ink)
    # логотипы одного размера — сверху, мелко
    lh = 96
    logos = [fit_size(load_rgba(p, height=lh), height=lh, width=170) for p in logo_paths]
    gap = 54
    total = sum(l.width for l in logos) + gap * (len(logos) - 1)
    x = (VW - total) / 2
    for l in logos:
        overlay.alpha_composite(l, (int(x), int(90 + (lh - l.height) / 2)))
        x += l.width + gap
    return shade, overlay


def apply_poster(frame, shade, overlay, amount):
    if amount <= 0:
        return frame
    arr = np.array(frame).astype(np.float32)
    arr[..., :3] *= (1 - shade * amount)[..., None]
    out = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGBA")
    ov = overlay if amount >= 1 else Image.fromarray(
        (np.array(overlay).astype(np.float32) * np.array([1, 1, 1, amount], np.float32)).astype(np.uint8), "RGBA")
    out.alpha_composite(ov)
    return out


def poster_amount(t):
    """0 — чистый радар, 1 — афиша; переходы растворением XFADE."""
    amt = 0.0
    for i, (s, kind) in enumerate(SEGMENTS):
        if t < s:
            break
        target = 1.0 if kind == "poster" else 0.0
        prev = 1.0 if i > 0 and SEGMENTS[i - 1][1] == "poster" else 0.0
        amt = prev + (target - prev) * smooth((t - s) / XFADE)
    return amt


# ------------------------------------------------------------------ сборка
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--track", required=True)
    ap.add_argument("--start", type=float, default=28.0)
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--cache", required=True, help="папка кеша одного фото (photo.json, background.png, el_*.png)")
    ap.add_argument("--w", required=True)
    ap.add_argument("--ut2", required=True)
    ap.add_argument("--logos", required=True, help="через запятую")
    ap.add_argument("--font", required=True)
    a = ap.parse_args()

    print("звук, сцена, слой афиши…", flush=True)
    scene = Scene(a.cache, a.track, a.start, a.bpm)
    wl = load_rgba(a.w, width=820)
    w_logo = wl.convert("L").convert("RGBA")
    w_logo.putalpha(wl.getchannel("A"))
    ut2 = load_rgba(a.ut2, width=820, height=900)
    shade, overlay = make_poster_layer(a.font, a.logos.split(","))

    ff = subprocess.Popen(
        [rd.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}", "-r", str(FPS),
         "-i", "-", "-ss", f"{a.start:.3f}", "-t", f"{DUR:.3f}", "-i", a.track,
         "-af", f"afade=t=in:st=0:d=0.3,afade=t=out:st={DUR - 1.5}:d=1.5",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    black = Image.new("RGBA", (VW, VH), (0, 0, 0, 255))
    dt, n = 1 / FPS, int(DUR * FPS)
    still = None
    for fi in range(n):
        t = fi * dt
        sc = scene.frame(t, dt) if t >= W_HOLD_END - dt else None
        if t < W_HOLD_END:                                   # 1: крупно W
            fr = black.copy()
            z = 1.0 + 0.05 * t / W_HOLD_END
            paste_center(fr, w_logo.resize((round(w_logo.width * z), round(w_logo.height * z)), Image.LANCZOS),
                         VW / 2, VH / 2, smooth(t / W_IN))
        elif t < W_DISSOLVE_END:                             # 2: W растворяется в сцене
            u = smooth((t - W_HOLD_END) / (W_DISSOLVE_END - W_HOLD_END))
            fr = Image.blend(black, sc, u)
            paste_center(fr, w_logo.resize((round(w_logo.width * 1.05), round(w_logo.height * 1.05))),
                         VW / 2, VH / 2, 1 - u)
        else:                                                # 3: радар ↔ афиша
            fr = apply_poster(sc, shade, overlay, poster_amount(t))
        tu = t - UT2_START                                   # мерцание ut2 в участке радара
        if 0 <= tu < UT2_FLICKER + UT2_HOLD + UT2_OUT:
            if tu < UT2_FLICKER:
                al = 1.0 if int(tu / (scene.beat / 8)) % 2 == 0 else 0.0
            elif tu < UT2_FLICKER + UT2_HOLD:
                al = 1.0
            else:
                al = 1 - smooth((tu - UT2_FLICKER - UT2_HOLD) / UT2_OUT)
            fr = fr.copy()
            paste_center(fr, ut2, VW / 2, VH / 2, al)
        if t > DUR - 0.8:
            fr = Image.blend(fr, black, smooth((t - (DUR - 0.8)) / 0.8))
        if abs(t - 27.0) < dt / 2:
            still = fr.convert("RGB")
        ff.stdin.write(np.array(fr.convert("RGB")).tobytes())
        if fi % 150 == 0:
            print(f"  кадр {fi}/{n}", flush=True)
    ff.stdin.close()
    ff.wait()
    if still:
        still.save(Path(a.out).with_suffix(".png"))
    print("готово:", a.out)


if __name__ == "__main__":
    main()
