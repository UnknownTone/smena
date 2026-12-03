"""Триггеры таблицы автора в реальном времени (SPEC §5, docs/build/05_TRIGGERS_FADERS.md).
Эталон — render_demo.Triggers / detect_events / onsets, но всё только по прошлому (скользящие окна).

Работает в потоке звука после Features: уровни → нормализация по скользящим перцентилям (5–95%),
«активен» = значимое изменение за 2 доли против 8 предыдущих, ks по числу активных (ряд Фибоначчи),
импульсы (акценты, бочка, атаки 2–6 кГц, обрывы) и события (новый раздел, смена аккорда, ясность пульса).
Фейдеры: ВКЛ, VALUE (множитель действия — применяется в сцене), ЧУВСТВ. (делит пороги).

0.3.0 (п. 12): №1 — новый раздел трека: почти пауза (RMS ≥ 18 дБ ниже медианы ~1.5 с или полная тишина ≥ 1 с) и резкий
возврат (+12 дБ за ≤ 0.5 с), не чаще раза в 8 тактов; №12 — смена аккорда чаще (раз в 4 такта); сила у №12 и №18 —
громкость в момент срабатывания (loud 0..1). Счётчик срабатываний за сессию (п. 6): counts, per_min(), reset_counts();
ratio {№: признак / порог} — 1 и выше значит «сработал бы» (индикатор вкладки ТРИГГЕРЫ).

Наружу (читается без блокировок): levels {№: 0..1}, active {№}, ks, events (deque (№, время, сила)),
flash {№: время последнего срабатывания}, entry {"bottom"/"top": время последнего триггера въезда}.
"""
import math
import time
from collections import deque

import numpy as np

FIB = [1, 1, 2, 3, 5, 8, 13, 21]
ACTIVE_Z, ACTIVE_MIN = 1.0, 0.04      # активен: |Δ| / (σ + 0.03) > 1 и |Δ| > 0.04
LEVELS = {  # № таблицы: признак Features.raw
    2: "bass", 3: "centroid", 5: "side", 6: "perc", 7: "tonal", 8: "flat", 9: "sub", 10: "high",
    11: "lowmid", 13: "flux_high", 16: "mid", 17: "lfo", 18: "himid", 19: "rms", 20: "wobble",
}
RISING = (7, 9, 13, 19)               # срабатывают на «рост активности»
SECTION_KEYS = ("bass", "sub", "high", "centroid", "flat", "side", "perc", "mid", "lowmid", "rms")
LEVEL_ONLY = tuple(n for n in LEVELS if n not in RISING and n != 18)   # счёт — по включению активности
PAUSE_DB, RISE_DB = 10.0, 8.0         # №1: почти пауза — ниже медианы на 10 дБ; возврат — на 8 дБ (замер: в середине треков провалы 9–15 дБ)
PAUSE_S, RISE_S, SILENCE_S = 1.5, 0.5, 1.0
DECIM = 4                             # история уровней — каждый 4-й блок (~23 Гц)
HIST_S = 40.0                         # окно перцентилей и событий, с
ONSET_S = 4.0                         # локальный фон для импульсов (медиана/MAD), с
OVER_MUTE = (8, 10, 13)               # 0.9.2 «перегруз»: клип сам рождает шум и верха — не срабатывают
OVER_COARSE = (3, 7, 18)              # … загрублены (как ЧУВСТВ. −50 %)


class Onsets:
    """Пики выше локального фона: z = (x − медиана) / MAD за 4 с, не чаще min_gap."""

    def __init__(self, fps, z_thr, min_gap, pct=None):
        self.buf = deque(maxlen=int(ONSET_S * fps))
        self.z_thr, self.min_gap, self.pct = z_thr, min_gap, pct
        self.med, self.mad, self.p = 0.0, 1.0, 1e9
        self.last = -1e9
        self.n = 0
        self.prev_z = 0.0

    def push(self, x, now, sens):
        self.buf.append(x)
        self.n += 1
        if self.n % 8 == 0 and len(self.buf) > 20:
            a = np.asarray(self.buf)
            self.med = float(np.median(a))
            self.mad = float(np.median(np.abs(a - self.med))) * 1.4826 + 1e-9
            if self.pct:
                self.p = float(np.percentile(a, self.pct))
        z = (x - self.med) / self.mad
        hit = None
        thr = self.z_thr / max(sens, 0.05)
        if z > thr and self.prev_z <= thr and now - self.last > self.min_gap and (not self.pct or x > self.p):
            self.last = now
            hit = z
        self.prev_z = z
        return hit


