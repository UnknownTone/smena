"""Производительность: кадр 1920×1080 со всеми эффектами сразу должен успевать в живом показе (≤ 33 мс — 30 к/с;
цель — 60 к/с). Время — с чтением кадра (как при записи REC), поэтому оценка сверху."""
import time
import unittest

import numpy as np

from tests.test_effects import IDS


class PerfTests(unittest.TestCase):
    def test_all_effects_frame_time(self):
        from tests.ui_harness import app, window
        win, a = window(), app()
        t_end = time.monotonic() + 15
        while (win.view.gl.renderer is None or not win.clock.entries) and time.monotonic() < t_end:
            a.processEvents()
            time.sleep(0.02)
        gl = win.view.gl
        if gl.renderer is None:
            self.skipTest("нет OpenGL")
        p = win.params
        for i in IDS:
            p.set(f"fx.{i}.on", True)
            p.set(f"fx.{i}.amt", 100.0)
        win.set_render_size((1920, 1080))
        times = []
        try:
            for k in range(90):
                win.frame()
                win.clock.hit = 1.0 if k % 8 == 0 else win.clock.hit
                gl.makeCurrent()
                r = gl.renderer
                t0 = time.perf_counter()
                r.render(win.clock, win.loader, win.overlay_args(r))
                r.output(win.mapping, 1.0, use_mask=False)
                r.out_fbo.read(components=3)
                times.append(time.perf_counter() - t0)
                gl.doneCurrent()
                a.processEvents()
        finally:
            p.reset_effects()
        ms = np.median(times[10:]) * 1000
        print(f"\n  кадр со всеми эффектами: {ms:.1f} мс (медиана), {1000 / ms:.0f} к/с")
        self.assertLess(ms, 33.0)


if __name__ == "__main__":
    unittest.main()
