"""Видоискатель: превью вывода (moderngl в QOpenGLWidget, общий GL-контекст) + рамка и HUD поверх.

Сцена рисуется Renderer'ом в FBO размера вывода, превью показывает этот FBO уменьшенным.
host (главное окно) даёт верхнее фото и яркость и после кадра делает выходной проход, запись, снимок калибровки.

0.9.5: кадр рисуется не здесь, а в своём контексте (render/host.py) по таймеру главного окна — `render_frame()`;
превью только показывает готовую текстуру сцены. Свернул окно — рендер, вывод и REC идут дальше.
"""
import logging

import moderngl
import numpy as np
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from smena.perfmon import MON
from smena.render import glx as GLX
from smena.render.gl import FS_BLIT, VS_BLIT
from smena.render.host import RenderHost
from smena.ui.theme import THEME

log = logging.getLogger("smena.gl")


class GLPreview(QOpenGLWidget):
    ready = Signal(str)      # GL_RENDERER

    def __init__(self, clock, loader, size, parent=None):
        super().__init__(parent)
        self.clock, self.loader = clock, loader
        self.render_size = tuple(size)
        self.ctx = None                     # контекст показа (свой у виджета)
        self.host = None                    # главное окно
        self.rh = RenderHost(size, self)    # 0.9.5: рендер — в своём контексте
        self.gl_renderer = self.rh.gl_renderer
        self.paints = 0
        self._tex = None
        self._key = None
        QTimer.singleShot(0, lambda: self.ready.emit(self.gl_renderer))

    # совместимость (тесты, офлайн-рендер): renderer и makeCurrent/doneCurrent — это контекст рендера
    @property
    def renderer(self):
        return self.rh.renderer

    @property
    def frames(self):
        """Кадров рендера (fps показа считается по ним)."""
        return self.rh.frames

    def makeCurrent(self):                  # noqa: N802
        self.rh.make_current()

    def doneCurrent(self):                  # noqa: N802
        self.rh.done()

    def set_render_size(self, size):
        self.render_size = tuple(size)
        self.rh.resize(size)

    def render_frame(self):
        """Кадр (из таймера главного окна): сцена → выход → REC; видимость окна не важна."""
        h = self.host

        def scene(r):
            r.render(self.clock, self.loader, h.overlay_args(r) if h else (0.0, 0.5))
        return self.rh.frame(scene, h.after_render if h else None)

    # ------------------------------------------------------------- показ
    def initializeGL(self):
        self._tex = self._key = None                       # повторный initializeGL — объекты прежнего контекста
        try:
            self.ctx = moderngl.create_context()
            self.prog = self.ctx.program(vertex_shader=VS_BLIT, fragment_shader=FS_BLIT)
            self._quad = self.ctx.buffer(np.array([0, 0, 1, 0, 0, 1, 1, 1], np.float32).tobytes())
            self.vao = self.ctx.vertex_array(self.prog, [(self._quad, "2f", "corner")])
            self.context().aboutToBeDestroyed.connect(self._ctx_gone)
            MON.event("превью: контекст показа создан")
        except Exception:                                   # noqa: BLE001
            log.exception("превью: контекст показа не создан")
            self.ctx = None

    def _ctx_gone(self):
        """Контекст виджета уничтожается (перенос окна, смена экрана) — освободить своё, забыть текстуру."""
        MON.event("превью: контекст показа уничтожается")
        if self.ctx:
            QOpenGLWidget.makeCurrent(self)
            for o in (self.vao, self._quad, self.prog):
                o.release()
            QOpenGLWidget.doneCurrent(self)
        self.ctx = self._tex = self._key = None

    def paintGL(self):
        if not self.ctx:
            return
        rh = self.rh
        r = rh.renderer
        k = self.devicePixelRatioF()
        fb = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        fb.use()
        self.ctx.viewport = (0, 0, round(self.width() * k), round(self.height() * k))
        self.ctx.clear(0, 0, 0, 1)
        if not r:
            return
        key = rh.key()
        if key != self._key:                               # текстура сцены пересоздана (размер, контекст)
            self._key = key
            self._tex = self.ctx.external_texture(r.color.glo, r.size, 4, 0, "f1")
        g = GLX.get()
        g.gpu_wait(rh.fence)                               # кадр рендера дописан
        self._tex.use(0)
        self.prog["gain"].value = self.host.brightness() if self.host else 1.0
        self.vao.render(moderngl.TRIANGLE_STRIP)
        rh.consumed("preview", g.fence())
        self.paints += 1
        MON.count("preview")


