"""Подключение SMENA к Claude (0.2): команда для Claude Code и запись MCP-сервера в конфиг Claude Desktop.

Конфиг Claude Desktop меняется только по кнопке и после подтверждения; старый файл сохраняется рядом (.bak).
"""
import json
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

from smena.runtime import FROZEN, IS_MAC, IS_WIN, ROOT

SCRIPT = ROOT / "tools" / "claude_bridge" / "smena_mcp.py"


def server_command():
    """(команда, аргументы) запуска MCP-сервера: сборка — само приложение с --run-script, разработка — python."""
    if FROZEN:
        return sys.executable, ["--run-script", str(SCRIPT)]
    py = sys.executable
    if IS_WIN and py.lower().endswith("pythonw.exe"):
        py = py[:-len("pythonw.exe")] + "python.exe"
    return py, ["-X", "utf8", str(SCRIPT)]


def desktop_config_path():
    if IS_WIN:
        return Path(os.environ.get("APPDATA", Path.home())) / "Claude" / "claude_desktop_config.json"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def desktop_entry():
    cmd, args = server_command()
    return {"command": cmd, "args": args}


def code_command():
    cmd, args = server_command()
    q = lambda s: f'"{s}"' if " " in s else s           # noqa: E731
    return "claude mcp add smena -- " + " ".join(q(x) for x in [cmd, *args])


def merge_desktop_config(path):
    """Добавить сервер «smena» в конфиг Claude Desktop, остальное не трогать; → путь копии старого файла."""
    data, backup = {}, None
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        backup = path.with_suffix(".json.bak")
        shutil.copy2(path, backup)
    data.setdefault("mcpServers", {})["smena"] = desktop_entry()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


class ConnectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Подключить SMENA к Claude")
        self.resize(720, 420)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("1. Включите «МОСТ» на вкладке ПРЕСЕТЫ (SMENA должна быть запущена).\n"
                           "2. Claude Code — выполните в терминале:"))
        code = QPlainTextEdit(code_command())
        code.setReadOnly(True)
        code.setMaximumHeight(60)
        v.addWidget(code)
        v.addWidget(QLabel("3. Claude Desktop — блок для claude_desktop_config.json (или кнопка ниже), "
                           "затем перезапустите Claude Desktop:"))
        block = QPlainTextEdit(json.dumps({"mcpServers": {"smena": desktop_entry()}}, ensure_ascii=False, indent=2))
        block.setReadOnly(True)
        v.addWidget(block, 1)
        v.addWidget(QLabel("Дальше попросите Claude, например: «собери в SMENA пресет для дрона: медленно, "
                           "без вспышек, много диффузии, сохрани как drone-1»."))
        row = QHBoxLayout()
        for text, fn in (("Копировать команду Claude Code", lambda: QApplication.clipboard().setText(code_command())),
                         ("Записать в Claude Desktop…", self.write_desktop), ("Закрыть", self.accept)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)

    def write_desktop(self):
        path = desktop_config_path()
        if QMessageBox.question(self, "Claude Desktop",
                                f"Добавить сервер «smena» в\n{path}?\n\nОстальные настройки не меняются, старый "
                                "файл сохранится рядом (.bak).") != QMessageBox.Yes:
            return
        try:
            backup = merge_desktop_config(path)
        except Exception as e:
            QMessageBox.warning(self, "Claude Desktop", f"Не получилось: {e}")
            return
        QMessageBox.information(self, "Claude Desktop", "Готово. Перезапустите Claude Desktop."
                                + (f"\nКопия старого конфига: {backup}" if backup else ""))
