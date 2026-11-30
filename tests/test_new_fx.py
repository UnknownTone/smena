"""Пробные эффекты (2026-11-30): ЗУМ-ПОГРУЖЕНИЕ, ЭХО ДВИЖЕНИЯ, ПРОЕКЦИИ СВЕТА."""
import time
import unittest

import numpy as np

import tests  # noqa: F401
from tests.ui_harness import app, window


def wait_gl(win):
    a = app()
    t_end = time.monotonic() + 15
    while (win.view.gl.renderer is None or not win.clock.entries) and time.monotonic() < t_end:
        a.processEvents()
        time.sleep(0.02)


def frame(win):
    """Кадр сцены настоящим рендером → (массив кадра, ошибка GL)."""
    a = app()
    win.frame()
    for _ in range(300):
        if all(win.loader.get(e) is not None for e in win.clock.needed()):
            break
        a.processEvents()
        time.sleep(0.005)
    gl = win.view.gl
    gl.makeCurrent()
    r = gl.renderer
    r.render(win.clock, win.loader, win.overlay_args(r))
    data = r.fbo.read(components=3)
    err = r.ctx.error
    gl.doneCurrent()
    return np.frombuffer(data, np.uint8).astype(np.int16), err


class LightPatchTests(unittest.TestCase):
    def test_patches_from_photo(self):
        from PySide6.QtGui import QImage
        from smena.scene.assets import light_patches
        from smena.runtime import ROOT
        img = QImage(256, 160, QImage.Format_RGB32)
        img.fill(0x202020)
        for x, y in ((40, 40), (180, 100)):                # два «окна»
            for dx in range(14):
                for dy in range(10):
                    img.setPixel(x + dx, y + dy, 0xfff0c0)
        ps = light_patches(img)
        self.assertGreaterEqual(len(ps), 2)
        (cx, cy, w, h), (pw, ph, data) = ps[0]
        self.assertEqual(len(data), pw * ph * 4)
        self.assertTrue(0 <= cx <= 1 and 0 <= cy <= 1)
        a = np.frombuffer(data, np.uint8).reshape(ph, pw, 4)[..., 3]
        self.assertGreater(a.max(), 200)                   # свет — непрозрачный
        self.assertLess(a[0, 0], 40)                       # край — мягкий
        demo = sorted((ROOT / "data" / "demo_photos").glob("*.jpg"))
        if demo:
            self.assertGreater(len(light_patches(QImage(str(demo[0])))), 0)


class EchoTests(unittest.TestCase):
    def test_ghosts_follow_movement(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        p.set("fx.echo.on", True)
        p.set("fx.echo.amt", 100.0)
        try:
            base = len(c.draw_list())
            moved = None
            for k in range(40):
                for inst in (c.master,):
                    for e in inst.elements:
                        e.dx = k * 6.0                     # элементы едут вправо
                out = c.draw_list()
                moved = len(out) - base
            self.assertGreater(moved, 0, "копий нет")
            out = c.draw_list()
            counts = {}
            for inst, e, *_ in out:
                counts[id(e)] = counts.get(id(e), 0) + 1
            busiest = max(counts, key=counts.get)              # элемент с копиями (на экране и движется)
            xs = [x for inst, e, x, *_ in out if id(e) == busiest]
            self.assertGreater(len(set(round(x) for x in xs)), 2)   # копии — в разных местах (разные моменты)
        finally:
            for e in c.master.elements:
                e.dx = 0.0
            p.set("fx.echo.on", False)
        self.assertEqual(len(c.draw_list()), base)


class ZoomTests(unittest.TestCase):
    def test_zoom_transition_renders(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        if len(c.entries) < 2:
            self.skipTest("нужно 2+ фото")
        p.set("fx.zoom.on", True)
        p.set("fx.zoom.amt", 0.0)                          # 4 доли — быстро
        try:
            c._rotate()                                    # смена фото прямо сейчас
            from smena.scene.clock import ZOOM
            self.assertEqual(c.tr_kind, ZOOM)
            us, frames = [], []
            c0 = c.c0
            for b in np.linspace(0.0, 3.99, 9):
                c.beat = c0 + b
                zs = c.zoom_state()
                self.assertIsNotNone(zs)
                us.append(zs[2])
                img, err = frame_at(win, c0 + b)
                self.assertEqual(err, "GL_NO_ERROR")
                frames.append(img)
            self.assertEqual(us, sorted(us))               # камера только приближается
            self.assertGreater(np.abs(frames[0] - frames[-1]).mean(), 3.0)
        finally:
            p.set("fx.zoom.on", False)

    def test_target_is_medium_central(self):
        win = window()
        c = win.clock
        if not c.master or not c.master.elements:
            self.skipTest("нет элементов")
        e = c._zoom_target(c.master)
        if e is not None:
            frac = e.w * e.h / (c.W * c.H)
            self.assertTrue(0.015 <= frac <= 0.25)


def frame_at(win, beat):
    """Кадр при заданной доле (без хода часов)."""
    gl = win.view.gl
    win.clock.beat = beat
    gl.makeCurrent()
    r = gl.renderer
    r.render(win.clock, win.loader, win.overlay_args(r))
    data = r.fbo.read(components=3)
    err = r.ctx.error
    gl.doneCurrent()
    return np.frombuffer(data, np.uint8).astype(np.int16), err


class ProjTests(unittest.TestCase):
    def test_projection_changes_frame(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        c.set_paused(True)
        c.fx_in = 1.0                                      # ВХОД FX (0.3.0): ввод после СТОП / ПУСК соседних тестов
        try:
            base, _ = frame(win)
            p.set("fx.proj.on", True)
            p.set("fx.proj.amt", 50.0)
            img, err = frame(win)
            self.assertEqual(err, "GL_NO_ERROR")
            self.assertGreater(np.abs(img - base).mean(), 0.5)
            p.set("fx.proj.amt", 100.0)                    # здание гаснет — кадр темнее
            dark, _ = frame(win)
            self.assertLess(dark.mean(), base.mean())
        finally:
            p.set("fx.proj.on", False)
            c.set_paused(False)


if __name__ == "__main__":
    unittest.main()
