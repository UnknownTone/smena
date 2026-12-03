"""Захват звука: loopback выхода (по умолчанию) или вход звуковой карты, блоки по 512 сэмплов.

Программа только слушает — ничего не воспроизводит (docs/build/03_AUDIO_CAPTURE.md).
COM: QApplication создаётся раньше, главный поток остаётся STA (нужно Qt-диалогам);
soundcard импортируется лениво — в потоке захвата или после QApplication (проверено, работает).
Тестовый режим «файл» — исключение: программа сама играет файл (репетиции без Traktor).
0.1.2: эквалайзер и громкость (audio/eq.py) — на звук, который играет SMENA, и на звук записи REC (`rec_tap`).
0.9.2 п. 17: вход → CLIP (до GAIN IN — `clip_in`, после — `clip`) → GAIN IN → анализ (режим «перегруз») и → EQ →
REC (мягкий ограничитель — в recorder). В режиме «файл» GAIN IN — на анализ и запись, не на то, что слышно.
"""
import logging
import re
import subprocess
import threading
import time
import warnings
from collections import deque
from pathlib import Path

import numpy as np

from smena.audio.beat import BeatTracker
from smena.audio.clip import ClipMeter, Overload, db_to_lin
from smena.audio.eq import Eq
from smena.audio.features import HOP, SILENCE_RMS, Features
from smena.runtime import IS_MAC

log =logging.getLogger("smena.audio")

SR = 48000                # WASAPI / CoreAudio сами приводят частоту; 48 кГц — частота большинства устройств
SILENCE_HINT_S = 5.0      # после стольких секунд тишины — подсказка про ASIO


ANTIPHASE_RATIO = 0.3     # 0.9.3: RMS(M) < 0.3 · RMS(L, R) — вход в противофазе (L ≈ −R)
ANTIPHASE_HOLD_S = 2.0    # столько секунд подряд, чтобы включить / выключить режим
ANTIPHASE_WARN = "⚠ вход в противофазе — проверьте кабель / моно-переключатель пульта"
FILE_BLOCKS = 4           # режим «файл»: блоков по 512 на одну порцию плееру (~43 мс)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe_duration(path):
    """Длительность файла в секундах (по выводу ffmpeg), 0 — не удалось."""
    try:
        p = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True,
                           text=True, errors="replace", creationflags=NO_WINDOW, timeout=10)
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
        if m:
            return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    except Exception:
        log.exception("длительность файла не определена")
    return 0.0


VIRTUAL = ("blackhole", "loopback audio", "soundflower", "vb-cable")   # виртуальные «кабели» звука системы


def _is_virtual(name):
    return any(v in name.lower() for v in VIRTUAL)


def _mac_virtual(sc):
    """macOS: виртуальное устройство (BlackHole и т.п.), куда направлен звук системы, или None."""
    for m in sc.all_microphones():
        if _is_virtual(m.name):
            return m
    return None


def _sc():
    import soundcard
    # soundcard при импорте сам включает свои предупреждения — глушим после импорта
    # («data discontinuity» в loopback бывает при тишине и безвредна)
    # класс предупреждения есть только в Windows-версии soundcard (на macOS его нет)
    w = getattr(soundcard, "SoundcardRuntimeWarning", None)
    if w:
        warnings.filterwarnings("ignore", category=w)
    return soundcard


