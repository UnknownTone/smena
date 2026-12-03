"""0.9.2: видеокарты и питание без пакетов (ctypes). Список адаптеров — DXGI (CreateDXGIFactory1 → EnumAdapters1 →
GetDesc1), какой рисует — сопоставление с GL_RENDERER, питание — GetSystemPowerStatus. Не Windows или DXGI не
ответил — пустой список, программа работает как раньше (без предупреждений).

Переключение на мощную карту — HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences, <exe> = GpuPreference=2;
(то же, что «Параметры → Дисплей → Графика → Высокая производительность»)."""
import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("smena.gpu")

VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x8086: "Intel"}
VENDOR_WORDS = {0x10DE: ("nvidia", "geforce", "quadro", "rtx", "gtx"), 0x1002: ("amd", "radeon", "ati "),
                0x8086: ("intel",)}
DISCRETE_MB = 1024                     # дискретная — видеопамять ≥ 1 ГБ
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"


@dataclass
class Adapter:
    name: str
    vendor_id: int
    vram_mb: int
    software: bool = False

    @property
    def vendor(self):
        return VENDORS.get(self.vendor_id, f"0x{self.vendor_id:04X}")

    def text(self):
        return f"{self.name} ({self.vendor}, {self.vram_mb} МБ)"


def adapters():
    """Аппаратные и программные адаптеры DXGI → [Adapter] (повторы по имени убраны). Ошибка — []."""
    if sys.platform != "win32":
        return []
    try:
        return _dxgi()
    except Exception as e:                     # noqa: BLE001 — диагностика не должна ронять программу
        log.info("DXGI: %s", e)
        return []


def _dxgi():
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                    ("d4", ctypes.c_ubyte * 8)]

    class DESC1(ctypes.Structure):
        _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
                    ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                    ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t), ("LuidLow", wintypes.DWORD), ("LuidHigh", wintypes.LONG),
                    ("Flags", ctypes.c_uint)]

    iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    dxgi = ctypes.WinDLL("dxgi")
    factory = ctypes.c_void_p()
    hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory))
    if hr != 0 or not factory:
        raise OSError(f"CreateDXGIFactory1 0x{hr & 0xFFFFFFFF:08X}")

    def method(obj, index, *argtypes):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])

    out, seen = [], set()
    try:
        for i in range(16):
            ad = ctypes.c_void_p()
            # IDXGIFactory1::EnumAdapters1 — 12-й в таблице (IUnknown 3 + IDXGIObject 4 + IDXGIFactory 5)
            hr = method(factory, 12, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(factory, i, ctypes.byref(ad))
            if hr != 0 or not ad:
                break                          # DXGI_ERROR_NOT_FOUND — адаптеры кончились
            try:
                d = DESC1()
                # IDXGIAdapter1::GetDesc1 — 10-й (IUnknown 3 + IDXGIObject 4 + IDXGIAdapter 3)
                if method(ad, 10, ctypes.POINTER(DESC1))(ad, ctypes.byref(d)) == 0:
                    a = Adapter(d.Description.strip(), int(d.VendorId), int(d.DedicatedVideoMemory // 2 ** 20),
                                bool(d.Flags & 2) or "basic render" in d.Description.lower())
                    if a.name not in seen:
                        seen.add(a.name)
                        out.append(a)
            finally:
                method(ad, 2)(ad)              # Release
    finally:
        method(factory, 2)(factory)
    return out


def hardware(ads):
    return [a for a in ads if not a.software]


def discrete(ads):
    """Самая мощная карта, если аппаратных две и больше и у неё ≥ 1 ГБ своей памяти; иначе None."""
    hw = hardware(ads)
    if len(hw) < 2:
        return None
    best = max(hw, key=lambda a: a.vram_mb)
    return best if best.vram_mb >= DISCRETE_MB else None


def drawing(ads, gl_renderer, gl_vendor=""):
    """Какой адаптер рисует (по GL_RENDERER / GL_VENDOR) или None."""
    text = f"{gl_renderer} {gl_vendor}".lower()
    hw = hardware(ads)
    words = set(w for w in text.replace("/", " ").replace("(", " ").replace(")", " ").split() if len(w) > 2)
    best, score = None, 0
    for a in hw:
        s = len(words & set(a.name.lower().split()))
        if any(w in text for w in VENDOR_WORDS.get(a.vendor_id, ())):
            s += 2
        if s > score:
            best, score = a, s
    return best


@dataclass
class State:
    """Итог диагностики: name — имя рисующей (или GL_RENDERER), weak — рисует встроенная при наличии мощной."""
    adapters: list
    draw: Adapter = None
    strong: Adapter = None
    gl: str = ""

    @property
    def weak(self):
        return bool(self.strong and self.draw and self.draw is not self.strong)

    @property
    def name(self):
        return self.draw.name if self.draw else self.gl

    def lines(self):
        out = [f"видеокарты: {'; '.join(a.text() for a in self.adapters) or 'DXGI не ответил'}",
               f"рисует: {self.name or '—'}" + (f" (есть мощнее: {self.strong.name})" if self.weak else "")]
        return out


def diagnose(gl_renderer, gl_vendor="", ads=None):
    ads = adapters() if ads is None else ads
    return State(ads, drawing(ads, gl_renderer, gl_vendor), discrete(ads), gl_renderer)


def on_battery():
    """True — ноутбук от батареи; False — от сети или батареи нет; None — не узнать."""
    if sys.platform != "win32":
        return None

    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
    s = SPS()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
    except Exception:                          # noqa: BLE001
        return None
    if s.BatteryFlag == 128 or s.BatteryFlag == 255:      # батареи нет / неизвестно
        return False if s.BatteryFlag == 128 else None
    return s.ACLineStatus == 0


def exe_paths():
    """Какие exe прописать в UserGpuPreferences: сборка — SMENA.exe; из исходников — python(w).exe venv и базовый."""
    if getattr(sys, "frozen", False):
        return [Path(sys.executable)]
    dirs = {Path(sys.executable).parent}
    base = getattr(sys, "_base_executable", None)
    if base:
        dirs.add(Path(base).parent)
    out = []
    for d in dirs:
        for n in ("python.exe", "pythonw.exe"):
            if (d / n).is_file():
                out.append(d / n)
    return out


def prefer_strong(paths=None):
    """Прописать «высокая производительность» для exe → список путей. Ошибка реестра — исключение."""
    import winreg
    paths = exe_paths() if paths is None else paths
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, GPU_PREF_KEY) as k:
        for p in paths:
            winreg.SetValueEx(k, os.fspath(p), 0, winreg.REG_SZ, "GpuPreference=2;")
    return paths
