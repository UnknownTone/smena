"""ВХОД FX в верхней полосе (0.3.0, п. 2): горизонтальный фейдер, экран с формой кривой (клик — следующая форма,
правый клик — предыдущая), режим КАДР / СТАРТ и гнездо LFO. Значения — `fxin`, `fxin.curve`, `fxin.mode` в Params
(входят в пресет); сам ввод считает мастер-клок (scene/fxin.py)."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from smena.scene.fxin import CURVE_TIPS, CURVES, MODE_TIPS, MODES, curve
from smena.triggers_table import GLOBAL_BY_KEY
from smena.ui.theme import THEME
from smena.ui.widgets import Jack, ValueControl, fmt_num


class HFader(ValueControl):
    """Маленький горизонтальный фейдер: подпись и значение сверху, жёлтая дорожка снизу."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.setCursor(Qt.SizeHorCursor)
        self.setFixedSize(84, 40)

    def travel(self):
        return max(self.width() - 20.0, 20.0)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (e.position().x(), self.value)
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag:
            x0, v0 = self._drag
            k = 0.2 if e.modifiers() & Qt.ShiftModifier else 1.0
            self.set_value(v0 + (e.position().x() - x0) / self.travel() * (self.hi - self.lo) * k)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        p.setFont(THEME.font("engrave", 9, bold=True))
        p.setPen(QColor(220, 218, 205))
        p.drawText(QRectF(0, 0, w, 14), Qt.AlignLeft | Qt.AlignVCenter, self.label)
        p.setPen(THEME.c("hazard"))
        p.drawText(QRectF(0, 0, w, 14), Qt.AlignRight | Qt.AlignVCenter, f"{fmt_num(self.value, self.step)} {self.unit}")
        x0, x1, y = 10.0, w - 10.0, 28.0
        yel, yel_d = THEME.c("hazard"), THEME.c("hazard_dark")
        p.setPen(QPen(yel, 1.0))                                     # риски
        for i in range(11):
            x = x0 + (x1 - x0) * i / 10
            L = 4 if i % 5 == 0 else 2
            p.drawLine(QPointF(x, y - 7 - L), QPointF(x, y - 7))
        p.setPen(QPen(QColor("#3b2c18"), 1.2))                       # прорезь
        p.setBrush(QColor("#030303"))
        p.drawRoundedRect(QRectF(x0 - 3, y - 3.5, x1 - x0 + 6, 7), 3.5, 3.5)
        cx = x0 + self.norm() * (x1 - x0)
        g = QLinearGradient(QPointF(0, y - 2), QPointF(0, y + 2))
        g.setColorAt(0, yel_d)
        g.setColorAt(0.5, yel)
        g.setColorAt(1, yel_d)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(QRectF(x0 - 1, y - 2, cx - x0 + 1, 4), 2, 2)
        if self.auto_value is not None:                              # «призрак» LFO
            xa = x0 + self.norm(self.auto_value) * (x1 - x0)
            p.setBrush(QColor("#ff8a2a"))
            p.drawRect(QRectF(xa - 1.2, y - 8, 2.4, 16))
        cap = QRectF(cx - 6, y - 7, 12, 14)                           # колпачок
        g = QLinearGradient(cap.topLeft(), cap.bottomLeft())
        g.setColorAt(0, QColor("#f3d540"))
        g.setColorAt(0.55, QColor("#d9b61c"))
        g.setColorAt(1, QColor("#a07f0e"))
        p.setBrush(g)
        p.setPen(QPen(QColor("#4b2b10"), 1.2))
        p.drawRoundedRect(cap, 3, 3)
        p.setPen(QPen(QColor(60, 40, 10, 200), 1.0))
        for k in (-2.5, 0, 2.5):
            p.drawLine(QPointF(cx + k, cap.top() + 3), QPointF(cx + k, cap.bottom() - 3))
        p.end()


