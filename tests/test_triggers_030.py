"""0.3.0 п. 12: новые триггеры №1 / №12 / №16 / №18 — синтетический звук и действия со сценой; счётчик (п. 6)."""
import math
import time
import unittest

import numpy as np

import tests  # noqa: F401
from tests.ui_harness import app, window

SR, HOP = 48000, 512


def engine():
    from smena.audio.capture import AudioEngine
    from smena.audio.triggers import Triggers
    from smena.params import Params
    p = Params()
    eng = AudioEngine()
    eng.triggers = Triggers(eng, p)
    eng.triggers.t0 = 0.0                          # время в тесте — с нуля
    eng.log_event = lambda *a, **k: None
    return eng, p


def feed(eng, x, t0=0.0):
    """Моно-сигнал → блоками в анализ с «виртуальным» временем; → время конца."""
    n = len(x) // HOP
    for i in range(n):
        t = t0 + (i + 1) * HOP / SR
        eng._process(x[i * HOP:(i + 1) * HOP].reshape(-1, 1), t)
    return t0 + n * HOP / SR


def music(sec, freqs=(110, 220, 330, 1200, 3100), amp=0.25, seed=0):
    """Ровная «музыка»: аккорд + шумовой хэт на каждой доле 120 BPM."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(sec * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs)
    env = np.exp(-((t % 0.5) / 0.03))
    x = x * 0.7 + rng.normal(0, 0.3, len(t)) * env
    return (x * amp).astype(np.float32)


def chord(names, sec, amp=0.2):
    t = np.arange(int(sec * SR)) / SR
    f = [261.63 * 2 ** (k / 12) for k in names]
    x = sum(np.sin(2 * np.pi * fr * t) + 0.4 * np.sin(4 * np.pi * fr * t) for fr in f) / len(f)
    pulse = 0.6 + 0.4 * np.exp(-((t % 0.5) / 0.08))
    return (x * pulse * amp).astype(np.float32)


class DetectTests(unittest.TestCase):
    def test_01_new_section_after_near_pause(self):
        eng, _ = engine()
        tr = eng.triggers
        t = feed(eng, music(24))
        self.assertEqual(tr.counts[1], 0, "ровная музыка — не новый раздел")
        t = feed(eng, music(2.0, amp=0.25 * 10 ** (-30 / 20), seed=1), t)     # почти пауза: −30 дБ
        t_back = t
        feed(eng, music(3, seed=2), t)
        self.assertEqual(tr.counts[1], 1)
        n, ft, _ = [e for e in tr.events if e[0] == 1][-1]
        self.assertLess(ft - t_back, 0.6)                                  # сразу после возврата

    def test_01_new_section_after_silence(self):
        eng, _ = engine()
        tr = eng.triggers
        t = feed(eng, music(24))
        t = feed(eng, np.zeros(int(1.5 * SR), np.float32), t)              # полная тишина 1.5 с
        feed(eng, music(2, seed=3), t)
        self.assertEqual(tr.counts[1], 1)

    def test_12_chord_change(self):
        eng, _ = engine()
        tr = eng.triggers
        t = feed(eng, chord((0, 4, 7), 30))                                # до мажор
        n0 = tr.counts[12]
        feed(eng, chord((6, 10, 13), 10), t)                               # фа-диез мажор
        self.assertGreater(tr.counts[12], n0)
        self.assertLessEqual(tr.counts[12] - n0, 2, "не постоянно")
        mag = [e[2] for e in tr.events if e[0] == 12][-1]
        self.assertTrue(0.0 <= mag <= 1.0)                                 # сила — громкость 0..1

    def test_18_himid_attacks(self):
        eng, _ = engine()
        tr = eng.triggers
        rng = np.random.default_rng(4)
        x = (rng.normal(0, 0.01, int(20 * SR))).astype(np.float32)        # тихий фон
        t = np.arange(len(x)) / SR
        burst = np.sin(2 * np.pi * 3500 * t) * np.exp(-((t % 1.0) / 0.02)) * (t > 6)
        feed(eng, x + 0.5 * burst.astype(np.float32))
        self.assertGreater(tr.counts[18], 3)

    def test_counter_and_reset(self):
        eng, _ = engine()
        tr = eng.triggers
        tr.fire(4, 1.0)
        tr.fire(4, 2.0)
        tr.manual(4)                                                       # ручной ▶ не считается
        self.assertEqual(tr.counts[4], 2)
        self.assertGreater(tr.per_min(4, now=tr.count_t0 + 60), 1.9)
        tr.reset_counts()
        self.assertEqual(sum(tr.counts.values()), 0)


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.win = window()
        c = self.win.clock
        if not c.master or len(c.master.elements) < 6:
            self.skipTest("нужно фото с 6+ элементами")
        c.goto(c.master.index)
        c.beat = math.floor(c.beat) + 0.1
        c.fx_in, c.effect = 1.0, 1.0                 # ВХОД FX и ОРИГИНАЛ — без ослабления
        for e in c.master.elements:
            e.diffuse = 0.0
            e.flick_in = False

    def test_01_half_of_elements(self):
        c, a = self.win.clock, self.win.actions
        vis = [e for e in c.master.elements if e.rank < c.gran and e.visible(c.beat)]
        n = a.new_section(math.ceil(c.beat))
        self.assertEqual(n, (len(vis) + 1) // 2)
        gone = [e for e in vis if e.t_out is not None or e.flicker_from is not None]
        self.assertEqual(len(gone), n)
        ranks = sorted(e.rank for e in gone)
        self.assertEqual(ranks, sorted(e.rank for e in vis)[::2])          # крупные и мелкие поровну
        if c.future:
            come = [e for e in c.future.elements if e.t_in is not None]
            self.assertGreater(len(come), 0)

    def test_12_some_elements_scale(self):
        c, a = self.win.clock, self.win.actions
        c.effect = 1.0
        chosen = a.zoom_some(c.beat, 0.5)
        self.assertTrue(3 <= len(chosen) <= 6, len(chosen))
        L = chosen[0].zoom_len
        a.continuous(time.perf_counter(), 0.016, c.beat + L / 2)
        for e in c.master.elements:
            if e in chosen:
                self.assertNotAlmostEqual(e.scale, 1.0, places=2)
                self.assertTrue(0.6 <= e.scale <= 1.6)
            else:
                self.assertEqual(e.scale, 1.0)

    def test_18_round_spin_only(self):
        c, a = self.win.clock, self.win.actions
        els = c.master.elements
        for i, e in enumerate(els):
            e.round, e.spin, e.spin_v, e.spin_flip = (0.97 if i % 2 == 0 else 0.4), 0.0, 0.0, -1e9
        spun = a.spin_round(1.0)
        self.assertEqual({id(e) for e in spun} & {id(e) for e in els}, {id(e) for e in els[::2]})
        d0 = els[0].spin_dir
        a.continuous(time.perf_counter(), 0.05, c.beat)
        self.assertNotEqual(els[0].spin, 0.0)
        self.assertEqual(els[1].spin, 0.0)
        a.spin_round(1.0)
        self.assertEqual(els[0].spin_dir, d0)                               # атака сразу же — без рывка назад
        c.beat += 4.0
        a.spin_round(1.0)
        self.assertEqual(els[0].spin_dir, -d0)                              # через такт — в другую сторону


class ContentRotationTests(unittest.TestCase):
    def test_alpha_fixed_rgb_rotates(self):
        """№16: содержимое поворачивается внутри контура — альфа та же, картинка другая."""
        import moderngl
        win = window()
        a = app()
        t_end = time.monotonic() + 15
        while win.view.gl.renderer is None and time.monotonic() < t_end:
            a.processEvents()
            time.sleep(0.02)
        gl = win.view.gl
        gl.makeCurrent()
        r = gl.renderer
        ctx = r.ctx
        W = H = 64
        yy, xx = np.mgrid[0:H, 0:W]
        img = np.zeros((H, W, 4), np.uint8)
        img[..., 0] = xx * 4                                               # градиент по X
        img[..., 3] = np.where(np.hypot(xx - 32, yy - 32) < 20, 255, 0)  # круглый силуэт
        tex = ctx.texture((W, H), 4, img.tobytes())
        col = ctx.texture((W, H), 4)
        fbo = ctx.framebuffer(color_attachments=[col])
        pe = r.prog_el

        def draw(crot):
            fbo.use()
            ctx.viewport = (0, 0, W, H)
            ctx.clear(0, 0, 0, 0)
            ctx.disable(moderngl.BLEND)
            tex.use(0)
            r.paper_none.use(1)
            pe["tex"].value, pe["paper"].value = 0, 1
            pe["canvas"].value = (W, H)
            pe["rect"].value = (0, 0, W, H)
            pe["inner_off"].value, pe["inner_scale"].value = (0.0, 0.0), (1.0, 1.0)
            pe["news"].value, pe["angle"].value = 0.0, 0.0
            pe["crot"].value, pe["esize"].value = crot, (W, H)
            pe["pol"].value, pe["nstrip"].value, pe["offs"].value = 0, 2, [0.0] * 8
            pe["opacity"].value = 1.0
            r.vao_el.render(moderngl.TRIANGLE_STRIP)
            return np.frombuffer(fbo.read(components=4), np.uint8).reshape(H, W, 4).astype(int)

        try:
            f0, f1 = draw(0.0), draw(math.pi / 2)
            self.assertEqual(int(np.abs(f0[..., 3] - f1[..., 3]).max()), 0)    # силуэт стоит
            self.assertGreater(np.abs(f0[..., 0] - f1[..., 0])[f0[..., 3] > 0].mean(), 20)
        finally:
            for o in (fbo, col, tex):
                o.release()
            gl.doneCurrent()


class ShapeTests(unittest.TestCase):
    def test_roundness(self):
        from smena.scene.shape import ROUND_MIN, roundness_alpha
        yy, xx = np.mgrid[0:200, 0:300]
        circle = np.hypot(xx - 150, yy - 100) < 80
        square = (abs(xx - 150) < 70) & (abs(yy - 100) < 70)
        strip = (abs(xx - 150) < 120) & (abs(yy - 100) < 30)
        self.assertGreater(roundness_alpha(circle.astype(float)), ROUND_MIN)
        self.assertLess(roundness_alpha(square.astype(float)), ROUND_MIN)
        self.assertLess(roundness_alpha(strip.astype(float)), ROUND_MIN)


if __name__ == "__main__":
    unittest.main()
