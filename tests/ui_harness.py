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
    return _APP


def window():
    """Одно окно на весь прогон (создание дорогое)."""
    global _WIN
    if _WIN is None:
        a = app()
        from smena.audio.capture import AudioEngine
        from smena.audio.triggers import Triggers
        from smena.params import Params
        from smena.settings import Settings
        from smena.ui.main_window import MainWindow
        from smena.ui.theme import THEME
        s = Settings()
        s.save = lambda: None
        THEME.load(a, s["theme"])
        p = Params()
        Params.install_factory()
        eng = AudioEngine()
        eng.triggers = Triggers(eng, p)
        _WIN = MainWindow(a, s, eng, p)
        _WIN.move(-2400, 40)
        _WIN.show()
        for _ in range(30):
            a.processEvents()
    return _WIN


def pump(n=10):
    for _ in range(n):
        app().processEvents()