class Hud(QWidget):
    """Рамка видоискателя (всегда) и тонкий HUD (роли, фаза цикла, ks, доли) — отключается."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.show_hud = False
        self.info = {}
        self.message = ""         # крупная надпись по центру (например, «нет фото с кешем»)
        self.idle = False         # фото нет — со дна коробки смотрит глаз
        self._eye = None

    def message_rect(self, w, h):
        """Где надпись: под глазом (0.2 — не наезжает на него), без глаза — по центру."""
        eb = getattr(self, "_eye_bottom", None)
        top = eb + max(14.0, h * 0.03) if eb is not None else h / 2 - 12
        top = min(top, h - 60)
        return QRectF(24, top, w - 48, h - top - 20)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        # уголки рамки, как в видоискателе камеры
        p.setPen(QPen(THEME.c("engrave", 0.55), 1.5))
        m, L = 14, 26
        for x, y, dx, dy in ((m, m, 1, 1), (w - m, m, -1, 1), (m, h - m, 1, -1), (w - m, h - m, -1, -1)):
            p.drawLine(x, y, x + dx * L, y)
            p.drawLine(x, y, x, y + dy * L)
        self._eye_bottom = None
        if self.idle:
            self._paint_eye(p, w, h)
        if self.message:
            p.setFont(THEME.font("screen", 15))
            p.setPen(THEME.c("screen_warn"))
            p.drawText(self.message_rect(w, h), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.message)
        if not self.show_hud:
            p.end()
            return
        i = self.info
        p.setFont(THEME.font("screen", 12))
        fg = THEME.c("screen_fg")
        dim = THEME.c("screen_dim")
        bar_h = 22
        p.fillRect(QRectF(0, 0, w, bar_h + m), THEME.c("screen_bg", 0.55))
        p.fillRect(QRectF(0, h - bar_h - m, w, bar_h + m), THEME.c("screen_bg", 0.55))
        p.setPen(dim)
        p.drawText(QRectF(m + 8, m - 2, w / 3, 18), Qt.AlignLeft, f"past {i.get('past', '—')}")
        p.setPen(fg)
        p.drawText(QRectF(w / 3, m - 2, w / 3, 18), Qt.AlignCenter, f"MASTER {i.get('master', '—')}")
        p.setPen(dim)
        p.drawText(QRectF(2 * w / 3 - m - 8, m - 2, w / 3, 18), Qt.AlignRight, f"future {i.get('future', '—')}")
        p.setPen(fg)
        bars = "".join("▮" if k <= i.get("in_bar", 0) else "▯" for k in range(4))
        p.drawText(QRectF(m + 8, h - m - 18, w - 2 * m - 16, 18), Qt.AlignLeft,
                   f"{bars}  такт {i.get('bar', 0)}  {i.get('bpm', '—')} BPM")
        p.drawText(QRectF(m + 8, h - m - 18, w - 2 * m - 16, 18), Qt.AlignRight,
                   f"{i.get('cycle', '—')}  ks {i.get('ks', 1)}  {i.get('fps', 0)} fps")
        p.end()


def _eye_paint(self, p, w, h):
    """Полупрозрачный глаз в глубине: тёмная виньетка, глаз дышит (медленно светлеет и гаснет)."""
    import math
    import time
    from PySide6.QtGui import QPixmap, QRadialGradient, QColor
    if self._eye is None:
        f = THEME.textures.get("eye")
        self._eye = QPixmap(str(THEME.dir / f)) if f else QPixmap()
    if self._eye.isNull():
        return
    g = QRadialGradient(w / 2, h / 2, max(w, h) * 0.6)
    g.setColorAt(0, QColor(20, 28, 22, 255))
    g.setColorAt(1, QColor(0, 0, 0, 255))
    p.fillRect(self.rect(), g)
    pm = self._eye.scaledToWidth(int(min(w * 0.42, h * 0.6 * self._eye.width() / self._eye.height())),
                                 Qt.SmoothTransformation)
    breath = 0.5 + 0.5 * math.sin(time.perf_counter() * 2 * math.pi / 6.0)
    p.setOpacity(0.16 + 0.12 * breath)
    y = int((h - pm.height()) / 2 - h * 0.04)
    p.drawPixmap(int((w - pm.width()) / 2), y, pm)
    p.setOpacity(1.0)
    self._eye_bottom = y + pm.height()


Hud._paint_eye = _eye_paint


class SideTab(QWidget):
    """0.9.2: тонкий жёлтый язычок у левого края видоискателя — «ТИТРЫ ▸» (закрыто) / «ТИТРЫ ◂» (открыто)."""

    def __init__(self, text, on_click, parent=None):
        super().__init__(parent)
        self.text, self.on_click, self.open = text, on_click, False
        self.setFixedWidth(18)
        self.setCursor(Qt.PointingHandCursor)

    def set_open(self, on):
        self.open = on
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.on_click()

    def paintEvent(self, _):
        from PySide6.QtGui import QColor, QFont, QPainter
        from smena.ui.theme import THEME
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = min(self.height(), 130)
        y0 = (self.height() - h) / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(213, 226, 43, 210 if self.underMouse() else 170))
        p.drawRoundedRect(1, int(y0), self.width() - 2, int(h), 3, 3)
        f = THEME.font("engrave", 10, bold=True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 2)
        p.setFont(f)
        p.setPen(QColor("#0b0a05"))
        p.translate(self.width() / 2, y0 + h / 2)
        p.rotate(-90)
        from PySide6.QtCore import QRectF
        p.drawText(QRectF(-h / 2, -self.width() / 2, h, self.width()), Qt.AlignCenter,
                   self.text + (" ◂" if self.open else " ▸"))
        p.end()

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class Viewfinder(QWidget):
    """Рамка видоискателя с превью в пропорциях вывода; HUD поверх превью."""

    def __init__(self, clock, loader, size):
        super().__init__()
        self.setObjectName("Viewfinder")
        self.setAttribute(Qt.WA_StyledBackground)
        self.gl = GLPreview(clock, loader, size, self)
        self.hud = Hud(self)
        self.aspect = size[0] / size[1]
        self.side = None                 # панель слева от картинки (ТИТРЫ) — в чёрной полосе, под катом
        self.side_open = False           # 0.9.2: панель закрыта — виден только язычок «ТИТРЫ ▸»
        self.side_tab = None
        self.setMinimumSize(480, 280)

    def set_side(self, w, width=104, tab=None, open_=False):
        """Панель слева; tab — язычок у левого края (клик — открыть / закрыть)."""
        self.side, self.side_w, self.side_tab = w, width, tab
        w.setParent(self)
        if tab is not None:
            tab.setParent(self)
            tab.show()
        self.set_side_open(open_)

    def set_side_open(self, on):
        self.side_open = bool(on)
        if self.side is not None:
            self.side.setVisible(self.side_open)
        if self.side_tab is not None:
            self.side_tab.set_open(self.side_open)
        self.resizeEvent(None)

    def set_render_size(self, size):
        self.aspect = size[0] / size[1]
        self.gl.set_render_size(size)
        self.resizeEvent(None)

    def resizeEvent(self, e):
        tab_w = self.side_tab.width() if self.side_tab is not None else 0
        left = tab_w + (self.side_w if (self.side and self.side_open) else 0)
        if self.side_tab is not None:
            self.side_tab.setGeometry(4, 4, tab_w, self.height() - 8)
        if self.side and self.side_open:
            self.side.setGeometry(4 + tab_w, 4, self.side_w, self.height() - 8)
        w, h = self.width() - 12 - left, self.height() - 12
        if w / max(h, 1) > self.aspect:
            gw, gh = int(h * self.aspect), h
        else:
            gw, gh = w, int(w / self.aspect)
        x, y = left + (self.width() - left - gw) // 2, (self.height() - gh) // 2
        self.gl.setGeometry(x, y, gw, gh)
        self.hud.setGeometry(x, y, gw, gh)
        self.hud.raise_()
        btn = getattr(self, "top_btn", None)             # кнопка шторки — сверху по центру картинки
        if btn:
            btn.move(x + (gw - btn.width()) // 2, 3)
            btn.raise_()
        for ch in self.children():                       # шторка — поверх всего видоискателя
            if ch.__class__.__name__ == "Shutter" and ch.isVisible():
                ch.anim.stop()
                ch.setGeometry(self.rect())
                ch.raise_()
                if btn:
                    btn.raise_()