class AudioEngine:
    def __init__(self):
        self.sr = SR
        self.features = Features(SR)
        self.beat = BeatTracker(SR / HOP)
        self.events = deque(maxlen=200)     # (номер, время, текст) — журнал для вкладки ЗВУК
        self._seq = 0
        self._ev_lock = threading.Lock()    # 0.9.5: пишут поток звука и главный — читать через events_since
        self.triggers = None                # audio/triggers.py — подключается после создания Params
        self.eq = Eq(SR)
        self.rec_tap = None                 # REC: функция(блок (n, 2) после эквалайзера) или None

        self.device_id = None
        self.device_name = ""
        self.file_path = None      # не None — играет тестовый файл
        self.file_pos = 0.0
        self.file_dur = 0.0
        self.running = False
        self.error = None
        self.silent_since = time.perf_counter()
        self.last_block_t = 0.0
        self.blocks = 0
        self._thread = None
        self._stop = threading.Event()
        self._gen = 0                       # 0.9.3: номер запуска; блоки потока с чужим номером — мимо анализа
        self._file_proc = None              # 0.9.3: ffmpeg режима «файл» — stop() убивает, read() сразу вернётся
        self.antiphase = False              # 0.9.3: вход в противофазе — анализ по S вместо M
        self._ap_t = None
        self.gain_db, self.gain = 0.0, 1.0          # 0.9.2: GAIN IN (настройка машины, не пресет)
        self.clip_in, self.clip = ClipMeter(), ClipMeter()
        self.overload = Overload()
        self._clip_warn_t = -1e9

    CLIP_WARN = "⚠ вход перегружен — убавьте на пульте / GAIN IN ниже"
    CLIP_WARN_EVERY = 180.0                       # пока продолжается — раз в 3 мин

    def set_gain(self, db):
        self.gain_db = max(-24.0, min(6.0, float(db)))
        self.gain = db_to_lin(self.gain_db)

    def _input(self, data, now):
        """Вход → CLIP до и после GAIN IN, режим «перегруз» → блок для анализа и записи."""
        self.clip_in.push(data, now)
        if self.gain != 1.0:
            data = data * np.float32(self.gain)
        n, _ = self.clip.push(data, now)
        if n and now - self._clip_warn_t >= self.CLIP_WARN_EVERY:
            self._clip_warn_t = now
            self.log_event(self.CLIP_WARN)
        ch = self.overload.update(self.clip, now)
        if ch == "on":
            self.log_event("⚠ режим перегруз: атаки по басу, верха загрублены")
        elif ch == "off":
            self.log_event("режим перегруз выключен")
        if self.triggers is not None:
            self.triggers.overload = self.overload.on
        return data

    # ------------------------------------------------------------ устройства
    @staticmethod
    def list_devices():
        """[(id, подпись, это_loopback)] — выходы (loopback) и входы звуковых карт."""
        out = []
        try:
            sc = _sc()
            mics = sc.all_microphones() if IS_MAC else sc.all_microphones(include_loopback=True)
            for m in mics:
                loop = bool(getattr(m, "isloopback", False)) or _is_virtual(m.name)
                out.append((m.id, ("🔊 " if loop else "🎤 ") + m.name, loop))
        except Exception:
            log.exception("список устройств не получен")
        return out

    @staticmethod
    def default_label():
        try:
            if IS_MAC:
                v = _mac_virtual(_sc())
                return ("🔊 по умолчанию: " + v.name) if v else "🎤 по умолчанию: " + _sc().default_microphone().name
            return "🔊 по умолчанию: " + _sc().default_speaker().name
        except Exception:
            return "🔊 выход по умолчанию"

    def log_event(self, text):
        with self._ev_lock:
            self._seq += 1
            self.events.append((self._seq, time.time(), text))
        log.info(text)

    def events_since(self, seq):
        """0.9.5: события с номером больше seq — копия под замком. Раньше главное окно перебирало deque, пока
        поток звука в него дописывал (на СТОПе — часто): RuntimeError «deque mutated during iteration»."""
        with self._ev_lock:
            return [e for e in self.events if e[0] > seq]

    # --------------------------------------------------------------- захват
    def start(self, device_id=None):
        """Запуск или переключение устройства — без перезапуска программы."""
        self.stop()
        self.device_id = device_id
        self.file_path = None
        self._run(self._loop)

    def start_file(self, path, offset=0.0):
        """Тестовый режим «файл»: программа сама играет аудиофайл на выход по умолчанию и анализирует его."""
        self.stop()
        self.file_path = str(path)
        self.file_pos = float(offset)
        self.file_dur = probe_duration(self.file_path)
        self._run(self._file_loop)

    def _run(self, target):
        """0.9.3: у каждого потока свой номер и свой флаг остановки — старый, если проснётся, увидит свой флаг."""
        self.error = None
        self._gen += 1
        self._stop = threading.Event()
        self.running = True
        self._thread = threading.Thread(target=target, args=(self._gen, self._stop), name=f"audio-{self._gen}",
                                        daemon=True)
        self._thread.start()

    def _current(self, gen):
        return gen == self._gen

    def stop(self):
        self.running = False
        self._stop.set()
        self._gen += 1                       # блоки старого потока больше не идут в анализ и в REC
        p, self._file_proc = self._file_proc, None
        if p:
            try:
                p.kill()
            except Exception:                # noqa: BLE001
                pass
        t, self._thread = self._thread, None
        if t and t is not threading.current_thread():
            t.join(timeout=1.5)
            if t.is_alive():
                self.log_event("старый поток звука не ответил — его блоки в анализ не попадут")

    def _loop(self, gen=None, stop=None):
        gen = self._gen if gen is None else gen
        stop = stop or self._stop
        try:
            sc = _sc()
            if self.device_id is None and IS_MAC:          # macOS: системного loopback нет
                mic = _mac_virtual(sc) or sc.default_microphone()
            elif self.device_id is None:
                spk = sc.default_speaker()
                mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
            elif IS_MAC:
                mic = sc.get_microphone(id=self.device_id)
            else:
                mic = sc.get_microphone(id=self.device_id, include_loopback=True)
            if not self._current(gen):
                return
            self.device_name = mic.name
            self.log_event(f"устройство: {mic.name}")
            with mic.recorder(samplerate=SR, blocksize=HOP) as rec:
                while not stop.is_set():
                    block = rec.record(numframes=HOP)
                    if stop.is_set() or not self._current(gen):     # проснулся после переключения — мимо
                        break
                    now = time.perf_counter()
                    data = self._input(block, now)
                    self._process(data, now)
                    tap = self.rec_tap
                    if tap:
                        st = data[:, :2] if data.ndim == 2 and data.shape[1] >= 2 else                             np.repeat(data.reshape(-1, 1), 2, axis=1)
                        tap(self.eq.process(np.ascontiguousarray(st, np.float32)))
        except Exception as e:  # покажем в интерфейсе, а не уроним программу
            if self._current(gen):
                self.error = repr(e)
            log.exception("ошибка захвата звука")
        finally:
            if self._current(gen):
                self.running = False

    def _file_loop(self, gen=None, stop=None):
        """ffmpeg → f32le стерео → плеер soundcard; анализ получает те же блоки с отметкой времени,
        когда они прозвучат (через буфер плеера). В конце файла — с начала (репетиция по кругу)."""
        gen = self._gen if gen is None else gen
        stop = stop or self._stop
        proc = None
        try:
            sc = _sc()
            spk = sc.default_speaker()
            name = Path(self.file_path).name
            self.device_name = f"файл: {name}"
            self.log_event(f"тестовый файл: {name} → {spk.name}")
            chunk = HOP * FILE_BLOCKS
            latency = chunk / SR      # примерная задержка буфера плеера
            with spk.player(samplerate=SR, channels=2, blocksize=chunk) as pl:
                while not stop.is_set():
                    proc = subprocess.Popen(
                        [ffmpeg_exe(), "-v", "error", "-ss", f"{self.file_pos:.3f}", "-i", self.file_path,
                         "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                        stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                    if stop.is_set() or not self._current(gen):
                        break
                    self._file_proc = proc
                    got = False
                    while not stop.is_set():
                        raw = proc.stdout.read(chunk * 8)
                        if len(raw) < 8 or stop.is_set() or not self._current(gen):
                            break
                        got = True
                        data = np.frombuffer(raw[:len(raw) // 8 * 8], np.float32).reshape(-1, 2)
                        out = self.eq.process(data)          # эквалайзер, громкость, «беззвучно»
                        pl.play(out)
                        t = time.perf_counter() + latency
                        data = self._input(data, t)            # 0.9.2: GAIN IN — на анализ и запись
                        tap = self.rec_tap
                        if tap:
                            tap(out * np.float32(self.gain) if self.gain != 1.0 else out)
                        for i in range(0, len(data) - HOP + 1, HOP):
                            self._process(data[i:i + HOP], t + i / SR)
                        self.file_pos += len(data) / SR
                    proc.kill()
                    proc.wait()
                    if self._file_proc is proc:
                        self._file_proc = None
                    proc = None
                    if stop.is_set() or not self._current(gen):
                        break
                    if not got:
                        raise RuntimeError("ffmpeg не прочитал файл")
                    self.file_pos = 0.0
                    self.log_event("тестовый файл: с начала")
        except Exception as e:
            if self._current(gen):
                self.error = repr(e)
            log.exception("ошибка тестового файла")
        finally:
            if proc:
                proc.kill()
                proc.wait()
                if self._file_proc is proc:
                    self._file_proc = None
            if self._current(gen):
                self.running = False

    def _process(self, data, now):
        """data — (HOP, каналы). Стерео сохраняется для признаков M3 (стерео-ширина S/M)."""
        level = None
        if data.ndim == 2 and data.shape[1] > 1:
            L, R = data[:, 0], data[:, 1]
            mono = (L + R) * 0.5
            side = (L - R) * 0.5
            level = float(np.sqrt(np.mean((L * L + R * R) * 0.5)))
            m = float(np.sqrt(np.mean(mono * mono)))
            self._phase(m, level, now)
            if self.antiphase and float(np.sqrt(np.mean(side * side))) > m:
                mono, side = side, mono               # противофаза: музыка — в S, анализ по нему
        else:
            mono = data.reshape(-1)
            side = None
        f = self.features
        f.process(mono, side, level)
        if self.overload.on:                       # 0.9.2 «перегруз»: атаки и сильная доля — по низу
            self.beat.push(f.bass_flux, f.bass_flux, now)
        else:
            self.beat.push(f.flux, f.bass_flux, now)
        if self.triggers:
            self.triggers.process(now)
        if not f.silent:
            self.silent_since = now
        self.last_block_t = now
        self.blocks += 1

    def _phase(self, m, level, now):
        """0.9.3: противофаза — устойчиво 2 с RMS(M) много меньше RMS(L, R); в тишине не решаем."""
        if level < SILENCE_RMS * 4:
            return
        low = m < ANTIPHASE_RATIO * level
        if low == self.antiphase:
            self._ap_t = None
            return
        if self._ap_t is None:
            self._ap_t = now
        elif now - self._ap_t >= ANTIPHASE_HOLD_S:
            self.antiphase, self._ap_t = low, None
            self.log_event(ANTIPHASE_WARN if low else "вход: противофазы больше нет")

    # ----------------------------------------------------------------- статус
    def silence_s(self, now):
        return now - self.silent_since

    def stalled(self, now):
        """Блоки перестали приходить (устройство пропало)."""
        return self.running and self.blocks > 0 and now - self.last_block_t > 1.0
