"""Вкладка ЭФФЕКТЫ (0.2 / 0.2.1): девять эффектов — ДИФФУЗИЯ, ДАТАМОШ, СЛИТ-СКАН, ХРОНОФОТО, СОРТИРОВКА, 1-БИТ,
МОЗАИКА, ФИДБЕК, РАЗВОД КАНАЛОВ.

У каждого — тоггл ВКЛ/ВЫКЛ, фейдер VALUE с гнездом и живая схема: как эффект меняет кадр (вместо отсылок к
авторам). Под блоком — «ВСЁ ВЫКЛ», ниже — тот же блок LFO, что на вкладке ФЕЙДЕРЫ (провода тянутся прямо отсюда:
от выхода LFO к гнезду под силой эффекта), и глаз со дна. Значения — в пресете (SAVE).
"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from smena.triggers_table import EFFECTS, N_LFO
from smena.ui.instruments import EyeFill, Scope
from smena.ui.tabs.faders import LfoPanel, ScreenFader, lbl
from smena.ui.widgets import css

FG = QColor("#3dff7a")
DIM = QColor(61, 255, 122, 70)
YEL = QColor("#e2c21e")


class EffectDiagram(QWidget):
    """Живая схема эффекта: маленький экран, на котором видно, что эффект делает с кадром."""

    def __init__(self, eid, params):
        super().__init__()
        self.eid, self.p = eid, params
        self.setFixedHeight(46)
        self.setMinimumWidth(80)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(DIM, 1))
        p.setBrush(QColor("#03140a"))
        p.drawRoundedRect(r, 4, 4)
        on = bool(self.p[f"fx.{self.eid}.on"])
        amt = self.p[f"fx.{self.eid}.amt"] / 100.0
        t = time.perf_counter() * (1.0 if on else 0.35)
        p.setOpacity(1.0 if on else 0.55)
        getattr(self, f"_{self.eid}", lambda *_: None)(p, r.adjusted(5, 5, -5, -5), t, amt)
        p.end()

    # --- схемы (кадр — прямоугольник, «элемент» — квадрат)
    def _diff(self, p, r, t, a):
        for k in range(3):                                  # элементы проявляются и гаснут на месте, по очереди
            ph = (t * 0.35 + k / 3) % 1.0
            al = math.sin(ph * math.pi) ** 2
            x = r.left() + k * r.width() / 3 + 4
            c = QColor(FG)
            c.setAlphaF(al)
            p.setPen(QPen(DIM, 1, Qt.DashLine))
            p.setBrush(c)
            p.drawRect(QRectF(x, r.top() + 4, r.width() / 3 - 10, r.height() - 8))

    def _mosh(self, p, r, t, a):
        w = r.width() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(YEL)
        p.drawRect(QRectF(r.left(), r.top(), w - 6, r.height()))
        for k in range(6):                                  # пиксели старого кадра текут в новый
            ph = (t * 0.6 + k / 6) % 1.0
            y = r.top() + (k + 0.5) * r.height() / 6
            x = r.left() + w - 6 + ph * w * (0.6 + 0.4 * math.sin(k))
            c = QColor(YEL)
            c.setAlphaF(1 - ph)
            p.setBrush(c)
            p.drawRect(QRectF(x, y - 2, 8, 4))
        p.setPen(QPen(FG, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(r.left() + w, r.top(), w, r.height()))

    def _slit(self, p, r, t, a):
        n = 7
        for k in range(n):                                  # строки — из разных моментов: полоса изгибается
            y = r.top() + k * r.height() / n
            x = r.left() + (0.5 + 0.4 * math.sin(t * 1.5 - k * 0.5 * (0.3 + a))) * (r.width() - 14)
            p.setPen(Qt.NoPen)
            p.setBrush(FG)
            p.drawRect(QRectF(x, y, 14, r.height() / n - 1))

    def _chrono(self, p, r, t, a):
        cx = r.left() + ((t * 0.25) % 1.0) * r.width()
        for k in range(5, -1, -1):                          # копии позади движения
            c = QColor(FG)
            c.setAlphaF(1.0 if k == 0 else 0.6 / (k + 0.5))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QPointF(cx - k * 12, r.center().y()), 8, 8)

    def _sort(self, p, r, t, a):
        cols = 12
        for k in range(cols):                               # светлое стекает вниз полосами разной длины
            x = r.left() + k * r.width() / cols
            L = (0.3 + 0.7 * abs(math.sin(k * 1.7 + t * 0.8))) * r.height()
            c = QColor(YEL if k % 3 == 0 else FG)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRect(QRectF(x + 1, r.top(), r.width() / cols - 3, L))

    def _bit(self, p, r, t, a):
        inv = int(t * 0.8) % 2 == 1                         # медленно — схема, а не вспышки
        s = 4
        p.setPen(Qt.NoPen)
        for i in range(int(r.width() // s)):
            for j in range(int(r.height() // s)):
                v = (i / (r.width() / s)) > ((i * 3 + j * 5) % 7) / 7.0
                if v != inv:
                    p.setBrush(FG)
                    p.drawRect(QRectF(r.left() + i * s, r.top() + j * s, s - 1, s - 1))

    def _mosaic(self, p, r, t, a):
        from smena.render.effects import mosaic_params
        n, mi, ka, sec = mosaic_params((t * 0.12) % 1.0)   # как при движении силы 0 → 100 %
        k = max(1, int(round(n)))
        w, h = r.width() / k, r.height() / k
        for i in range(k):
            for j in range(k):
                cell = QRectF(r.left() + i * w, r.top() + j * h, w - 1, h - 1)
                p.setPen(QPen(FG, 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(cell)
                fx = i % 2 == 1 and mi > 0.5
                tri = [QPointF(cell.left() + cell.width() * (0.8 if fx else 0.2), cell.bottom() - 2),
                       QPointF(cell.left() + cell.width() * (0.2 if fx else 0.8), cell.bottom() - 2),
                       QPointF(cell.left() + cell.width() * (0.8 if fx else 0.2), cell.top() + 2)]
                p.setBrush(YEL)
                p.setPen(Qt.NoPen)
                p.drawPolygon(tri)
        if ka > 0:                                          # калейдоскоп: лучи секторов
            c = r.center()
            col = QColor(FG)
            col.setAlphaF(ka)
            p.setPen(QPen(col, 1.2))
            for s_ in range(int(sec)):
                ang = 2 * math.pi * s_ / sec
                p.drawLine(c, QPointF(c.x() + math.cos(ang) * r.width(), c.y() + math.sin(ang) * r.width()))

    def _feedback(self, p, r, t, a):
        c = r.center()
        for k in range(6):                                  # коридор: кадр в кадре, с поворотом
            s = (1.0 - ((k + (t * 0.5) % 1.0) / 6))
            ang = (k + t * 0.5) * 6
            p.save()
            p.translate(c)
            p.rotate(ang)
            col = QColor(FG)
            col.setAlphaF(max(0.15, s))
            p.setPen(QPen(col, 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(-r.width() / 2 * s, -r.height() / 2 * s, r.width() * s, r.height() * s))
            p.restore()

    def _zoom(self, p, r, t, a):
        u = (t * 0.3) % 1.0                                 # окно растёт, пока не займёт кадр
        z = 0.18 + 0.82 * u * u
        w, h = r.width() * z, r.height() * z
        win = QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)
        p.setPen(QPen(DIM, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        p.setPen(QPen(FG, 1.5))
        p.setBrush(QColor(226, 194, 30, int(60 + 120 * u)))
        p.drawRect(win)

    def _echo(self, p, r, t, a):
        x0 = r.left() + ((t * 0.3) % 1.0) * (r.width() - 14)
        for k in range(6, -1, -1):                          # копии прошлых положений (и поворотов)
            c = QColor(FG)
            c.setAlphaF(1.0 if k == 0 else 0.55 * (1 - k / 7))
            p.save()
            p.translate(x0 - k * 9 + 7, r.center().y() + 4 * math.sin(t * 2 - k * 0.6))
            p.rotate(-k * 8)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRect(QRectF(-7, -7, 14, 14))
            p.restore()

    def _proj(self, p, r, t, a):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRect(QRectF(r.left(), r.top() + r.height() * 0.3, r.width() * 0.5, r.height() * 0.7))   # «здание»
        for k in range(4):                                  # окна-огни уплывают плоскостями в глубину
            ph = (t * 0.25 + k / 4) % 1.0
            s = 1.0 - 0.6 * ph
            x = r.left() + 10 + k * 8 + ph * r.width() * 0.55
            y = r.top() + r.height() * (0.45 + 0.1 * math.sin(k)) - ph * r.height() * 0.3
            c = QColor(YEL)
            c.setAlphaF(1 - ph * 0.8)
            p.setBrush(c)
            p.save()
            p.translate(x, y)
            p.scale(s * abs(math.cos(t + k)) + 0.2, s)
            p.drawRect(QRectF(-5, -4, 10, 8))
            p.restore()

    def _rgb(self, p, r, t, a):
        d = 3 + 6 * abs(math.sin(t * 1.3))
        for col, dx in ((QColor(255, 60, 60, 200), -d), (QColor(61, 255, 122, 200), 0), (QColor(80, 120, 255, 200), d)):
            p.setPen(QPen(col, 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(r.center().x() + dx, r.center().y()), r.height() * 0.38, r.height() * 0.38)


class EffectCard(QFrame):
    def __init__(self, eff, params, patch):
        super().__init__()
        self.eff, self.p = eff, params
        self.setProperty("role", "group")
        self.key_on = f"fx.{eff.id}.on"
        h = QHBoxLayout(self)
        h.setContentsMargins(4, 3, 4, 3)
        h.setSpacing(6)
        self.fader = ScreenFader(f"fx.{eff.id}.amt", params, patch, title=False)
        h.addWidget(self.fader)
        col = QVBoxLayout()
        col.setSpacing(2)
        title = lbl(eff.name, "")
        css(title, "font-size: 13px; font-weight: bold;")
        title.setToolTip(f"{eff.name}: {eff.hint}")
        col.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(3)
        self.btn = QPushButton("ВЫКЛ")
        self.btn.setCheckable(True)
        self.btn.setProperty("role", "warn")
        css(self.btn, "padding: 2px 4px; font-size: 11px;")
        self.btn.setToolTip(f"{eff.name}: включить или выключить. {eff.hint}")
        self.btn.toggled.connect(lambda x: params.set(self.key_on, x))
        row.addWidget(self.btn)
        # LFO: щелчок — следующий генератор (провод можно тянуть и мышью от блока LFO ниже)
        self.lfo = QPushButton("LFO —")
        css(self.lfo, "padding: 2px 4px; font-size: 11px;")
        self.lfo.setToolTip("Какой LFO качает фейдер эффекта. Клик перебирает: нет, 1, 2, 3, 4. Это тот же провод, "
                            "что тянется от «ВЫХ» внизу. Правый клик по гнезду снимает.")
        self.lfo.clicked.connect(self._next_lfo)
        row.addWidget(self.lfo)
        col.addLayout(row)
        self.diagram = EffectDiagram(eff.id, params)
        self.diagram.setToolTip(f"Как работает: {eff.hint}")
        col.addWidget(self.diagram)
        music = QLabel(f"♪ {eff.music}")
        music.setProperty("role", "dim")
        music.setWordWrap(True)
        css(music, "font-size: 10px;")
        music.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        music.setToolTip(eff.hint)
        col.addWidget(music)
        col.addStretch()
        h.addLayout(col, 1)
        params.changed.connect(lambda k: k in (self.key_on, "lfo.wires") and self.refresh())
        self.refresh()

    def _wired(self):
        key = self.fader.key
        return [int(i) for i, k in self.p["lfo.wires"] if k == key]

    def _next_lfo(self):
        key = self.fader.key
        cur = self._wired()
        n = 0 if cur and cur[0] == N_LFO else (cur[0] + 1 if cur else 1)
        wires = [list(w) for w in self.p["lfo.wires"] if w[1] != key]
        if n:
            wires.append([n, key])
        self.p.set("lfo.wires", wires)

    def refresh(self):
        on = bool(self.p[self.key_on])
        self.btn.blockSignals(True)
        self.btn.setChecked(on)
        self.btn.setText("ВКЛ" if on else "ВЫКЛ")
        css(self.btn, "padding: 2px 4px; font-size: 11px;" + (" background: #c8281e; color: #fff2e8; "
                                                              "border-color: #ff5a3c;" if on else ""))
        self.btn.blockSignals(False)
        w = self._wired()
        self.lfo.setText("LFO " + ("+".join(map(str, w)) if w else "—"))
        self.diagram.update()


class EffectsTab(QScrollArea):
    def __init__(self, win):
        super().__init__()
        self.win, self.p = win, win.params
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        self.setWidget(inner)
        v = QVBoxLayout(inner)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(6)
        grid = QGridLayout()
        grid.setSpacing(4)
        self.cards = {}
        for i, e in enumerate(EFFECTS):
            c = EffectCard(e, self.p, win.patch)
            win.patch.register(c.fader.jack)
            win.patch.local.add(c.fader.key)
            self.cards[e.id] = c
            grid.addWidget(c, i // 3, i % 3)
        v.addLayout(grid)
        off_row = QHBoxLayout()                               # «ВСЁ ВЫКЛ» — под блоком эффектов
        off_row.addStretch()
        off = QPushButton("ВСЁ ВЫКЛ")
        off.setToolTip("Выключить все эффекты и вернуть их фейдеры на 50 %.")
        css(off, "padding: 2px 10px; font-size: 11px;")
        off.clicked.connect(self._reset)
        off_row.addWidget(off)
        v.addLayout(off_row)

        # тот же блок LFO, что на ФЕЙДЕРАХ: провод от «ВЫХ» к гнезду под силой эффекта — прямо здесь
        self.scope = Scope(win.mod)
        lfos = QHBoxLayout(self.scope)
        lfos.setContentsMargins(14, 22 + Scope.STRIP, 14, 12)
        lfos.setSpacing(4)
        self.lfos = []
        for i in range(1, N_LFO + 1):
            lp = LfoPanel(i, self.p, win.patch)
            lp.setProperty("role", "scope_lfo")
            win.patch.register(lp.out)
            for j in lp.inputs:
                win.patch.register(j)
                win.patch.local.add(j.key)
            self.lfos.append(lp)
            lfos.addWidget(lp)
        v.addWidget(self.scope)
        v.addWidget(EyeFill(), 1)                             # глаз со дна, как на ФЕЙДЕРАХ

    def _reset(self):
        self.p.reset_effects()
        self.win.engine.log_event("ЭФФЕКТЫ: всё выключено")

    def set_profile(self, pr):
        """0.9.2: тяжёлые эффекты, которые глушит профиль, — тусклые (пресеты их не включают, но и не теряют)."""
        self._profile = pr
        self._dim(None)

    def _dim(self, amt):
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        from smena.quality import HEAVY, off_by_profile
        pr = getattr(self, "_profile", None)
        if pr is None:
            return
        raw = {e: (1.0 if self.p[f"fx.{e}.on"] else 0.0) * self.p[f"fx.{e}.amt"] for e in HEAVY}
        off = set(HEAVY) if pr.heavy == "none" else off_by_profile(pr.heavy, raw)
        for e in HEAVY:
            c = self.cards.get(e)
            if c is None:
                continue
            dim = e in off
            if dim != getattr(c, "_dimmed", False):
                c._dimmed = dim
                if dim:
                    fx = QGraphicsOpacityEffect(c)
                    fx.setOpacity(0.4)
                    c.setGraphicsEffect(fx)
                else:
                    c.setGraphicsEffect(None)
            tip = (f"Выключено профилем {pr.name}. Вернётся, если выбрать другой профиль." if pr.heavy == "none" else
                   f"Профиль {pr.name}: из тяжёлых эффектов работает один — самый сильный.") if dim else ""
            c.setToolTip(tip)

    def tick(self, mod):
        """«Призраки» на фейдерах с проводами LFO, живые схемы и кривые LFO."""
        self._dim(None)
        for c in self.cards.values():
            k = c.fader.key
            c.fader.show_mod(mod.v(k) if k in mod.offsets else None)
            c.diagram.update()
        self.scope.update()
