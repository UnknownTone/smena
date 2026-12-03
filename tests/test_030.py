"""Правки 0.3.0 (docs/build/10_PRAVKI_030.md)."""
import unittest

import tests  # noqa: F401
from tests.ui_harness import window


class ManyWiresTests(unittest.TestCase):
    def test_one_lfo_many_inputs(self):
        win = window()
        p, patch = win.params, win.patch
        keys = ["bright", "orig", "fx.mosh.amt", "T", "tr.dur"]
        p.set("lfo.wires", [[1, k] for k in keys])
        win.mod.update(0.0)
        p.set("lfo1.depth", 80.0)
        for _ in range(5):
            win.mod.update(0.0)
        self.assertEqual(set(win.mod.offsets) & set(keys), set(keys))      # все пять качаются
        out = patch.jack("lfo1")
        patch.unplug(out)                                                   # правый клик по выходу — минус один
        self.assertEqual(len(p["lfo.wires"]), 4)
        p.set("lfo.wires", [])


class ForwardTests(unittest.TestCase):
    def test_fast_presses_and_stop(self):
        win = window()
        c = win.clock
        n = len(c.entries)
        if n < 3 or not c.master:
            self.skipTest("нужно 3+ фото")
        win.set_playing(True)
        i0 = c.master.index
        win.go_next()                                       # первое — на ближайшей доле
        self.assertTrue(c.shutter_pending)
        self.assertLessEqual(c.c_end - c.beat, 1.0 + 1e-6)
        win.go_next()                                       # второе до смены — сразу, ничего не теряется
        self.assertEqual(c.master.index, (i0 + 1) % n)
        win.set_playing(False)                              # на стопе — сразу
        i1 = c.master.index
        win.go_next()
        self.assertEqual(c.master.index, (i1 + 1) % n)
        win.set_playing(True)


class UndoTests(unittest.TestCase):
    def test_undo_redo(self):
        import time as _t
        from smena.params import Params
        p = Params()
        base = {k: p[k] for k in ("fx", "T", "bright")}
        for k, v in (("fx", 150.0), ("T", 8.0), ("bright", 60.0)):
            p.set(k, v)
            _t.sleep(0.9)                                   # разные действия, а не одно движение ручки
        for _ in range(3):
            p.undo()
        self.assertEqual({k: p[k] for k in base}, base)
        for _ in range(3):
            p.redo()
        self.assertEqual((p["fx"], p["T"], p["bright"]), (150.0, 8.0, 60.0))

    def test_one_knob_drag_is_one_record(self):
        from smena.params import Params
        p = Params()
        for x in range(10, 60, 5):
            p.set("fx", float(x))
        self.assertEqual(len(p.hist), 1)
        p.undo()
        self.assertEqual(p["fx"], 100.0)

    def test_preset_and_rnd_are_one_record(self):
        from smena.params import Params
        p = Params()
        Params.install_factory()
        p.load_preset("trance")
        p.randomize_bank()
        self.assertEqual([h["label"] for h in p.hist][-2:], ["пресет «trance»", "RND банка"])
        snap = dict(p.v)
        p.undo()
        self.assertNotEqual(dict(p.v), snap)
        self.assertEqual(p.undo(), "пресет «trance»")
        self.assertEqual(p.redo_label(), "пресет «trance»")

    def test_log_buttons(self):
        win = window()
        lt = win.log_tab
        win.params.set("fx", 33.0)
        self.assertTrue(lt.undo_btn.isEnabled())
        self.assertIn("fx", lt.undo_btn.toolTip())
        lt.undo_btn.click()
        self.assertTrue(lt.redo_btn.isEnabled())
        lt.redo_btn.click()
        self.assertEqual(win.params["fx"], 33.0)


