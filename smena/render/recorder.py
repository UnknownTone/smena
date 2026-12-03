"""REC: запись выхода (то, что идёт на HDMI) в mp4 со звуком.

Видео: кадры текстуры выхода, 30 к/с, через PBO (чтение без остановки видеокарты) → поток записи → ffmpeg
(NVENC видеокарты, если есть; иначе x264). Звук: блоки источника после эквалайзера и громкости (поток звука) →
временный wav. На СТОП — склейка в mp4 (видео без перекодирования + AAC). Файлы: Видео\\SMENA\\SMENA_дата_время.mp4.
"""
import logging
import queue
import subprocess
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QStandardPaths

from smena.audio.capture import NO_WINDOW, SR, ffmpeg_exe

log = logging.getLogger("smena.rec")
FPS = 30
CHECK_S = 1.0                     # 0.9.3: раз в столько секунд — жив ли ffmpeg
DROP_LOG_S = 10.0                 # 0.9.3: пропуски кадров — в журнал не чаще
_enc = None

# аппаратные кодеки по порядку: NVIDIA (Windows), Apple VideoToolbox (macOS); иначе — x264 на процессоре
HW = (("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "19", "-b:v", "0"]),
      ("h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-q:v", "70", "-allow_sw", "1"]))
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]


def encoder():
    """Аргументы кодека: первый аппаратный, что прошёл пробный кадр (результат запоминается)."""
    global _enc
    if _enc is None:
        _enc = X264
        for name, args in HW:
            try:
                p = subprocess.run([ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x144:d=0.1",
                                    "-c:v", name, "-f", "null", "-"], capture_output=True, timeout=20,
                                   creationflags=NO_WINDOW)
                if p.returncode == 0:
                    _enc = args
                    break
            except Exception:
                pass
        log.info("кодек записи: %s", _enc[1])
    return _enc


def has_nvenc():
    return encoder()[1] != "libx264"


def rec_dir():
    base = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation) or str(Path.home() / "Videos")
    return Path(base) / "SMENA"


