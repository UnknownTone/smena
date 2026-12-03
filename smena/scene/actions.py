"""Действия триггеров над сценой (таблица автора v2, SPEC §5–§6; эталон — render_demo main / element_frame).

Э — двигается сам элемент (множитель FX), С — содержимое (полосы), замены и исключения — через мастер-клок.
VALUE канала умножает величину действия, ВКЛ выключает его. Внезапное — на ближайшую долю.
"""
import math
import random

from smena.scene.elements import EXIT_BEATS
from smena.scene.shape import ROUND_MIN

FLIP_BEATS = 4.0           # №18: направление вращения меняется не чаще раза в такт


class Actions:
    def __init__(self, clock, triggers, params):
        self.clock, self.trig, self.params = clock, triggers, params
        self.rng = random.Random(11)
        self.bass_s = self.side_s = self.cent_s = 0.5
        self.pwm_w = 0.0
        self.last_drop = -1e9          # доля последнего обрыва
        self.pwm_display = None        # для анимации фейдера PWM
        self._entry_seen = {"bottom": 0.0, "top": 0.0}
        self._t = None
        self.loader = None             # AssetLoader (круглость элементов для №18) — ставит главное окно
        self.mid_s = self.mid_prev = 0.0   # №16: сглаженная полоса 0.5–2 кГц и её наклон
        self.mid_slope = 0.0
        self.mid_dir = 1

    def g(self, n):
        """VALUE канала (0..2), 0 если выключен."""
        p = self.params
        return p[f"t{n}.gain"] / 100.0 if p[f"t{n}.on"] else 0.0

    def instances(self):
        c = self.clock
        return [(i, r) for i, r in ((c.past, "past"), (c.master, "master"), (c.future, "future")) if i]

    # ------------------------------------------------------------------ кадр
    def update(self, now):
        clk, tr = self.clock, self.trig
        if not clk.master:
            return
        dt = 0.0 if self._t is None else min(0.1, now - self._t)
        self._t = now
        beat = clk.beat
        lv = tr.levels
        # входы мастер-клока
        clk.ks = tr.ks
        clk.stepped = lv[6] * self.g(6) > 0.55                     # №6 почерк
        clk.circular = self.g(20) > 0                              # №20 круговая замена
        d = {"high": lv[10] * self.g(10), "lowmid": lv[11] * self.g(11), "mid": lv[16] * self.g(16),
             "lfo": lv[17] * self.g(17)}
        clk.levels = lambda d=d: d
        for half in ("bottom", "top"):                             # въезд future — на атаки своей половины
            if tr.entry[half] > self._entry_seen[half]:
                self._entry_seen[half] = tr.entry[half]
                clk.entry_trigger[half] = True
        while tr.events:
            n, t, mag = tr.events.popleft()
            self.handle(n, mag, now, beat)
        self.continuous(now, dt, beat)

    # --------------------------------------------------------------- события
    def handle(self, n, mag, now, beat):
        clk = self.clock
        b0 = math.ceil(beat - 1e-6)                                # на ближайшую долю
        if n == 1:          # новый раздел: половина элементов на экране резко меняется (МЕРЦ / ВЪЕЗД / ДИФФУЗИЯ)
            self.new_section(b0)
        elif n == 12:       # смена аккорда: 2–4 мелких + 1–2 средних приближаются / удаляются
            self.zoom_some(beat, mag)
        elif n == 4:        # акцент: встряска всех (сильный) или части
            amp = (4 + min(10.0, max(0.0, mag - 6))) * self.g(4)
            for inst, _ in self.instances():
                for e in inst.elements:
                    if mag > 12 or self.rng.random() < 0.5:
                        a = self.rng.uniform(0, 2 * math.pi)
                        e.shake = (now, math.cos(a), math.sin(a), amp)
        elif n == 18:       # 2–6 кГц: круглые элементы вращаются, каждое срабатывание — в другую сторону
            self.spin_round(mag)
        elif n == 7:        # тональность: мигание элемента master
            cand = [e for e in clk.master.elements if e.present(beat)]
            if cand and self.g(7) > 0:
                self.rng.choice(cand).blink_from = math.ceil(beat * 2) / 2
        elif n == 9:        # суббас: замена нижнего past
            if self.g(9) > 0:
                clk.extra_replace("bottom")
        elif n == 19:       # громкость: замена верхнего past
            if self.g(19) > 0:
                clk.extra_replace("top")
        elif n == 13:       # хэты: смена паттерна полос по Y
            for inst, _ in self.instances():
                for e in inst.elements:
                    if e.pol == "Y":
                        e.new_pattern()
        elif n == 14:       # ритмичность: быстрая замена содержимого нижних; скорость — по крутизне
            k = 1 + 6 * min(1.0, mag / 0.3) * self.g(14)
            for inst, _ in self.instances():
                for e in inst.elements:
                    if e.half == "bottom":
                        e.boost = max(e.boost, k)
        elif n == 15:       # обрыв: PWM для past — ширина к 100%, затем к положению ручки
            self.pwm_w = 1.0
            self.last_drop = beat

    # -------------------------------------------------- 0.3.0: №1, №12, №18
    def new_section(self, b0):
        """№1: половина элементов master (крупные и мелкие поровну — через один по размеру) уходит, их место
        занимают элементы следующего фото. Как — решают фейдеры: МЕРЦ (мерцанием на месте), ДИФФУЗИЯ
        (растворение), иначе — выезд по лучу и въезд (SLIDE)."""
        clk = self.clock
        if not clk.master or self.g(1) <= 0:
            return 0
        beat = clk.beat
        cand = sorted((e for e in clk.master.elements if e.rank < clk.gran and e.visible(beat)
                       and e.gone_from is None and e.t_out is None), key=lambda e: e.rank)
        leave = cand[::2]
        for e in leave:
            if e.flick_in and e.diffuse <= 0:
                e.flicker_from, e.gone_from = b0, b0 + 1
            else:
                e.t_out = b0
                e.gone_from = b0 + max(EXIT_BEATS, e.diffuse)
        come = [e for e in clk.order[clk.next_i:] if e.t_in is None][:len(leave)]
        for i, e in enumerate(come):
            e.t_in = b0 + 1 + 0.25 * i
        if leave:
            self.trig.eng.log_event(f"№1 новый раздел: {len(leave)} элем. уходят, {len(come)} — со следующего фото")
        return len(leave)

    def zoom_some(self, beat, mag):
        """№12: 2–4 самых мелких и 1–2 средних элемента master плавно приближаются или удаляются (масштаб 0.8–1.25,
        туда и обратно); громче смена — быстрее (2–4 доли). Согласованное исключение из «2D, масштаб — редко»."""
        clk = self.clock
        if not clk.master or self.g(12) <= 0:
            return []
        els = sorted((e for e in clk.master.elements if e.rank < clk.gran and e.visible(beat)),
                     key=lambda e: e.w * e.h)
        if not els:
            return []
        small = els[:self.rng.randint(2, 4)]
        rest = [e for e in els if e not in small]
        mid = []
        if rest:
            c = len(rest) // 2
            mid = rest[max(0, c - 1):c + 1][:self.rng.randint(1, 2)]
        length = 4.0 - 2.0 * max(0.0, min(1.0, mag))
        for e in small + mid:
            e.zoom_from, e.zoom_len = beat, length
            e.zoom_amp = self.rng.choice((1, -1)) * self.rng.uniform(0.7, 1.0)
        return small + mid

    def _round(self, inst, e):
        if e.round is None and self.loader is not None:
            a = self.loader.get(inst.entry)
            sh = a.shapes.get(e.file) if a else None
            if sh:
                e.round = sh["round"]
        return e.round

    def spin_round(self, mag):
        """№18: круглые и почти круглые элементы (круглость ≥ ROUND_MIN) вращаются целиком; скорость — от громкости
        в момент атаки. Направление меняется на новом срабатывании, но не чаще раза в такт: на частых атаках
        (до ~80 в минуту на техно) элемент не дёргается туда-сюда, а только разгоняется."""
        out = []
        beat = self.clock.beat
        for inst, _ in self.instances():
            for e in inst.elements:
                r = self._round(inst, e)
                if r is None or r < ROUND_MIN:
                    continue
                if beat - e.spin_flip >= FLIP_BEATS - 1e-6:
                    e.spin_dir, e.spin_flip = -e.spin_dir, beat
                e.spin_v = max(e.spin_v, 60.0 + 240.0 * max(0.0, min(1.0, mag)))
                out.append(e)
        return out

    # ---------------------------------------------------------- непрерывное
    def continuous(self, now, dt, beat):
        tr, p = self.trig, self.params
        lv = tr.levels
        fx = p["fx"] / 100.0 * self.clock.dyn * self.clock.fx_in   # ОРИГИНАЛ ниже 50 — больше; RUN FX — плавно
        if dt > 0:
            self.bass_s += (lv[2] - self.bass_s) * dt / 0.6
            self.side_s += (lv[5] - self.side_s) * dt / 1.5
            self.cent_s += (lv[3] - self.cent_s) * dt / 0.8
            prev = self.mid_s                                    # №16: полоса и её наклон (рост / спад)
            self.mid_s += (lv[16] - self.mid_s) * min(1.0, dt / 0.3)
            self.mid_slope += ((self.mid_s - prev) / dt - self.mid_slope) * min(1.0, dt / 0.5)
            if self.mid_slope > 0.03:
                self.mid_dir = 1
            elif self.mid_slope < -0.03:
                self.mid_dir = -1
        period = 60.0 / tr.eng.beat.grid_bpm
        # №15 PWM
        base = p["pwm"] / 100.0
        if dt > 0:
            self.pwm_w += (base - self.pwm_w) * (1 - math.exp(-dt / (2 * period)))
        pwm_on = beat - self.last_drop < 4 and self.g(15) > 0
        self.pwm_display = self.pwm_w * 100 if pwm_on else None
        hide_past = pwm_on and (beat % 1.0) < self.pwm_w
        W = self.clock.W
        g2, g3, g5, g8, g12, g13, g16, g18 = (self.g(n) for n in (2, 3, 5, 8, 12, 13, 16, 18))
        E = self.clock.effect
        # №16: содержимое чётных элементов вращается внутри контура; рост полосы — по часовой, спад — против
        w16 = self.mid_dir * (25.0 + 140.0 * min(1.0, abs(self.mid_slope) * 3.0)) * lv[16] * g16 * fx
        spin_decay = math.exp(-dt / (4 * period)) if dt > 0 else 1.0
        jitter = lv[13] * g13 > 0.85
        decay = math.exp(-dt / period) if dt > 0 else 1.0
        for inst, role in self.instances():
            for e in inst.elements:
                px = e.px_scale                                  # пиксели эталона → холста
                dx = dy = ang = 0.0
                if e.half == "bottom":
                    dx += W * 0.012 * (self.bass_s - 0.5) * 2 * g2 * fx           # №2 бас → X
                    e.vib = 3 * lv[8] * g8                                         # №8 вибрация содержимого
                else:
                    dx += W * 0.010 * (self.side_s - 0.5) * 2 * g5 * fx           # №5 стерео → X
                    ang = 6.0 * max(0.0, self.cent_s - 0.45) / 0.55 * g3 * fx     # №3 яркость → по часовой
                    if jitter:                                                     # №13 дрожь верхних
                        dx += self.rng.uniform(-2, 2) * px * g13 * fx
                        dy += self.rng.uniform(-2, 2) * px * g13 * fx
                    e.vib = 0.0
                t0, sx, sy, amp = e.shake                                          # №4 встряска
                if now - t0 < 0.4:
                    k = amp * px * fx * math.exp(-(now - t0) / 0.1) * math.sin(2 * math.pi * 16 * (now - t0))
                    dx += sx * k
                    dy += sy * k
                if e.spin_v > 0.5:                                                 # №18 вращение круглых
                    e.spin = (e.spin + e.spin_dir * e.spin_v * (0.3 + 0.7 * lv[18]) * g18 * fx * dt) % 360.0
                    e.spin_v *= spin_decay
                if e.id % 2 == 0 and dt > 0:                                       # №16 вращение содержимого
                    e.crot = (e.crot + w16 * dt) % 360.0
                sc = 1.0                                                           # №12 приближение / удаление
                if e.zoom_from is not None:
                    r = (beat - e.zoom_from) / max(e.zoom_len, 0.1)
                    if 0.0 <= r < 1.0:
                        k = math.sin(math.pi * r) * e.zoom_amp * g12 * min(1.5, fx)
                        sc = 1.0 + (0.25 if k > 0 else 0.2) * k
                    elif r >= 1.0:
                        e.zoom_from = None
                e.scale = 1.0 + (max(0.6, min(1.6, sc)) - 1.0) * E
                e.dx, e.dy, e.ang = dx, dy, ang + (e.spin if e.spin else 0.0)
                e.hidden = role == "past" and hide_past
                if e.boost > 1.0:                                                  # №14 затухает за ~долю
                    e.boost = 1.0 + (e.boost - 1.0) * decay
