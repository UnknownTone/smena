"""Пресеты 0.2: SAVE сохраняет все ручки, «звук» (EQ, громкость, темп), ЗАДЕРЖКУ; старые пресеты читаются."""
import json
import unittest

import tests  # noqa: F401
from smena.params import DEFAULTS, PRESET_KEYS, Params
from smena.settings import PRESET_DIR


class PresetTests(unittest.TestCase):
    def setUp(self):
        PRESET_DIR.mkdir(parents=True, exist_ok=True)
        self.p = Params()

    def test_all_keys_roundtrip(self):
        self.p.set("fx", 150)
        self.p.set("tr.kind", 2)
        self.p.set("sync_ms", -35.0)
        self.p.set("lfo.wires", [[1, "bright"]])
        self.p.save_preset("t_all")
        q = Params()
        q.load_preset("t_all")
        for k in PRESET_KEYS:
            self.assertEqual(q[k], self.p[k], k)
        self.assertEqual(q["sync_ms"], -35.0)

    def test_sound_block(self):
        state = {"eq": [3.0, -2.5, 1.0], "volume": 80.0, "tempo": 128.0}
        got = []
        self.p.sound_get = lambda: state
        self.p.save_preset("t_sound")
        data = json.loads((PRESET_DIR / "t_sound.json").read_text(encoding="utf-8"))
        self.assertEqual(data["sound"], state)
        q = Params()
        q.sound_set = got.append
        q.load_preset("t_sound")
        self.assertEqual(got, [state])
        self.assertEqual(q.loaded_sound, state)

    def test_old_preset_keeps_delay(self):
        """Пресет 0.1.2 без sync_ms и без «sound»: ЗАДЕРЖКА машины не сбрасывается, звук не трогается."""
        old = {k: DEFAULTS[k] for k in PRESET_KEYS if k != "sync_ms"}
        (PRESET_DIR / "t_old.json").write_text(json.dumps(old), encoding="utf-8")
        self.p.set("sync_ms", 42.0)
        called = []
        self.p.sound_set = called.append
        self.p.load_preset("t_old")
        self.assertEqual(self.p["sync_ms"], 42.0)
        self.assertEqual(called, [])

    def test_reset_keeps_delay(self):
        self.p.set("sync_ms", 17.0)
        self.p.set("fx", 10)
        self.p.reset()
        self.assertEqual(self.p["sync_ms"], 17.0)
        self.assertEqual(self.p["fx"], DEFAULTS["fx"])

    def test_factory_presets_load(self):
        Params.install_factory()
        for name in ("slow", "medium", "trance"):
            Params().load_preset(name)


if __name__ == "__main__":
    unittest.main()
