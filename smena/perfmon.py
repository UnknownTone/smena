"""0.9.5: расширенное логирование производительности (docs/build/18_PRAVKI_095.md).

Раз в секунду в `<папка данных>/logs/perf.log` — одна строка:
  fps рендера / превью / окна вывода / REC; время кадра на процессоре и видеокарте (среднее/макс., мс);
  чтение кадра GPU → CPU, запись в ffmpeg, очередь REC (сейчас/макс./размер); повторы кадров REC по причинам
  (рендер, чтение GPU, очередь, кодировщик, диск); GL-ресурсы (создано/освобождено/живых, оценка МБ);
  ОЗУ процесса и системы, видеопамять (что сообщает драйвер), потоки процесса и Python.
События (свернуть/развернуть окно, смена разрешения, контекст GL, начало/конец REC) — и в perf.log, и в
основной журнал (smena.log, «smena.diag»).

Учёт GL-ресурсов — обёртки над moderngl (создание в Context, release у классов), включаются один раз.
"""
import logging
import logging.handlers
import sys
import threading
import time
from collections import defaultdict

log = logging.getLogger("smena.diag")
plog = logging.getLogger("smena.perf")

REASONS = ("render", "gpu", "queue", "encoder", "disk")
REASON_RU = {"render": "рендер", "gpu": "чтение GPU", "queue": "очередь", "encoder": "кодировщик", "disk": "диск"}


class Stat:
    __slots__ = ("n", "s", "mx")

    def __init__(self):
        self.n, self.s, self.mx = 0, 0.0, 0.0

    def add(self, v):
        self.n += 1
        self.s += v
        if v > self.mx:
            self.mx = v

    def take(self):
        r = (self.s / self.n if self.n else 0.0, self.mx, self.n)
        self.n, self.s, self.mx = 0, 0.0, 0.0
        return r


class PerfMon:
    def __init__(self):
        self.lock = threading.Lock()              # время записи в ffmpeg и диска — из потоков REC и звука
        self.counts = defaultdict(int)
        self.stats = defaultdict(Stat)
        self.gauges = {}
        self.reasons = defaultdict(int)           # повторы кадров REC за запись, по причинам
        self.last = {}                            # прошлая секунда (для HUD / вкладки ВЫВОД / тестов)
        self.vram = {}
        self.sys = {}
        self._t = time.perf_counter()
        self._sys_t = 0.0
        self.installed = False

    # ------------------------------------------------------------- сбор
    def count(self, k, n=1):
        with self.lock:
            self.counts[k] += n

    def time(self, k, ms):
        with self.lock:
            self.stats[k].add(ms)

    def gauge(self, k, v):
        self.gauges[k] = v

    def reason(self, k, n=1):
        with self.lock:
            self.reasons[k] += n
            self.counts["rep_" + k] += n

    def reset_reasons(self):
        with self.lock:
            self.reasons.clear()

    def event(self, text, *args):
        """Событие: в основной журнал и в perf.log."""
        msg = text % args if args else text
        log.info(msg)
        plog.info("EVENT %s", msg)

    # ------------------------------------------------------------- раз в секунду
    def second(self, now=None):
        now = time.perf_counter() if now is None else now
        dt = max(1e-3, now - self._t)
        self._t = now
        with self.lock:
            counts, self.counts = self.counts, defaultdict(int)
            stats = {k: v.take() for k, v in self.stats.items()}
        if now - self._sys_t >= 2.0:
            self._sys_t = now
            self.sys = system()
        g = GL.snapshot()
        d = {"fps_render": counts["render"] / dt, "fps_preview": counts["preview"] / dt,
             "fps_output": counts["output"] / dt, "fps_rec": counts["rec"] / dt, "stats": stats,
             "rep": {r: counts["rep_" + r] for r in REASONS}, "gauges": dict(self.gauges), "gl": g,
             "vram": dict(self.vram), "sys": dict(self.sys)}
        self.last = d
        if self.installed:
            plog.info(line(d))
        return d


def _ms(stats, k):
    a, m, n = stats.get(k, (0.0, 0.0, 0))
    return f"{a:.1f}/{m:.1f}" if n else "-"


