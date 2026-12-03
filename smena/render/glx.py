"""0.9.5: функции OpenGL, которых нет в moderngl, — через ctypes.

- fence (glFenceSync / glWaitSync / glClientWaitSync): синхронизация контекстов рендера, превью и вывода без
  остановки процессора; готовность кадра REC в PBO проверяется без ожидания;
- glBufferData(GL_STREAM_READ): PBO для чтения кадра в системной памяти (moderngl создаёт буферы как
  STATIC/DYNAMIC_DRAW — у NVIDIA такой буфер живёт в видеопамяти и каждое чтение отображает его процессору);
- запросы времени GPU (GL_TIME_ELAPSED) с проверкой готовности — moderngl.Query.elapsed ждёт результат;
- glGetIntegerv: видеопамять (GL_NVX_gpu_memory_info у NVIDIA, GL_ATI_meminfo у AMD).

Адреса функций берутся при текущем контексте (Windows — wglGetProcAddress). Нет функции — None, вызывающий
идёт запасным путём (glFlush вместо fence, чтение без проверки готовности).
"""
import ctypes
import logging
import sys

log = logging.getLogger("smena.gl")

SYNC_GPU_COMMANDS_COMPLETE = 0x9117
ALREADY_SIGNALED, TIMEOUT_EXPIRED, CONDITION_SATISFIED, WAIT_FAILED = 0x911A, 0x911B, 0x911C, 0x911D
SYNC_FLUSH_COMMANDS_BIT = 0x1
TIMEOUT_IGNORED = 0xFFFFFFFFFFFFFFFF
PIXEL_PACK_BUFFER = 0x88EB
STREAM_READ = 0x88E1
TIME_ELAPSED = 0x88BF
QUERY_RESULT = 0x8866
QUERY_RESULT_AVAILABLE = 0x8867
# GL_NVX_gpu_memory_info (кБ)
NVX_DEDICATED, NVX_TOTAL, NVX_AVAIL, NVX_EVICT_COUNT, NVX_EVICTED = 0x9047, 0x9048, 0x9049, 0x904A, 0x904B
ATI_TEXTURE_FREE = 0x87FC                      # GL_ATI_meminfo: 4 числа, первое — свободно, кБ

_u = ctypes.c_uint
_p = ctypes.c_void_p
_SIGS = {                                       # имя → (результат, аргументы)
    "glFenceSync": (_p, (_u, _u)),
    "glWaitSync": (None, (_p, _u, ctypes.c_uint64)),
    "glClientWaitSync": (_u, (_p, _u, ctypes.c_uint64)),
    "glDeleteSync": (None, (_p,)),
    "glFlush": (None, ()),
    "glGetError": (_u, ()),
    "glGetIntegerv": (None, (_u, ctypes.POINTER(ctypes.c_int))),
    "glBindBuffer": (None, (_u, _u)),
    "glBufferData": (None, (_u, ctypes.c_ssize_t, _p, _u)),
    "glGenQueries": (None, (ctypes.c_int, ctypes.POINTER(_u))),
    "glDeleteQueries": (None, (ctypes.c_int, ctypes.POINTER(_u))),
    "glBeginQuery": (None, (_u, _u)),
    "glEndQuery": (None, (_u,)),
    "glGetQueryObjectiv": (None, (_u, _u, ctypes.POINTER(ctypes.c_int))),
    "glGetQueryObjectui64v": (None, (_u, _u, ctypes.POINTER(ctypes.c_uint64))),
}