class CurveScreen(QWidget):
    """Экран-люминофор с формой кросс-фейдера; точка — где сейчас ввод (u, уровень)."""

    def __init__(self, params, parent=None):
        super().__init__(parent)
        self.p = params
        self.u, self.k = 1.0, 1.0
        self.setFixedSize(48, 26)
        self.setCursor(Qt.PointingHandCursor)
        self._tip()

    def _tip(self):
        i = int(self.p["fxin.curve"]) % len(CURVES)
        self.setToolTip(f"ФОРМА ВВОДА — {CURVES[i]}: {CURVE_TIPS[i]}\nклик — следующая форма, правый клик — "
                        f"предыдущая ({len(CURVES)} форм, как у кросс-фейдеров Reaper)")

    def set_pos(self, u, k):
        if abs(u - self.u) + abs(k - self.k) > 0.004:
            self.u, self.k = u, k
            self.update()

    def mousePressEvent(self, e):
        d = -1 if e.button() == Qt.RightButton else 1
        self.p.set("fxin.curve", (int(self.p["fxin.curve"]) + d) % len(CURVES))

    def refresh(self):
        self._tip()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor("#3b2c18"), 1))
        p.setBrush(THEME.c("screen_bg"))
        p.drawRoundedRect(r, 3, 3)
        i = int(self.p["fxin.curve"])
        x0, x1, y0, y1 = r.left() + 4, r.right() - 4, r.bottom() - 5, r.top() + 6     # y1 — уровень 1
        path = QPainterPath()
        for j in range(41):
            u = j / 40
            pt = QPointF(x0 + (x1 - x0) * u, y0 + (y1 - y0) * curve(i, u))
            path.moveTo(pt) if j == 0 else path.lineTo(pt)
        p.setPen(QPen(THEME.c("screen_dim"), 1, Qt.DotLine))
        p.drawLine(QPointF(x0, y1), QPointF(x1, y1))
        p.setPen(QPen(THEME.c("screen_fg"), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.setFont(THEME.font("screen", 7))
        p.setPen(THEME.c("screen_dim"))
        p.drawText(QRectF(r.left() + 3, r.top(), r.width() - 6, 9), Qt.AlignLeft | Qt.AlignVCenter, CURVES[i % len(CURVES)])
        if self.u < 1.0:                                              # ввод идёт — точка на кривой
            p.setPen(Qt.NoPen)
            p.setBrush(THEME.c("screen_warn"))
            p.drawEllipse(QPointF(x0 + (x1 - x0) * self.u, y0 + (y1 - y0) * curve(i, self.u)), 2.2, 2.2)
        p.end()


class FxInControl(QFrame):
    """ВХОД FX: фейдер · экран кривой над переключателем КАДР / СТАРТ · гнездо LFO."""

    def __init__(self, params, patch=None):
        super().__init__()
        self.p = params
        g = GLOBAL_BY_KEY["fxin"]
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        self.fader = HFader(g.lo, g.hi, g.default, g.step, label=g.label, unit=g.unit, hint=g.hint)
        self.fader.valueChanged.connect(lambda x: params.set("fxin", x))
        h.addWidget(self.fader)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.screen = CurveScreen(params)
        col.addWidget(self.screen)
        self.mode = QPushButton()
        self.mode.setCheckable(True)
        self.mode.setFocusPolicy(Qt.NoFocus)
        self.mode.setFixedSize(48, 16)
        self.mode.setStyleSheet("padding: 0px; font-size: 9px;")
        self.mode.toggled.connect(lambda on: params.set("fxin.mode", 1 if on else 0))
        col.addWidget(self.mode)
        h.addLayout(col)
        self.jack = Jack(patch, "fxin") if patch else None
        if self.jack:
            patch.register(self.jack)
            h.addWidget(self.jack, 0, Qt.AlignVCenter)
        params.changed.connect(self._param)
        for k in ("fxin", "fxin.curve", "fxin.mode"):
            self._param(k)

    def _param(self, k):
        if k == "fxin":
            self.fader.set_value(self.p["fxin"], emit=False)
        elif k == "fxin.curve":
            self.screen.refresh()
        elif k == "fxin.mode":
            m = int(self.p["fxin.mode"]) % len(MODES)
            self.mode.blockSignals(True)
            self.mode.setChecked(m == 1)
            self.mode.blockSignals(False)
            self.mode.setText(MODES[m])
            self.mode.setToolTip(f"РЕЖИМ ВВОДА — {MODES[m]}: {MODE_TIPS[m]}\nнажать — {MODES[1 - m]}")

    def tick(self, clock, mod):
        """30 Гц: точка на экране кривой и «призрак» LFO на фейдере."""
        self.screen.set_pos(clock.fx_in_u, clock.fx_in)
        ghost = mod.v("fxin") if "fxin" in mod.offsets else None
        if ghost != self.fader.auto_value:
            self.fader.auto_value = ghost
            self.fader.update()