class Recorder:
    def __init__(self, log_event=None):
        self.log_event = log_event or log.info
        self.active = False
        self.path = None
        self.t0 = 0.0
        self.frames = 0
        self._pbo = []
        self._pending = None
        self._next_t = 0.0
        self._q = None
        self._thread = None
        self._wav = None
        self._wav_lock = threading.Lock()
        self._limiter = None              # 0.9.2: мягкий ограничитель звука записи (новый на каждую запись)
        self.size = None
        self.error = None
        self.dropped = 0                  # 0.9.3: кадры, которые не влезли в очередь (диск не успевает)
        self._dropped_logged = 0
        self._drop_t = 0.0
        self._check_t = 0.0
        self._proc = None
        self._err_file = None
        self._mux = None

    # ------------------------------------------------------------- старт / стоп
    def start(self, size):
        if self.active:
            return
        self._limiter = None
        d = rec_dir()
        d.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.path = d / f"SMENA_{stamp}.mp4"
        self._video = d / f".SMENA_{stamp}_video.mp4"
        self._audio = d / f".SMENA_{stamp}_audio.wav"
        self._errlog = d / f".SMENA_{stamp}_ffmpeg.log"     # 0.9.3: stderr ffmpeg — причина отказа
        self.size = tuple(size)
        w, h = self.size
        enc = encoder()
        self._err_file = open(self._errlog, "wb")
        self._proc = subprocess.Popen(
            self._video_cmd(w, h, enc), stdin=subprocess.PIPE, stderr=self._err_file, creationflags=NO_WINDOW)
        with self._wav_lock:
            self._wav = wave.open(str(self._audio), "wb")
            self._wav.setnchannels(2)
            self._wav.setsampwidth(2)
            self._wav.setframerate(SR)
        self._q = queue.Queue(maxsize=12)
        self._thread = threading.Thread(target=self._writer, name="rec", daemon=True)
        self._thread.start()
        self.t0 = self._next_t = self._check_t = self._drop_t = time.perf_counter()
        self.frames = 0
        self.dropped = self._dropped_logged = 0
        self.error = None
        self.active = True
        self.log_event(f"REC: запись → {self.path.name}")

    def _video_cmd(self, w, h, enc):
        return [ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                "-r", str(FPS), "-i", "-", "-vf", "vflip", *enc, "-pix_fmt", "yuv420p", str(self._video)]

    def _end_writer(self):
        """0.9.3: знак конца без ожидания — очередь могла встать (ffmpeg умер, поток записи вышел)."""
        try:
            self._q.put_nowait(None)
        except queue.Full:
            try:
                while True:
                    self._q.get_nowait()
            except queue.Empty:
                pass
            self._q.put_nowait(None)

    def _close_wav(self):
        with self._wav_lock:
            if self._wav:
                self._wav.close()
            self._wav = None

    def stop(self):
        if not self.active:
            return
        self.active = False
        self._close_wav()
        self._end_writer()
        self._mux = threading.Thread(target=self._finish, name="rec-mux", daemon=True)
        self._mux.start()

    @property
    def muxing(self):
        """Идёт склейка после ■ REC (закрытие программы ждёт её — п. 3)."""
        return bool(self._mux and self._mux.is_alive())

    def wait_mux(self, timeout):
        if self._mux:
            self._mux.join(timeout)
        return not self.muxing

    def _err_tail(self, n=300):
        """Последние строки stderr ffmpeg (файл рядом с частями)."""
        try:
            if self._err_file:
                self._err_file.flush()
            t = self._errlog.read_bytes()[-n:].decode("utf-8", "replace").strip()
            return " ".join(t.split())
        except Exception:                                          # noqa: BLE001
            return ""

    def _close_err(self):
        if self._err_file:
            try:
                self._err_file.close()
            except Exception:                                      # noqa: BLE001
                pass
            self._err_file = None

    def check(self, now=None):
        """0.9.3: жив ли ffmpeg и поток записи; умер — запись остановить, причину в журнал. True — всё в порядке."""
        if not self.active:
            return True
        now = time.perf_counter() if now is None else now
        if self.dropped - self._dropped_logged and now - self._drop_t >= DROP_LOG_S:
            self._drop_t = now
            self.log_event(f"⚠ REC: диск не успевает — пропущено {self.dropped - self._dropped_logged} кадров")
            self._dropped_logged = self.dropped
        code = self._proc.poll() if self._proc else None
        if code is None and not self.error:
            return True
        self.active = False
        self._close_wav()
        self._end_writer()
        try:
            self._proc.kill()
        except Exception:                                          # noqa: BLE001
            pass
        why = self._err_tail() or self.error or f"код {code}"
        self.error = why
        self._close_err()
        log.error("ffmpeg записи остановился: %s", why)
        self.log_event(f"⚠ REC: ffmpeg остановился — {why[:160]}. Части записи остались в {self._video.parent}")
        return False

    def _finish(self):
        self._thread.join(timeout=30)
        try:
            try:
                self._proc.stdin.close()
            except OSError:                                        # ffmpeg уже закрыл канал — разберёмся по коду
                pass
            code = self._proc.wait(timeout=60)
            self._close_err()
            if code != 0:
                raise RuntimeError(f"ffmpeg видео: код {code}. {self._err_tail()}")
            r = subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-i", str(self._video), "-i", str(self._audio),
                                "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart",
                                str(self.path)], capture_output=True, creationflags=NO_WINDOW, timeout=600)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.decode("utf-8", "replace")[-400:])
            self._video.unlink(missing_ok=True)
            self._audio.unlink(missing_ok=True)
            self._errlog.unlink(missing_ok=True)
            skip = f", пропущено {self.dropped} кадров" if self.dropped else ""
            self.log_event(f"REC: сохранено {self.path} ({self.frames / FPS:.0f} с{skip})")
        except Exception as e:
            self._close_err()
            self.error = str(e)
            log.exception("запись не склеена")
            self.log_event(f"REC: ошибка склейки — части остались в {self._video.parent}")

    # ------------------------------------------------------------- видео
    def tick(self, renderer, now):
        """Из кадра GL (контекст текущий): по часам — кадр 30 к/с; при отставании кадр повторяется."""
        if not self.active:
            if self._pbo:
                self.release()
            return
        if now - self._check_t >= CHECK_S:
            self._check_t = now
            if not self.check(now):
                return
        if renderer.size != self.size:
            self.stop()
            self.log_event("REC: разрешение изменилось — запись остановлена")
            return
        if now < self._next_t:
            return
        n = 1 + int((now - self._next_t) * FPS)
        self._next_t += n / FPS
        if not self._pbo:
            w, h = self.size
            self._pbo = [renderer.ctx.buffer(reserve=w * h * 3) for _ in range(2)]
            self._k = 0
        buf = self._pbo[self._k]
        renderer.out_fbo.read_into(buf, components=3, alignment=1)    # асинхронно в PBO
        if self._pending is not None:                                  # прошлый кадр уже готов
            data, cnt = self._pending
            self._push(data.read(), cnt)
        self._pending = (buf, n)
        self._k ^= 1

    def _push(self, data, cnt):
        for i in range(cnt):
            try:
                self._q.put_nowait(data)
                self.frames += 1
            except queue.Full:                                         # диск не успевает — кадры пропускаем
                self.dropped += cnt - i
                break

    def release(self):
        for b in self._pbo:
            b.release()
        self._pbo, self._pending = [], None

    def _writer(self):
        while True:
            data = self._q.get()
            if data is None:
                return
            try:
                self._proc.stdin.write(data)
            except Exception as e:
                self.error = str(e)
                log.exception("ffmpeg записи")
                return

    # ------------------------------------------------------------- звук
    def audio(self, block):
        """Из потока звука: блок (n, 2) float32 после эквалайзера."""
        if not self.active:
            return
        if self._limiter is None:                      # 0.9.2: мягкий ограничитель вместо жёсткой обрезки
            from smena.audio.clip import SoftLimiter
            self._limiter = SoftLimiter()
        pcm = (np.clip(self._limiter.process(block), -1, 1) * 32767).astype("<i2").tobytes()
        with self._wav_lock:
            if self._wav:
                self._wav.writeframes(pcm)

    @property
    def elapsed(self):
        return time.perf_counter() - self.t0 if self.active else 0.0
