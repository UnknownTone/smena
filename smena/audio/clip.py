"""0.9.2 п. 17: перегруз входа — индикатор CLIP, режим «перегруз» для триггеров и мягкий ограничитель записи REC.
Пороги рабочие (0.98, 3 отсчёта подряд, 0.5 %), подобрать на прогоне (M6)."""
import math
from collections import deque

import numpy as np

CLIP_X = 0.98              # отсчёт «в потолке»
SHELF_N = 3                # столько подряд — срезанная «полка», а не одиночный пик
LAMP_S = 1.0               # лампа CLIP горит после события
WINDOW_S = 10.0            # процент клипа — за последние 10 с
OVER_FRAC, OVER_FRAC_S = 0.005, 5.0     # «перегруз» включается: клип > 0.5 % отсчётов за 5 с
OVER_SHELVES = 8                        # … или столько «полок» за 10 с
OVER_CLEAN_S = 10.0                     # выключается после 10 с чистого звука


def db_to_lin(db):
    return 10.0 ** (float(db) / 20.0)


def shelves(mask):
    """Сколько серий ≥ SHELF_N подряд идущих True в одномерной маске."""
    if not mask.any():
        return 0
    m = np.concatenate(([False], mask, [False])).astype(np.int8)
    d = np.diff(m)
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return int(np.count_nonzero(ends - starts >= SHELF_N))


class ClipMeter:
    """По блокам: доля отсчётов |x| ≥ 0.98 и «полки». Лампа — время последнего клипа."""

    def __init__(self):
        self.hist = deque()            # (время, клип-отсчётов, всего, полок)
        self.last_t = -1e9

    def push(self, block, now):
        a = np.abs(np.asarray(block, np.float32))
        if a.ndim == 2:
            mask = (a >= CLIP_X).any(axis=1)
        else:
            mask = a.reshape(-1) >= CLIP_X
        n = int(np.count_nonzero(mask))
        sh = shelves(mask) if n >= SHELF_N else 0
        if n:
            self.last_t = now
        self.hist.append((now, n, len(mask), sh))
        while self.hist and now - self.hist[0][0] > WINDOW_S:
            self.hist.popleft()
        return n, sh

    def lamp(self, now):
        return now - self.last_t < LAMP_S

    # 0.9.5: frac / shelves зовёт главный поток (вкладка ЗВУК), а push — поток звука. Перебор deque, пока в него
    # дописывают, — RuntimeError «deque mutated during iteration»; list(deque) копирует атомарно (под GIL).
    def frac(self, now, window=WINDOW_S):
        c = t = 0
        for ts, n, total, _ in list(self.hist):
            if now - ts <= window:
                c += n
                t += total
        return c / t if t else 0.0

    def shelves(self, now, window=WINDOW_S):
        return sum(sh for ts, _, _, sh in list(self.hist) if now - ts <= window)


class Overload:
    """Режим «перегруз»: включается по CLIP (доля > 0.5 % за 5 с или ≥ 8 полок за 10 с), выключается после
    10 с чистого звука. mode: auto / off. update() → "on" / "off" при переключении, иначе None."""

    def __init__(self):
        self.mode = "auto"
        self.on = False
        self.clean_from = None

    def update(self, meter, now):
        if self.mode != "auto":
            if self.on:
                self.on = False
                return "off"
            return None
        hot = meter.frac(now, OVER_FRAC_S) > OVER_FRAC or meter.shelves(now) >= OVER_SHELVES
        if not self.on:
            if hot:
                self.on, self.clean_from = True, None
                return "on"
            return None
        if meter.lamp(now):
            self.clean_from = None
        elif self.clean_from is None:
            self.clean_from = now
        elif now - self.clean_from >= OVER_CLEAN_S:
            self.on, self.clean_from = False, None
            return "off"
        return None


class SoftLimiter:
    """Мягкий ограничитель перед записью: потолок −1 дБFS, атака ≈ 1 мс (по под-блокам по 1 мс, усиление
    снижается до того, как отсчёт записан), отпускание ≈ 100 мс, сверху — скругление tanh выше колена.
    Тихий сигнал (ниже колена) проходит без изменений."""

    def __init__(self, sr=48000, ceil_db=-1.0, release_s=0.1):
        self.ceil = db_to_lin(ceil_db)
        self.knee = 0.75 * self.ceil
        self.sub = max(1, int(sr * 0.001))
        self.rel = 1.0 - math.exp(-self.sub / (release_s * sr))
        self.g = 1.0

    def process(self, block):
        x = np.asarray(block, np.float32)
        out = np.empty_like(x)
        n = len(x)
        for i in range(0, n, self.sub):
            seg = x[i:i + self.sub]
            peak = float(np.abs(seg).max()) if len(seg) else 0.0
            target = min(1.0, self.ceil / peak) if peak > 0 else 1.0
            if target < self.g:
                g0 = g1 = target                       # атака: сразу, на весь под-блок
            else:
                g0 = self.g
                g1 = self.g + (target - self.g) * self.rel
            self.g = g1
            if g0 == 1.0 and g1 == 1.0:
                out[i:i + self.sub] = seg
            else:
                ramp = np.linspace(g0, g1, len(seg), dtype=np.float32)
                out[i:i + self.sub] = seg * (ramp[:, None] if seg.ndim == 2 else ramp)
        a = np.abs(out)
        over = a > self.knee
        if over.any():                                 # скругление верха: колено → потолок, без «полки»
            w = self.ceil - self.knee
            out[over] = np.sign(out[over]) * (self.knee + w * np.tanh((a[over] - self.knee) / w))
        return out
