"""Вкладка ТРИГГЕРЫ: таблица 20 триггеров — что слышит, что делает с картинкой, когда крутить; ВКЛ / СИЛА / ЧУВСТВ.

0.3.0 (п. 6): живой индикатор «признак против порога» у каждого триггера (видно, почему сработал или нет) и счётчик
срабатываний за сессию — сколько раз и сколько в минуту, сброс кнопкой. Тексты — triggers_table (HEAR / DETAILS /
TUNE, п. 8). Таблица хранится отдельно от пресетов — файлами в кеше набора фото: <кеш>\\triggers\\*.json
(у каждого набора фото свои настройки триггеров). SAVE наверху пишет её в выбранный здесь файл.
"""
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from smena.triggers_table import DETAILS, HEAR, TRIGGERS, TUNE, trigger_tip
from smena.ui.theme import THEME

BAD = '\\/:*?"<>|'
COLS = ["ВКЛ №", "ТРИГГЕР: СЛЫШИТ · ДЕЛАЕТ · КРУТИТЬ", "ПОРОГ\nСРАБ.", "СИЛА", "ЧУВСТВ."]
C_ON, C_TEXT, C_SIG, C_GAIN, C_SENS = range(5)


def lbl(text="", role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(True)
    return w


class SignalBar(QWidget):
    """Признак триггера против порога: полоса — признак / порог (черта посередине — порог, правее — срабатывает),
    тонкая полоса снизу — уровень признака 0..1, вспышка — сработал только что."""

    def __init__(self, n):
        super().__init__()
        self.n = n
        self.ratio, self.level, self.flash = 0.0, 0.0, 0.0
        self.setMinimumSize(80, 18)
        self.setToolTip(f"№{n:02d} · полоса — насколько признак близок к порогу: дошла до черты — триггер "
                        "срабатывает. ЧУВСТВ. вверх — порог ниже (черту легче достать). Тонкая полоса — "
                        "уровень признака")

    def set(self, ratio, level, flash):
        r = max(0.0, min(2.0, ratio))
        if abs(r - self.ratio) + abs(level - self.level) + abs(flash - self.flash) > 0.01:
            self.ratio, self.level, self.flash = r, level, flash
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width() - 4, self.height() - 6
        x0, y0 = 2, 3
        p.fillRect(QRectF(x0, y0, w, h), THEME.c("screen_bg"))
        fg, warn, dim = THEME.c("screen_fg"), THEME.c("screen_warn"), THEME.c("screen_dim")
        col = warn if self.ratio >= 1.0 else fg
        p.fillRect(QRectF(x0, y0 + 1, w * self.ratio / 2.0, h - 6), col)
        p.fillRect(QRectF(x0, y0 + h - 3, w * self.level, 3), dim)
        p.setPen(QColor(255, 255, 255, 200))
        p.drawLine(int(x0 + w / 2), y0 - 1, int(x0 + w / 2), y0 + h + 1)
        if self.flash > 0:
            c = QColor(warn)
            c.setAlpha(int(200 * self.flash))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QRectF(x0 + w - 9, y0 + 1, 8, 8))
        p.end()


class TriggersTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win, self.p = win, win.params
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(4)
        row = QHBoxLayout()
        row.addWidget(lbl("ТРИГГЕРЫ · ТАБЛИЦА", "title"))
        self.cfg = QComboBox()
        self.cfg.setToolTip("файл таблицы триггеров в кеше набора фото — выбор загружает его")
        self.cfg.activated.connect(lambda _: self.load_cfg())
        row.addWidget(self.cfg, 1)
        for text, fn, tip in (("СОХР.", self.save_cfg, "сохранить таблицу в выбранный файл"),
                              ("СОХР. КАК…", self.save_cfg_as, "сохранить таблицу в новый файл кеша набора")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        info = lbl("Каждый триггер слушает своё в музыке и по-своему двигает картинку. СИЛА — насколько сильно "
                   "двигает, ЧУВСТВ. — как легко срабатывает (порог). Полоса ПОРОГ показывает, сколько не "
                   "хватает до срабатывания; СРАБ. — сколько раз сработал за сессию и сколько в минуту. Молчит "
                   "нужный триггер — ЧУВСТВ. вверх; дёргается без конца — вниз.", "dim")
        info.setStyleSheet("font-size: 11px;")
        v.addWidget(info)
        row2 = QHBoxLayout()
        self.cfg_dir = lbl("", "dim")
        self.cfg_dir.setStyleSheet("font-size: 10px;")
        row2.addWidget(self.cfg_dir, 1)
        self.count_lbl = lbl("", "dim")
        self.count_lbl.setStyleSheet("font-size: 10px;")
        row2.addWidget(self.count_lbl)
        self.reset_cnt = QPushButton("↺ СЧЁТЧИК")
        self.reset_cnt.setToolTip("обнулить счётчик срабатываний всех 20 триггеров (например, перед новым треком)")
        self.reset_cnt.clicked.connect(self.reset_counts)
        row2.addWidget(self.reset_cnt)
        v.addLayout(row2)

        self.table = QTableWidget(len(TRIGGERS), len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setEditTriggers(QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed)
        self.table.setWordWrap(True)
        self.table.setTextElideMode(Qt.ElideNone)
        hh = self.table.horizontalHeader()
        for c, mode in enumerate((QHeaderView.ResizeToContents, QHeaderView.Stretch, QHeaderView.Fixed,
                                  QHeaderView.Fixed, QHeaderView.Fixed)):
            hh.setSectionResizeMode(c, mode)
        for c, w in ((C_SIG, 92), (C_GAIN, 52), (C_SENS, 60)):
            self.table.setColumnWidth(c, w)
        self.rows, self.bars, self.cnt = {}, {}, {}
        for r, t in enumerate(TRIGGERS):
            tip = trigger_tip(t.n)
            on = QCheckBox(f"{t.n:02d}")
            on.setToolTip(trigger_tip(t.n, "on"))
            on.toggled.connect(lambda x, n=t.n: self.p.set(f"t{n}.on", x))
            self.table.setCellWidget(r, C_ON, on)
            it = QTableWidgetItem(f"{t.short} · {t.kind}\nслышит: {HEAR[t.n]}\nделает: {DETAILS[t.n]}\n"
                                  f"▸ {TUNE[t.n]}")
            it.setToolTip(tip)
            it.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(r, C_TEXT, it)
            cell = QWidget()                                   # индикатор признак / порог и счётчик — одна ячейка
            cv = QVBoxLayout(cell)
            cv.setContentsMargins(2, 4, 2, 4)
            cv.setSpacing(2)
            bar = SignalBar(t.n)
            cv.addWidget(bar)
            cnt = QLabel("0 · 0.0/мин")
            cnt.setAlignment(Qt.AlignCenter)
            cnt.setStyleSheet("font-size: 10px;")
            cnt.setToolTip(f"№{t.n:02d} · сколько раз сработал за сессию · сколько в минуту (↺ СЧЁТЧИК — обнулить)")
            cv.addWidget(cnt)
            cv.addStretch()
            self.table.setCellWidget(r, C_SIG, cell)
            self.bars[t.n] = bar
            self.cnt[t.n] = cnt
            spins = []
            for c, key in ((C_GAIN, "gain"), (C_SENS, "sens")):
                it = QTableWidgetItem("")
                it.setTextAlignment(Qt.AlignCenter)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsEditable)
                it.setData(Qt.UserRole, (t.n, key))
                it.setToolTip(trigger_tip(t.n, key) + chr(10) + "двойной клик — ввести число 0…200")
                self.table.setItem(r, c, it)
                spins.append(it)
            self.rows[t.n] = (on, *spins)
        self.table.resizeRowsToContents()
        self.table.itemChanged.connect(self._edited)
        v.addWidget(self.table, 1)
        self.p.changed.connect(self._param)
        for t in TRIGGERS:
            self._row(t.n)
        self.refresh_cfg()

    def showEvent(self, e):
        super().showEvent(e)
        self.table.resizeRowsToContents()                  # высота строк — по ширине текста (известна на показе)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.table.resizeRowsToContents()

    # ------------------------------------------------------------- живой звук и счётчик
    def tick(self, tr, now=None):
        """30 Гц, пока вкладка видна: индикаторы признак / порог и счётчик срабатываний."""
        now = time.perf_counter() if now is None else now
        for t in TRIGGERS:
            n = t.n
            fl = max(0.0, 1.0 - (now - tr.flash.get(n, -1e9)) / 0.6)
            lvl = tr.levels.get(n, getattr(tr, "loud", 0.0) if n in (1, 12, 14, 15) else 0.0)
            self.bars[n].set(tr.ratio.get(n, 0.0), lvl, fl)
            c = tr.counts[n]
            text = f"{c} · {tr.per_min(n, now):.1f}/мин"
            if self.cnt[n].text() != text:
                self.cnt[n].setText(text)
        mins = (now - tr.count_t0) / 60.0
        self.count_lbl.setText(f"счёт за {mins:.0f} мин" if mins >= 1 else "счёт: меньше минуты")

    def reset_counts(self):
        self.win.engine.triggers.reset_counts()
        self.win.engine.log_event("счётчик срабатываний триггеров обнулён")
        self.tick(self.win.engine.triggers)

    # ------------------------------------------------------------- файлы таблиц
    def cache_dir(self):
        return self.win.settings["cache_dir"]

    def refresh_cfg(self):
        names = self.p.trigger_names(self.cache_dir())
        cur = self.win.settings.v.get("trigger_config")
        self.cfg.clear()
        self.cfg.addItems(names)
        if cur in names:
            self.cfg.setCurrentIndex(names.index(cur))
        self.cfg_dir.setText(f"{self.p.trigger_dir(self.cache_dir())}" + ("" if names else " · файлов пока нет"))

    def load_cfg(self, name=None):
        n = name or self.cfg.currentText()
        if not n:
            return
        try:
            self.p.load_triggers(self.cache_dir(), n)
        except Exception as e:
            QMessageBox.warning(self, "Таблица триггеров", str(e))
            return
        self.win.settings["trigger_config"] = n
        self.win.settings.save()
        self.win.engine.log_event(f"таблица триггеров: {n}")

    def save_cfg(self):
        n = self.cfg.currentText()
        if not n:
            return self.save_cfg_as()
        self.p.save_triggers(self.cache_dir(), n)
        self.win.settings["trigger_config"] = n
        self.win.settings.save()
        self.refresh_cfg()
        return n

    def save_cfg_as(self):
        n, ok = QInputDialog.getText(self, "Таблица триггеров", "Имя файла таблицы (в кеше набора):")
        n = n.strip()
        if not ok:
            return None
        if not n or any(c in n for c in BAD):
            QMessageBox.warning(self, "Таблица триггеров", f"Имя пустое или содержит {BAD}")
            return None
        self.p.save_triggers(self.cache_dir(), n)
        self.win.settings["trigger_config"] = n
        self.win.settings.save()
        self.refresh_cfg()
        return n

    # ------------------------------------------------------------- значения
    def _edited(self, it):
        d = it.data(Qt.UserRole)
        if not d:
            return
        n, key = d
        try:
            x = float(it.text().replace("%", "").strip())
        except ValueError:
            self._row(n)
            return
        self.p.set(f"t{n}.{key}", float(min(max(round(x), 0), 200)))
        self._row(n)

    def _row(self, n):
        on, gain, sens = self.rows[n]
        on.blockSignals(True)
        on.setChecked(bool(self.p[f"t{n}.on"]))
        on.blockSignals(False)
        self.table.blockSignals(True)
        for it, k in ((gain, "gain"), (sens, "sens")):
            it.setText(f"{self.p[f't{n}.{k}']:.0f} %")
        self.table.blockSignals(False)
        for c in (C_TEXT,):
            self.table.item(n - 1, c).setForeground(Qt.gray if not self.p[f"t{n}.on"] else
                                                    self.table.palette().text())

    def _param(self, k):
        if k.startswith("t") and "." in k and k[1:k.index(".")].isdigit():
            self._row(int(k[1:k.index(".")]))