def line(d):
    s, gq, sy, v, g = d["stats"], d["gauges"], d["sys"], d["vram"], d["gl"]
    parts = [f"fps R{d['fps_render']:.0f} P{d['fps_preview']:.0f} O{d['fps_output']:.0f} REC{d['fps_rec']:.0f}",
             f"cpu {_ms(s, 'cpu_frame')}", f"gpu {_ms(s, 'gpu_frame')}", f"readback {_ms(s, 'readback')}",
             f"ffmpeg {_ms(s, 'ffmpeg_write')}", f"disk {_ms(s, 'disk_write')}"]
    if "rec_q" in gq:
        parts.append(f"recq {gq['rec_q']}/{gq.get('rec_qmax', 0)}/{gq.get('rec_qsize', 0)}"
                     f" pbo {gq.get('rec_inflight', 0)} owed {gq.get('rec_owed', 0)}")
    rep = d["rep"]
    if any(rep.values()):
        parts.append("repeat " + " ".join(f"{k}={n}" for k, n in rep.items() if n))
    parts.append(f"gl tex {g['live'].get('texture', 0)} fbo {g['live'].get('framebuffer', 0)}"
                 f" buf {g['live'].get('buffer', 0)} ~{g['mb']:.0f}MB (+{g['created']}/-{g['released']})")
    if v:
        parts.append("vram " + " ".join(f"{k}={x}" for k, x in v.items()))
    if sy:
        parts.append(f"ram {sy.get('ws', 0)}/{sy.get('private', 0)}MB sys {sy.get('load', '?')}%"
                     f" avail {sy.get('avail', '?')}MB threads {sy.get('threads', '?')}/py {sy.get('py_threads', 0)}"
                     f" handles {sy.get('handles', '?')}")
    return " | ".join(parts)


# ------------------------------------------------------------------ система
def system():
    """ОЗУ процесса (рабочий набор, частная), загрузка памяти системы, потоки и дескрипторы процесса."""
    out = {"py_threads": threading.active_count()}
    if sys.platform == "darwin":                                  # 0.9.5: текущая память (task_info), не пик
        from smena import macos
        m = macos.memory()
        if m:
            out["ws"], out["private"] = m["ws"], m["peak"]            # на macOS во втором поле — пик
            return out
    if sys.platform != "win32":
        try:
            import resource
            out["ws"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // (1024 * 1024 if sys.platform == "darwin"
                                                                               else 1024)
        except Exception:                                         # noqa: BLE001
            pass
        return out
    try:
        import ctypes
        from ctypes import wintypes as W
        k32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")

        class PMC(ctypes.Structure):
            _fields_ = [("cb", W.DWORD), ("PageFaultCount", W.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]

        class MSX(ctypes.Structure):
            _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD), ("ullTotalPhys", ctypes.c_uint64),
                        ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                        ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                        ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                        ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", W.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        k32.GetCurrentProcess.restype = W.HANDLE
        h = k32.GetCurrentProcess()
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        psapi.GetProcessMemoryInfo.argtypes = (W.HANDLE, ctypes.c_void_p, W.DWORD)
        if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            out["ws"] = pmc.WorkingSetSize // 2**20
            out["private"] = pmc.PrivateUsage // 2**20
        ms = MSX()
        ms.dwLength = ctypes.sizeof(MSX)
        if k32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            out["load"] = ms.dwMemoryLoad
            out["avail"] = ms.ullAvailPhys // 2**20
        n = W.DWORD(0)
        k32.GetProcessHandleCount.argtypes = (W.HANDLE, ctypes.POINTER(W.DWORD))
        if k32.GetProcessHandleCount(h, ctypes.byref(n)):
            out["handles"] = n.value
        k32.CreateToolhelp32Snapshot.restype = W.HANDLE
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)                 # TH32CS_SNAPPROCESS
        if snap and snap != W.HANDLE(-1).value:
            pid = k32.GetCurrentProcessId()
            pe = PE()
            pe.dwSize = ctypes.sizeof(PE)
            ok = k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                if pe.th32ProcessID == pid:
                    out["threads"] = pe.cntThreads
                    break
                ok = k32.Process32NextW(snap, ctypes.byref(pe))
            k32.CloseHandle(snap)
    except Exception as e:                                          # noqa: BLE001
        out["err"] = str(e)[:60]
    return out


