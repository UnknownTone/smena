"""Анализ звука в реальном времени: захват системного выхода (WASAPI loopback),
полосы спектра, атаки (kick), темп и фаза бита, энергия, детектор дропа.

Работает с любым плеером (foobar, браузер, Traktor) — слушает то, что идёт в колонки.
"""
import math
import threading
import time
import warnings
from collections import deque

import numpy as np
import soundcard as sc   # импорт в главном потоке: soundcard сам инициализирует COM

warnings.filterwarnings("ignore", module="soundcard")

SR = 44100
HOP = 512                 # ~11.6 мс на блок
NFFT = 2048
FPS = SR / HOP            # частота кадров огибающей, ~86 Гц

BPM_MIN, BPM_MAX = 70.0, 180.0
BPM_CENTER = 125.0        # куда тянуть при октавной неоднозначности (х2 / х0.5)
TEMPO_WINDOW_S = 8.0      # сколько секунд истории для автокорреляции
TEMPO_EVERY_S = 0.5       # как часто пересчитывать темп


class AutoGain:
    """Нормализация к 0..1 по скользящему пику, который медленно затухает."""

    def __init__(self, half_life_s, floor):
        self.decay = 0.5 ** (1.0 / (half_life_s * FPS))
        self.peak = floor
        self.floor = floor

    def __call__(self, v):
        self.peak = max(v, self.peak * self.decay, self.floor)
        return min(v / self.peak, 1.0)


class Ema:
    def __init__(self, tau_s):
        self.a = 1.0 - math.exp(-1.0 / (tau_s * FPS))
        self.v = 0.0

    def __call__(self, x):
        self.v += self.a * (x - self.v)
        return self.v


