"""Вкладка ВЫВОД: монитор и окно вывода (HDMI), BLACKOUT, разрешение рендера, GL_RENDERER, fps;
калибровка геометрии сеткой узлов и маска (вырезать изображение под мапинг) — простыми инструментами мышью.

Холст показывает выход (без маски — видно, что вырезаешь), маску — жёлтым. Сохраняется по монитору сразу
после каждого действия (render/mapping.py).
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from smena.render.mapping import MASK_H, MASK_W
from smena.ui.widgets import Fader

SIZES = [(1920, 1080), (1280, 720), (2560, 1440), (3840, 2160)]
TOOLS = [("grid", "⊞ СЕТКА", "сетка — тяните узлы мышью: изображение изгибается (кривой экран, угол стены, трапеция)"),
         ("rect", "▭", "маска-прямоугольник: тяните мышью — область станет видимой"),
         ("poly", "⬠", "маска-многоугольник: клик — точка, двойной клик — замкнуть"),
         ("brush", "✎", "кисть — дорисовать маску от руки"),
         ("erase", "⌫", "ластик — стереть часть маски")]


def small(text):
    """Подпись под фейдером полосы ВЫВОДА — мелко, чтобы панели помещались рядом."""
    w = lbl(text, "dim")
    w.setWordWrap(False)
    w.setStyleSheet("font-size: 10px;")
    return w


def lbl(text="", role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(True)
    return w


class MapCanvas(QWidget):
    """Холст калибровки: снимок выхода, сетка узлов, маска."""

    def __init__(self, mapping, changed):
        super().__init__()
        self.m = mapping
        self.changed = changed            # вызвать после правки (сохранить)
        self.tool = "grid"
        self.brush = 30
        self.snap = None
        self.poly = []
        self._node = None
        self._start = None
        self._cur = None
        self.setMouseTracking(True)
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_snapshot(self, w, h, data):
        img = QImage(data, w, h, 4 * w, QImage.Format_RGBA8888).mirrored(False, True)
        self.snap = img.copy()
        self.update()

    def frame(self):
        W, H = self.width() - 16, self.height() - 16
        k = min(W / 16, H / 9)
        w, h = 16 * k, 9 * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def to_norm(self, pos):
        r = self.frame()
        return (pos.x() - r.x()) / r.width(), (pos.y() - r.y()) / r.height()

    def to_px(self, x, y):
        r = self.frame()
        return QPointF(r.x() + x * r.width(), r.y() + y * r.height())

    # ------------------------------------------------------------- рисование
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.frame()
        p.fillRect(r, QColor("#000"))
        if self.snap:
            p.drawImage(r, self.snap)
        if self.m.mask is not None:                    # маска: снаружи — затемнение, граница — жёлтым
            a = self.m.mask if not self.m.invert else self._inverted(self.m.mask)
            alpha = QImage(a.constBits(), a.width(), a.height(), a.bytesPerLine(), QImage.Format_Alpha8).copy()
            tint = QImage(a.size(), QImage.Format_ARGB32_Premultiplied)
            tint.fill(QColor(0, 0, 0, 170))
            pm = QPainter(tint)
            pm.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            pm.drawImage(0, 0, alpha)                  # где маска видна — затемнение снимается
            pm.end()
            p.drawImage(r, tint)
        nx, ny, nodes = self.m.nx, self.m.ny, self.m.out_nodes()   # как на выходе: с шириной / высотой / сдвигом
        grid_on = self.tool == "grid"
        p.setPen(QPen(QColor(61, 255, 122, 220 if grid_on else 90), 1))
        for j in range(ny):
            for i in range(nx):
                a = self.to_px(*nodes[j * nx + i])
                if i < nx - 1:
                    p.drawLine(a, self.to_px(*nodes[j * nx + i + 1]))
                if j < ny - 1:
                    p.drawLine(a, self.to_px(*nodes[(j + 1) * nx + i]))
        if grid_on:
            for k, n in enumerate(nodes):
                c = self.to_px(*n)
                p.setBrush(QColor("#3dff7a") if k == self._node else QColor("#04130a"))
                p.setPen(QPen(QColor("#3dff7a"), 2))
                p.drawRect(QRectF(c.x() - 5, c.y() - 5, 10, 10))
        y = QColor("#ffcf3d")
        if self.tool == "rect" and self._start and self._cur:
            p.setPen(QPen(y, 2, Qt.DashLine))
            p.setBrush(QColor(255, 207, 61, 40))
            p.drawRect(QRectF(self._start, self._cur).normalized())
        if self.tool == "poly" and self.poly:
            pts = [self.to_px(*q) for q in self.poly] + ([self._cur] if self._cur else [])
            p.setPen(QPen(y, 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF(pts))
            p.setBrush(y)
            for q in pts[:len(self.poly)]:
                p.drawEllipse(q, 4, 4)
        if self.tool in ("brush", "erase") and self._cur:
            rad = self.brush / MASK_W * r.width()
            p.setPen(QPen(y if self.tool == "brush" else QColor("#ff6050"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(self._cur, rad, rad)
        p.setPen(QPen(QColor("#1e8a44"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        p.end()

    @staticmethod
    def _inverted(img):
        out = QImage(img)
        out.invertPixels()
        return out

    # ------------------------------------------------------------- маска
    def _mask_painter(self, white):
        img = self.m.ensure_mask()
        if self.m.invert:                                # рисуем в «видимое» и при инверсии
            white = not white
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(255, 255, 255) if white else QColor(0, 0, 0)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        return p, c

    def _mpt(self, nx_ny):
        return QPointF(nx_ny[0] * MASK_W, nx_ny[1] * MASK_H)

    def _dab(self, pos, white):
        p, c = self._mask_painter(white)
        x, y = self.to_norm(pos)
        p.drawEllipse(self._mpt((x, y)), self.brush, self.brush)
        p.end()
        self.m.touch()

    # ------------------------------------------------------------- мышь
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() != Qt.LeftButton:
            if self.tool == "poly":
                self.poly = []
                self.update()
            return
        if self.tool == "grid":
            best = None
            for k, n in enumerate(self.m.out_nodes()):
                d = (self.to_px(*n) - pos).manhattanLength()
                if d < 18 and (best is None or d < best[0]):
                    best = (d, k)
            self._node = best[1] if best else None
        elif self.tool == "rect":
            self._start = self._cur = pos
        elif self.tool == "poly":
            self.poly.append(self.to_norm(pos))
        else:
            self._dab(pos, self.tool == "brush")
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        self._cur = pos
        if e.buttons() & Qt.LeftButton:
            if self.tool == "grid" and self._node is not None:
                x, y = self.to_norm(pos)                     # обратно из выхода в узел сетки
                m = self.m
                x = 0.5 + (x - 0.5 - m.dx) / max(m.sx, 0.01)
                y = 0.5 + (y - 0.5 - m.dy) / max(m.sy, 0.01)
                m.nodes[self._node] = [min(max(x, -0.5), 1.5), min(max(y, -0.5), 1.5)]
                self.m.touch()
            elif self.tool in ("brush", "erase"):
                self._dab(pos, self.tool == "brush")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self.tool == "rect" and self._start:
            a, b = self.to_norm(self._start), self.to_norm(e.position())
            if abs(a[0] - b[0]) > 0.005 and abs(a[1] - b[1]) > 0.005:
                p, _ = self._mask_painter(True)
                p.drawRect(QRectF(self._mpt(a), self._mpt(b)).normalized())
                p.end()
                self.m.touch()
            self._start = None
        self._node = None
        self.changed()
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.tool == "poly" and len(self.poly) >= 3:
            p, _ = self._mask_painter(True)
            path = QPainterPath()
            path.addPolygon(QPolygonF([self._mpt(q) for q in self.poly]))
            p.fillPath(path, QBrush(QColor(255, 255, 255) if not self.m.invert else QColor(0, 0, 0)))
            p.end()
            self.poly = []
            self.m.touch()
            self.changed()
            self.update()

    def leaveEvent(self, _):
        self._cur = None
        self.update()


class SlidePanel(QWidget):
    """Выдвижная панель полосы ВЫВОДА: закрыта — жёлтый вертикальный язычок у своего края; открыта — заголовок
    с ◂ / ▸ и содержимое. Ширина едет ≈ 0,25 с."""
    toggled = Signal(bool)

    def __init__(self, title, body, side, width, tip, open_, save, head=None):
        super().__init__()
        self.title, self.side, self.full_w, self._save = title, side, width, save
        self.is_open = False
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.tab = QPushButton()
        self.tab.setFixedWidth(20)
        self.tab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.tab.setToolTip(tip)
        self.tab.setStyleSheet("QPushButton { background: #d5e22b; color: #101400; border: 1px solid #8a9417; "
                               "border-radius: 3px; padding: 0; font-weight: bold; font-size: 11px; }")
        self.tab.setText("\n".join((title + (" ▸" if side == "left" else "") if side == "left"
                                    else "◂ " + title).replace(" ", "")))
        self.tab.clicked.connect(lambda: self.set_open(True))
        self.box = QFrame()
        self.box.setProperty("role", "group")
        bv = QVBoxLayout(self.box)
        bv.setContentsMargins(6, 3, 6, 4)
        bv.setSpacing(2)
        hd = QHBoxLayout()
        name = lbl(title, "title")
        name.setToolTip(tip)
        close = QPushButton("◂" if side == "left" else "▸")
        close.setToolTip(f"закрыть {title}")
        close.setStyleSheet("padding: 0px 6px;")
        close.clicked.connect(lambda: self.set_open(False))
        if side == "left":
            hd.addWidget(name)
            hd.addStretch()
            if head:
                hd.addWidget(head)
            hd.addWidget(close)
        else:
            hd.addWidget(close)
            hd.addWidget(name)
            hd.addStretch()
            if head:
                hd.addWidget(head)
        bv.addLayout(hd)
        bv.addWidget(body)
        self.box.setFixedWidth(width)
        if side == "left":
            h.addWidget(self.tab)
            h.addWidget(self.box)
        else:
            h.addWidget(self.box)
            h.addWidget(self.tab)
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation
        self.anim = QPropertyAnimation(self.box, b"maximumWidth", self)
        self.anim.setDuration(250)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.finished.connect(self._anim_done)
        self.set_open(open_, animate=False, save=False)

    def set_open(self, on, animate=True, save=True):
        on = bool(on)
        if on == self.is_open and save:
            return
        self.is_open = on
        self.tab.setVisible(not on)
        self.box.setMinimumWidth(0)
        if animate and self.isVisible():
            self.box.show()
            self.anim.stop()
            self.anim.setStartValue(self.box.width() if not on else 0)
            self.anim.setEndValue(self.full_w if on else 0)
            self.anim.start()
        else:
            self.box.setMaximumWidth(self.full_w)
            self.box.setVisible(on)
            if on:
                self.box.setMinimumWidth(self.full_w)
        if save:
            self._save(on)
        self.toggled.emit(on)

    def _anim_done(self):
        if self.is_open:
            self.box.setMinimumWidth(self.full_w)
        else:
            self.box.hide()
            self.box.setMaximumWidth(self.full_w)


class CurveScreen(QWidget):
    """Экран-кривая ПРОЕКТОРА 84 × 84: по горизонтали — яркость кадра, по вертикали — что уйдёт на проектор."""

    def __init__(self, get):
        super().__init__()
        self.get = get
        self.setFixedSize(84, 84)
        self.setToolTip("что делают ручки вместе: по горизонтали — яркость кадра, по вертикали — что уйдёт на "
                        "проектор. Диагональ — без изменений")

    def paintEvent(self, _):
        import numpy as np
        from smena.render.projector import apply_np
        from smena.ui.instruments import graticule, paint_bezel
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        inner = paint_bezel(p, QRectF(self.rect()), t=4.0)
        graticule(p, inner, 4, 4, 30)
        r = inner.adjusted(4, 4, -4, -4)
        p.setPen(QPen(QColor(61, 255, 122, 60), 1, Qt.DashLine))
        p.drawLine(QPointF(r.left(), r.bottom()), QPointF(r.right(), r.top()))
        xs = np.linspace(0, 1, 48)
        ys = apply_np(xs, self.get())
        path = QPainterPath()
        for i, (x, y) in enumerate(zip(xs, ys)):
            pt = QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())
            path.lineTo(pt) if i else path.moveTo(pt)
        p.setPen(QPen(QColor(61, 255, 122, 70), 3))
        p.drawPath(path)
        p.setPen(QPen(QColor("#3dff7a"), 1.2))
        p.drawPath(path)
        p.end()


class ProjectorPanel(QWidget):
    """ПРОЕКТОР: 4 ручки, экран-кривая, ВКЛ / ВЫКЛ (кнопка — в заголовке панели), площадки.
    Не пресет сцены: хранится в settings.json (`projector`, `venue`) и в файлах площадок."""
    changed = Signal()

    def __init__(self, win):
        super().__init__()
        from smena.render import projector as pj
        self.win, self.pj = win, pj
        st = win.settings
        self.venue = st.v.get("venue") or pj.NONE_VENUE
        d = pj.load_venue(self.venue) if self.venue != pj.NONE_VENUE else None
        self.d = pj.defaults()
        self.d.update(st.v.get("projector") or d or {})
        self.dirty = bool(st.v.get("projector_dirty", False))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        self.on_btn = QPushButton()
        self.on_btn.setCheckable(True)
        self.on_btn.setToolTip("Сравнить: с коррекцией и без.")
        self.on_btn.setStyleSheet("padding: 1px 6px; font-size: 11px;")
        self.on_btn.toggled.connect(lambda x: self._set("on", x))
        row = QHBoxLayout()
        row.setSpacing(3)
        self.curve = CurveScreen(lambda: self.d)
        row.addWidget(self.curve, 0, Qt.AlignTop)
        self.knobs = {}
        for k, (name, lo, hi, default, step) in pj.KNOBS.items():
            f = Fader(lo, hi, default, step, label=name, unit="", variant="screen", hint=pj.TIPS[k])
            f.setFixedSize(32, 84)
            f.valueChanged.connect(lambda x, k=k: self._set(k, x))
            f.mouseDoubleClickEvent = lambda e, f=f, default=default: f.set_value(default)
            self.knobs[k] = f
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(f, 0, Qt.AlignHCenter)
            col.addWidget(small(name), 0, Qt.AlignHCenter)
            row.addLayout(col)
        v.addLayout(row)
        vr = QHBoxLayout()
        vr.setSpacing(3)
        self.venues = QComboBox()
        self.venues.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.venues.setMinimumContentsLength(6)
        self.venues.setMinimumWidth(90)
        self.venues.setToolTip("Настройки проектора под зал. Выбрали — сразу применились.")
        self.venues.activated.connect(lambda i: self.select(self.venues.itemData(i)))
        vr.addWidget(self.venues, 1)
        for text, fn, tip in (("СОХР.", self.save_as, "Сохранить ручки ПРОЕКТОРА под именем площадки."),
                              ("✕", self.delete, "Удалить площадку из списка."),
                              ("↺", self.zero, "Ручки ПРОЕКТОРА к нулю.")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setStyleSheet("padding: 1px 5px; font-size: 11px;")
            b.clicked.connect(fn)
            vr.addWidget(b)
        v.addLayout(vr)
        self.sync()

    # ----------------------------------------------------------------- данные
    def cc(self):
        return None if self.pj.neutral(self.d) else self.pj.uniforms(self.d)

    def state_text(self):
        if self.venue == self.pj.NONE_VENUE and self.cc() is None:
            return "ПРОЕКТОР: без коррекции"
        name = self.venue + (" *" if self.dirty else "")
        return f"ПРОЕКТОР: {name} · {self.pj.summary(self.d)}"

    def _set(self, k, val):
        if self.d.get(k) == val:
            return
        self.d[k] = bool(val) if k == "on" else float(val)
        self.dirty = True
        self._store()
        self.sync()

    def _store(self):
        st = self.win.settings
        st["projector"] = dict(self.d)
        st["venue"] = self.venue
        st["projector_dirty"] = self.dirty
        st.save()

    def sync(self):
        """Ручки, ВКЛ, список площадок — по данным."""
        for k, f in self.knobs.items():
            f.set_value(self.d[k], emit=False)
        on = bool(self.d.get("on", True))
        self.on_btn.blockSignals(True)
        self.on_btn.setChecked(on)
        self.on_btn.setText("ВКЛ" if on else "ВЫКЛ")
        self.on_btn.blockSignals(False)
        self.venues.blockSignals(True)
        self.venues.clear()
        for n in self.pj.venues():
            self.venues.addItem(n + (" *" if n == self.venue and self.dirty else ""), n)
        i = self.venues.findData(self.venue)
        self.venues.setCurrentIndex(max(0, i))
        self.venues.blockSignals(False)
        self.curve.update()
        self.changed.emit()

    # ----------------------------------------------------------------- площадки
    def select(self, name):
        d = self.pj.load_venue(name)
        if d is None:
            self.win.engine.log_event(f"площадка «{name}» не прочитана")
            return
        self.venue, self.d, self.dirty = name, d, False
        self._store()
        self.sync()
        self.win.engine.log_event(f"площадка: {name}")

    def save_as(self):
        from PySide6.QtWidgets import QInputDialog
        cur = self.venue if self.venue != self.pj.NONE_VENUE else ""
        name, ok = QInputDialog.getText(self, "Площадка", "Имя площадки (например «BASS PLACE, экран»):", text=cur)
        name = name.strip()
        if not ok or not name or name == self.pj.NONE_VENUE:
            return
        self.pj.save_venue(name, self.d)
        self.venue, self.dirty = self.pj._file(name).stem, False
        self._store()
        self.sync()
        self.win.engine.log_event(f"площадка сохранена: {self.venue}")

    def delete(self):
        from PySide6.QtWidgets import QMessageBox
        if self.venue == self.pj.NONE_VENUE:
            return
        if QMessageBox.question(self, "Площадка", f"Удалить площадку «{self.venue}»?") != QMessageBox.Yes:
            return
        self.pj.delete_venue(self.venue)
        self.win.engine.log_event(f"площадка удалена: {self.venue}")
        self.venue, self.dirty = self.pj.NONE_VENUE, True
        self._store()
        self.sync()

    def zero(self):
        on = self.d.get("on", True)
        self.d = self.pj.defaults()
        self.d["on"] = on
        self.dirty = True
        self._store()
        self.sync()


class OutputTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        s = win.settings
        self.mapping = win.mapping
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(4)
        # 0.9.2: профиль качества — первой строкой над «МОНИТОР»
        from smena.quality import ORDER, PROFILES
        q = QHBoxLayout()
        q.setSpacing(3)
        q.addWidget(lbl("КАЧЕСТВО", "dim"))
        self.q_group = QButtonGroup(self)
        self.q_btns = {}
        for k in ORDER:
            pr = PROFILES[k]
            b = QPushButton(pr.name)
            b.setCheckable(True)
            b.setToolTip(pr.tip)
            b.setStyleSheet("padding: 2px 8px;")
            b.clicked.connect(lambda _=False, k=k: win.perf.set_profile(k))
            self.q_group.addButton(b)
            self.q_btns[k] = b
            q.addWidget(b)
        self.q_auto = QCheckBox("АВТО")
        self.q_auto.setToolTip("Видеокарта не успевает — размер картинки уменьшается на смене фото. Запас "
                               "вернулся — увеличивается обратно. Во время REC не меняется.")
        self.q_auto.setChecked(win.perf.auto)
        self.q_auto.toggled.connect(win.perf.set_auto)
        q.addWidget(self.q_auto)
        b = QPushButton("Замерить заново")
        b.setToolTip("4 секунды проверить скорость этой машины и выбрать профиль.")
        b.clicked.connect(win.perf.start_bench)
        q.addWidget(b)
        q.addStretch()
        v.addLayout(q)
        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.addWidget(lbl("МОНИТОР", "dim"), 0, 0)
        self.monitor = QComboBox()
        self.monitor.setToolTip("Монитор или проектор для окна вывода.")
        self.monitor.currentIndexChanged.connect(self._monitor)
        g.addWidget(self.monitor, 0, 1)
        b = QPushButton("Обновить")
        b.setToolTip("Перечитать список мониторов.")
        b.clicked.connect(self.refresh_monitors)
        g.addWidget(b, 0, 2)
        self.show_btn = QPushButton("ВЫВОД ▶")
        self.show_btn.setCheckable(True)
        self.show_btn.setToolTip("Открыть или закрыть окно вывода на выбранном мониторе. В окне: F на весь экран, "
                                 "Esc обратно в окно.")
        self.show_btn.toggled.connect(win.set_output)
        g.addWidget(self.show_btn, 1, 0)
        self.full = QCheckBox("на весь экран")
        self.full.setToolTip("Окно вывода на весь экран, без рамки.")
        self.full.setChecked(bool(s["output_fullscreen"]))
        self.full.toggled.connect(self._full)
        g.addWidget(self.full, 1, 1)
        self.blackout = QPushButton("BLACKOUT")
        self.blackout.setCheckable(True)
        self.blackout.setProperty("role", "warn")
        self.blackout.setToolTip("Чёрный экран на выходе и в записи. Превью тоже темнеет.")
        self.blackout.toggled.connect(win.set_blackout)
        g.addWidget(self.blackout, 1, 2)
        g.addWidget(lbl("РЕНДЕР", "dim"), 2, 0)
        self.size = QComboBox()
        self.size.setToolTip("авто: размер картинки ставит профиль. Выбрали размер сами — действует он, профиль "
                             "остаётся.")
        self.size.addItem("авто", None)
        for w, h in SIZES:
            self.size.addItem(f"{w}×{h}", [w, h])
        self.size.currentIndexChanged.connect(self._size)
        g.addWidget(self.size, 2, 1)
        self.fill = QCheckBox("фото на весь кадр")
        self.fill.setToolTip("Фото на весь кадр: края обрезаются, элементы летают до края экрана. Выключено: фото "
                             "целиком, по бокам размытая подложка.")
        self.fill.setChecked(bool(s["photo_fill"]))
        self.fill.toggled.connect(self._fill)
        g.addWidget(self.fill, 2, 2)
        v.addLayout(g)

        v.addWidget(lbl("КАЛИБРОВКА · СЕТКА И МАСКА", "title"))
        tools = QHBoxLayout()
        tools.setSpacing(2)
        self.tool_group = QButtonGroup(self)
        for k, (key, text, tip) in enumerate(TOOLS):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setStyleSheet("padding: 2px 6px;")
            if key != "grid":
                b.setProperty("role", "warn")
            self.tool_group.addButton(b, k)
            tools.addWidget(b)
        self.tool_group.button(0).setChecked(True)
        self.tool_group.idClicked.connect(self._tool)
        self.grid = QComboBox()
        self.grid.setToolTip("Сколько узлов в сетке.")
        for n in range(2, 9):
            self.grid.addItem(f"{n}×{n}", n)
        self.grid.setCurrentIndex(max(0, self.mapping.nx - 2))
        self.grid.currentIndexChanged.connect(lambda _: self._grid())
        tools.addSpacing(8)
        for text, fn, tip in (("⇆", self._invert, "инвертировать маску: видно снаружи ↔ внутри"),
                              ("РОВНО", self._reset_grid, "сетка — ровная (узлы на места)"),
                              ("БЕЗ МАСКИ", self._clear_mask, "убрать маску — видно всё")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setStyleSheet("padding: 2px 6px;")
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch()
        tools.addWidget(lbl("СЕТКА", "dim"))           # плотность сетки — справа
        tools.addWidget(self.grid)
        v.addLayout(tools)

        self.canvas = MapCanvas(self.mapping, self._changed)
        geo = QHBoxLayout()
        geo.setSpacing(4)
        self.geo = {}
        for key, name, lo, hi, step, unit, hint in (
                ("sx", "ШИР.", 10, 200, 1, "%", "ширина картинки на выходе"),
                ("sy", "ВЫС.", 10, 200, 1, "%", "высота картинки на выходе"),
                ("dx", "X", -50, 50, 0.5, "%", "сдвиг картинки по горизонтали"),
                ("dy", "Y", -50, 50, 0.5, "%", "сдвиг картинки по вертикали")):
            f = Fader(lo, hi, 100 if key in ("sx", "sy") else 0, step, label=name, unit=unit, variant="screen",
                      hint=hint)
            f.setFixedSize(34, 84)
            f.valueChanged.connect(lambda x, key=key: self._geo(key, x))
            self.geo[key] = f
            col = QVBoxLayout()
            col.addWidget(f, 0, Qt.AlignHCenter)
            col.addWidget(small(name), 0, Qt.AlignHCenter)
            geo.addLayout(col)
        geo_col = QVBoxLayout()
        geo_col.setSpacing(0)
        geo_col.addWidget(lbl("КАРТИНКА", "dim"))
        geo_col.addLayout(geo)
        faders = QHBoxLayout()
        faders.setSpacing(4)
        self.feather = Fader(0, 60, 12, 1, label="РАСТУШЁВКА", unit="px", variant="screen",
                             hint="Мягкость края маски.")
        self.offset = Fader(-40, 40, 0, 1, label="ОТСТУП", unit="px", variant="screen",
                            hint="Расширить (+) или сузить (−) маску.")
        self.brush = Fader(4, 120, 30, 1, label="КИСТЬ", unit="px", variant="screen", hint="Размер кисти и ластика.")
        for f, name in ((self.feather, "РАСТ."), (self.offset, "ОТСТ."), (self.brush, "КИСТЬ")):
            f.setFixedSize(34, 84)
            col = QVBoxLayout()
            col.addWidget(f, 0, Qt.AlignHCenter)
            col.addWidget(small(name), 0, Qt.AlignHCenter)
            faders.addLayout(col)
        self.feather.set_value(self.mapping.feather, emit=False)
        self.offset.set_value(self.mapping.offset, emit=False)
        self.feather.valueChanged.connect(self._mask_opts)
        self.offset.valueChanged.connect(self._mask_opts)
        self.brush.valueChanged.connect(lambda x: setattr(self.canvas, "brush", int(x)))
        mask_col = QVBoxLayout()
        mask_col.setSpacing(0)
        mask_col.addWidget(lbl("МАСКА", "dim"))
        mask_col.addLayout(faders)
        v.addWidget(self.canvas, 1)

        # 0.9.2 (файл 15): полоса под дублем экрана — выдвижные ГЕОМЕТРИЯ (слева) и ПРОЕКТОР (справа)
        s = win.settings
        reset = QPushButton("↺ СБРОС")
        reset.setToolTip("Сбросить калибровку этого монитора: ровная сетка, без маски, 100 % по ширине и высоте, без "
                         "сдвига.")
        reset.setStyleSheet("padding: 2px 6px; font-size: 11px;")
        reset.clicked.connect(self._reset_all)
        gbody = QWidget()
        gb = QVBoxLayout(gbody)
        gb.setContentsMargins(0, 0, 0, 0)
        gb.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addLayout(geo_col)
        row.addLayout(mask_col)
        gb.addLayout(row)
        foot = QHBoxLayout()
        note = lbl("калибровка хранится по монитору", "dim")
        note.setStyleSheet("font-size: 10px;")
        foot.addWidget(note, 1)
        foot.addWidget(reset)
        gb.addLayout(foot)
        self.geom_panel = SlidePanel("ГЕОМЕТРИЯ", gbody, "left", 284,
                                     "Растянуть, сдвинуть и обрезать картинку под экран. Хранится для каждого монитора",
                                     bool(s.v.get("out_geom_open", False)),
                                     lambda on: self._save("out_geom_open", on))
        self.proj = ProjectorPanel(win)
        self.proj_panel = SlidePanel("ПРОЕКТОР", self.proj, "right", 284,
                                     "Контраст, чёрное, гамма и цвет под проектор в зале. Меняет только то, что "
                                     "уходит на проектор", bool(s.v.get("out_proj_open", False)),
                                     lambda on: self._save("out_proj_open", on), head=self.proj.on_btn)
        self.geom_panel.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.proj_panel.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        strip = QHBoxLayout()
        strip.setSpacing(6)
        strip.addWidget(self.geom_panel)
        self.state_line = lbl("", "dim")                   # что включено — между язычками
        self.state_line.setAlignment(Qt.AlignCenter)
        strip.addWidget(self.state_line, 1)
        strip.addWidget(self.proj_panel)
        v.addLayout(strip)
        self.geom_panel.toggled.connect(lambda on: self._panel(self.geom_panel, on))
        self.proj_panel.toggled.connect(lambda on: self._panel(self.proj_panel, on))
        self.proj.changed.connect(self.update_state)

        info = QHBoxLayout()
        self.renderer = lbl("…", "dim")
        info.addWidget(self.renderer, 1)
        self.fps = lbl("", "dim")
        info.addWidget(self.fps)
        v.addLayout(info)
        self.gpu_btn = QPushButton("Переключить на мощную видеокарту")   # 0.9.2: видна, когда рисует встроенная
        self.gpu_btn.setProperty("role", "warn")
        self.gpu_btn.setToolTip("Картинка идёт через встроенную видеокарту. Кнопка переключит SMENA на мощную и "
                                "перезапустит программу.")
        self.gpu_btn.clicked.connect(win.perf.switch_to_strong)
        self.gpu_btn.hide()
        v.addWidget(self.gpu_btn)
        self.refresh_monitors()
        self.sync_quality()
        self._sync_geo()
        self.update_state()

    def update_state(self):
        """Строка «что включено» между язычками (видна, когда обе панели закрыты)."""
        m = self.mapping
        g = f"ГЕОМЕТРИЯ: сетка {m.nx}×{m.ny} · маска " + ("вкл." if m.mask is not None else "выкл.")
        self.state_line.setText(g + "\n" + self.proj.state_text())
        self.state_line.setVisible(not (self.geom_panel.is_open and self.proj_panel.is_open))

    def _panel(self, panel, on):
        """Обе панели не помещаются рядом (узкое окно, мелкий масштаб) — вторая закрывается сама."""
        other = self.proj_panel if panel is self.geom_panel else self.geom_panel
        if on and other.is_open and self.width() > 100 and                 self.geom_panel.full_w + self.proj_panel.full_w + 8 > self.width():
            other.set_open(False)
        self.update_state()

    def cc(self):
        """Uniforms ПРОЕКТОРА для прохода выхода или None — без коррекции."""
        return self.proj.cc()

    # ------------------------------------------------------------- настройки
    def _fill(self, x):
        self._save("photo_fill", x)
        self.win.clock.set_fill(x)

    def _geo(self, key, x):
        setattr(self.mapping, key, x / 100.0)
        self.mapping.touch()
        self._changed()

    def _sync_geo(self):
        for key, f in self.geo.items():
            f.set_value(getattr(self.mapping, key) * 100.0, emit=False)
    def _save(self, k, val):
        self.win.settings[k] = val
        self.win.settings.save()

    def _size(self, k):
        self.win.perf.set_manual(self.size.itemData(k))

    def sync_quality(self):
        """Кнопки профиля, АВТО и список РЕНДЕР — по состоянию PerfControl."""
        perf = self.win.perf
        for k, b in self.q_btns.items():
            b.setChecked(k == perf.key)
        self.size.blockSignals(True)
        m = list(perf.manual) if perf.manual else None
        self.size.setCurrentIndex(next((i for i in range(self.size.count()) if self.size.itemData(i) == m), 0))
        self.size.setItemText(0, f"авто {perf.size[0]}×{perf.size[1]}" if not perf.manual else "авто")
        self.size.blockSignals(False)

    def _full(self, x):
        self._save("output_fullscreen", x)
        self.win.place_output()

    def refresh_monitors(self):
        self.monitor.blockSignals(True)
        self.monitor.clear()
        for i, sc in enumerate(QGuiApplication.screens(), 1):
            g = sc.geometry()
            r = sc.devicePixelRatio()
            self.monitor.addItem(f"{i}: {sc.name()} · {round(g.width() * r)}×{round(g.height() * r)} "
                                 f"· {sc.refreshRate():.0f} Гц")
        want = int(self.win.settings["output_monitor"]) - 1
        self.monitor.setCurrentIndex(min(max(want, 0), self.monitor.count() - 1))
        self.monitor.blockSignals(False)

    def _monitor(self, i):
        if i >= 0:
            self._save("output_monitor", i + 1)
            self.mapping.load(i + 1)
            self.grid.blockSignals(True)
            self.grid.setCurrentIndex(max(0, self.mapping.nx - 2))
            self.grid.blockSignals(False)
            self.feather.set_value(self.mapping.feather, emit=False)
            self.offset.set_value(self.mapping.offset, emit=False)
            self._sync_geo()
            self.win.place_output()
            self.canvas.update()

    # ------------------------------------------------------------- калибровка
    def _tool(self, k):
        self.canvas.tool = TOOLS[k][0]
        self.canvas.poly = []
        self.canvas.update()

    def _grid(self):
        n = self.grid.currentData()
        self.mapping.set_grid(n, n)
        self._changed()

    def _reset_all(self):
        m = self.mapping
        m.nx = m.ny = 2
        m.nodes = m.grid_nodes(2, 2)
        m.mask, m.invert, m.feather, m.offset = None, False, 12, 0
        m.sx = m.sy = 1.0
        m.dx = m.dy = 0.0
        m.touch()
        self.grid.blockSignals(True)
        self.grid.setCurrentIndex(0)
        self.grid.blockSignals(False)
        self.feather.set_value(12, emit=False)
        self.offset.set_value(0, emit=False)
        self._sync_geo()
        self._changed()
        self.win.engine.log_event("ВЫВОД: калибровка сброшена")

    def _reset_grid(self):
        self.mapping.reset_grid()
        self._changed()

    def _invert(self):
        if self.mapping.mask is None:
            return
        self.mapping.invert = not self.mapping.invert
        self.mapping.touch()
        self._changed()

    def _clear_mask(self):
        self.mapping.clear_mask()
        self._changed()

    def _mask_opts(self, *_):
        self.mapping.feather = int(self.feather.value)
        self.mapping.offset = int(self.offset.value)
        self.mapping.touch()
        self._changed()

    def _changed(self):
        self.mapping.save()
        self.canvas.update()
        if hasattr(self, "state_line"):
            self.update_state()

    # ------------------------------------------------------------- статус
    def set_renderer(self, text):
        self.renderer.setText(f"GL: {text}")

    def set_gpu(self, state):
        """0.9.2: кнопка переключения — только когда рисует встроенная, а есть мощная."""
        self.gpu_btn.setVisible(bool(state and state.weak))
        if state and state.weak:
            self.gpu_btn.setToolTip(f"Картинка идёт через встроенную видеокарту ({state.draw.name}). Кнопка переключит "
                                    f"SMENA на мощную ({state.strong.name}) и перезапустит программу.")

    def tick(self, fps):
        self.fps.setText(f"превью: {fps:.0f} fps")

