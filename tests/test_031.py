"""Правки 0.3.1 (docs/build/11_PRAVKI_031.md)."""
import unittest

from tests.ui_harness import pump, window


class TopBarTests(unittest.TestCase):
    def test_eq_vol_fx_always_visible(self):
        """0.3.1: EQ / VOL, FX, ВХОД FX видны при любой ширине — в узком окне переезжают во второй ряд, не прячутся."""
        win = window()
        for w in (1920, 1536, 1366, 1280):
            win.showNormal()
            win.resize(w, 900)
            pump(15)
            win._fit_top()
            pump(5)
            for k in (*win.eq_knobs, win.vol_knob, win.fx_ring, win.sync_ring, win.fxin):
                self.assertTrue(k.isVisible(), f"{w}: не видно {getattr(k, 'label', k)}")
            win.topbar.layout().invalidate()
            self.assertLessEqual(win.topbar.layout().minimumSize().width(), win.topbar.width() + 1, f"{w}: не влезает")
        win.resize(1920, 1040)
        pump(10)
        win._fit_top()
        self.assertFalse(win._row2w.isVisible(), "на 1920 — один ряд")


class WireTipTests(unittest.TestCase):
    def test_tips_and_unplug(self):
        """0.3.1: подсказки гнёзд и провода — куда идёт и как снять; правый клик / Del по проводу снимает один."""
        from PySide6.QtCore import QPointF
        from smena.ui.tabs.faders import jack_name
        win = window()
        win.resize(1920, 1040)
        win.tabs.setCurrentWidget(win.faders_tab)
        pump(10)
        pl = win.patch
        pl._set([(1, "orig"), (1, "t5.gain"), (2, "orig")])
        win.patch.update()
        pump(10)
        out = pl.jack("lfo1")
        tip = pl.jack_tip(out)
        self.assertIn("проводов: 2", tip)
        self.assertIn(jack_name("orig"), tip)
        self.assertIn("№5", tip)
        self.assertIn("Del", tip)
        tip_in = pl.jack_tip(pl.jack("orig"))
        self.assertIn("LFO 1, LFO 2", tip_in)
        self.assertIn("правый клик", tip_in)
        self.assertIn("LFO 3", pl.jack_tip(pl.jack("lfo3")))
        self.assertIn("проводов нет", pl.jack_tip(pl.jack("lfo3")))
        # провод под точкой середины кабеля
        paths = pl.cable_paths()
        self.assertTrue(paths, "провода на экране")
        i, key, path = paths[0]
        mid = path.pointAtPercent(0.5)
        self.assertEqual(pl.wire_at(pl.mapToGlobal(mid.toPoint())), (i, key))
        self.assertIn(f"LFO {i}", pl.wire_tip(i, key))
        pl.remove_wire(i, key)
        self.assertNotIn((i, key), pl.wires())
        self.assertEqual(len(pl.wires()), 2)
        pl._set([])


class SelectModelTests(unittest.TestCase):
    """0.3.1: модель отбора — бустинг деревьев, кривая порога, ручка ОТБОР."""

    def _labels(self, path, n_photos=24, per=20, seed=1):
        import json
        import random
        from smena.editor.train import FEATS
        rnd = random.Random(seed)
        with open(path, "w", encoding="utf-8") as f:
            for ph in range(n_photos):
                for c in range(per):
                    feats = {k: rnd.random() for k in FEATS}
                    # нужен «сочетанием»: крупный И не у края — регрессии такое даётся хуже
                    lab = int(feats["area"] > 0.5 and feats["edges"] < 0.5)
                    if rnd.random() < 0.05:
                        lab = 1 - lab
                    f.write(json.dumps({"set": "T", "photo": f"p{ph}", "cand": c, "mask": None, "label": lab,
                                        "auto": int(feats["area"] > 0.5), "features": feats}) + "\n")

    def test_gbt_curve_bias(self):
        import sys
        import tempfile
        from pathlib import Path
        from smena.editor import train
        import sel_model
        d = Path(tempfile.mkdtemp())
        self._labels(d / "labels.jsonl")
        m = train.train(d / "labels.jsonl", d / "model.json")
        self.assertEqual(m["kind"], "gbt", "на сочетании признаков бустинг лучше регрессии")
        self.assertGreater(m["compare"]["gbt"]["f1"], m["compare"]["logreg"]["f1"])
        self.assertTrue(m["curve"])
        loaded = train.load_model(d / "model.json")
        f = {k: 0.0 for k in train.FEATS}
        f.update(area=0.9, edges=0.1)
        self.assertGreater(sel_model.proba(f, loaded), 0.5)
        f.update(area=0.1)
        self.assertLess(sel_model.proba(f, loaded), 0.5)
        thr = [sel_model.pick_threshold(loaded, b) for b in (0, 50, 100)]
        self.assertGreaterEqual(thr[0], thr[1])
        self.assertGreaterEqual(thr[1], thr[2])
        self.assertEqual(thr[1], loaded["threshold"])
        self.assertIn("щедрее", sel_model.bias_text(loaded, 100))
        old = {"features": ["a"], "mean": [0], "std": [1], "weights": [1.0], "bias": 0.0, "threshold": 0.5}
        self.assertAlmostEqual(sel_model.proba({"a": 0}, old), 0.5)      # старые модели (регрессия) работают

    def test_editor_bias_and_background_train(self):
        import tempfile
        import time
        from pathlib import Path
        from unittest import mock
        from smena.editor import train
        from smena.editor.window import EditorWindow
        win = window()
        d = Path(tempfile.mkdtemp())
        self._labels(d / "labels.jsonl", n_photos=10)
        real_train, real_load = train.train, train.load_model
        with mock.patch("smena.editor.window.SamClient.start"),                 mock.patch.object(train, "train", lambda: real_train(d / "labels.jsonl", d / "model.json")),                 mock.patch.object(train, "load_model", lambda path=None: real_load(d / "model.json")),                 mock.patch("smena.editor.window.QMessageBox.information") as info:
            ed = EditorWindow(win)
            ed.move(-2400, 40)
            try:
                ed.train_model()
                self.assertIn("обучаю", ed.model_info.text(), "сразу видно, что идёт обучение")
                t0 = time.time()
                while ed._training and time.time() - t0 < 60:
                    pump(5)
                    time.sleep(0.05)
                self.assertFalse(ed._training)
                self.assertTrue((d / "model.json").is_file())
                info.assert_called_once()
                ed.bias.setValue(10)
                self.assertEqual(win.settings.v.get("prep_select_bias"), 10)
                self.assertIn("строже", ed.bias_info.text())
            finally:
                ed.close()

if __name__ == "__main__":
    unittest.main()
