"""0.9.3: сообщения Qt (предупреждения «QProcess: Destroyed…», «setGeometry», «setPointSize») — в журнал с отметкой
«qt:», а не только в консоль. SMENA_QT_TRACE=1 — к предупреждению setPointSize ещё и стек Python (найти место).
Подписчики (`listen`) — тесты: собирают сообщения за тест."""
import logging
import os
import traceback

from PySide6.QtCore import QtMsgType, qInstallMessageHandler

log = logging.getLogger("smena.qt")
_listeners = []
_installed = False
LEVEL = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
         QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
         QtMsgType.QtFatalMsg: logging.CRITICAL}


def _handler(kind, ctx, msg):
    log.log(LEVEL.get(kind, logging.WARNING), "qt: %s", msg)
    if "setPointSize" in msg and os.environ.get("SMENA_QT_TRACE"):
        log.warning("qt: стек setPointSize:\n%s", "".join(traceback.format_stack(limit=25)))
    for fn in list(_listeners):
        fn(msg)


def install():
    global _installed
    if not _installed:
        qInstallMessageHandler(_handler)
        _installed = True


def listen(fn):
    install()
    _listeners.append(fn)


def unlisten(fn):
    if fn in _listeners:
        _listeners.remove(fn)