# ------------------------------------------------------------------ GL-ресурсы
class GLTrack:
    """Сколько GL-объектов создано / освобождено и оценка их памяти (текстуры, буферы, рендербуферы)."""

    KINDS = ("texture", "framebuffer", "buffer", "vertex_array", "program", "query", "renderbuffer")

    def __init__(self):
        self.created = defaultdict(int)
        self.released = defaultdict(int)
        self.bytes = 0
        self.on = False

    def install(self):
        if self.on:
            return
        try:
            import moderngl
        except Exception:                                           # noqa: BLE001
            return
        self.on = True
        C = moderngl.Context
        tr = self

        def wrap_make(name, kind):
            orig = getattr(C, name)

            def make(ctx, *a, **k):
                obj = orig(ctx, *a, **k)
                try:
                    obj._smena_kind = kind
                    obj._smena_bytes = tr._size(kind, obj)
                    tr.created[kind] += 1
                    tr.bytes += obj._smena_bytes
                except Exception:                                   # noqa: BLE001
                    pass
                return obj
            make.__wrapped__ = orig
            setattr(C, name, make)

        for name, kind in (("texture", "texture"), ("depth_texture", "texture"), ("texture_array", "texture"),
                           ("texture3d", "texture"), ("framebuffer", "framebuffer"), ("buffer", "buffer"),
                           ("vertex_array", "vertex_array"), ("simple_vertex_array", "vertex_array"),
                           ("program", "program"), ("query", "query"), ("renderbuffer", "renderbuffer"),
                           ("depth_renderbuffer", "renderbuffer")):
            if hasattr(C, name):
                wrap_make(name, kind)

        invalid = getattr(moderngl, "InvalidObject", None)

        def wrap_release(cls):
            orig = cls.release

            def release(obj):
                kind = getattr(obj, "_smena_kind", None)
                live = not (invalid and isinstance(getattr(obj, "mglo", None), invalid))   # второй release не считаем
                orig(obj)
                if kind and live:
                    tr.released[kind] += 1
                    tr.bytes -= getattr(obj, "_smena_bytes", 0)
            release.__wrapped__ = orig
            cls.release = release

        for cname in ("Texture", "TextureArray", "Texture3D", "Framebuffer", "Buffer", "VertexArray", "Program",
                      "Query", "Renderbuffer"):
            cls = getattr(moderngl, cname, None)
            if cls is not None and hasattr(cls, "release"):
                wrap_release(cls)

    @staticmethod
    def _size(kind, obj):
        if kind == "texture":
            w, h = obj.size[:2]
            d = obj.size[2] if len(obj.size) > 2 else getattr(obj, "layers", 1) or 1
            bpc = {"f1": 1, "u1": 1, "i1": 1, "f2": 2, "u2": 2, "i2": 2, "f4": 4, "u4": 4, "i4": 4}.get(
                getattr(obj, "dtype", "f1"), 1)
            return int(w * h * d * obj.components * bpc)
        if kind == "buffer":
            return int(obj.size)
        if kind == "renderbuffer":
            w, h = obj.size
            return int(w * h * max(1, obj.components) * 4)
        return 0

    def snapshot(self):
        live = {k: self.created[k] - self.released[k] for k in self.KINDS}
        return {"live": live, "created": sum(self.created.values()), "released": sum(self.released.values()),
                "mb": self.bytes / 2**20}


GL = GLTrack()
MON = PerfMon()


def install(log_dir):
    """perf.log рядом с основным журналом, учёт GL-ресурсов. Один раз за запуск."""
    if MON.installed:
        return MON
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(log_dir / "perf.log", maxBytes=4_000_000, backupCount=3,
                                                  encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        plog.addHandler(fh)
        plog.setLevel(logging.INFO)
        plog.propagate = False
        MON.installed = True
    except Exception as e:                                          # noqa: BLE001
        log.warning("perf.log не открыт: %s", e)
    GL.install()
    return MON
