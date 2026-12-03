"""REC: запись выхода (то, что идёт на HDMI) в mp4 со звуком.

Видео: кадры текстуры выхода, 30 к/с → поток записи → ffmpeg (NVENC видеокарты, если есть; иначе x264).
Звук: блоки источника после эквалайзера и громкости (поток звука) → временный wav. На СТОП — склейка в mp4
(видео без перекодирования + AAC). Файлы: Видео\\SMENA\\SMENA_дата_время.mp4.

0.9.5 (docs/build/18_PRAVKI_095.md):
- кадр переводится в YUV 4:2:0 (BT.709, ТВ-диапазон) и переворачивается на видеокарте — читается вдвое меньше
  байт, ffmpeg не тратит процессор на swscale; качество то же (yuv420p был и раньше, теперь цвет помечен);
- кольцо из 3 PBO с хранилищем GL_STREAM_READ и fence: кадр читается, только когда видеокарта его дописала,
  главный поток не ждёт видеокарту;
- временная шкала видео = реальное время: каждые 1/30 с — кадр. Не успели (рендер отстал, чтение GPU не готово,
  очередь полна) — повторяется последний кадр, а не выпадает (раньше выпадал: видео короче звука, -shortest
  резал звук, к концу — расхождение на десятки секунд). Повторы считаются по причинам (perfmon.REASONS);
- ffmpeg, не закрывшийся за отведённое время, убивается (раньше оставался с открытой сессией NVENC).
"""
import logging
import queue
import subprocess
import threading
import time
import wave
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QStandardPaths

from smena.audio.capture import NO_WINDOW, SR, ffmpeg_exe
from smena.perfmon import MON, REASON_RU, REASONS

log = logging.getLogger("smena.rec")
FPS = 30
CHECK_S = 1.0                     # 0.9.3: раз в столько секунд — жив ли ffmpeg
DROP_LOG_S = 10.0                 # 0.9.3: повторы кадров — в журнал не чаще
QMAX = 12                         # очередь к потоку записи (элементов; элемент — кадр и сколько раз его записать)
PBO_N = 3                         # 0.9.5: кольцо буферов чтения
GPU_STUCK_S = 0.5                 # 0.9.5: кадр в PBO не готов так долго — читаем с ожиданием (и в журнал)
SLOW_WRITE_S = 2.0 / FPS          # 0.9.5: запись в канал ffmpeg дольше двух кадров — кодировщик или диск стоит
DISK_SLOW_MS = 50.0               # 0.9.5: запись блока wav дольше — диск медленный
_enc = None

# аппаратные кодеки по порядку: NVIDIA (Windows), Apple VideoToolbox (macOS); иначе — x264 на процессоре
HW = (("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "19", "-b:v", "0"]),
      ("h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-q:v", "70", "-allow_sw", "1"]))
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
BT709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]

