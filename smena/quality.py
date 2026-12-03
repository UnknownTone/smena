"""0.9.2 п. 12: профили качества ПОЛНЫЙ / СРЕДНИЙ / ЛЁГКИЙ, замер при первом запуске и автоснижение размера
рендера на лету. Числа рабочие (открытый вопрос 2 в 14_PRAVKI_092.md)."""
import math
from dataclasses import dataclass

HEAVY = ("feedback", "mosh", "slit", "chrono")          # ФИДБЕК, ДАТАМОШ, СЛИТ-СКАН, ХРОНОФОТО


@dataclass(frozen=True)
class Profile:
    key: str
    name: str
    size: tuple          # размер рендера при РЕНДЕР «авто»
    gran: int            # потолок элементов на фото (поверх фейдера ЭЛЕМЕНТЫ)
    heavy: str           # all — все тяжёлые эффекты; one — по одному одновременно; none — выключены
    fps: int             # ограничение кадров
    need: tuple          # какие фото подгружать заранее (сдвиги от текущего)
    tip: str


PROFILES = {
    "full": Profile("full", "ПОЛНЫЙ", (1920, 1080), 32, "all", 60, (-1, 0, 1, 2),
                    "Для дискретной видеокарты: 1920×1080, до 32 элементов на фото, все эффекты, 60 кадров в секунду."),
    "medium": Profile("medium", "СРЕДНИЙ", (1600, 900), 20, "one", 60, (-1, 0, 1),
                      "Для новой встроенной видеокарты: 1600×900, до 20 элементов, тяжёлые эффекты по одному."),
    "light": Profile("light", "ЛЁГКИЙ", (1280, 720), 12, "none", 30, (0, 1),
                     "Для слабого ноутбука и работы от батареи: 1280×720, до 12 элементов, без тяжёлых эффектов, "
                     "30 кадров."),
}
ORDER = ["full", "medium", "light"]
STEPS = [(1920, 1080), (1600, 900), (1280, 720), (960, 540)]   # автоснижение — по этим ступеням

BENCH_S = 4.0                                              # замер при первом запуске, с
FPS_FULL, FPS_MEDIUM = 55.0, 35.0


def get(key):
    return PROFILES.get(key) or PROFILES["full"]


def pick(fps):
    """Средний fps замера → профиль."""
    return "full" if fps >= FPS_FULL else "medium" if fps >= FPS_MEDIUM else "light"


def limit_heavy(amt, mode):
    """Силы пост-эффектов {id: 0..1} → с учётом профиля (новый словарь)."""
    if mode == "all":
        return amt
    out = dict(amt)
    on = [e for e in HEAVY if out.get(e, 0) > 0]
    keep = max(on, key=lambda e: out[e]) if (mode == "one" and on) else None
    for e in on:
        if e != keep:
            out[e] = 0.0
    return out


def off_by_profile(mode, amt=None):
    """Какие тяжёлые эффекты профиль сейчас глушит (для тусклых карточек на вкладке ЭФФЕКТЫ)."""
    if mode == "all":
        return set()
    if mode == "none":
        return set(HEAVY)
    lim = limit_heavy(amt or {}, mode)
    return {e for e in HEAVY if (amt or {}).get(e, 0) > 0 and lim[e] == 0}


def step_below(size, top):
    """Ступень ниже текущей (не ниже 960×540)."""
    i = next((k for k, s in enumerate(STEPS) if s[0] * s[1] <= size[0] * size[1] - 1), len(STEPS) - 1)
    return STEPS[i]


def step_above(size, top):
    """Ступень выше текущей, не выше размера профиля."""
    up = [s for s in STEPS if size[0] * size[1] < s[0] * s[1] <= top[0] * top[1]]
    return up[-1] if up else tuple(top)


class AutoScale:
    """fps ниже цели дольше DOWN_S → шаг вниз; запас ≥ цели + 10 % дольше UP_S → шаг вверх (не выше профиля).
    update() отвечает желаемым размером; менять его — дело окна (только на смене фото и не во время REC)."""
    DOWN_S, UP_S = 3.0, 15.0

    def __init__(self):
        self.low_t = self.high_t = None

    def reset(self):
        self.low_t = self.high_t = None

    def update(self, fps, target, size, top, now):
        size, top = tuple(size), tuple(top)
        if fps < target * 0.92:
            self.high_t = None
            if self.low_t is None:
                self.low_t = now
            if now - self.low_t >= self.DOWN_S and size != STEPS[-1]:
                self.low_t = None
                return step_below(size, top)
        elif fps >= target * 1.1 or (target >= 55 and fps >= target - 2):   # 60 Гц-экран не даст больше 60
            self.low_t = None
            if self.high_t is None:
                self.high_t = now
            if now - self.high_t >= self.UP_S and size[0] * size[1] < top[0] * top[1]:
                self.high_t = None
                return step_above(size, top)
        else:
            self.low_t = self.high_t = None
        return None


class Bench:
    """Замер при первом запуске: время кадров BENCH_S секунд → средний fps и 95-я перцентиль."""

    def __init__(self, now):
        self.t0, self.last, self.dts = now, None, []

    def frame(self, now):
        if self.last is not None:
            self.dts.append(now - self.last)
        self.last = now
        return now - self.t0 >= BENCH_S

    def result(self):
        d = sorted(self.dts[5:] or self.dts or [1 / 60])          # первые кадры — разгон
        mean = sum(d) / len(d)
        p95 = d[min(len(d) - 1, int(len(d) * 0.95))]
        return 1.0 / mean, 1.0 / p95


def beats_per_photo(params, mod_v):
    """Сколько долей держится фото при текущих ручках (как clock._begin_cycle, без сетки — оценка)."""
    morph = params["tr.on"]
    T = max(4, int(round(mod_v("T") if morph else params["T"]))) * 4
    q = int(round(params["tr.quant"])) if morph else 1
    if q == 2:
        return math.ceil(T / 16) * 16
    if q == 1:
        return math.ceil(T / 4) * 4
    return T


def five_minutes(params, mod_v, bpm, n, paused=False):
    """Строка «за 5 мин ≈ N фото (из 71 — круг за ~38 мин)» для статуса."""
    if paused:
        return "показ остановлен"
    if n <= 0:
        return ""
    bpm = bpm if bpm and bpm > 0 else 120.0
    per_min = bpm / beats_per_photo(params, mod_v)
    k = per_min * 5
    if n <= 1:
        return f"за 5 мин ≈ {k:.0f} смен фото (в наборе одно фото)"
    if k >= n:
        times = k / n
        return f"за 5 мин ≈ {k:.0f} фото — набор пройдёт {times:.0f} раз" + ("а" if 2 <= round(times) <= 4 else "")
    return f"за 5 мин ≈ {k:.0f} фото (из {n} — круг за ~{n / per_min:.0f} мин)"
