"""Вкладка ПРЕСЕТЫ: пресеты (все ручки, кроме каналов триггеров — они на вкладке ТРИГГЕРЫ).

Пресет — %APPDATA%\\SMENA\\presets\\*.json; таблица триггеров (ВКЛ / VALUE / ЧУВСТВ. 20 каналов) — отдельные файлы
в кеше набора фото: <кеш>\\triggers\\*.json. Так пресет «под человека» и таблица «под набор» не мешают друг другу.
"""
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from PySide6.QtCore import Qt

from smena.settings import PRESET_DIR

BAD = '\\/:*?"<>|'


def lbl(text="", role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(True)
    return w


def bad_name(n):
    return not n or any(c in n for c in BAD)


class PresetsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.p = win.params
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 6, 6, 6)
        h.setSpacing(10)

        # ---------- пресеты
        left = QVBoxLayout()
        left.addWidget(lbl("ПРЕСЕТЫ", "title"))
        self.list = QListWidget()
        self.list.setToolTip("Двойной клик загружает пресет.")
        self.list.itemDoubleClicked.connect(lambda _: self.load())
        left.addWidget(self.list, 1)
        for text, fn, tip in (("ЗАГРУЗИТЬ", self.load, "загрузить выбранный пресет"),
                              ("СОХРАНИТЬ", self.save, "сохранить все ручки в выбранный пресет (то же — SAVE наверху)"),
                              ("СОХР. КАК…", self.save_as, "сохранить под новым именем"),
                              ("ИМПОРТ…", self.import_file, "добавить пресет с диска: выбрать файл .json на ноутбуке "
                                                           "(флешка, Загрузки, присланный файл) — он скопируется сюда"),
                              ("УДАЛИТЬ", self.delete, "удалить выбранный пресет"),
                              ("ПО УМОЛЧАНИЮ", self.p.reset, "все ручки пресета — по умолчанию (фейдеры триггеров "
                                                             "не меняются — для них СБРОС под банком)")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            left.addWidget(b)
        self.with_trig = QCheckBox("загружать с триггерами")
        self.with_trig.setToolTip("Галочка стоит: пресет хранит и 20 каналов триггеров (ВКЛ, фейдер, ЧУВСТВ.). "
                                  "Снята: при загрузке каналы остаются как есть. В пресетах старше 0.3.0 каналов "
                                  "нет.")
        self.with_trig.setChecked(bool(win.settings.v.get("preset_triggers", True)))
        self.with_trig.toggled.connect(self._with_trig)
        left.addWidget(self.with_trig)
        info = lbl(f"папка: {PRESET_DIR}", "dim")
        info.setStyleSheet("font-size: 10px;")
        left.addWidget(info)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(240)
        h.addWidget(lw)

        side = QVBoxLayout()
        side.addWidget(lbl("Пресет — все ручки, фейдеры, LFO, провода и переходы, с 0.3.0 — и фейдеры 20 триггеров "
                           "(ВКЛ / VALUE / ЧУВСТВ.). Отдельные таблицы триггеров по наборам фото — на вкладке "
                           "ТРИГГЕРЫ, как раньше. SAVE наверху пишет в текущий пресет. Заводские: slow — мягко и неспешно, medium — середина, trance — максимум "
                           "движения и модуляций.", "dim"))
        side.addSpacing(10)
        side.addWidget(lbl("CLAUDE", "title"))
        side.addWidget(lbl("Мост к Claude: Claude Desktop / Claude Code управляет ручками SMENA и собирает пресеты по "
                           "текстовому заданию («медленно, без вспышек, много диффузии»). Работает только на этом "
                           "компьютере (127.0.0.1, с токеном); снимки и звук через мост не передаются.", "dim"))
        row = QHBoxLayout()
        self.bridge_btn = QPushButton("МОСТ: ВЫКЛ")
        self.bridge_btn.setCheckable(True)
        self.bridge_btn.setProperty("role", "warn")
        self.bridge_btn.setToolTip("Включить или выключить мост к Claude. Программа запомнит.")
        self.bridge_btn.toggled.connect(self.win.set_bridge)
        row.addWidget(self.bridge_btn)
        how = QPushButton("ПОДКЛЮЧИТЬ К CLAUDE…")
        how.setToolTip("Как подключить SMENA к Claude Desktop или Claude Code.")
        how.clicked.connect(self.connect_help)
        row.addWidget(how)
        row.addStretch()
        side.addLayout(row)
        self.bridge_state = lbl("", "dim")
        side.addWidget(self.bridge_state)
        side.addStretch()
        h.addLayout(side, 1)

        self.list.currentTextChanged.connect(lambda n: setattr(self, "_sel", n))
        self._sel = ""
        self.refresh()

    # ------------------------------------------------------------- пресеты
    def refresh(self):
        cur = self.win.settings["last_preset"]
        self.list.clear()
        names = self.p.preset_names()
        self.list.addItems(names)
        if cur in names:
            self.list.setCurrentRow(names.index(cur))

    def _with_trig(self, on):
        self.win.settings["preset_triggers"] = on
        self.win.settings.save()

    def _remember(self, n):
        self.win.settings["last_preset"] = n
        self.win.settings.save()

    def current(self):
        it = self.list.currentItem()
        return it.text() if it else None

    def load(self):
        n = self.current()
        if n:
            self.p.load_preset(n, triggers=self.with_trig.isChecked())
            self._remember(n)
            self.win.engine.log_event(f"пресет: {n}")

    def save(self, name=None):
        n = name or self.p.current or self.win.settings["last_preset"] or self.current()
        if not n:
            return self.save_as()
        self.p.save_preset(n)
        self._remember(n)
        self.refresh()
        return n

    def save_as(self):
        n, ok = QInputDialog.getText(self, "Пресет", "Имя пресета:")
        n = n.strip()
        if not ok:
            return None
        if bad_name(n):
            QMessageBox.warning(self, "Пресет", f"Имя пустое или содержит {BAD}")
            return None
        return self.save(n)

    # --------------------------------------------------------------- мост к Claude
    def show_bridge(self, on, port=None):
        self.bridge_btn.blockSignals(True)
        self.bridge_btn.setChecked(on)
        self.bridge_btn.setText("МОСТ: ВКЛ" if on else "МОСТ: ВЫКЛ")
        self.bridge_btn.blockSignals(False)
        self.bridge_state.setText(f"мост слушает 127.0.0.1:{port}" if on else "мост выключен")

    def connect_help(self):
        """Окно с настройкой MCP: готовая строка для Claude Code и блок для Claude Desktop (по кнопке — записать)."""
        from smena.claude_setup import ConnectDialog
        ConnectDialog(self).exec()

    def import_file(self):
        """Пресет с диска (0.2.1): выбрать .json → проверить → скопировать в папку пресетов."""
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        start = self.win.settings.v.get("import_dir") or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Пресет SMENA с диска", start,
                                              "Пресеты SMENA (*.json);;Все файлы (*)")
        if not path:
            return
        self.win.settings["import_dir"] = str(Path(path).parent)
        name = Path(path).stem
        try:
            try:
                n = self.p.import_preset(path, name)
            except FileExistsError:
                ans = QMessageBox.question(self, "Пресет", f"Пресет «{name}» уже есть. Заменить?\n"
                                           "Нет — сохранить под новым именем.",
                                           QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
                if ans == QMessageBox.Cancel:
                    return
                if ans == QMessageBox.Yes:
                    n = self.p.import_preset(path, name, overwrite=True)
                else:
                    k = 2
                    while (PRESET_DIR / f"{name}-{k}.json").exists():
                        k += 1
                    n = self.p.import_preset(path, f"{name}-{k}")
        except ValueError as e:
            QMessageBox.warning(self, "Пресет", f"Не получилось: {e}")
            return
        self.refresh()
        items = self.list.findItems(n, Qt.MatchExactly)
        if items:
            self.list.setCurrentItem(items[0])
        self.win.engine.log_event(f"пресет импортирован: {n} (из {path})")

    def delete(self):
        n = self.current()
        if n and QMessageBox.question(self, "Пресет", f"Удалить пресет «{n}»?") == QMessageBox.Yes:
            self.p.delete_preset(n)
            self.refresh()

