"""Окно SMENA для тестов: настоящий MainWindow за краем экрана, без захвата звука, своя папка данных."""
import tests  # noqa: F401
from PySide6.QtCore import Qt
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

_APP = None
_WIN = None


def app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance()
    if _APP is None:
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        QSurfaceFormat.setDefaultFormat(fmt)
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        _APP = QApplication(["smena-tests"])
        from smena import perfmon
        perfmon.GL.install()                     # 0.9.5: учёт GL-ресурсов и в тестах (без perf.log)
    return _APP


def window():
    """Одно окно на весь прогон (создание дорогое)."""
    global _WIN
    if _WIN is None:
        _WIN = make_window()
    return _WIN


def make_window():
    """Новое окно SMENA за краем экрана (0.9.3: тесты закрытия — своё окно, общее не трогать)."""
    if True:
        a = app()
        from smena.audio.capture import AudioEngine
        from smena.audio.triggers import Triggers
        from smena.params import Params
        from smena.settings import Settings
        from smena.ui.main_window import MainWindow
        from smena.ui.theme import THEME
        s = Settings()
        s.save = lambda: None
        s.v.setdefault("quality", "full")   # 0.9.2: без замера видеокарты при первом запуске
        THEME.load(a, s["theme"])
        p = Params()
        Params.install_factory()
        p.set("fxin.mode", 0)     # 0.9.2: тесты кадра — без «чистого старта» (его тесты ставят СТАРТ сами)
        eng = AudioEngine()
        eng.triggers = Triggers(eng, p)
        win = MainWindow(a, s, eng, p)
        win.move(-2400, 40)
        win.show()
        for _ in range(30):
            a.processEvents()
    return win


def pump(n=10):
    for _ in range(n):
        app().processEvents()
