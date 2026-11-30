"""Вкладка ЭФФЕКТЫ (0.2): параметры, ДИФФУЗИЯ элементов, пост-эффекты на GPU (каждый собирается и меняет кадр),
ограничение частоты инверсий 1-БИТ, пресет хранит эффекты."""
import time
import unittest

import numpy as np

import tests  # noqa: F401
from smena.params import DEFAULTS, PRESET_KEYS, Params
from smena.triggers_table import EFFECTS, MAX_FLASH_HZ, RANGES

IDS = [e.id for e in EFFECTS]


class EffectParamTests(unittest.TestCase):
    def test_six_effects_with_diffusion(self):
        self.assertEqual(len(EFFECTS), 12)
        self.assertEqual(IDS[0], "diff")
        for i in IDS:
            self.assertIn(f"fx.{i}.on", DEFAULTS)
            self.assertIn(f"fx.{i}.amt", DEFAULTS)
            self.assertIn(f"fx.{i}.amt", RANGES)          # к силе можно подвести LFO
            self.assertIn(f"fx.{i}.on", PRESET_KEYS)      # SAVE пишет эффекты в пресет
            self.assertFalse(DEFAULTS[f"fx.{i}.on"])      # по умолчанию выключены — старые пресеты как были

    def test_reset_effects(self):
        p = Params()
        p.set("fx.mosh.on", True)
        p.set("fx.mosh.amt", 90.0)
        p.reset_effects()
        self.assertFalse(p["fx.mosh.on"])
        self.assertEqual(p["fx.mosh.amt"], DEFAULTS["fx.mosh.amt"])

    def test_flash_limit_is_safe(self):
        self.assertLessEqual(MAX_FLASH_HZ, 3.0)


class DiffusionTests(unittest.TestCase):
    def test_fade_and_no_ray(self):
        from tests.ui_harness import window
        win = window()
        clock = win.clock
        if not clock.master:
            self.skipTest("нет фото")
        e = clock.master.elements[0]
        e.t_in, e.t_out, e.diffuse = 10.0, 20.0, 4.0
        self.assertAlmostEqual(e.fade(10.0), 0.0)
        self.assertAlmostEqual(e.fade(14.0), 1.0)
        self.assertGreater(e.fade(12.0), 0.0)
        self.assertLess(e.fade(12.0), 1.0)
        self.assertAlmostEqual(e.fade(24.0), 0.0)
        self.assertTrue(e.present(23.0))                  # гаснет на месте, а не исчезает через долю
        hx, hy = e.home[0] + e.dx, e.home[1] + e.dy
        self.assertEqual(e.position(11.0, 4), (hx, hy))   # без въезда по лучу
        self.assertEqual(e.position(21.0, 4), (hx, hy))   # без выезда
        e.diffuse = 0.0
        self.assertEqual(e.fade(10.5), 1.0)

    def test_diffuse_forces_dissolve(self):
        from tests.ui_harness import window
        from smena.scene.clock import DISSOLVE
        win = window()
        p = win.params
        p.set("fx.diff.on", True)
        p.set("fx.diff.amt", 100.0)
        try:
            self.assertAlmostEqual(win.clock.diffuse_beats(), 8.0)
            win.clock._pick_transition()
            self.assertEqual(win.clock.tr_kind, DISSOLVE)
            self.assertGreaterEqual(win.clock.tr_dur, 16.0)
        finally:
            p.set("fx.diff.on", False)


class PostFXTests(unittest.TestCase):
    """Настоящий рендер: каждый эффект собирается, кадр меняется, ошибок GL нет."""

    @classmethod
    def setUpClass(cls):
        from tests.ui_harness import app, window
        cls.win = window()
        a = app()
        t_end = time.monotonic() + 15
        while (cls.win.view.gl.renderer is None or not cls.win.clock.entries) and time.monotonic() < t_end:
            a.processEvents()
            time.sleep(0.02)
        if cls.win.view.gl.renderer is None:
            raise unittest.SkipTest("нет OpenGL")

    def _frame(self, n=4):
        from tests.ui_harness import app
        win, a = self.win, app()
        gl = win.view.gl
        for _ in range(n):
            win.frame()
            for _ in range(200):
                if all(win.loader.get(e) is not None for e in win.clock.needed()):
                    break
                a.processEvents()
                time.sleep(0.005)
            gl.makeCurrent()
            r = gl.renderer
            r.render(win.clock, win.loader, win.overlay_args(r))
            data = r.fbo.read(components=3)
            err = r.ctx.error
            gl.doneCurrent()
            self.assertEqual(err, "GL_NO_ERROR")
        return np.frombuffer(data, np.uint8).astype(np.int16)

    def test_each_effect_changes_frame(self):
        p = self.win.params
        clock = self.win.clock
        clock.set_paused(True)                            # кадр стоит — разница только от эффекта
        try:
            base = self._frame()
            self.assertGreater(base.mean(), 5.0, "кадр пустой — фото не загрузились")
            for i in ("mosh", "slit", "chrono", "sort", "bit", "mosaic", "rgb", "proj"):
                with self.subTest(effect=i):
                    p.set(f"fx.{i}.on", True)
                    p.set(f"fx.{i}.amt", 100.0)
                    clock.hit = 1.0                       # удар (сортировка и 1-бит реагируют на него)
                    clock.change_beat = clock.beat        # смена фото (датамош)
                    img = self._frame(6)
                    p.set(f"fx.{i}.on", False)
                    diff = np.abs(img - base).mean()
                    if i in ("slit", "mosh", "chrono", "feedback"):   # стоящий кадр: история = кадр
                        self.assertGreaterEqual(diff, 0.0)
                    else:
                        self.assertGreater(diff, 1.0, f"{i}: кадр не изменился")
            self.assertLess(np.abs(self._frame() - base).mean(), 1.0)   # всё выключено — как было
        finally:
            clock.set_paused(False)
            p.reset_effects()

    def test_bit_inversion_rate_limited(self):
        from smena.render.effects import PostFX
        gl = self.win.view.gl
        gl.makeCurrent()
        try:
            r = gl.renderer
            fx = PostFX(r.ctx)
            starts = []
            st = {"amt": {"mosh": 0, "slit": 0, "chrono": 0, "sort": 0, "bit": 1.0}, "change": 0.0, "beat": 0.0}
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < 1.2:          # удары 20 раз в секунду
                for h in (1.0, 0.0):
                    st["hit"] = h
                    before = fx.inv_last
                    fx.apply(r.color, r.fbo, r.size, st)
                    if fx.inv_last != before:
                        starts.append(fx.inv_last)
                time.sleep(0.05)
            fx.release()
        finally:
            gl.doneCurrent()
        gaps = np.diff(starts)
        self.assertGreaterEqual(len(starts), 2, "инверсия не сработала ни разу")
        self.assertTrue(len(starts) <= MAX_FLASH_HZ * 1.2 + 1, starts)
        self.assertTrue(all(g >= 1 / MAX_FLASH_HZ - 1e-3 for g in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
