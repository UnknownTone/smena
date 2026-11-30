r"""Офлайн-рендер настоящим движком SMENA: трек + набор фото (с кешем) → mp4 1920×1080 со звуком.

Время виртуальное (time.perf_counter подменён): каждый кадр — ровно 1/FPS с, звук подаётся в анализ блоками
по 512 сэмплов с теми же отметками времени, что при живом звуке; перед кадром фото гарантированно подгружены.
Поэтому результат не зависит от скорости машины и без пропусков. Настройки автора не меняются.

Запуск (.venv-smena):
  python tools/render/offline.py ТРЕК ПАПКА_ФОТО КЕШ ВЫХОД.mp4 [--dur 480] [--start 0] [--preset slow]
         [--triggers ИМЯ] [--photos-per-run 0] [--test] [--set ключ=значение ...]
  --test — лёгкий файл для проверки (1280×720, сильное сжатие).
  --photos-per-run N — подобрать ПЕРИОД T так, чтобы за --dur прошли N фото (0 — не трогать T).
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time as _time
from pathlib import Path

VT = [0.0]                                   # виртуальное время, с
_real_sleep = _time.sleep
_time.perf_counter = lambda: VT[0]           # до импорта smena: все модули зовут time.perf_counter()

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ["SMENA_SMOKE"] = "1"              # ничего не сохранять в настройки автора

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SR, HOP = 48000, 512


def decode(track, start, dur):
    from smena.audio.capture import ffmpeg_exe
    p = subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{start}", "-t", f"{dur}", "-i", str(track),
                        "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"], capture_output=True, check=True)
    return np.frombuffer(p.stdout, np.float32).reshape(-1, 2)


def estimate_bpm(audio, params):
    """Предпрогон: темп по первым 2 минутам тем же трекером, что в программе."""
    from smena.audio.capture import AudioEngine
    from smena.audio.triggers import Triggers
    eng = AudioEngine()
    eng.triggers = Triggers(eng, params)
    n = min(len(audio), SR * 120) // HOP
    for i in range(n):
        VT[0] = (i + 1) * HOP / SR
        eng._process(audio[i * HOP:(i + 1) * HOP], VT[0])
    return eng.beat.grid_bpm, eng.beat.conditional


def parse_val(v):
    try:
        return json.loads(v)
    except ValueError:
        return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("track")
    ap.add_argument("photos")
    ap.add_argument("cache")
    ap.add_argument("out")
    ap.add_argument("--dur", type=float, default=480.0)
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--triggers", default=None, help="таблица триггеров из <кеш>/triggers")
    ap.add_argument("--photos-per-run", type=int, default=0)
    ap.add_argument("--fade", type=float, default=4.0, help="затухание звука и картинки в конце, с")
    ap.add_argument("--test", action="store_true", help="лёгкий файл для проверки: 1280×720, сильнее сжатие")
    ap.add_argument("--set", nargs="*", default=[], help="ключ=значение поверх пресета")
    a = ap.parse_args()
    W, H = map(int, a.size.split("x"))
    FPS = a.fps

    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])

    from smena.app import setup_logging
    from smena.audio.capture import AudioEngine, ffmpeg_exe
    from smena.audio.triggers import Triggers
    from smena.params import Params
    from smena.settings import Settings
    from smena.ui.main_window import MainWindow
    from smena.ui.theme import THEME
    setup_logging()

    s = Settings()
    s.save = lambda: None
    s["photos_dir"], s["cache_dir"] = str(Path(a.photos)), str(Path(a.cache))
    s["render_size"], s["hud"], s["photo_fill"] = [W, H], False, True
    s["trigger_config"] = a.triggers
    s["window_geometry"] = None
    THEME.load(app, s["theme"])
    params = Params()
    params.load_preset(a.preset)
    for kv in a.set:
        k, v = kv.split("=", 1)
        params.set(k, parse_val(v))

    print("звук…", flush=True)
    audio = decode(a.track, a.start, a.dur)
    bpm, cond = estimate_bpm(audio, params)
    VT[0] = 0.0
    print(f"темп {bpm:.1f}{' (условный)' if cond else ''}", flush=True)

    engine = AudioEngine()
    engine.triggers = Triggers(engine, params)
    win = MainWindow(app, s, engine, params)
    win.ui_timer.stop()
    win.gl_timer.stop()
    win.move(-2600, 0)
    win.resize(1920, 1040)
    win.show()
    t_end = _time.monotonic() + 20
    while (win.view.gl.renderer is None or not win.clock.entries) and _time.monotonic() < t_end:
        app.processEvents()
        _real_sleep(0.02)
    gl = win.view.gl
    if gl.renderer is None or not win.clock.entries:
        sys.exit(f"нет GL или фото с кешем: GL={gl.gl_renderer!r}, фото={len(win.clock.entries)}")
    if a.triggers:
        win.triggers_tab.load_cfg(a.triggers)
    if a.photos_per_run:
        bar = 4 * 60.0 / bpm
        T = int(min(32, max(4, round(a.dur / a.photos_per_run / bar))))
        params.set("T", T)
        print(f"ПЕРИОД T = {T} тактов ≈ {T * bar:.1f} с на фото", flush=True)
    win.set_render_size((W, H))
    print(f"фото: {len(win.clock.entries)}, GL: {gl.gl_renderer}", flush=True)

    cq = "30" if a.test else "18"
    enc = ["-c:v", "h264_nvenc", "-preset", "p6", "-cq", cq, "-b:v", "0"]
    probe = subprocess.run([ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x144:d=0.1",
                            "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    if probe.returncode != 0:
        enc = ["-c:v", "libx264", "-preset", "medium", "-crf", "28" if a.test else "18"]
    dur = len(audio) / SR
    fo = max(0.0, dur - a.fade)
    proc = subprocess.Popen(
        [ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-ss", f"{a.start}", "-t", f"{dur:.3f}", "-i", str(a.track),
         "-vf", f"vflip,fade=t=in:st=0:d=1.5,fade=t=out:st={fo:.3f}:d={a.fade}" + (",scale=1280:720" if a.test else ""),
         "-af", f"afade=t=in:st=0:d=0.05,afade=t=out:st={fo:.3f}:d={a.fade}",
         "-map", "0:v", "-map", "1:a", *enc, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k" if a.test else "320k",
         "-movflags", "+faststart", "-shortest", str(a.out)], stdin=subprocess.PIPE)

    n_frames = int(dur * FPS)
    blk = 0
    n_blk = len(audio) // HOP
    t0 = _time.monotonic()
    for f in range(n_frames):
        tf = f / FPS
        while blk < n_blk and (blk + 1) * HOP / SR <= tf:               # звук, прозвучавший к этому кадру
            VT[0] = (blk + 1) * HOP / SR
            engine._process(audio[blk * HOP:(blk + 1) * HOP], VT[0])
            blk += 1
        VT[0] = tf
        win.frame()                                                      # LFO, клок, действия, заказ фото
        need = win.clock.needed()
        while any(win.loader.get(e) is None for e in need):
            app.processEvents()
            _real_sleep(0.002)
        gl.makeCurrent()
        r = gl.renderer
        r.render(win.clock, win.loader, win.overlay_args(r))
        r.output(win.mapping, win.brightness(), use_mask=False)
        proc.stdin.write(r.out_fbo.read(components=3, alignment=1))
        gl.doneCurrent()
        if f % 300 == 0:
            app.processEvents()
            el = _time.monotonic() - t0
            eta = el / (f + 1) * (n_frames - f - 1)
            m = win.clock.master
            print(f"кадр {f}/{n_frames}  {tf / 60:4.1f} мин  фото {m.index + 1 if m else '-'}  "
                  f"осталось ~{eta / 60:.1f} мин", flush=True)
    proc.stdin.close()
    proc.wait()
    print("готово:", a.out, flush=True)
    win.close()


if __name__ == "__main__":
    main()
