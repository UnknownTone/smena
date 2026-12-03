"""Окно вывода (HDMI): текстура выхода рендера на выбранный монитор — полный экран без рамки или окно.

Контекст GL общий с превью (AA_ShareOpenGLContexts): текстура выхода берётся по её номеру (external_texture),
своя только программа показа. F — полный экран / окно, Esc — в окно.

0.9.5: кадр рисует контекст рендера (render/host.py) по таймеру — окно вывода не зависит от главного окна;
перед показом видеокарта ждёт метку готового кадра (fence), после показа — своя метка, чтобы рендер не переписал
текстуру во время показа. Окно меньше кадра — рендер строит мип-уровни выхода (иначе — мерцание при уменьшении).
Пересоздание контекста окна (смена рамки / экрана) — свои объекты освобождаются, текстура берётся заново.
"""
import logging

import moderngl
import numpy as np
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from smena.perfmon import MON
from smena.render import glx as GLX
from smena.render.gl import FS_BLIT, VS_BLIT

log = logging.getLogger("smena.output")


class OutputWindow(QOpenGLWidget):
    closed = Signal()

    def __init__(self, preview):
        super().__init__(None, Qt.Window)
        self.preview = preview                 # GLPreview: его RenderHost держит текстуру выхода
        self.setWindowTitle("SMENA — вывод")
        self.setCursor(Qt.BlankCursor)
        self.ctx = None
        self._tex = None
        self._tex_key = None

    def place(self, monitor, fullscreen):
        screens = QGuiApplication.screens()
        sc = screens[min(max(monitor - 1, 0), len(screens) - 1)]
        self.setScreen(sc)
        g = sc.geometry()
        if fullscreen:
            self.setWindowFlag(Qt.FramelessWindowHint, True)
            self.setGeometry(g)
            self.showFullScreen()
        else:
            self.setWindowFlag(Qt.FramelessWindowHint, False)
            self.showNormal()
            self.setGeometry(g.x() + 60, g.y() + 60, g.width() // 2, g.height() // 2)
        self.show()
        MON.event("окно вывода: монитор %d (%s), %s, %dx%d", monitor, sc.name(),
                  "полный экран" if fullscreen else "окно", g.width(), g.height())

    def initializeGL(self):
        self._tex = self._tex_key = None                   # повторный initializeGL — объекты прежнего контекста
        self.ctx = moderngl.create_context()
        self.prog = self.ctx.program(vertex_shader=VS_BLIT, fragment_shader=FS_BLIT)
        self._quad = self.ctx.buffer(np.array([0, 0, 1, 0, 0, 1, 1, 1], np.float32).tobytes())
        self.vao = self.ctx.vertex_array(self.prog, [(self._quad, "2f", "corner")])
        self.context().aboutToBeDestroyed.connect(self._ctx_gone)
        MON.event("окно вывода: контекст показа создан")

    def _ctx_gone(self):
        MON.event("окно вывода: контекст показа уничтожается")
        if self.ctx:
            self.makeCurrent()
            for o in (self.vao, self._quad, self.prog):
                o.release()
            self.doneCurrent()
        self.ctx = self._tex = self._tex_key = None

    def paintGL(self):
        rh = self.preview.rh
        r = rh.renderer
        if not self.ctx or not r:
            return
        key = rh.key()
        if key != self._tex_key:              # текстура выхода пересоздана (смена разрешения, контекст)
            self._tex_key = key
            self._tex = self.ctx.external_texture(r.out_color.glo, r.size, 4, 0, "f1")
        fb = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        fb.use()
        k = self.devicePixelRatioF()
        vw, vh = round(self.width() * k), round(self.height() * k)
        r.out_mips = vw < r.size[0] * 0.95 or vh < r.size[1] * 0.95
        self.ctx.viewport = (0, 0, vw, vh)
        self.ctx.clear(0, 0, 0, 1)
        g = GLX.get()
        g.gpu_wait(rh.fence)
        self._tex.use(0)
        self.prog["gain"].value = 1.0
        self.vao.render(moderngl.TRIANGLE_STRIP)
        rh.consumed("output", g.fence())
        MON.count("output")

    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange:
            s = self.windowState()
            MON.event("окно вывода: %s", "свёрнуто" if s & Qt.WindowMinimized else
                      "полный экран" if s & Qt.WindowFullScreen else "развёрнуто" if s & Qt.WindowMaximized
                      else "обычное")
        super().changeEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
        elif e.key() in (Qt.Key_F, 0x0410):     # F / А
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        r = self.preview.renderer
        if r:
            r.out_mips = False                  # мип-уровни выхода больше никому не нужны
        MON.event("окно вывода закрыто")
        self.closed.emit()
        super().closeEvent(e)