class Triggers:
    def __init__(self, engine, params):
        self.eng, self.params = engine, params
        self.ks_cap = None          # 0.9.2: () → DRAG с учётом LFO (ставит окно)
        self.overload = False       # 0.9.2: режим «перегруз» (ставит AudioEngine по CLIP)
        self.rms_b = deque(maxlen=max(1, int(2.0 * engine.sr / 512)))   # «перегруз»: RMS по блокам за 2 с
        fps = engine.sr / 512
        self.fps = fps
        self.hfps = fps / DECIM
        n = int(HIST_S * self.hfps)
        self.keys = sorted(set(LEVELS.values()) | set(SECTION_KEYS))
        self.hist = {k: deque(maxlen=n) for k in self.keys}
        self.chroma_hist = deque(maxlen=n)
        self.conf_hist = deque(maxlen=int(HIST_S * 2))       # ясность пульса, 2 раза в с
        self.dist_hist = deque(maxlen=n)
        self.lo = {k: 0.0 for k in self.keys}
        self.hi = {k: 1.0 for k in self.keys}
        self.accent = Onsets(fps, 6.0, 0.25, pct=99)          # №4
        self.kick = Onsets(fps, 3.0, 0.18)                   # въезд нижних
        self.himid = Onsets(fps, 4.0, 0.15)                  # въезд верхних
        self.bounce = Onsets(fps, 8.0, 0.5)                  # №18 — только сильные атаки 2–6 кГц (вращение круглых)
        self.drop_armed = True
        self.rms_s = deque(maxlen=max(1, int(0.25 * fps)))   # №15: RMS за 0.25 с
        self.blocks = 0
        self.t0 = time.perf_counter()

        # --- наружу ---
        self.levels = {n_: 0.0 for n_ in LEVELS}
        self.active = set()
        self.ks = 1
        self.n_active = 0
        self.events = deque(maxlen=256)
        self.paused = False                                   # 0.9.5: СТОП — события не выполняются (журнал так и пишет)
        self.flash = {n_: -1e9 for n_ in range(1, 21)}
        self.entry = {"bottom": -1e9, "top": -1e9}
        self.dropout_on = False
        self.last = {1: -1e9, 12: -1e9, 14: -1e9, 4: -1e9, 15: -1e9}
        self.rms_med = None                                   # медиана RMS за 40 с, дБ
        self.loud = 0.5                                       # громкость сейчас 0..1 (по перцентилям RMS)
        self._sil_from = None                                 # №1: полная тишина — с какого времени
        self._after_sil = -1e9                                # … когда звук вернулся после тишины ≥ 1 с
        self.ratio = {n_: 0.0 for n_ in range(1, 21)}        # признак / порог (вкладка ТРИГГЕРЫ)
        self.reset_counts()

    # ------------------------------------------------------------ счётчик (п. 6)
    def reset_counts(self):
        self.counts = {n_: 0 for n_ in range(1, 21)}
        self.count_t0 = time.perf_counter()

    def per_min(self, n, now=None):
        now = time.perf_counter() if now is None else now
        return self.counts[n] / max(1.0 / 60, (now - self.count_t0) / 60.0)

    # ---------------------------------------------------------------- фейдеры
    def on(self, n):
        if self.overload and n in OVER_MUTE:
            return False
        return bool(self.params[f"t{n}.on"])

    def sens(self, n):
        s = self.params[f"t{n}.sens"] / 100.0
        return s * 0.5 if self.overload and n in OVER_COARSE else s

    def fire(self, n, now, mag=1.0, manual=False):
        """Срабатывание: в очередь для сцены, лампа, журнал (кроме частых импульсов)."""
        if not manual and not self.on(n):
            return
        self.events.append((n, now, float(mag)))
        self.flash[n] = now
        if not manual:
            self.counts[n] += 1
        if n in (1, 12, 14, 15) or manual:
            from smena.triggers_table import TRIGGERS
            t = TRIGGERS[n - 1]
            stop = "СТОП, не выполняется — " if self.paused else ""
            self.eng.log_event(f"{stop}{'▶ ' if manual else ''}№{n} {t.short}: {t.action}")

    def manual(self, n):
        self.fire(n, time.perf_counter(), 1.0, manual=True)

    # ------------------------------------------------------------------ блок
    def process(self, now):
        f = self.eng.features
        r = f.raw
        self.blocks += 1
        if f.silent:                                     # полная тишина — для №1 (новый раздел после паузы)
            if self._sil_from is None:
                self._sil_from = now
            return
        if self._sil_from is not None:
            if now - self._sil_from >= SILENCE_S:
                self._after_sil = now
            self._sil_from = None
        beat = 60.0 / self.eng.beat.grid_bpm

        # импульсы — каждый блок
        z = self.accent.push(r["flux"], now, self.sens(4))
        if z is not None:
            self.fire(4, now, z)
            self.entry["top"] = now
            self.last[4] = now
        if self.kick.push(r["flux_bass"], now, 1.0) is not None:
            self.entry["bottom"] = now
        if self.himid.push(r["flux_himid"], now, 1.0) is not None:
            self.entry["top"] = now
        if self.bounce.push(r["flux_himid"], now, self.sens(18)) is not None:
            self.fire(18, now, self.loud)                      # сила — громкость в момент атаки
        self.rms_s.append(r["rms"])
        self.ratio[4] = max(0.0, self.accent.prev_z) / (self.accent.z_thr / max(self.sens(4), 0.05))
        self.ratio[18] = max(0.0, self.bounce.prev_z) / (self.bounce.z_thr / max(self.sens(18), 0.05))

        self.rms_b.append(r["rms"])
        if self.blocks % DECIM:
            return
        for k in self.keys:
            self.hist[k].append(r[k])
        if self.overload:                        # громкость — средняя огибающая за долю, а не пики блока
            nb = max(1, min(len(self.rms_b), int(beat * self.fps)))
            self.hist["rms"][-1] = sum(list(self.rms_b)[-nb:]) / nb
        self.chroma_hist.append(f.chroma.copy())
        if self.blocks % (DECIM * 12) == 0:            # ~2 раза в секунду
            self._percentiles()
            self.conf_hist.append(self.eng.beat.confidence)
            self._events(now, beat)
        self._levels_and_activity(now, beat)
        self._dropout(now, beat)
        self._section(now, beat)

    # -------------------------------------------------------------- уровни
    def _percentiles(self):
        for k in self.keys:
            h = self.hist[k]
            if len(h) > 30:
                a = np.asarray(h)
                self.lo[k], self.hi[k] = float(np.percentile(a, 5)), float(np.percentile(a, 95))
        if len(self.hist["rms"]) > 30:
            self.rms_med = float(np.median(np.asarray(self.hist["rms"])))

    def norm(self, k, x):
        return float(np.clip((x - self.lo[k]) / (self.hi[k] - self.lo[k] + 1e-9), 0, 1))

    def _levels_and_activity(self, now, beat):
        a2 = max(2, int(2 * beat * self.hfps))
        a8 = max(4, int(8 * beat * self.hfps))
        active = set()
        for n, k in LEVELS.items():
            h = self.hist[k]
            last = list(h)[-3:]
            self.levels[n] = self.norm(k, sum(last) / len(last))
            if len(h) < a2 + a8 or not self.on(n):
                continue
            arr = (np.asarray(h)[-(a2 + a8):] - self.lo[k]) / (self.hi[k] - self.lo[k] + 1e-9)
            arr = np.clip(arr, 0, 1)
            c2, prev = arr[-a2:].mean(), arr[:a8]
            d = abs(c2 - prev.mean())
            s = self.sens(n)
            self.ratio[n] = min(d / (prev.std() + 0.03) / (ACTIVE_Z / s), d / (ACTIVE_MIN / s))
            if d / (prev.std() + 0.03) > ACTIVE_Z / s and d > ACTIVE_MIN / s:
                active.add(n)
        for n in RISING:                                # «рост активности» → событие
            if n in active and n not in self.active:
                self.fire(n, now, self.levels[n])
        for n in LEVEL_ONLY:                            # уровни: счётчик — сколько раз включалась активность
            if n in active and n not in self.active:
                self.counts[n] += 1
                self.flash[n] = now
        win = 2 * beat
        n_act = len(active)
        n_act += (now - self.last[4] < win) + (now - self.last[1] < win)
        n_act += (now - self.last[12] < win) + (now - self.last[15] < win)
        self.active = active
        self.n_active = n_act
        ks = 1 if n_act == 0 else FIB[min(n_act, 8) - 1]
        cap = self.ks_cap() if self.ks_cap else self.params["ks_max"]    # 0.9.2: DRAG с проводом LFO
        self.ks = int(min(ks, max(1, int(round(cap)))))

    def _dropout(self, now, beat):
        """№15: RMS за 0.25 с ниже медианы на 6 дБ (ЧУВСТВ. уменьшает требуемый провал).
        Эпизод: повторно — только после возврата громкости (выше медианы − 3 дБ) и не чаще раза в 2 такта."""
        h = self.hist["rms"]
        if len(h) < 50:
            return
        med = float(np.median(np.asarray(h)))
        r = sum(self.rms_s) / len(self.rms_s)
        if self.overload:                        # «перегруз»: обрыв — по огибающей за долю
            nb = max(1, min(len(self.rms_b), int(beat * self.fps)))
            r = sum(list(self.rms_b)[-nb:]) / nb
        low = r < med - 6.0 / max(self.sens(15), 0.2)
        self.ratio[15] = max(0.0, med - r) / (6.0 / max(self.sens(15), 0.2))
        self.loud = self.norm("rms", r)
        if r > med - 3.0:
            self.drop_armed = True
        if low and self.drop_armed and now - self.last[15] > 8 * beat:
            self.fire(15, now)
            self.last[15] = now
            self.drop_armed = False
        self.dropout_on = low

    def _section(self, now, beat):
        """№1 новый раздел трека: почти пауза (≈1.5 с ниже медианы на 18 дБ — или полная тишина ≥ 1 с) и резкий
        возврат громкости (+12 дБ за ≤ 0.5 с). ЧУВСТВ. делит оба порога. Не чаще раза в 8 тактов."""
        h, med = self.hist["rms"], self.rms_med
        n_pre, n_rise = max(4, int(PAUSE_S * self.hfps)), max(2, int(RISE_S * self.hfps))
        if med is None or len(h) < n_pre + n_rise + 10:
            return
        s = max(self.sens(1), 0.2)
        a = np.asarray(h)
        pre = float(a[-(n_pre + n_rise):-n_rise].mean())
        cur = sum(self.rms_s) / len(self.rms_s)
        rise = cur - pre
        quiet = pre < med - PAUSE_DB / s
        after_sil = now - self._after_sil < RISE_S
        back = cur > med - 10.0                       # громкость вернулась почти к обычной
        self.ratio[1] = min(max(0.0, med - pre) / (PAUSE_DB / s), max(0.0, rise) / (RISE_DB / s))
        if after_sil and back:
            self.ratio[1] = max(self.ratio[1], 1.0)
        if ((quiet and rise >= RISE_DB / s) or after_sil) and back and now - self.last[1] > 32 * beat:
            self.last[1] = now
            self._after_sil = -1e9
            self.fire(1, now, max(rise, RISE_DB))

    # --------------------------------------------------------------- события
    def _events(self, now, beat):
        bar = 4 * beat
        a2 = int(2 * bar * self.hfps)
        a8 = int(8 * bar * self.hfps)
        if len(self.hist["rms"]) < a2 + a8 or now - self.t0 < 10 * bar:
            return
        # №12 смена тонального центра / аккорда: хрома 2 тактов далеко от 8 предыдущих
        ch = np.asarray(self.chroma_hist)[-(a2 + a8):]
        c2, c8 = ch[-a2:].mean(0), ch[:a8].mean(0)
        dist = 1 - float(c2 @ c8 / (np.linalg.norm(c2) * np.linalg.norm(c8) + 1e-9))
        self.dist_hist.append(dist)
        if len(self.dist_hist) > 20:
            dh = np.asarray(self.dist_hist)
            med = np.median(dh)
            z = (dist - med) / (1.4826 * np.median(np.abs(dh - med)) + 1e-9)
            s12 = self.sens(12)
            self.ratio[12] = max(0.0, min(z / (3 / s12), dist / (0.015 / s12)))
            if z > 3 / s12 and dist > 0.015 / s12 and now - self.last[12] > 4 * bar:
                self.last[12] = now
                self.fire(12, now, self.loud)                   # сила — громкость в момент смены (ответ автора)
        # №14 ритмичность: ясность пульса за 8 с изменилась больше чем на 0.1; сила — крутизна
        c = list(self.conf_hist)
        if len(c) >= 32:
            d = float(np.mean(c[-16:]) - np.mean(c[-32:-16]))
            self.ratio[14] = abs(d) / (0.1 / self.sens(14))
            if abs(d) > 0.1 / self.sens(14) and now - self.last[14] > 8 * bar:
                self.last[14] = now
                self.fire(14, now, abs(d))