class SetsTests(unittest.TestCase):
    def test_step_between_known_sets(self):
        from smena.runtime import ROOT
        win = window()
        s = win.settings
        a = {"photos_dir": str(ROOT / "data" / "sample_cache"), "cache_dir": str(ROOT / "data" / "sample_cache"),
             "trigger_config": None}
        b = {"photos_dir": str(ROOT / "data" / "demo_photos"), "cache_dir": str(ROOT / "data" / "sample_cache"),
             "trigger_config": None}
        old = (s["photos_dir"], s["cache_dir"], s.v.get("known_sets"))
        try:
            s["known_sets"] = [a, b]
            s["photos_dir"], s["cache_dir"] = a["photos_dir"], a["cache_dir"]
            nxt = win.photos_tab.step_set(1)
            self.assertEqual(nxt["photos_dir"], b["photos_dir"])
            self.assertEqual(s["photos_dir"], b["photos_dir"])
            self.assertEqual(win.photos_tab.step_set(1)["photos_dir"], a["photos_dir"])   # по кругу
        finally:
            s["photos_dir"], s["cache_dir"], s["known_sets"] = old[0], old[1], old[2] or []
            win.photos_tab.rescan()


class TipsTests(unittest.TestCase):
    def test_tips_in_ticker(self):
        from smena.tips import GENERAL, Tips
        t = Tips(seed=1)
        seen = {t.next() for _ in range(len(GENERAL))}
        self.assertEqual(seen, set(GENERAL))                 # круг без повторов
        win = window()
        sc = win.status_scope
        sc.events.clear()                                    # 0.9.2: события старта — первыми, по приоритету
        sc._last_shown = __import__("time").monotonic()
        kinds = set()
        for _ in range(6):
            sc._next_text()
            kinds.add(sc.kind)
        self.assertIn("tip", kinds)
        self.assertTrue(any("RND" in s or "LFO" in s for s in GENERAL))


class FxInTests(unittest.TestCase):
    """п. 2: RUN FX — кривые кросс-фейдера и режимы КАДР / СТАРТ."""

    def test_curves(self):
        from smena.scene.fxin import CURVES, curve
        self.assertGreaterEqual(len(CURVES), 6)
        for i, name in enumerate(CURVES):
            self.assertAlmostEqual(curve(i, 0.0), 0.0, places=6, msg=name)
            self.assertAlmostEqual(curve(i, 1.0), 1.0, places=6, msg=name)
            ys = [curve(i, j / 200) for j in range(201)]
            if name == "ОТСКОК":
                self.assertGreater(max(ys), 1.0)                 # перелёт выше 1
            else:
                self.assertTrue(all(b >= a - 1e-9 for a, b in zip(ys, ys[1:])), name)   # монотонна

    def test_modes(self):
        from smena.scene.fxin import level
        vals = {"fxin": 80.0, "tr.dur": 4.0, "fxin.curve": 0, "fxin.mode": 0}
        v = vals.__getitem__
        k, u = level(vals, v, beat=10.0, change_beat=10.0, start_beat=0.0)   # КАДР: смена фото — с нуля
        self.assertEqual((k, u), (0.0, 0.0))
        k, _ = level(vals, v, beat=12.0, change_beat=10.0, start_beat=0.0)   # середина ДЛИТ.
        self.assertAlmostEqual(k, 0.4)
        k, u = level(vals, v, beat=15.0, change_beat=10.0, start_beat=0.0)
        self.assertEqual((k, u), (0.8, 1.0))                                # вышла на уровень фейдера
        vals["fxin.mode"] = 1                     # 0.9.2 СТАРТ: первое фото 0 → RUN FX, потом к полной силе
        k, _ = level(vals, v, beat=8.0, change_beat=0.0, start_beat=0.0, start_end=16.0)
        self.assertAlmostEqual(k, 0.4)
        k, _ = level(vals, v, beat=16.0, change_beat=16.0, start_beat=0.0, start_done=16.0)
        self.assertAlmostEqual(k, 0.8)
        k, _ = level(vals, v, beat=30.0, change_beat=30.0, start_beat=0.0, start_done=16.0)
        self.assertAlmostEqual(k, 1.0)

    def test_window_control(self):
        win = window()
        p = win.params
        old = (p["fxin"], p["fxin.curve"], p["fxin.mode"])
        try:
            win.fxin.screen.mousePressEvent(type("E", (), {"button": lambda self: 1})())
            self.assertEqual(p["fxin.curve"], (old[1] + 1) % 8)
            win.fxin.mode.click()
            self.assertEqual(p["fxin.mode"], 1 - old[2])
            p.set("fxin", 0.0)
            win.clock.update(__import__("time").perf_counter())
            self.assertEqual(win.clock.fx_in, 0.0)
            self.assertIn("fxin", __import__("smena.params", fromlist=["PRESET_KEYS"]).PRESET_KEYS)
            self.assertIsNotNone(win.patch.jack("fxin"))                     # гнездо LFO
        finally:
            p.set("fxin", old[0]); p.set("fxin.curve", old[1]); p.set("fxin.mode", old[2])