class AudioAnalyzer:
    def __init__(self):
        freqs = np.fft.rfftfreq(NFFT, 1.0 / SR)
        self.bands = {
            "bass": (freqs >= 30) & (freqs < 150),
            "mid": (freqs >= 150) & (freqs < 2000),
            "high": (freqs >= 2000) & (freqs < 12000),
        }
        self.flux_mask = freqs < 8000
        self.window = np.hanning(NFFT).astype(np.float32)
        self.buf = np.zeros(NFFT, np.float32)
        self.prev_log = np.zeros(len(freqs), np.float32)

        self.gain = {k: AutoGain(15.0, 1e-4) for k in self.bands}
        self.smooth = {k: Ema(0.06) for k in self.bands}
        self.kick_gain = AutoGain(8.0, 1.0)
        self._loud = Ema(0.4)
        self._bassy = Ema(0.4)
        self.loud_gain = AutoGain(30.0, 1e-3)
        self.bassy_gain = AutoGain(30.0, 0.05)
        self._e_slow = Ema(3.0)

        n_hist = int(TEMPO_WINDOW_S * FPS)
        self.onset_env = deque([0.0] * n_hist, maxlen=n_hist)   # для темпа
        self.bass_env = deque([0.0] * n_hist, maxlen=n_hist)    # для фазы (бочка)
        self.bass_flux_hist = deque([0.0] * int(FPS), maxlen=int(FPS))
        self.slow_hist = deque([0.0] * int(8 * FPS), maxlen=int(8 * FPS))
        self.hops = 0
        self.last_kick_t = 0.0
        self.last_drop_t = -1e9
        self._pending_bpm = None
        self._pending_n = 0

        # --- публичное состояние (читается из потока рендера) ---
        self.bass = self.mid = self.high = 0.0
        self.energy = 0.0          # быстрая, 0..1
        self.energy_slow = 0.0     # медленная, для «сцены»
        self.centroid = 0.0        # «яркость» звука, 0..1
        self.bpm = 0.0             # 0 — темп не определён
        self.confidence = 0.0
        self.beat_ref = 0.0        # perf_counter() момента одной из долей
        self.kick_count = 0
        self.drop_count = 0
        self.silent = True

        self.manual_bpm = 0.0      # >0 — темп зафиксирован вручную (tap / ×2 / ÷2)
        self.device_id = None      # None — loopback колонок по умолчанию
        self.device_name = ""
        self._taps = []

        self._running = False
        self._thread = None
        self.error = None

    # ------------------------------------------------------------------ захват
    @staticmethod
    def list_devices():
        """[(id, подпись)] — выходы (loopback) и входы звуковых карт."""
        out = []
        for m in sc.all_microphones(include_loopback=True):
            out.append((m.id, ("🔊 " if m.isloopback else "🎤 ") + m.name))
        return out

    def start(self, device_id=None):
        self.stop()
        self.device_id = device_id
        self.error = None
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _capture_loop(self):
        try:
            if self.device_id is None:
                spk = sc.default_speaker()
                mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
            else:
                mic = sc.get_microphone(id=self.device_id, include_loopback=True)
            self.device_name = mic.name
            with mic.recorder(samplerate=SR, blocksize=HOP) as rec:
                while self._running:
                    data = rec.record(numframes=HOP)
                    self.process(data.mean(axis=1), time.perf_counter())
        except Exception as e:  # покажем в интерфейсе, а не уроним рендер
            self.error = repr(e)

    # ------------------------------------------------------ ручное управление
    def tap(self, now):
        """Tap tempo: после 4 нажатий фиксирует темп и ставит долю на последний тап."""
        if self._taps and now - self._taps[-1] > 2.0:
            self._taps = []
        self._taps = (self._taps + [now])[-8:]
        if len(self._taps) >= 4:
            self.manual_bpm = 60.0 * (len(self._taps) - 1) / (self._taps[-1] - self._taps[0])
            self.bpm = self.manual_bpm
            self.beat_ref = now

    def scale_bpm(self, k):
        if self.bpm > 0:
            self.manual_bpm = self.bpm = self.bpm * k

    def auto_bpm(self):
        self.manual_bpm = 0.0
        self._taps = []

    # ----------------------------------------------------------------- анализ
    def process(self, x, now):
        """x — моно-блок длиной HOP, now — время в секундах (perf_counter)."""
        self.hops += 1
        self.buf = np.concatenate((self.buf[len(x):], x.astype(np.float32)))
        spec = np.abs(np.fft.rfft(self.buf * self.window))

        rms = float(np.sqrt(np.mean(self.buf[-HOP * 2:] ** 2)))
        self.silent = rms < 2e-4

        for k, m in self.bands.items():
            v = self.gain[k](float(spec[m].mean()))
            setattr(self, k, self.smooth[k](0.0 if self.silent else v))

        w = spec[self.flux_mask]
        self.centroid = float((w * np.arange(len(w))).sum() / (w.sum() + 1e-9) / len(w)) * 3.0
        self.centroid = min(self.centroid, 1.0)

        # спектральный поток (атаки): положительный прирост лог-спектра
        log = np.log1p(spec * 100.0).astype(np.float32)
        diff = np.maximum(log - self.prev_log, 0.0)
        self.prev_log = log
        flux = 0.0 if self.silent else float(diff[self.flux_mask].sum())
        bass_flux = 0.0 if self.silent else float(diff[self.bands["bass"]].sum())
        self.onset_env.append(flux)
        self.bass_env.append(bass_flux)

        # kick: всплеск потока в басу выше адаптивного порога
        h = self.bass_flux_hist
        thr = np.mean(h) + 1.6 * np.std(h)
        h.append(bass_flux)
        strong = self.kick_gain(bass_flux) > 0.35   # отсекаем бас от хэтов/шума
        if bass_flux > thr and strong and now - self.last_kick_t > 0.15:
            self.last_kick_t = now
            self.kick_count += 1

        # энергия: громкость + присутствие баса (в брейках бочка пропадает),
        # нормированные по своим сглаженным максимумам за ~30 с
        loud = self.loud_gain(self._loud(rms))
        bassy = self.bassy_gain(self._bassy(self.bass))
        e = 0.0 if self.silent else 0.5 * loud + 0.5 * bassy
        self.energy = e
        self.energy_slow = self._e_slow(e)
        self.slow_hist.append(self.energy_slow)

        # дроп: резкий рост после затишья
        if (self.energy > 0.7 and min(self.slow_hist) < 0.35
                and now - self.last_drop_t > 16.0):
            self.last_drop_t = now
            self.drop_count += 1

        if self.hops % int(TEMPO_EVERY_S * FPS) == 0:
            self._estimate_tempo(now)

    def _estimate_tempo(self, now):
        env = np.asarray(self.onset_env, np.float64)
        if env.max() <= 0:
            self.bpm = self.manual_bpm
            self.confidence = 0.0
            return
        # убираем медленную составляющую, оставляем только «щелчки»
        k = int(FPS * 0.3)
        env = np.maximum(env - np.convolve(env, np.ones(k) / k, mode="same"), 0.0)
        env /= env.std() + 1e-9

        n = len(env)
        f = np.fft.rfft(env, 2 * n)
        ac = np.fft.irfft(f * np.conj(f))[:n]
        ac /= ac[0] + 1e-9

        lag_lo = int(FPS * 60 / BPM_MAX)
        lag_hi = int(FPS * 60 / BPM_MIN) + 1
        lags = np.arange(lag_lo, lag_hi)
        score = ac[lags].copy()
        dbl = 2 * lags
        score[dbl < n] += 0.5 * ac[dbl[dbl < n]]       # гармоника (такт из 2 долей)
        bpms = FPS * 60 / lags
        score *= np.exp(-0.5 * (np.log2(bpms / BPM_CENTER) / 0.9) ** 2)

        i = int(np.argmax(score))
        lag = float(lags[i])
        if 0 < i < len(score) - 1:                     # параболическое уточнение
            a, b, c = score[i - 1], score[i], score[i + 1]
            den = a - 2 * b + c
            if den != 0:
                lag += 0.5 * (a - c) / den
        conf = float(ac[lags[i]])
        new_bpm = FPS * 60 / lag
        self.confidence = conf

        if self.manual_bpm > 0:                         # темп задан вручную — только фаза
            self.bpm = self.manual_bpm
            if not self._taps or now - self._taps[-1] > 4.0:
                bass = np.asarray(self.bass_env, np.float64)
                if bass.max() > 0:
                    self._estimate_phase(bass / (bass.std() + 1e-9), now)
            return

        if conf < 0.1:
            self.bpm = 0.0
            return

        # сглаживание: мелкие уточнения сразу, смена темпа — только если держится
        if self.bpm == 0.0:
            self.bpm = new_bpm
        elif abs(new_bpm - self.bpm) / self.bpm < 0.04:
            self.bpm = 0.8 * self.bpm + 0.2 * new_bpm
            self._pending_n = 0
        else:
            if self._pending_bpm and abs(new_bpm - self._pending_bpm) / self._pending_bpm < 0.04:
                self._pending_n += 1
            else:
                self._pending_bpm, self._pending_n = new_bpm, 1
            if self._pending_n >= 3:
                self.bpm, self._pending_n = new_bpm, 0
                self.beat_ref = 0.0   # фазу ищем заново

        bass = np.asarray(self.bass_env, np.float64)
        # фаза — по бочке; если баса нет (брейк), то по общей огибающей
        self._estimate_phase(bass / (bass.std() + 1e-9) if bass.max() > 0 else env, now)

    def _estimate_phase(self, env, now):
        """Гребёнка с шагом в период: где огибающая лучше всего «ложится» на доли."""
        period = FPS * 60 / self.bpm
        n = len(env)
        best_o, best_s = 0, -1.0
        for o in range(int(period)):
            idx = (n - 1 - o - np.arange(0, 16) * period).round().astype(int)
            idx = idx[idx >= 0]
            s = env[idx].sum()
            if s > best_s:
                best_o, best_s = o, s
        est = now - best_o / FPS
        period_s = 60.0 / self.bpm
        if self.beat_ref == 0.0:
            self.beat_ref = est
            return
        # мягкая подстройка фазы, без скачков
        d = ((est - self.beat_ref) / period_s + 0.5) % 1.0 - 0.5
        self.beat_ref += 0.35 * d * period_s

    def beat_phase(self, t):
        """Фаза внутри доли 0..1 и сквозной номер доли для момента t."""
        if self.bpm <= 0 or self.beat_ref == 0.0:
            return 0.0, None
        x = (t - self.beat_ref) * self.bpm / 60.0
        return x % 1.0, math.floor(x)
