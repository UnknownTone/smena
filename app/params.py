"""Общие параметры между панелью управления и движком визуала + пресеты."""
import json
import queue
from pathlib import Path

PRESET_DIR = Path(__file__).resolve().parent / "presets"

# ключ: (значение по умолчанию, подпись в интерфейсе, минимум, максимум)
EFFECTS = {
    "fx":       (1.0, "Общая сила эффектов", 0.0, 2.0),
    "zoom":     (1.0, "Удар-зум на бочку", 0.0, 2.0),
    "flash":    (1.0, "Вспышка на бочку", 0.0, 2.0),
    "rgb":      (1.0, "RGB-сдвиг", 0.0, 3.0),
    "warp":     (1.0, "Жидкая деформация", 0.0, 3.0),
    "glitch":   (1.0, "Глитч-полосы", 0.0, 3.0),
    "wave":     (1.0, "Волна от баса", 0.0, 3.0),
    "trails":   (1.0, "Шлейфы (feedback)", 0.0, 1.6),
    "color":    (1.0, "Цвет от энергии", 0.0, 1.5),
    "grain":    (1.0, "Зерно", 0.0, 3.0),
    "vignette": (1.0, "Виньетка", 0.0, 2.0),
}

DEFAULTS = {k: v[0] for k, v in EFFECTS.items()}
DEFAULTS.update({
    "switch_every": 0,      # смена фото каждые N долей, 0 — авто по энергии
    "trans_beats": 0.0,     # длина перехода в долях, 0 — авто
    "order": "random",      # random | sequential
    "auto_mode": True,      # авто-смена режимов кадр/зеркало/сетка
    "drop_react": True,     # вспышка и смена фото на дропе
    "sync_ms": 0.0,         # сдвиг фазы бита
    "hud": False,
    "freeze": False,        # не менять фото автоматически
    "blackout": False,
})
# что сохраняется в пресет (состояние «на сейчас» — нет)
PRESET_KEYS = [k for k in DEFAULTS if k not in ("freeze", "blackout", "hud", "sync_ms")]


class Params:
    def __init__(self):
        self.v = dict(DEFAULTS)
        self.commands = queue.Queue()   # действия для потока рендера: (имя, аргументы...)

    def __getitem__(self, k):
        return self.v[k]

    def __setitem__(self, k, val):
        self.v[k] = val

    def send(self, *cmd):
        self.commands.put(cmd)

    # ------------------------------------------------------------- пресеты
    @staticmethod
    def preset_names():
        if not PRESET_DIR.exists():
            return []
        return sorted(p.stem for p in PRESET_DIR.glob("*.json"))

    def save_preset(self, name, extra=None):
        PRESET_DIR.mkdir(exist_ok=True)
        data = {k: self.v[k] for k in PRESET_KEYS}
        data.update(extra or {})
        (PRESET_DIR / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_preset(self, name):
        data = json.loads((PRESET_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for k, val in data.items():
            if k in DEFAULTS:
                self.v[k] = val
        return data