class GeometryTests(unittest.TestCase):
    """п. 9: ГЕОМЕТРИЯ — 0 % исходная альфа, 50 % углы скруглены, 100 % почти эллипс по рамке; ГАЗЕТЫ нет."""

    def test_params(self):
        from smena.params import DEFAULTS, PRESET_KEYS
        from smena.triggers_table import GLOBAL_BY_KEY, RANGES
        self.assertNotIn("news", DEFAULTS)
        self.assertIn("geom", PRESET_KEYS)
        self.assertIn("geom", RANGES)                                   # гнездо LFO
        self.assertEqual(GLOBAL_BY_KEY["geom"].default, 0)
        win = window()
        self.assertIn("geom", win.bank_r.globals)                      # фейдер в правом банке

    def test_silhouette(self):
        import time as _t

        import moderngl
        import numpy as np
        from tests.ui_harness import app
        win = window()
        t_end = _t.monotonic() + 15
        while win.view.gl.renderer is None and _t.monotonic() < t_end:
            app().processEvents()
            _t.sleep(0.02)
        gl = win.view.gl
        gl.makeCurrent()
        r = gl.renderer
        ctx = r.ctx
        W = H = 128
        img = np.zeros((H, W, 4), np.uint8)
        img[..., :3] = 200
        img[8:120, 8:120, 3] = 255                                     # квадрат с острыми углами
        img[40:88, 40:88, 3] = 0                                       # и дыркой
        tex = ctx.texture((W, H), 4, img.tobytes())
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        col = ctx.texture((W, H), 4)
        fbo = ctx.framebuffer(color_attachments=[col])
        pe = r.prog_el

        def alpha(g):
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
            pe["news"].value, pe["angle"].value, pe["crot"].value = 0.0, 0.0, 0.0
            pe["esize"].value, pe["geom"].value = (W, H), g
            pe["pol"].value, pe["nstrip"].value, pe["offs"].value = 0, 2, [0.0] * 8
            pe["opacity"].value = 1.0
            r.vao_el.render(moderngl.TRIANGLE_STRIP)
            a = np.frombuffer(fbo.read(components=4), np.uint8).reshape(H, W, 4)[..., 3].astype(int)
            return a[::-1]                                             # строки снизу вверх → как в картинке

        try:
            src = img[..., 3].astype(int)
            a0, a5, a10 = alpha(0.0), alpha(0.5), alpha(1.0)
            self.assertLessEqual(int(np.abs(a0 - src).max()), 1)       # 0 % — исходная альфа
            self.assertLess(a5[9, 9], 128)                             # 50 % — угол срезан (скруглён)
            self.assertGreater(a5[64, 12], 128)                        # а край по середине стороны на месте
            yy, xx = np.mgrid[0:H, 0:W]
            ell = np.hypot((xx + 0.5) / W - 0.5, (yy + 0.5) / H - 0.5) < 0.5
            iou = ((a10 > 127) & ell).sum() / ((a10 > 127) | ell).sum()
            self.assertGreater(iou, 0.95)                              # 100 % — эллипс по рамке
        finally:
            for o in (fbo, col, tex):
                o.release()
            gl.doneCurrent()


