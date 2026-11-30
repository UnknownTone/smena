"""Запуск целиком, отдельным процессом: самопроверка и окно (за краем экрана, само закрывается) — без ошибок,
папка данных создаётся своя, настройки 0.1.2 не трогаются."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(args, data_dir, extra=None, timeout=90):
    env = dict(os.environ, SMENA_DATA_DIR=str(data_dir), PYTHONIOENCODING="utf-8", **(extra or {}))
    return subprocess.run([sys.executable, "-m", "smena", *args], cwd=ROOT, env=env, capture_output=True,
                          timeout=timeout)


class SmokeTests(unittest.TestCase):
    def test_selftest(self):
        p = run(["--selftest"], tempfile.mkdtemp())
        out = p.stdout.decode("utf-8", "replace")
        self.assertEqual(p.returncode, 0, out)
        self.assertIn("OpenGL", out)

    def test_window_runs_and_closes(self):
        d = Path(tempfile.mkdtemp())
        shot = d / "shot.png"
        p = run([], d, {"SMENA_SMOKE": "8", "SMENA_SHOT": str(shot)})
        err = p.stderr.decode("utf-8", "replace")
        self.assertEqual(p.returncode, 0, err[-2000:])
        self.assertNotIn("Traceback", err)
        self.assertTrue(shot.is_file() and shot.stat().st_size > 50_000)       # окно нарисовалось
        self.assertTrue((d / "settings.json").is_file())

    def test_seed_from_previous_version(self):
        """Первый запуск 0.2: настройки и пресеты копируются из папки 0.1.2, сама она не меняется."""
        from smena.runtime import seed_data_dir
        base = Path(tempfile.mkdtemp())
        old, new = base / "SMENA", base / "SMENA-0.2"
        (old / "presets").mkdir(parents=True)
        (old / "settings.json").write_text('{"hud": true}', encoding="utf-8")
        (old / "presets" / "a.json").write_text("{}", encoding="utf-8")
        before = sorted(str(x) for x in old.rglob("*"))
        self.assertTrue(seed_data_dir(new, old))
        self.assertTrue((new / "settings.json").is_file() and (new / "presets" / "a.json").is_file())
        self.assertFalse(seed_data_dir(new, old))                            # второй раз — ничего
        self.assertEqual(sorted(str(x) for x in old.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
