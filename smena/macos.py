"""0.9.5: macOS без пакетов (ctypes). На других системах — ничего не делает.

keep_awake() — App Nap не притормаживает SMENA: NSProcessInfo beginActivityWithOptions:reason: с флагами
«действие пользователя» + «важна задержка» (без запрета сна дисплея). Без этого macOS, посчитав окна невидимыми
(Cmd+H, перекрыты, другой рабочий стол), прореживает таймеры — рендер и вывод на проектор проседают до единиц
кадров в секунду. В сборке то же страхует ключ NSAppSleepDisabled в Info.plist (packaging/smena.spec).

memory() — текущая и пиковая память процесса (task_info MACH_TASK_BASIC_INFO), МБ; ru_maxrss — только пик,
по нему утечку не видно."""
import ctypes
import ctypes.util
import logging
import sys

log = logging.getLogger("smena.mac")

IS_MAC = sys.platform == "darwin"
# NSActivityUserInitiated (0x00FFFFFF, без запрета сна системы — тот ниже) | NSActivityLatencyCritical
ACTIVITY = 0x00FFFFFF | 0xFF00000000
_token = None                       # держим ссылку: пока объект жив, активность действует


def _objc():
    lib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib")
    lib.objc_getClass.restype = ctypes.c_void_p
    lib.objc_getClass.argtypes = (ctypes.c_char_p,)
    lib.sel_registerName.restype = ctypes.c_void_p
    lib.sel_registerName.argtypes = (ctypes.c_char_p,)
    return lib


def _send(lib, restype, *argtypes):
    """objc_msgSend со своим прототипом (на arm64 вызов с переменным числом аргументов недопустим)."""
    return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(
        ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value)


def keep_awake(reason="SMENA: живой визуал"):
    """Начать активность (один раз за запуск). True — получилось; не macOS или ошибка — False."""
    global _token
    if not IS_MAC or _token is not None:
        return _token is not None
    try:
        lib = _objc()
        Foundation = ctypes.util.find_library("Foundation")
        if Foundation:
            ctypes.cdll.LoadLibrary(Foundation)                 # классы NSProcessInfo / NSString
        sel = lib.sel_registerName
        info = _send(lib, ctypes.c_void_p)(lib.objc_getClass(b"NSProcessInfo"), sel(b"processInfo"))
        text = _send(lib, ctypes.c_void_p, ctypes.c_char_p)(lib.objc_getClass(b"NSString"),
                                                            sel(b"stringWithUTF8String:"), reason.encode())
        tok = _send(lib, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p)(
            info, sel(b"beginActivityWithOptions:reason:"), ACTIVITY, text)
        if tok:
            _send(lib, ctypes.c_void_p)(tok, sel(b"retain"))      # не отдать в autorelease-пул
            _token = tok
            log.info("macOS: App Nap отключён на время работы")
            return True
    except Exception as e:                                        # noqa: BLE001 — не мешать запуску
        log.warning("macOS: App Nap не отключён — %s", e)
    return False


class _BasicInfo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("virtual_size", ctypes.c_uint64), ("resident_size", ctypes.c_uint64),
                ("resident_size_max", ctypes.c_uint64), ("user_time", ctypes.c_int32 * 2),
                ("system_time", ctypes.c_int32 * 2), ("policy", ctypes.c_int32), ("suspend_count", ctypes.c_int32)]


MACH_TASK_BASIC_INFO = 20


def memory():
    """{"ws": текущая резидентная, "peak": пиковая} в МБ; не macOS или ошибка — {}."""
    if not IS_MAC:
        return {}
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib")
        task = ctypes.c_uint32.in_dll(libc, "mach_task_self_").value
        info = _BasicInfo()
        count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
        libc.task_info.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
        if libc.task_info(task, MACH_TASK_BASIC_INFO, ctypes.byref(info), ctypes.byref(count)) != 0:
            return {}
        return {"ws": info.resident_size // 2 ** 20, "peak": info.resident_size_max // 2 ** 20}
    except Exception:                                             # noqa: BLE001
        return {}
