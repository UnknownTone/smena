"""Советы для бегущей строки (0.3.0): коротко, по делу, для тех, кто открыл SMENA впервые.
Общие — по кругу; ситуативные — когда видно, что они нужны (триггеры молчат, всё стоит, нет пресета…)."""
import random

GENERAL = [
    "RND под банком — случайный набор ручек. Не понравилось — Ctrl+Z",
    "провод от «ВЫХ» любого LFO к гнезду под фейдером — и ручка качается сама",
    "один LFO можно подать на много фейдеров: тяните провод от «ВЫХ» ещё раз",
    "ДИФФУЗИЯ и длинный наплыв — для эмбиента и дрона: элементы тают на месте",
    "СОРТИРОВКА и 1-БИТ срабатывают на ударах — им нужна бочка",
    "МОЗАИКА до 50 % множит кадр, дальше — калейдоскоп. Подайте на неё медленный LFO",
    "SAVE пишет все ручки в текущий пресет. Новое имя — ПРЕСЕТЫ → СОХР. КАК…",
    "лампа на канале мигает — триггер сработал. VALUE — насколько сильно действует, ЧУВСТВ. — как легко срабатывает",
    "B и N открывают банки фейдеров, H — подписи поверх картинки, пробел — стоп",
    "▼ над картинкой опускает шторку: там правила подключения и руководство",
    "МОСТ на вкладке ПРЕСЕТЫ: Claude соберёт пресет по описанию словами",
    "ТИТРЫ слева (клавиша L) — логотип или надпись поверх показа. ПРОЗРАЧН. делает их еле заметными",
    "CYCLE — сколько тактов держится фото. Медленная музыка — больше",
    "RUN FX наверху: эффекты входят плавно. КАДР — на каждом фото, СТАРТ — один раз после ▶",
    "клик по экранчику рядом с RUN FX — другая форма ввода: S, рывок, ступени, отскок…",
]


def situational(win):
    """Совет по текущему состоянию (или None)."""
    p, eng = win.params, win.engine
    tr = getattr(eng, "triggers", None)
    if tr and getattr(win, "playing", True):
        import time
        now = time.perf_counter()
        recent = sum(1 for t in tr.flash.values() if now - t < 20.0)
        if recent == 0 and eng.features.rms_db > -50:
            return "триггеры молчат: поднимите ЧУВСТВ. у каналов или выберите другой источник звука"
    if not p.current:
        return "пресет не выбран: SAVE спросит имя и сохранит все ручки"
    if p["fx"] <= 10:
        return "FX почти на нуле — движения от триггеров не видно"
    if not any(p[f"t{n}.on"] for n in range(1, 21)):
        return "все триггеры выключены — картинка не слушает музыку"
    return None


class Tips:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.order = []

    def next(self, win=None):
        s = situational(win) if win is not None else None
        if s and self.rng.random() < 0.6:
            return s
        if not self.order:
            self.order = GENERAL[:]
            self.rng.shuffle(self.order)
        return self.order.pop()


def manual_lines():
    """0.9.2: описания функций для бегущей строки — из тех же таблиц, что руководство (`triggers_table.py`):
    триггеры, ручки банков, вкладка ФЕЙДЕРЫ, эффекты — по разделам руководства."""
    from smena.triggers_table import DETAILS, EFFECTS, GLOBALS, SCENE_FADERS, TRIGGERS
    out = [f"№{t.n} {t.short} — {DETAILS.get(t.n, t.action)}" for t in TRIGGERS]
    seen = set()
    for g in GLOBALS + SCENE_FADERS:
        if g.label not in seen:
            seen.add(g.label)
            out.append(f"{g.label} — {g.hint}")
    out += [f"{e.name} — {e.hint}" for e in EFFECTS]
    return [" ".join(s.split()) for s in out]


class Descriptions:
    """Описания по кругу (по разделам руководства) или случайно — переключатель во вкладке ЖУРНАЛ."""

    def __init__(self, mode="cycle", seed=None):
        self.lines = manual_lines()
        self.mode = mode
        self.i = 0
        self.rng = random.Random(seed)

    def next(self):
        if not self.lines:
            return None
        if self.mode == "random":
            return self.rng.choice(self.lines)
        s = self.lines[self.i % len(self.lines)]
        self.i += 1
        return s
