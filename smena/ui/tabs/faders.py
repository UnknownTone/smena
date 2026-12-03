"""Вкладка ФЕЙДЕРЫ: образ (ОРИГИНАЛ, FX VALUE, ЭЛЕМЕНТЫ, ЯРКОСТЬ), смена кадров и 4 LFO с проводами.

Под каждым фейдером — гнездо: провод от выхода LFO к гнезду модулирует фейдер (несколько проводов складываются).
Провод тянется мышью от выхода LFO к гнезду; правый клик по гнезду снимает его провода; провод можно взять
с гнезда фейдера и перенести (или бросить мимо — снять). 0.3.1: наведение на гнездо или провод — подсказка, куда он
идёт и как снять; правый клик по проводу или Del над ним — снять один провод.
"""
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QScrollArea, QToolTip, QVBoxLayout, QWidget)

from smena.scene.modulation import rate_text
from smena.ui.instruments import EyeFill, Scope
from smena.triggers_table import (EFFECT_FADERS, GLOBAL_BY_KEY, N_LFO, ORDER_NAMES, QUANT_NAMES, SCENE_BY_KEY,
                                  TRANSITION_TIPS, TRANSITIONS, TRIGGERS, WAVE_TIPS, WAVES)
from smena.ui.widgets import Fader, Jack, Knob, css, fmt_num

WIRE_COLORS = ["#d5e22b", "#f1d81f", "#efeedd", "#3dff7a"]
WIRE_COLOR_NAMES = ["жёлто-зелёный", "жёлтый", "белый", "зелёный"]
_FX_BY_KEY = {g.key: g for g in EFFECT_FADERS}
UNPLUG_HINT = "снять: правый клик по проводу или наведите на провод и нажмите Del"


def jack_name(key):
    """Человеческое имя гнезда и где оно (0.3.1: подсказки проводов)."""
    if key.startswith("lfo") and "." not in key:
        return f"LFO {key[3:]} · ВЫХ (вкладка ФЕЙДЕРЫ)"
    if key.startswith("lfo"):
        j, part = key[3:].split(".", 1)
        return f"LFO {j} · " + {"rate": "СКОРОСТЬ", "depth": "ГЛУБИНА", "sync_in": "СИНК"}.get(part, part) + \
            " (вкладка ФЕЙДЕРЫ)"
    if key.startswith("t") and key.endswith(".gain") and key[1:-5].isdigit():
        n = int(key[1:-5])
        tr = next((x for x in TRIGGERS if x.n == n), None)
        return f"№{n} {tr.short if tr else ''} · VALUE (левый банк ТРИГГЕРЫ)".replace("  ", " ")
    if key == "fxin":
        return "RUN FX (верхняя полоса)"
    if key in _FX_BY_KEY:
        return f"{_FX_BY_KEY[key].label} · VALUE (вкладка ЭФФЕКТЫ)"
    if key in SCENE_BY_KEY:
        return f"{SCENE_BY_KEY[key].label} (вкладка ФЕЙДЕРЫ)"
    if key == "sync_ms":
        return f"{GLOBAL_BY_KEY[key].label} (вкладка ЗВУК, темп)"
    if key in GLOBAL_BY_KEY:
        return f"{GLOBAL_BY_KEY[key].label} (правый банк, ОТСЕК УПРАВЛЕНИЯ)"
    return key


