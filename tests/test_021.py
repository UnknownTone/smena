"""Правки 0.2.1: ПУСК/СТОП, узкое окно, шторка по оси кнопки, LFO → LFO (СИНК / СКОР / ГЛУБ), гнёзда на двух
вкладках, МОЗАИКА, крайние настройки в статусе, импорт пресета, редактор → строка статуса, цепочка папок данных."""
import json
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401
from tests.ui_harness import pump, window


class PlayStopTests(unittest.TestCase):
    def test_lit_button_shows_state(self):
        win = window()
        win.set_playing(True)
        self.assertTrue(win.play_btn.isChecked() and not win.stop_btn.isChecked())
        self.assertFalse(win.clock.paused)
        win.stop_btn.clicked.emit()                       # ■ — стоп: горит ■, кадр замер
        self.assertTrue(win.stop_btn.isChecked() and not win.play_btn.isChecked())
        self.assertTrue(win.clock.paused)
        win.play_btn.clicked.emit()                       # ▶ — пуск
        self.assertTrue(win.play_btn.isChecked())
        self.assertFalse(win.clock.paused)


class NarrowWindowTests(unittest.TestCase):
    def test_top_bar_fits(self):
        win = window()
        for w, h in ((1920, 1040), (1600, 900), (1300, 860)):
            win.showNormal()
            win.resize(w, h)
            pump(20)
            tb = win.topbar
            tb.layout().invalidate()
            self.assertLessEqual(tb.layout().minimumSize().width(), tb.width() + 1, f"{w}×{h}: полоса не влезает")
        win.resize(1920, 1040)
        pump(10)
        self.assertTrue(all(f[1].isVisible() for f in win._folds), "на 1920 видно всё")


class ShutterTests(unittest.TestCase):
    def test_axis_is_button_center(self):
        win = window()
        win.resize(1920, 1040)
        pump(10)
        sh = win.shutter_w
        self.assertAlmostEqual(sh.axis(win.view.width()), win.shutter_btn.geometry().center().x(), delta=1)

    def test_text_styles(self):
        import smena.ui.shutter as s
        self.assertIn("salad", s.TEXT_STYLES)
        self.assertGreaterEqual(len(s.TEXT_STYLES), 4)


class LfoTests(unittest.TestCase):
    def setUp(self):
        from smena.params import Params
        from smena.scene.modulation import Modulation
        self.p = Params()
        for i in (1, 2):
            self.p.set(f"lfo{i}.sync", False)
        self.m = Modulation(self.p)

    def test_sync_resets_phase(self):
        p, m = self.p, self.m
        p.set("lfo1.rate", 100.0)                           # быстрый источник
        p.set("lfo2.rate", 20.0)
        p.set("lfo.wires", [[1, "lfo2.sync_in"]])
        resets = 0
        t = 0.0
        for _ in range(400):
            t += 0.016
            before = m.lfos[1].phase
            m.update(0.0, now=t)
            if m.lfos[0].wrapped and m.lfos[1].phase <= before:
                resets += 1
        self.assertGreater(resets, 3)

    def test_rate_modulated_by_other_lfo(self):
        p, m = self.p, self.m
        p.set("lfo1.depth", 100.0)
        p.set("lfo.wires", [[1, "lfo2.rate"]])
        seen = set()
        t = 0.0
        for _ in range(300):
            t += 0.05
            m.update(0.0, now=t)
            if m.lfos[1].rate_eff is not None:
                seen.add(round(m.lfos[1].rate_eff))
        self.assertGreater(len(seen), 5)                    # скорость LFO 2 качается
        self.assertNotIn("lfo2.rate", m.offsets)            # на сцену это не идёт

    def test_jacks_on_two_tabs(self):
        win = window()
        js = win.patch.jacks.get("lfo1")
        self.assertGreaterEqual(len(js), 2)                 # выход LFO 1 — на ФЕЙДЕРАХ и на ЭФФЕКТАХ
        win.tabs.setCurrentWidget(win.effects_tab)
        win.effects_tab.ensureWidgetVisible(win.effects_tab.lfos[0].out)
        pump(10)
        j = win.patch.jack("lfo1")
        self.assertIs(j, win.effects_tab.lfos[0].out)       # провод тянется от того гнезда, что на экране
        self.assertIn("lfo2.sync_in", win.patch.jacks)


class MosaicTests(unittest.TestCase):
    def test_params_continuous(self):
        """0.3.0: до 10 % — целый кадр, до 50 % — только множится, дальше — калейдоскоп; без скачков."""
        import numpy as np
        from smena.render.effects import mosaic_params
        self.assertEqual(mosaic_params(0.05)[:3], (1.0, 0.0, 0.0))
        n, mi, ka, _ = mosaic_params(0.45)
        self.assertTrue(n > 3 and mi == 0 and ka == 0)
        n, mi, ka, sec = mosaic_params(1.0)
        self.assertTrue(mi == 1 and ka == 1 and sec == 8)
        prev = np.array(mosaic_params(0.0))
        for a in np.linspace(0, 1, 401)[1:]:
            cur = np.array(mosaic_params(a))
            self.assertLess(np.abs(cur - prev).max(), 0.2, a)
            prev = cur


class DiagnosticsTests(unittest.TestCase):
    def test_extremes(self):
        from smena.diagnostics import extremes
        from smena.params import Params
        p = Params()
        self.assertEqual(extremes(p), [])
        p.set("fx", 200.0)
        p.set("flicker_in", 100.0)
        p.set("fx.sort.on", True)
        p.set("fx.sort.amt", 100.0)
        ex = " ".join(extremes(p))
        self.assertIn("FX 200", ex)
        self.assertIn("МЕРЦ", ex)
        self.assertIn("СОРТИРОВКА", ex)

    def test_status_shows_extremes(self):
        win = window()
        win.set_playing(True)
        win.params.set("bright", 10.0)
        try:
            self.assertTrue(any("ЯРКОСТЬ" in s for s in win._status_items()))
        finally:
            win.params.set("bright", 100.0)


class ImportPresetTests(unittest.TestCase):
    def test_import(self):
        from smena.params import DEFAULTS, Params
        from smena.settings import PRESET_DIR
        d = Path(tempfile.mkdtemp())
        good = d / "из-флешки.json"
        good.write_text(json.dumps({**{k: DEFAULTS[k] for k in list(DEFAULTS)[:40]}, "мусор": 1}), encoding="utf-8")
        n = Params.import_preset(good)
        data = json.loads((PRESET_DIR / f"{n}.json").read_text(encoding="utf-8"))
        self.assertNotIn("мусор", data)
        with self.assertRaises(FileExistsError):
            Params.import_preset(good)
        bad = d / "не пресет.json"
        bad.write_text('{"a": 1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            Params.import_preset(bad)
        (d / "битый.json").write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            Params.import_preset(d / "битый.json")


class EditorStatusTests(unittest.TestCase):
    def test_editor_status_label_signals(self):
        from smena.editor.window import StatusLabel
        got = []
        lab = StatusLabel()
        lab.changed.connect(got.append)
        lab.setText("SAM 2: маска по точке…")
        self.assertEqual(got, ["SAM 2: маска по точке…"])


class SeedChainTests(unittest.TestCase):
    def test_prev_ids(self):
        import smena
        self.assertEqual(smena.APP_ID, "SMENA-0.9.5")
        self.assertEqual(smena.PREV_APP_IDS[:3], ("SMENA-0.9.3", "SMENA-0.9.2", "SMENA-0.3.1"))


if __name__ == "__main__":
    unittest.main()