class GLX:
    """Набор функций; создаётся при текущем контексте (get())."""

    def __init__(self):
        self.ok = False
        try:
            self._load()
        except Exception as e:                                  # noqa: BLE001
            log.warning("функции GL через ctypes не загружены: %s", e)
        self.fences = all(getattr(self, n, None) for n in ("glFenceSync", "glWaitSync", "glClientWaitSync",
                                                          "glDeleteSync"))
        self.queries = all(getattr(self, n, None) for n in ("glGenQueries", "glBeginQuery", "glEndQuery",
                                                           "glGetQueryObjectiv", "glGetQueryObjectui64v"))
        self.ok = bool(getattr(self, "glFlush", None))

    def _load(self):
        if sys.platform == "win32":
            lib = ctypes.WinDLL("opengl32")
            ftype = ctypes.WINFUNCTYPE
            gpa = lib.wglGetProcAddress
            gpa.restype = _p
            gpa.argtypes = (ctypes.c_char_p,)

            def addr(name):
                a = gpa(name.encode())
                if a in (None, 0, 1, 2, 3, -1) or a == ctypes.c_void_p(-1).value:
                    return None
                return a
        else:
            path = ("/System/Library/Frameworks/OpenGL.framework/OpenGL" if sys.platform == "darwin"
                    else "libGL.so.1")
            lib = ctypes.CDLL(path)
            ftype = ctypes.CFUNCTYPE

            def addr(_name):
                return None
        for name, (res, args) in _SIGS.items():
            fn = None
            a = addr(name)
            if a:
                fn = ftype(res, *args)(a)
            else:
                f = getattr(lib, name, None)                    # GL 1.1 — прямо из библиотеки
                if f is not None:
                    f.restype, f.argtypes = res, args
                    fn = f
            setattr(self, name, fn)

    # ------------------------------------------------------------- fence
    def fence(self):
        """Метка «всё, что до неё, выполнено» + отправка команд видеокарте. Без fence — только glFlush."""
        if self.fences:
            s = self.glFenceSync(SYNC_GPU_COMMANDS_COMPLETE, 0)
            self.glFlush()
            return s or None
        if self.ok:
            self.glFlush()
        return None

    def gpu_wait(self, sync):
        """Видеокарта этого контекста ждёт метку другого (процессор не ждёт)."""
        if sync and self.fences:
            self.glWaitSync(sync, 0, TIMEOUT_IGNORED)

    def ready(self, sync, timeout_ns=0):
        """Метка пройдена? timeout 0 — без ожидания. Нет fence — True (запасной путь)."""
        if not sync or not self.fences:
            return True
        r = self.glClientWaitSync(sync, SYNC_FLUSH_COMMANDS_BIT, timeout_ns)
        return r in (ALREADY_SIGNALED, CONDITION_SATISFIED) or r == WAIT_FAILED

    def delete(self, sync):
        if sync and self.fences:
            self.glDeleteSync(sync)

    # ------------------------------------------------------------- буферы
    def stream_read(self, glo, size):
        """Переопределить хранилище буфера как GL_STREAM_READ (для чтения кадра). False — не вышло."""
        if not (self.glBindBuffer and self.glBufferData):
            return False
        self.glBindBuffer(PIXEL_PACK_BUFFER, glo)
        self.glBufferData(PIXEL_PACK_BUFFER, size, None, STREAM_READ)
        self.glBindBuffer(PIXEL_PACK_BUFFER, 0)
        return self.glGetError() == 0

    # ------------------------------------------------------------- видеопамять
    def _ints(self, pname, n=1):
        if not self.glGetIntegerv:
            return None
        self.glGetError()
        v = (ctypes.c_int * 4)()
        self.glGetIntegerv(pname, v)
        if self.glGetError():
            return None
        return list(v[:n])

    def vram(self, extensions):
        """Видеопамять, МБ: {"total", "free", "evictions", "evicted"} — что знает драйвер; {} — не знает."""
        out = {}
        if "GL_NVX_gpu_memory_info" in extensions:
            t, f = self._ints(NVX_DEDICATED), self._ints(NVX_AVAIL)
            c, e = self._ints(NVX_EVICT_COUNT), self._ints(NVX_EVICTED)
            if t and f:
                out.update(total=t[0] // 1024, free=f[0] // 1024)
            if c is not None:
                out["evictions"] = c[0]
            if e is not None:
                out["evicted"] = e[0] // 1024
        elif "GL_ATI_meminfo" in extensions:
            v = self._ints(ATI_TEXTURE_FREE, 4)
            if v:
                out["free"] = v[0] // 1024
        return out


class GpuTimer:
    """Время кадра на видеокарте: кольцо запросов GL_TIME_ELAPSED, результат читается, когда готов
    (обычно через 2–3 кадра), — без ожидания."""

    N = 4

    def __init__(self, glx):
        self.glx = glx
        self.ids = None
        self.k = 0
        self.busy = [False] * self.N
        self.active = False
        if glx.queries:
            ids = (_u * self.N)()
            glx.glGenQueries(self.N, ids)
            self.ids = list(ids)

    def begin(self):
        if not self.ids or self.busy[self.k]:
            return
        self.glx.glBeginQuery(TIME_ELAPSED, self.ids[self.k])
        self.active = True

    def end(self):
        if not self.active:
            return
        self.glx.glEndQuery(TIME_ELAPSED)
        self.active = False
        self.busy[self.k] = True
        self.k = (self.k + 1) % self.N

    def collect(self):
        """Готовые результаты, мс."""
        out = []
        if not self.ids:
            return out
        avail = ctypes.c_int(0)
        val = ctypes.c_uint64(0)
        for i in range(self.N):
            j = (self.k + i) % self.N                           # от старых к новым
            if not self.busy[j]:
                continue
            self.glx.glGetQueryObjectiv(self.ids[j], QUERY_RESULT_AVAILABLE, ctypes.byref(avail))
            if not avail.value:
                break
            self.glx.glGetQueryObjectui64v(self.ids[j], QUERY_RESULT, ctypes.byref(val))
            self.busy[j] = False
            out.append(val.value / 1e6)
        return out

    def release(self):
        if self.ids and self.glx.glDeleteQueries:
            ids = (_u * self.N)(*self.ids)
            self.glx.glDeleteQueries(self.N, ids)
        self.ids = None


_glx = None


def get():
    """Общий набор функций (грузится один раз, при текущем контексте)."""
    global _glx
    if _glx is None:
        _glx = GLX()
        log.info("GL через ctypes: fence %s, запросы времени %s", "да" if _glx.fences else "нет",
                 "да" if _glx.queries else "нет")
    return _glx