# 0.9.5: выход → I420 одной текстурой R8 (w × 1.5h): строки 0..h-1 — Y, дальше U и V (по h/4 строк, в каждой —
# две строки цветности шириной w/2). Сверху вниз, как ждёт ffmpeg (vflip не нужен). Цветность — среднее 2×2.
VS_YUV = """
#version 330
in vec2 corner;
void main() { gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""
FS_YUV = """
#version 330
uniform sampler2D src;
uniform ivec2 size;
out vec4 color;
const vec3 KY = vec3(0.2126, 0.7152, 0.0722);
vec3 px(int x, int y_top) { return texelFetch(src, ivec2(x, size.y - 1 - y_top), 0).rgb; }
void main() {
    int x = int(gl_FragCoord.x);
    int r = int(gl_FragCoord.y);
    int w = size.x, h = size.y;
    float v;
    if (r < h) {
        v = (16.0 + 219.0 * dot(clamp(px(x, r), 0.0, 1.0), KY)) / 255.0;
    } else {
        int q = h / 4;
        int rr = r - h;
        bool isv = rr >= q;
        if (isv) rr -= q;
        int cw = w / 2;
        int idx = rr * w + x;
        int cy = idx / cw;
        int cx = idx - cy * cw;
        vec3 c = clamp((px(2 * cx, 2 * cy) + px(2 * cx + 1, 2 * cy) + px(2 * cx, 2 * cy + 1)
                        + px(2 * cx + 1, 2 * cy + 1)) * 0.25, 0.0, 1.0);
        float y = dot(c, KY);
        float d = isv ? (c.r - y) / 1.5748 : (c.b - y) / 1.8556;
        v = (128.0 + 224.0 * d) / 255.0;
    }
    color = vec4(v, 0.0, 0.0, 1.0);
}
"""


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


def yuv_ok(size):
    """I420 на видеокарте — ширина чётная, высота кратна 4 (иначе — RGB и переворот в ffmpeg, как раньше)."""
    w, h = size
    return w % 2 == 0 and h % 4 == 0


class Recorder:
    def __init__(self, log_event=None):
        self.log_event = log_event or log.info
        self.active = False
        self.path = None
        self.t0 = 0.0
        self.frames = 0                   # кадров, отданных потоку записи (с повторами) — длина видео
        self.slots = 0                    # 0.9.5: шагов 1/30 с с начала записи — сколько кадров должно быть
        self._pbo = []                    # свободные буферы чтения
        self._inflight = []               # [(буфер, fence, сколько шагов, когда)] — чтение идёт
        self._ctx = None
        self._glx = None
        self._yuv_res = None
        self._last = None                 # последний прочитанный кадр (для повторов)
        self._carry = 0                   # шаги без своего кадра — уйдут повтором со следующим
        self._owed = 0                    # шаги, что не влезли в очередь, — запишутся повтором следующего кадра
        self._next_t = 0.0
        self._q = None
        self._thread = None
        self._wav = None
        self._wav_lock = threading.Lock()
        self._limiter = None              # 0.9.2: мягкий ограничитель звука записи (новый на каждую запись)
        self.size = None
        self.yuv = False
        self.error = None
        self.reasons = defaultdict(int)   # 0.9.5: повторы кадров по причинам (за запись)
        self._dropped_logged = 0
        self._drop_t = 0.0
        self._check_t = 0.0
        self._proc = None
        self._err_file = None
        self._mux = None
        self._writing_since = 0.0         # поток записи сейчас пишет в канал ffmpeg с этого времени (0 — не пишет)
        self._disk_slow_t = -1e9          # последняя медленная запись wav
        self._qmax = 0
        self._gpu_stuck_logged = False

    @property
    def dropped(self):
        """Шаги 1/30 с, где записан повтор вместо нового кадра (все причины)."""
        return sum(self.reasons.values())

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
        self.yuv = yuv_ok(self.size)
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
        self._q = queue.Queue(maxsize=QMAX)
        self._thread = threading.Thread(target=self._writer, name="rec", daemon=True)
        self._thread.start()
        self.t0 = self._next_t = self._check_t = self._drop_t = time.perf_counter()
        self.frames = self.slots = 0
        self._dropped_logged = 0
        self._owed = self._carry = 0
        self._last = None
        self._qmax = 0
        self._gpu_stuck_logged = False
        self.reasons = defaultdict(int)
        MON.reset_reasons()
        self.error = None
        self.active = True
        self.log_event(f"REC: запись → {self.path.name}")
        MON.event("REC старт: %dx%d, %s, кадр %s", w, h, enc[1], "YUV 4:2:0 на GPU" if self.yuv else "RGB")

    def _video_cmd(self, w, h, enc):
        if self.yuv:
            src = ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
            return [ffmpeg_exe(), "-v", "error", "-y", *src, *enc, "-pix_fmt", "yuv420p", *BT709, str(self._video)]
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
        # кадры, что ещё читаются с видеокарты, и долги очереди — повтором последнего кадра (шкала = реальное время)
        tail = self._owed + self._carry + sum(it[2] for it in self._inflight)
        if self._inflight:
            self._note("gpu", sum(it[2] for it in self._inflight))
        self._owed = self._carry = 0
        self._mux = threading.Thread(target=self._finish, args=(self._last, tail), name="rec-mux", daemon=True)
        self._mux.start()
        MON.event("REC стоп: кадров %d из %d шагов, повторы: %s", self.frames + tail, self.slots, self.reasons_text())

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

    def reasons_text(self):
        r = {k: n for k, n in self.reasons.items() if n}
        return ", ".join(f"{REASON_RU[k]} {n}" for k, n in r.items()) if r else "нет"

    def check(self, now=None):
        """0.9.3: жив ли ffmpeg и поток записи; умер — запись остановить, причину в журнал. True — всё в порядке."""
        if not self.active:
            return True
        now = time.perf_counter() if now is None else now
        if self.dropped - self._dropped_logged and now - self._drop_t >= DROP_LOG_S:
            self._drop_t = now
            self.log_event(f"⚠ REC: повторено {self.dropped - self._dropped_logged} кадров вместо пропуска "
                           f"(причины за запись: {self.reasons_text()})")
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
        MON.event("REC: кодировщик остановился — %s", why[:200])
        self.log_event(f"⚠ REC: ffmpeg остановился — {why[:160]}. Части записи остались в {self._video.parent}")
        return False

    def _finish(self, last=None, tail=0):
        # хвост: повтор последнего кадра на шаги без своего кадра, потом знак конца (поток записи жив — ждём места)
        try:
            if last is not None and tail > 0 and self._thread.is_alive():
                self._q.put((last, tail), timeout=10)
                self.frames += tail
            self._q.put(None, timeout=10)
        except queue.Full:
            self._end_writer()
        self._thread.join(timeout=30 + self._q.qsize() * 2)
        try:
            try:
                self._proc.stdin.close()
            except OSError:                                        # ffmpeg уже закрыл канал — разберёмся по коду
                pass
            try:
                code = self._proc.wait(timeout=60)
            except subprocess.TimeoutExpired:                      # 0.9.5: не закрылся — убить (сессия NVENC)
                self._proc.kill()
                self._proc.wait(timeout=10)
                MON.event("REC: ffmpeg не закрылся за 60 с — процесс завершён принудительно")
                raise RuntimeError(f"ffmpeg видео не закрылся за 60 с. {self._err_tail()}")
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
            skip = f", повторено {self.dropped} кадров: {self.reasons_text()}" if self.dropped else ""
            self.log_event(f"REC: сохранено {self.path} ({self.frames / FPS:.0f} с{skip})")
        except Exception as e:
            self._close_err()
            self.error = str(e)
            log.exception("запись не склеена")
            self.log_event(f"REC: ошибка склейки — части остались в {self._video.parent}")

    # ------------------------------------------------------------- видео
    def tick(self, renderer, now):
        """Из кадра GL (контекст рендера текущий): готовые кадры — в очередь; по часам — новое чтение 30 к/с."""
        if renderer.ctx is not self._ctx:
            self._forget_gl()                                       # контекст пересоздан — старые объекты мертвы
            self._ctx = renderer.ctx
        if not self.active:
            if self._pbo or self._inflight or self._yuv_res:
                self.release()
            return
        if now - self._check_t >= CHECK_S:
            self._check_t = now
            if not self.check(now):
                return
        if renderer.size != self.size:
            self.stop()
            self.log_event("REC: разрешение изменилось — запись остановлена")
            MON.event("REC: смена разрешения %s → %s — запись остановлена", self.size, renderer.size)
            return
        self._poll(now)
        if now < self._next_t:
            self._gauges()
            return
        n = 1 + int((now - self._next_t) * FPS)
        self._next_t += n / FPS
        self.slots += n
        if n > 1:                                                   # рендер не успел к шагу — повтор
            self._note("render", n - 1)
        if not self._pbo and not self._inflight:
            self._alloc(renderer)
        if not self._pbo:                                           # все буферы ещё читаются — повтор
            self._carry += n
            self._note("gpu", 1 if n > 1 else n)
            self._gauges()
            return
        buf = self._pbo.pop(0)
        if self.yuv:
            tex, fbo, prog, vao = self._yuv(renderer)
            fbo.use()
            renderer.ctx.viewport = (0, 0, *fbo.size)
            renderer.out_color.use(0)
            prog["size"].value = self.size
            vao.render(_strip())
            fbo.read_into(buf, components=1, alignment=1)          # асинхронно в PBO
        else:
            renderer.out_fbo.read_into(buf, components=3, alignment=1)
        self._inflight.append((buf, self._glx.fence() if self._glx else None, n + self._carry, now))
        self._carry = 0
        self._gauges()

    def _poll(self, now):
        """Готовые кадры из PBO — без ожидания (fence); застрявший дольше GPU_STUCK_S — с ожиданием."""
        while self._inflight:
            buf, sync, cnt, t_issue = self._inflight[0]
            if self._glx and not self._glx.ready(sync):
                if now - t_issue < GPU_STUCK_S:
                    return
                if not self._gpu_stuck_logged:
                    self._gpu_stuck_logged = True
                    MON.event("REC: кадр в PBO не готов %.0f мс — чтение с ожиданием", (now - t_issue) * 1000)
            self._inflight.pop(0)
            t0 = time.perf_counter()
            data = buf.read()
            MON.time("readback", (time.perf_counter() - t0) * 1000)
            MON.time("readback_age", (time.perf_counter() - t_issue) * 1000)
            if self._glx:
                self._glx.delete(sync)
            self._pbo.append(buf)
            self._last = data
            self._push(data, cnt)

    def _alloc(self, renderer):
        from smena.render import glx
        self._glx = glx.get()
        w, h = self.size
        nbytes = w * h * 3 // 2 if self.yuv else w * h * 3
        self._pbo = []
        for _ in range(PBO_N):
            b = renderer.ctx.buffer(reserve=nbytes)
            self._glx.stream_read(b.glo, nbytes)                   # хранилище для чтения (в системной памяти)
            self._pbo.append(b)
        self._ctx = renderer.ctx

    def _yuv(self, renderer):
        if self._yuv_res is None:
            import moderngl
            ctx = renderer.ctx
            w, h = self.size
            tex = ctx.texture((w, h * 3 // 2), 1)
            tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
            fbo = ctx.framebuffer(color_attachments=[tex])
            prog = ctx.program(vertex_shader=VS_YUV, fragment_shader=FS_YUV)
            prog["src"].value = 0
            quad = ctx.buffer(np.array([0, 0, 1, 0, 0, 1, 1, 1], np.float32).tobytes())
            vao = ctx.vertex_array(prog, [(quad, "2f", "corner")])
            self._yuv_res = (tex, fbo, prog, vao, quad)
        return self._yuv_res[:4]

    def _note(self, reason, n):
        self.reasons[reason] += n
        MON.reason(reason, n)

    def _queue_reason(self, now):
        """Почему очередь полна: поток записи стоит в канале ffmpeg (диск — если и wav пишется медленно, иначе
        кодировщик) или кадры приходят пачкой быстрее, чем поток записи их берёт (очередь)."""
        w = self._writing_since
        if w and now - w > SLOW_WRITE_S:
            return "disk" if now - self._disk_slow_t < 3.0 else "encoder"
        return "queue"

    def _push(self, data, cnt):
        """Кадр в очередь с числом повторов (cnt шагов + долг). Нет места — шаги в долг: запишутся повтором
        следующего кадра, длина видео не теряется."""
        self._last = data
        total = cnt + self._owed
        try:
            self._q.put_nowait((data, total))
            self.frames += total
            self._owed = 0
        except queue.Full:
            self._owed += cnt
            self._note(self._queue_reason(time.perf_counter()), cnt)

    def _gauges(self):
        q = self._q.qsize() if self._q else 0
        self._qmax = max(self._qmax, q)
        MON.gauge("rec_q", q)
        MON.gauge("rec_qmax", self._qmax)
        MON.gauge("rec_qsize", QMAX)
        MON.gauge("rec_inflight", len(self._inflight))
        MON.gauge("rec_owed", self._owed + self._carry)

    def _forget_gl(self):
        """Объекты старого контекста не освобождать (контекста нет) — только забыть."""
        self._pbo, self._inflight, self._yuv_res = [], [], None

    def release(self):
        """Освободить буферы и проход YUV (контекст рендера текущий)."""
        for b in self._pbo + [it[0] for it in self._inflight]:
            b.release()
        for it in self._inflight:
            if self._glx:
                self._glx.delete(it[1])
        if self._yuv_res:
            for o in reversed(self._yuv_res):
                o.release()
        self._pbo, self._inflight, self._yuv_res = [], [], None

    def _writer(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            data, cnt = item
            try:
                for _ in range(cnt):
                    t0 = time.perf_counter()
                    self._writing_since = t0
                    self._proc.stdin.write(data)
                    self._writing_since = 0.0
                    MON.time("ffmpeg_write", (time.perf_counter() - t0) * 1000)
                    MON.count("rec")
            except Exception as e:
                self._writing_since = 0.0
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
                t0 = time.perf_counter()
                self._wav.writeframes(pcm)
                ms = (time.perf_counter() - t0) * 1000
                MON.time("disk_write", ms)
                if ms > DISK_SLOW_MS:
                    self._disk_slow_t = time.perf_counter()

    @property
    def elapsed(self):
        return time.perf_counter() - self.t0 if self.active else 0.0


def _strip():
    import moderngl
    return moderngl.TRIANGLE_STRIP
