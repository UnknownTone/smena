"""Подсказки: у каждого элемента управления есть подсказка; REC показывает путь записи."""
import unittest

from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit, QTabBar

from tests.ui_harness import window

CONTROL_TYPES = (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit)


def controls(root):
    """Элементы управления окна, кроме служебных: полосы прокрутки, стрелки вкладок, внутренности списков."""
    from PySide6.QtWidgets import QScrollBar
    from smena.ui.widgets import Fader, Knob
    out = []
    for w in root.findChildren(object):
        if not isinstance(w, CONTROL_TYPES + (Fader, Knob)) or isinstance(w, QScrollBar):
            continue
        if isinstance(w.parent(), (QComboBox, QAbstractSpinBox, QTabBar)) or w.objectName().startswith("qt_"):
            continue
        out.append(w)
    return out


def describe(w):
    t = getattr(w, "text", lambda: "")()
    names = [w.metaObject().className(), w.objectName(), str(t)[:30] if isinstance(t, str) else ""]
    p, path = w.parent(), []
    while p is not None and len(path) < 3:
        path.append(p.metaObject().className())
        p = p.parent()
    return " · ".join(x for x in names if x) + "  ← " + " / ".join(path)


def has_tip(w):
    if w.toolTip().strip() or w.property("no_tip"):     # no_tip — подпись говорит сама (таблица А 0.9.2)
        return True
    hint = getattr(w, "hint", "")                # Fader / Knob: подсказка в hint (рисуется своим всплывающим окном)
    return bool(isinstance(hint, str) and hint.strip())


class TooltipTests(unittest.TestCase):
    def test_every_control_has_tip(self):
        win = window()
        missing = [describe(w) for w in controls(win) if not has_tip(w)]
        self.assertEqual(missing, [], "без подсказки:\n" + "\n".join(missing))

    def test_tabs_have_tips(self):
        win = window()
        bar = win.tabs.findChild(QTabBar)
        empty = [bar.tabText(i) for i in range(bar.count()) if not bar.tabToolTip(i).strip()]
        self.assertEqual(empty, [])

    def test_rec_tip_shows_path(self):
        win = window()
        from smena.render.recorder import rec_dir
        win.update_rec_tip()
        self.assertIn(str(rec_dir()), win.rec_btn.toolTip())


if __name__ == "__main__":
    unittest.main()
