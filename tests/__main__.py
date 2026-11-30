"""python -m tests [-v] [имя] — все тесты папки tests/."""
import sys
import unittest
from pathlib import Path

import tests  # noqa: F401  (временная папка данных — до импорта smena)

if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    loader = unittest.TestLoader()
    pattern = f"test_{sys.argv[-1]}*.py" if len(sys.argv) > 1 and not sys.argv[-1].startswith("-") else "test_*.py"
    suite = loader.discover(str(here), pattern=pattern, top_level_dir=str(here.parent))
    res = unittest.TextTestRunner(verbosity=2 if "-v" in sys.argv else 1).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