if __name__ == "__main__":
    unittest.main()


class TriggerTipsTests(unittest.TestCase):
    """п. 8: подсказки триггеров — из одного места, у всех элементов канала."""

    def test_texts_for_all(self):
        from smena.triggers_table import DETAILS, HEAR, TRIGGERS, TUNE, trigger_tip
        for t in TRIGGERS:
            for d in (HEAR, DETAILS, TUNE):
                self.assertGreater(len(d[t.n]), 10)
            full = trigger_tip(t.n)
            self.assertIn(HEAR[t.n], full)
            self.assertIn(TUNE[t.n], full)

    def test_bank_channel_tips(self):
        from smena.triggers_table import HEAR, TUNE
        win = window()
        for n, ch in win.bank_l.channels.items():
            tag = f"№{n:02d}"
            self.assertIn(tag, ch.card)          # 0.9.2: у канала — карточка, не подсказка
            for w in (ch.lamp, ch.meter, ch.on, ch.play):
                self.assertIn(tag, w.toolTip(), (n, w))
            self.assertIn(TUNE[n], ch.gain.toolTip())
            self.assertIn(HEAR[n], ch.sens.toolTip())
            if ch.jack:
                self.assertIn(tag, ch.jack.toolTip())


class TriggersTabTests(unittest.TestCase):
    """п. 6: вкладка ТРИГГЕРЫ — индикатор признак / порог и счётчик срабатываний всех 20."""

    def test_counter_and_meters(self):
        win = window()
        tab, tr = win.triggers_tab, win.engine.triggers
        self.assertEqual(len(tab.bars), 20)
        self.assertEqual(len(tab.cnt), 20)
        tr.reset_counts()
        tr.fire(12, tr.count_t0 + 1.0)
        tr.counts[2] += 3                                   # уровень: три включения активности
        tr.ratio[12] = 1.5
        tab.tick(tr, now=tr.count_t0 + 60.0)
        self.assertTrue(tab.cnt[12].text().startswith("1 · 1.0/мин"), tab.cnt[12].text())
        self.assertTrue(tab.cnt[2].text().startswith("3 · 3.0/мин"))
        self.assertAlmostEqual(tab.bars[12].ratio, 1.5)
        tab.reset_cnt.click()
        self.assertEqual(sum(tr.counts.values()), 0)
        self.assertTrue(tab.cnt[12].text().startswith("0 "))


class PresetTriggersTests(unittest.TestCase):
    """Фейдеры 20 триггеров — в пресете: SAVE пишет, загрузка ставит; старый пресет без них каналы не трогает."""

    def test_roundtrip(self):
        import json
        from smena.params import Params
        from smena.settings import PRESET_DIR
        p = Params()
        p.set("t3.gain", 170.0)
        p.set("t7.on", False)
        p.set("t12.sens", 40.0)
        p.save_preset("_test_trig")
        try:
            data = json.loads((PRESET_DIR / "_test_trig.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["triggers"]), 60)
            p.set("t3.gain", 100.0)
            p.set("t7.on", True)
            p.set("t12.sens", 100.0)
            p.load_preset("_test_trig")
            self.assertEqual((p["t3.gain"], p["t7.on"], p["t12.sens"]), (170.0, False, 40.0))
            self.assertEqual(p.undo(), "пресет «_test_trig»")            # одной записью
            self.assertEqual(p["t3.gain"], 100.0)
            p.set("t3.gain", 55.0)
            p.load_preset("_test_trig", triggers=False)                   # галочка снята — каналы как были
            self.assertEqual(p["t3.gain"], 55.0)
            del data["triggers"]                                          # пресет до 0.3.0
            (PRESET_DIR / "_test_trig.json").write_text(json.dumps(data), encoding="utf-8")
            p.load_preset("_test_trig")
            self.assertEqual(p["t3.gain"], 55.0)
        finally:
            Params.delete_preset("_test_trig")
