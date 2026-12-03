"""Значения фейдеров, пресеты и таблицы триггеров.

Ключи: `t{n}.on`, `t{n}.gain`, `t{n}.sens` — каналы триггеров (ТАБЛИЦА ТРИГГЕРОВ); GLOBALS — глобальные фейдеры
банка; SCENE_FADERS — вкладка ФЕЙДЕРЫ; `lfo{i}.*` и `lfo.wires` — генераторы и провода; `ov.*` — ТИТРЫ (бывш. верхнее фото).

Хранятся раздельно (так удобнее собирать пресеты разным людям):
  пресет  — все ручки, кроме каналов триггеров (0.2: и ЗАДЕРЖКА, и блок "sound" — EQ, громкость, темп):
            <папка данных>\\presets\\*.json;
  таблица триггеров — каналы 20 триггеров: <кеш набора>\\triggers\\*.json (у каждого набора фото свои).
Изменение значения рассылается сигналом `changed(key)` — все виды одного значения синхронны.
"""
import copy
import json
import logging
import random
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from smena.settings import PRESET_DIR
from smena.triggers_table import EFFECTS, GLOBALS, N_LFO, SCENE_FADERS, TRIGGERS

log = logging.getLogger("smena.params")

DEFAULTS = {}
for _t in TRIGGERS:
    DEFAULTS.update({f"t{_t.n}.on": True, f"t{_t.n}.gain": 100.0, f"t{_t.n}.sens": 100.0})
for _g in GLOBALS + SCENE_FADERS:
    DEFAULTS[_g.key] = _g.default
for _i in range(1, N_LFO + 1):
    DEFAULTS.update({f"lfo{_i}.wave": 0, f"lfo{_i}.rate": 40.0, f"lfo{_i}.depth": 50.0, f"lfo{_i}.sync": True})
for _e in EFFECTS:                         # вкладка ЭФФЕКТЫ (0.2): тоггл и СИЛА
    DEFAULTS.update({f"fx.{_e.id}.on": False, f"fx.{_e.id}.amt": 50.0})
DEFAULTS.update({"lfo.wires": [], "ov.on": False, "ov.file": "",
                 "img.smooth": False,      # ОБРАЗ: резко (сразу) / плавно (со следующего фото, мягко)
                 "img.alpha": False,       # ОБРАЗ: прозрачность элементов при СИЛЕ ЭФФ. / ОРИГИНАЛЕ (выкл — целиком)
                 "tr.on": True,            # МОРФИНГ: выкл — смена кадров как в первых версиях
                 "tr.rev": False,          # 0.9.2 ИНВЕРСИЯ: показ от последнего фото к первому
                 "fxin.curve": 3,          # 0.3.0 RUN FX: форма кривой (scene/fxin.CURVES), по умолчанию S
                 "fxin.mode": 1})          # … 0 — на каждом кадре, 1 — один раз после ▶

TRIGGER_KEYS = [k for k in DEFAULTS if k.startswith("t") and k[1:2].isdigit()]
# в пресет не входят: каналы триггеров (свой файл). 0.9.2: ВКЛ ТИТРОВ (ov.on) — в пресете (решение автора).
# 0.2: ЗАДЕРЖКА (sync_ms) тоже в пресете — «SAVE сохраняет все ручки»; в старых пресетах её нет — тогда не трогаем.
PRESET_KEYS = [k for k in DEFAULTS if k not in TRIGGER_KEYS]
OPTIONAL_KEYS = {"sync_ms"}         # нет в файле пресета — оставить как есть (а не ставить по умолчанию)
RESET_KEYS = [k for k in PRESET_KEYS if k != "sync_ms"]   # СБРОС не трогает задержку машины
BANK_KEYS = TRIGGER_KEYS + [g.key for g in GLOBALS if g.key != "sync_ms"]
# вкладка ФЕЙДЕРЫ: фейдеры сцены, тоглы, LFO и провода, верхнее фото (кроме включения)
SCENE_KEYS = [g.key for g in SCENE_FADERS] + ["img.smooth", "img.alpha", "tr.on", "tr.rev", "lfo.wires",
                                              "ov.file"] + \
    [k for k in DEFAULTS if k.startswith("lfo") and k != "lfo.wires"]
EFFECT_KEYS = [k for k in DEFAULTS if k.startswith("fx.")]    # вкладка ЭФФЕКТЫ
FACTORY_DIR = Path(__file__).resolve().parent.parent / "data" / "presets"