def lbl(text="", role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    return w


def value_text(key, x):
    g = SCENE_BY_KEY[key]
    if key == "tr.kind":
        return TRANSITIONS[int(round(x))].lower()
    if key == "tr.quant":
        return QUANT_NAMES[int(round(x))]
    if key == "tr.order":
        return ORDER_NAMES[int(round(x))]
    return f"{fmt_num(x, g.step)} {g.unit}".strip()


class ScreenFader(QWidget):
    """Подпись, фейдер экрана, значение и гнездо модуляции."""

    def __init__(self, key, params, patch, title=True):
        super().__init__()
        self.key, self.p = key, params
        g = SCENE_BY_KEY[key]
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        name = lbl(g.label.replace(" ", "\n", 1) if len(g.label) > 7 else g.label, "dim")
        name.setAlignment(Qt.AlignHCenter | Qt.AlignBottom)
        name.setFixedHeight(24)
        css(name, "font-size: 9px;")
        if title:                                    # 0.3.0: на карточке эффекта название уже есть
            v.addWidget(name)
        else:
            name.hide()
        self.fader = Fader(g.lo, g.hi, g.default, g.step, label=g.label, unit=g.unit, variant="screen", hint=g.hint)
        self.fader.setFixedSize(40, 96)
        v.addWidget(self.fader, 0, Qt.AlignHCenter)
        self.val = lbl("", "")
        self.val.setAlignment(Qt.AlignHCenter)
        css(self.val, "font-size: 11px;")
        v.addWidget(self.val)
        self.jack = Jack(patch, key)
        v.addWidget(self.jack, 0, Qt.AlignHCenter)
        self.setFixedWidth(44)
        for w in (name, self.val):
            w.setToolTip(f"{g.label}: {g.hint}")
        self.fader.valueChanged.connect(lambda x: params.set(key, x))
        params.changed.connect(lambda k: k == key and self.refresh())
        self.refresh()

    def refresh(self):
        x = self.p[self.key]
        self.fader.set_value(x, emit=False)
        self.val.setText(value_text(self.key, x))

    def show_mod(self, x):
        """Положение с учётом LFO — «призрак» на фейдере."""
        if x != self.fader.auto_value:
            self.fader.auto_value = x
            self.fader.update()


class LfoPanel(QFrame):
    def __init__(self, i, params, patch):
        super().__init__()
        self.i, self.p = i, params
        self.setProperty("role", "group")
        self.setFixedWidth(134)
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(4)
        top = QHBoxLayout()
        title = lbl(f"LFO {i}", "lfo")
        self.setToolTip("Тяните провод от «ВЫХ» к гнезду под любым фейдером, на этой вкладке или в банках. На один "
                        "фейдер можно несколько проводов. Снять: правый клик по гнезду или проводу, или Del под "
                        "курсором.")
        css(title, f"color: {WIRE_COLORS[i - 1]};")
        top.addWidget(title)
        top.addStretch()
        top.addWidget(lbl("ВЫХ", "dim"))
        self.out = Jack(patch, f"lfo{i}", out=True)
        top.addWidget(self.out)
        v.addLayout(top)

        waves = QHBoxLayout()
        waves.setSpacing(2)
        self.wave_group = QButtonGroup(self)
        for k, (w, tip) in enumerate(zip(WAVES, WAVE_TIPS)):
            b = QPushButton(w)
            b.setCheckable(True)
            b.setToolTip(f"Форма волны: {tip}.")
            css(b, "padding: 1px 0px; font-size: 10px;")
            self.wave_group.addButton(b, k)
            waves.addWidget(b)
        self.wave_group.idClicked.connect(lambda k: params.set(f"lfo{i}.wave", k))
        v.addLayout(waves)

        g = QGridLayout()
        g.setSpacing(2)
        self.rate = Knob(0, 100, 40, 1, label=f"LFO {i} · СКОРОСТЬ", variant="screen", size=30,
                         hint="Скорость. В режиме BPM от 1/4 доли до 256 тактов на цикл. В режиме Гц от 8 раз в "
                              "секунду до одного раза за 17 минут.")
        self.rate.valueChanged.connect(lambda x: params.set(f"lfo{i}.rate", x))
        g.addWidget(self.rate, 0, 0)
        self.rate_lbl = lbl("", "")
        css(self.rate_lbl, "font-size: 10px;")
        g.addWidget(self.rate_lbl, 1, 0, 1, 2)
        self.depth = Knob(0, 100, 50, 1, label=f"LFO {i} · ГЛУБИНА", unit="%", variant="screen", size=30,
                          hint="Глубина: насколько LFO двигает фейдер. 100 %: на полхода вверх и вниз.")
        self.depth.valueChanged.connect(lambda x: params.set(f"lfo{i}.depth", x))
        g.addWidget(self.depth, 0, 1)
        self.depth_lbl = lbl("", "")
        css(self.depth_lbl, "font-size: 10px;")
        g.addWidget(self.depth_lbl, 1, 2)
        self.sync = QPushButton("BPM")
        g.addWidget(self.sync, 0, 2)
        v.addLayout(g)
        ins = QHBoxLayout()                              # 0.2.1: входы — другой LFO качает этот
        ins.setSpacing(2)
        self.inputs = []
        for key, name, tip in ((f"lfo{i}.sync_in", "СИН", "СИНК: провод от выхода другого LFO — когда тот проходит "
                                                          "цикл, этот начинает свой с нуля"),
                               (f"lfo{i}.rate", "СКР", "СКОРОСТЬ: другой LFO качает скорость этого"),
                               (f"lfo{i}.depth", "ГЛБ", "ГЛУБИНА: другой LFO качает глубину этого")):
            n = lbl(name, "dim")
            css(n, "font-size: 9px;")
            n.setToolTip(tip)
            ins.addWidget(n)
            j = Jack(patch, key)
            j.setToolTip(tip + " (правый клик — снять)")
            self.inputs.append(j)
            ins.addWidget(j)
        ins.addStretch()
        v.addLayout(ins)
        self.sync.setCheckable(True)
        self.sync.setToolTip("BPM: цикл привязан к тактам трека. Выключено: свободная скорость в Гц.")
        css(self.sync, "padding: 1px 4px; font-size: 11px;")
        self.sync.toggled.connect(lambda x: params.set(f"lfo{i}.sync", x))
        params.changed.connect(lambda k: k.startswith(f"lfo{i}.") and self.refresh())
        self.refresh()

    def refresh(self):
        p, i = self.p, self.i
        self.wave_group.button(int(p[f"lfo{i}.wave"])).setChecked(True)
        self.rate.set_value(p[f"lfo{i}.rate"], emit=False)
        self.depth.set_value(p[f"lfo{i}.depth"], emit=False)
        self.sync.blockSignals(True)
        self.sync.setChecked(bool(p[f"lfo{i}.sync"]))
        self.sync.setText("BPM" if p[f"lfo{i}.sync"] else "Гц")
        self.sync.blockSignals(False)
        self.rate_lbl.setText(rate_text(p[f"lfo{i}.rate"], p[f"lfo{i}.sync"]))
        self.depth_lbl.setText(f"{p[f'lfo{i}.depth']:.0f}%")


class PatchLayer(QWidget):
    """Провода поверх всего окна (мышь проходит насквозь): от выходов LFO на вкладке ФЕЙДЕРЫ к гнёздам любых
    фейдеров — вкладки и обоих фейдербанков. Провод рисуется, когда оба гнезда на экране; провода между
    консолью и банками — полупрозрачные. Логика перетаскивания — для гнёзд Jack."""

    def __init__(self, parent, params):
        super().__init__(parent)
        self.p = params
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.jacks = {}               # ключ → [Jack, …] ("lfo1"… — выходы); блок LFO есть на двух вкладках
        self.local = set()            # ключи гнёзд вкладки ФЕЙДЕРЫ (провода к ним — непрозрачные)
        self._drag = None             # (номер LFO, глобальная точка конца)
        self._dirty = QRect()
        parent.installEventFilter(self)
        QApplication.instance().installEventFilter(self)   # подсказка / правый клик / Del над проводом
        params.changed.connect(lambda k: k == "lfo.wires" and self._wires_changed())

    def register(self, jack):
        self.jacks.setdefault(jack.key, []).append(jack)

    def jack(self, key):
        """Гнездо ключа, которое сейчас на экране (иначе первое)."""
        js = self.jacks.get(key) or []
        return next((j for j in js if self._shown(j)), js[0] if js else None)

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.Resize and obj is self.parent():
            self.setGeometry(obj.rect())
            self.raise_()
        elif t in (QEvent.ToolTip, QEvent.MouseButtonPress, QEvent.KeyPress) and self.p["lfo.wires"]:
            return self._wire_event(obj, e, t)
        return False

    # --------------------------------------------------------- 0.3.1: подсказки и снятие проводов
    def wire_at(self, gpos):
        """Провод под точкой экрана (ближайший верхний) или None."""
        if not self.isVisible() or self.window().isMinimized():
            return None
        pt = QPointF(self.mapFromGlobal(gpos))
        if not self.rect().contains(pt.toPoint()):
            return None
        st = QPainterPathStroker()
        st.setWidth(12)
        for i, key, path in reversed(self.cable_paths()):
            if st.createStroke(path).contains(pt):
                return i, key
        return None

    def wire_tip(self, i, key):
        return (f"провод: LFO {i} ({WIRE_COLOR_NAMES[(i - 1) % 4]}) → {jack_name(key)}\n"
                f"LFO {i} качает этот фейдер вокруг его положения (ГЛУБИНА — насколько)\n{UNPLUG_HINT}")

    def jack_tip(self, jack, base=""):
        ws = self.wires()
        if jack.out:
            n = int(jack.key[3:])
            to = [k for i, k in ws if i == n]
            if not to:
                return (f"LFO {n} · ВЫХОД — проводов нет.\nТяните мышью от гнезда к гнезду под любым фейдером "
                        "(вкладки ФЕЙДЕРЫ и ЭФФЕКТЫ, оба банка, RUN FX); с одного выхода — сколько угодно проводов")
            lines = "\n".join(f"  → {jack_name(k)}" for k in to)
            return (f"LFO {n} · ВЫХОД — проводов: {len(to)}\n{lines}\n"
                    f"новый провод — тяните от гнезда; правый клик по гнезду (или Del) — снять последний "
                    f"({jack_name(to[-1]).split(' (')[0]});\n{UNPLUG_HINT}")
        frm = [i for i, k in ws if k == jack.key]
        head = jack_name(jack.key)
        if not frm:
            return f"{head} — гнездо модуляции, свободно.\n{base}".rstrip()
        src = ", ".join(f"LFO {i}" for i in frm)
        return (f"{head} ← {src}" + (" (провода складываются)" if len(frm) > 1 else "") + "\n"
                "перенести — тяните провод с гнезда (бросить мимо — снять);\n"
                "снять все провода гнезда — правый клик по гнезду или Del, наведя на него;\n"
                "снять один — правый клик по самому проводу или Del, наведя на провод")

    def remove_wire(self, i, key):
        ws = self.wires()
        if (i, key) in ws:
            ws.remove((i, key))
            self._set(ws)

    def _wire_event(self, obj, e, t):
        if not isinstance(obj, QWidget) or obj.window() is not self.window():
            return False
        if t == QEvent.ToolTip:
            w = self.wire_at(e.globalPos())
            if w:
                QToolTip.showText(e.globalPos(), self.wire_tip(*w), self)
                return True
        elif t == QEvent.MouseButtonPress and e.button() == Qt.RightButton:
            w = self.wire_at(e.globalPosition().toPoint())
            if w and not isinstance(QApplication.widgetAt(e.globalPosition().toPoint()), Jack):
                self.remove_wire(*w)
                QToolTip.hideText()
                return True
        elif t == QEvent.KeyPress and e.key() == Qt.Key_Delete and not e.modifiers():
            from PySide6.QtWidgets import QAbstractSpinBox, QLineEdit, QPlainTextEdit, QTextEdit
            if isinstance(QApplication.focusWidget(), (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit)):
                return False                               # Del в поле ввода — его
            gp = QCursor.pos()
            under = QApplication.widgetAt(gp)
            if isinstance(under, Jack):
                self.unplug(under)
                QToolTip.hideText()
                return True
            w = self.wire_at(gp)
            if w:
                self.remove_wire(*w)
                QToolTip.hideText()
                return True
        return False

    def wires(self):
        return [tuple(w) for w in self.p["lfo.wires"]]

    def _set(self, wires):
        self.p.set("lfo.wires", [list(w) for w in wires])

    def _wires_changed(self):
        for js in self.jacks.values():
            for j in js:
                j.update()
        self.update()

    def tick(self):
        """Гнёзда двигаются (прокрутка, крышки банков, вкладки) — перерисовать только область проводов."""
        if not self.wires() and self._dirty.isEmpty():
            return
        r = QRect()
        sig = []
        for i, key in self.wires():
            a, b = self.jack(f"lfo{i}"), self.jack(key)
            if a and b and self._shown(a) and self._shown(b):
                pa, pb = self._center(a), self._center(b)
                sig.append((i, key, pa.toTuple(), pb.toTuple()))
                r = r.united(QRect(pa.toPoint(), pb.toPoint()).normalized().adjusted(-30, -30, 30, 140))
        if sig == getattr(self, "_sig", None):         # ничего не сдвинулось — не перерисовываем
            return
        self._sig = sig
        self.update(r.united(self._dirty))
        self._dirty = r

    @staticmethod
    def _shown(jack):
        return jack.isVisible() and not jack.visibleRegion().isEmpty()

    def busy(self, jack):
        return any(k == jack.key for _, k in self.wires())

    # --------------------------------------------------------- перетаскивание
    def begin(self, jack, gpos):
        if jack.out:
            self._drag = [int(jack.key[3:]), gpos, jack]
        else:                                          # взять последний провод с гнезда фейдера
            ws = self.wires()
            mine = [w for w in ws if w[1] == jack.key]
            if not mine:
                return
            ws.remove(mine[-1])
            self._set(ws)
            self._drag = [mine[-1][0], gpos, None]
        self.update()

    def drag(self, gpos):
        if self._drag:
            self._drag[1] = gpos
            self.update()

    def end(self, gpos):
        if not self._drag:
            return
        i = self._drag[0]
        self._drag = None
        w = QApplication.widgetAt(gpos.toPoint())
        if isinstance(w, Jack) and not w.out and w.key != f"lfo{i}.sync_in" and not w.key.startswith(f"lfo{i}."):
            ws = self.wires()
            if (i, w.key) not in ws:
                self._set(ws + [(i, w.key)])
        self.update()

    def unplug(self, jack):
        if jack.out:                                   # 0.3.0: правый клик по выходу — снять последний провод
            n = int(jack.key[3:])                      # (один LFO может идти на много входов)
            ws = self.wires()
            mine = [w for w in ws if w[0] == n]
            if mine:
                ws.remove(mine[-1])
                self._set(ws)
        else:
            self._set([w for w in self.wires() if w[1] != jack.key])

    # --------------------------------------------------------- рисование
    def _center(self, jack):
        return QPointF(self.mapFromGlobal(jack.mapToGlobal(jack.rect().center())))

    def cable_paths(self):
        """0.3.1: (номер LFO, ключ, контур) проводов, что сейчас на экране — для рисования, подсказки и снятия."""
        out = []
        for i, key in self.wires():
            a, b = self.jack(f"lfo{i}"), self.jack(key)
            if a and b and self._shown(a) and self._shown(b):
                out.append((i, key, self._path(self._center(a), self._center(b))))
        return out

    @staticmethod
    def _path(a, b):
        path = QPainterPath(a)
        sag = max(a.y(), b.y()) + 40 + min(abs(a.x() - b.x()) * 0.08, 60)
        path.cubicTo(QPointF(a.x() + 20, sag), QPointF(b.x() - 20, sag), b)
        return path

    def _cable(self, p, a, b, col):
        path = self._path(a, b)
        p.setPen(QPen(QColor(0, 0, 0, min(160, QColor(col).alpha())), 6, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
        p.setPen(QPen(QColor(col), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
        return path

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(Qt.NoBrush)
        for i, key in self.wires():
            a, b = self.jack(f"lfo{i}"), self.jack(key)
            if a and b and self._shown(a) and self._shown(b):
                col = QColor(WIRE_COLORS[(i - 1) % 4])
                if key not in self.local:                      # провод из консоли в фейдербанк
                    col.setAlpha(130)
                self._cable(p, self._center(a), self._center(b), col)
        if self._drag:
            a = self._drag[2] or self.jack(f"lfo{self._drag[0]}")
            self._cable(p, self._center(a), QPointF(self.mapFromGlobal(self._drag[1].toPoint())),
                        WIRE_COLORS[(self._drag[0] - 1) % 4])
        p.end()


class FadersTab(QScrollArea):
    def __init__(self, win):
        super().__init__()
        self.win, self.p = win, win.params
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)    # 0.9.2: без горизонтальной прокрутки
        inner = QWidget()
        self.setWidget(inner)
        self.patch = win.patch
        v = QVBoxLayout(inner)
        v.setContentsMargins(2, 4, 2, 4)                  # 0.9.2: промежутки уже — вкладка влезает на 1536
        v.setSpacing(6)
        self.faders = {}

        def group(title, keys, extra=None):
            f = QFrame()
            f.setProperty("role", "group")
            gv = QVBoxLayout(f)
            gv.setContentsMargins(4, 4, 4, 4)
            gv.setSpacing(3)
            gv.addWidget(lbl(title, "dim"))
            if extra:
                gv.addLayout(extra)
            row = QHBoxLayout()
            row.setSpacing(1)
            for k in keys:
                sf = ScreenFader(k, self.p, self.patch)
                self.patch.register(sf.jack)
                self.patch.local.add(k)
                self.faders[k] = sf
                row.addWidget(sf)
            row.addStretch()
            gv.addLayout(row)
            return f

        row1 = QHBoxLayout()
        img = QHBoxLayout()
        self.smooth = QPushButton("РЕЗКО")
        self.smooth.setCheckable(True)
        self.smooth.setToolTip("РЕЗКО: фейдеры ОБРАЗА действуют сразу. ПЛАВНО: новое положение берётся со следующего "
                               "фото и перетекает за две доли.")
        css(self.smooth, "padding: 2px 6px; font-size: 11px;")
        self.smooth.toggled.connect(lambda x: self.p.set("img.smooth", x))
        img.addWidget(self.smooth)
        self.alpha = QPushButton("ПРОЗР. ВЫКЛ")
        self.alpha.setCheckable(True)
        self.alpha.setToolTip("ВКЛ: когда убавляете FX VALUE или прибавляете ОРИГИНАЛ, элементы становятся "
                              "полупрозрачными. ВЫКЛ: элементы всегда целые, просто двигается их меньше.")
        css(self.alpha, "padding: 2px 6px; font-size: 11px;")
        self.alpha.toggled.connect(lambda x: self.p.set("img.alpha", x))
        img.addWidget(self.alpha)
        img.addStretch()
        row1.addWidget(group("ОБРАЗ", ["orig", "orig.hold", "orig.flash", "strength", "gran", "bright"], img))

        # смена кадров: кнопки видов (ставят фейдер ВИД) + фейдеры
        kinds = QHBoxLayout()
        kinds.setSpacing(2)
        self.morph = QPushButton("ON")
        self.morph.setCheckable(True)
        self.morph.setProperty("role", "warn")
        self.morph.setToolTip("ON: фото меняются по фейдерам ниже. OFF: элементы меняются на такт, по порядку "
                              "папки.")
        css(self.morph, "padding: 2px 4px; font-size: 10px;")
        self.morph.toggled.connect(lambda x: self.p.set("tr.on", x))
        kinds.addWidget(self.morph)
        kinds.addSpacing(6)
        self.kind_group = QButtonGroup(self)
        for k, (name, tip) in enumerate(zip(TRANSITIONS, TRANSITION_TIPS)):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setToolTip(tip)
            css(b, "padding: 2px 2px; font-size: 9px;")
            self.kind_group.addButton(b, k)
            kinds.addWidget(b)
        kinds.addStretch()
        self.kind_group.idClicked.connect(lambda k: self.p.set("tr.kind", float(k)))
        # 0.9.2: ПЕРИОД T убран с вкладки — его держит CYCLE в правом банке (тот же ключ T, своё гнездо LFO)
        row1.addWidget(group("СМЕНА КАДРОВ · МОРФИНГ", ["tr.kind", "tr.dur", "tr.curve", "tr.quant", "tr.rand",
                                                         "tr.order"], kinds))
        row1.addStretch()
        row1.setSpacing(4)
        v.addLayout(row1)                             # ОБРАЗ и МОРФИНГ — рядом, LFO — под ними: всё в один экран

        self.scope = Scope(win.mod)                       # LFO — в экране осциллографа
        lfos = QHBoxLayout(self.scope)
        lfos.setContentsMargins(8, 22 + Scope.STRIP, 8, 12)
        lfos.setSpacing(2)
        self.lfos = []
        for i in range(1, N_LFO + 1):
            lp = LfoPanel(i, self.p, self.patch)
            lp.setProperty("role", "scope_lfo")
            self.patch.register(lp.out)
            for j in lp.inputs:
                self.patch.register(j)
                self.patch.local.add(j.key)
            self.lfos.append(lp)
            lfos.addWidget(lp)
        v.addWidget(self.scope)
        v.addWidget(EyeFill(), 1)                         # пустое место — почти незаметный глаз со дна
        self.p.changed.connect(self._param)
        for k in ("tr.kind", "img.smooth", "img.alpha", "tr.on"):
            self._param(k)

    def _choose_overlay(self):
        cur = self.p["ov.file"]
        path, _ = QFileDialog.getOpenFileName(self, "Титры", cur or "",
                                              "Картинки (*.png *.jpg *.jpeg *.webp *.bmp);;Все файлы (*)")
        if path:
            self.p.set("ov.file", path)

    def _reset(self):
        if QMessageBox.question(self, "Сбросить настройки",
                                "Все фейдеры, переключатели, LFO и провода вкладки ФЕЙДЕРЫ — к заводскому состоянию?"
                                ) == QMessageBox.Yes:
            self.p.reset_scene()
            self.win.engine.log_event("ФЕЙДЕРЫ: заводские настройки")

    def _param(self, k):
        if k == "img.alpha":
            on = bool(self.p["img.alpha"])
            self.alpha.blockSignals(True)
            self.alpha.setChecked(on)
            self.alpha.setText("ПРОЗР. ВКЛ" if on else "ПРОЗР. ВЫКЛ")
            self.alpha.blockSignals(False)
            return
        if k == "img.smooth":
            on = bool(self.p["img.smooth"])
            self.smooth.blockSignals(True)
            self.smooth.setChecked(on)
            self.smooth.setText("ПЛАВНО" if on else "РЕЗКО")
            self.smooth.blockSignals(False)
            return
        if k == "tr.on":
            on = bool(self.p["tr.on"])
            self.morph.blockSignals(True)
            self.morph.setChecked(on)
            self.morph.setText("ON" if on else "OFF")
            self.morph.blockSignals(False)
            for key in ("tr.kind", "tr.dur", "tr.curve", "tr.quant", "tr.rand", "tr.order"):
                self.faders[key].setEnabled(on)
            for b in self.kind_group.buttons():
                b.setEnabled(on)
            return
        if k == "tr.kind":
            b = self.kind_group.button(int(round(self.p["tr.kind"])))
            if b:
                b.setChecked(True)

    def tick(self, mod):
        """«Призраки» на фейдерах с проводами — положение с учётом LFO."""
        for k, sf in self.faders.items():
            sf.show_mod(mod.v(k) if k in mod.offsets else None)
        self.scope.update()