class Params(QObject):
    changed = Signal(str)
    preset_changed = Signal(str)      # имя текущего пресета (последний загруженный / сохранённый)
    history_changed = Signal()        # 0.3.0: изменилась история отмены (кнопки ↶ ↷)

    def __init__(self):
        super().__init__()
        self.v = copy.deepcopy(DEFAULTS)
        self.current = None
        self.preset_has_triggers = False  # 0.3.0: последний загруженный пресет поставил каналы триггеров
        # 0.3.0: история действий для Ctrl+Z / Ctrl+Y: [{"label", "t", "ch": {ключ: [было, стало]}}]
        self.hist, self.redo_stack = [], []
        self._batch = None            # [метка, {ключ: [было, стало]}] — группа изменений одной записью
        self._mute = 0                # >0 — изменения не записываются (сама отмена / повтор)
        self.rng = random.Random()
        # «звук» пресета (0.2): EQ, громкость, темп — живут не в Params (настройки / трекер), их отдаёт и
        # принимает главное окно; пока окна нет — последний прочитанный блок ждёт в loaded_sound
        self.sound_get = None
        self.sound_set = None
        self.loaded_sound = None

    def __getitem__(self, k):
        return self.v[k]

    def set(self, k, val):
        if self.v.get(k) != val:
            self._record(k, copy.deepcopy(self.v.get(k)), copy.deepcopy(val))
            self.v[k] = val
            self.changed.emit(k)

    def apply(self, data, keys, label=None):
        with self.batch(label or "набор ручек"):
            for k in keys:
                if k in data:
                    self.set(k, copy.deepcopy(data[k]))

    # ------------------------------------------------------- отмена / повтор
    HIST_MAX = 200
    MERGE_S = 0.8                     # движения одной ручки чаще — одна запись

    def _record(self, k, old, new):
        if self._mute:
            return
        if self._batch is not None:
            ch = self._batch[1]
            if k in ch:
                ch[k][1] = new
            else:
                ch[k] = [old, new]
            return
        import time
        now = time.monotonic()
        last = self.hist[-1] if self.hist else None
        if last and list(last["ch"]) == [k] and now - last["t"] < self.MERGE_S and last.get("single"):
            last["ch"][k][1] = new
            last["t"] = now
        else:
            self.hist.append({"label": k, "t": now, "ch": {k: [old, new]}, "single": True})
            del self.hist[:-self.HIST_MAX]
        self.redo_stack.clear()
        self.history_changed.emit()

    class _Batch:
        def __init__(self, p, label):
            self.p, self.label = p, label

        def __enter__(self):
            self.outer = self.p._batch
            if self.outer is None:
                self.p._batch = [self.label, {}]
            return self

        def __exit__(self, *exc):
            if self.outer is not None:
                return False
            import time
            label, ch = self.p._batch
            self.p._batch = None
            ch = {k: v for k, v in ch.items() if v[0] != v[1]}
            if ch and not self.p._mute:
                self.p.hist.append({"label": label, "t": time.monotonic(), "ch": ch})
                del self.p.hist[:-self.p.HIST_MAX]
                self.p.redo_stack.clear()
                self.p.history_changed.emit()
            return False

    def batch(self, label):
        """with p.batch("RND банка"): … — все изменения внутри — одна запись истории."""
        return Params._Batch(self, label)

    def _replay(self, rec, idx):
        self._mute += 1
        try:
            for k, pair in rec["ch"].items():
                self.set(k, copy.deepcopy(pair[idx]))
        finally:
            self._mute -= 1

    def undo(self):
        """Ctrl+Z: отменить последнее действие → его название или None."""
        if not self.hist:
            return None
        rec = self.hist.pop()
        self._replay(rec, 0)
        self.redo_stack.append(rec)
        self.history_changed.emit()
        return rec["label"]

    def redo(self):
        """Ctrl+Y: повторить отменённое → название или None."""
        if not self.redo_stack:
            return None
        rec = self.redo_stack.pop()
        self._replay(rec, 1)
        self.hist.append(rec)
        self.history_changed.emit()
        return rec["label"]

    def undo_label(self):
        return self.hist[-1]["label"] if self.hist else None

    def redo_label(self):
        return self.redo_stack[-1]["label"] if self.redo_stack else None

    # ------------------------------------------------------------- пресеты
    @staticmethod
    def preset_names():
        if not PRESET_DIR.exists():
            return []
        return sorted(p.stem for p in PRESET_DIR.glob("*.json"))

    def save_preset(self, name):
        PRESET_DIR.mkdir(parents=True, exist_ok=True)
        data = {k: self.v[k] for k in PRESET_KEYS}
        data["triggers"] = {k: self.v[k] for k in TRIGGER_KEYS}   # 0.3.0: каналы 20 триггеров — тоже в пресете
        if self.sound_get:
            data["sound"] = self.sound_get()        # {"eq": [3], "volume", "tempo": ручной BPM или 0 — авто}
        (PRESET_DIR / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self._current(name)

    def load_preset(self, name, triggers=True):
        """Загрузить пресет. 0.3.0: блок "triggers" (каналы 20 триггеров) ставится, если он есть в файле и
        triggers=True (галочка «с триггерами» на ПРЕСЕТАХ); в старых пресетах его нет — каналы не трогаются.
        Всё — одной записью отмены."""
        data = json.loads((PRESET_DIR / f"{name}.json").read_text(encoding="utf-8"))
        keys = [k for k in PRESET_KEYS if k in data or k not in OPTIONAL_KEYS]
        vals = {k: data.get(k, DEFAULTS[k]) for k in keys}
        tr = data.get("triggers")
        self.preset_has_triggers = triggers and isinstance(tr, dict)
        if self.preset_has_triggers:
            tk = [k for k in TRIGGER_KEYS if k in tr]
            vals.update({k: tr[k] for k in tk})
            keys = keys + tk
        self.apply(vals, keys, label=f"пресет «{name}»")
        self.loaded_sound = data.get("sound")
        if self.loaded_sound and self.sound_set:
            self.sound_set(self.loaded_sound)
        self._current(name)

    def _current(self, name):
        self.current = name
        self.preset_changed.emit(name or "")

    @staticmethod
    def check_preset_file(path):
        """Файл с диска — пресет SMENA? → данные или ValueError с понятным текстом (импорт, 0.2.1)."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"не читается как JSON: {e}") from e
        if not isinstance(data, dict):
            raise ValueError("это не пресет SMENA (нет ручек)")
        known = [k for k in data if k in DEFAULTS or k in ("sound", "triggers")]
        if len(known) < 5:
            raise ValueError("это не пресет SMENA (почти нет знакомых ручек)")
        return {k: data[k] for k in known}

    @staticmethod
    def import_preset(path, name=None, overwrite=False):
        """Скопировать пресет с диска в папку пресетов → имя. Чужие ключи отбрасываются."""
        data = Params.check_preset_file(path)
        n = (name or Path(path).stem).strip()
        if not n or any(c in n for c in '\\/:*?"<>|'):
            raise ValueError("плохое имя пресета")
        dst = PRESET_DIR / f"{n}.json"
        if dst.exists() and not overwrite:
            raise FileExistsError(n)
        PRESET_DIR.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return n

    @staticmethod
    def delete_preset(name):
        (PRESET_DIR / f"{name}.json").unlink(missing_ok=True)

    def reset(self):
        self.apply(DEFAULTS, RESET_KEYS, label="ПО УМОЛЧАНИЮ")

    def reset_scene(self):
        """«Сбросить настройки» вкладки ФЕЙДЕРЫ — заводское состояние (фейдеры, тоглы, LFO, провода)."""
        self.apply(DEFAULTS, SCENE_KEYS, label="СБРОС вкладки ФЕЙДЕРЫ")

    def reset_effects(self):
        """«Сбросить» вкладки ЭФФЕКТЫ — все выключены, сила по умолчанию."""
        self.apply(DEFAULTS, EFFECT_KEYS, label="ЭФФЕКТЫ: всё выкл")

    @staticmethod
    def install_factory():
        """Заводские пресеты (slow / medium / trance) — в папку пресетов, если их там нет."""
        try:
            PRESET_DIR.mkdir(parents=True, exist_ok=True)
            for f in FACTORY_DIR.glob("*.json"):
                if not (PRESET_DIR / f.name).exists():
                    (PRESET_DIR / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            log.exception("заводские пресеты не установлены")

    # ------------------------------------------------------- таблицы триггеров
    @staticmethod
    def trigger_dir(cache_dir):
        return Path(cache_dir) / "triggers"

    @classmethod
    def trigger_names(cls, cache_dir):
        d = cls.trigger_dir(cache_dir)
        return sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []

    def save_triggers(self, cache_dir, name):
        d = self.trigger_dir(cache_dir)
        d.mkdir(parents=True, exist_ok=True)
        data = {k: self.v[k] for k in TRIGGER_KEYS}
        (d / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_triggers(self, cache_dir, name):
        f = self.trigger_dir(cache_dir) / f"{name}.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        self.apply({k: data.get(k, DEFAULTS[k]) for k in TRIGGER_KEYS}, TRIGGER_KEYS, label=f"таблица триггеров «{name}»")

    # ------------------------------------------------- фейдербанк: сброс и случай
    def reset_bank(self):
        """СБРОС: каналы триггеров и глобальные фейдеры банка — по умолчанию."""
        self.apply(DEFAULTS, BANK_KEYS, label="СБРОС банка")

    def randomize_bank(self):
        """RANDOM: каждый раз новый случайный набор ручек — в разумных пределах вокруг значений по умолчанию."""
        with self.batch("RND банка"):
            self._randomize()

    def _randomize(self):
        r = self.rng
        for t in TRIGGERS:
            n = t.n
            self.set(f"t{n}.on", r.random() < 0.85)
            self.set(f"t{n}.gain", float(round(r.uniform(40, 170))))
            self.set(f"t{n}.sens", float(round(r.uniform(60, 150))))
        for g in GLOBALS:
            if g.key in ("sync_ms", "fxin", "geom"):   # задержка машины, ввод эффектов и форма — не случайные
                continue
            x = g.default + (r.uniform(g.lo, g.hi) - g.default) * 0.65
            x = g.lo + round((x - g.lo) / g.step) * g.step
            self.set(g.key, round(min(max(x, g.lo), g.hi), 6))

    def undo_bank(self):
        """Старое имя (0.2): теперь общая отмена."""
        return self.undo() is not None


