"""Интерфейс 0.2: мини-осциллограф статуса, подпись powered by, надпись пустого экрана под глазом."""
import time
import unittest

from tests.ui_harness import pump, window


class StatusScopeTests(unittest.TestCase):
    def test_scope_on_lid(self):
        win = window()
        win.resize(1920, 1040)
        pump(20)
        win.lid_l.grab()                                  # отрисовка крышки размечает свободную середину
        sc = win.status_scope
        self.assertIs(sc.parent(), win.lid_l)
        self.assertTrue(sc.isVisible())
        g, (x0, x1) = sc.geometry(), win.lid_l._free
        self.assertGreaterEqual(g.left(), x0 - 1)        # не налезает на «powered by» и на «ТРИГГЕРЫ 1–20»
        self.assertLessEqual(g.right(), x1 + 1)

    def test_events_then_status(self):
        from smena.ui.instruments import StatusScope
        sc = StatusScope()
        sc.status = lambda: ["фото 1/3", "120 BPM"]
        sc.add_event("REC: запись → x.mp4", "rec")
        sc.add_event("REC: запись → x.mp4", "rec")       # подряд одинаковые — один раз
        self.assertEqual(len(sc.events), 1)
        sc._next_text()
        self.assertEqual(sc.kind, "rec")
        sc._next_text()
        self.assertIn("120 BPM", sc.text)
        for _ in range(200):
            sc.push(1.5)
        self.assertEqual(max(sc.levels), 1.0)            # уровень ограничен
        sc.resize(300, 46)
        sc.grab()                                         # рисуется без ошибок

    def test_status_kind(self):
        from smena.ui.main_window import status_kind
        self.assertEqual(status_kind("REC: запись → a.mp4"), "rec")
        self.assertEqual(status_kind("REC: не запустилась — x"), "rec")
        self.assertEqual(status_kind("ошибка захвата"), "alarm")
        self.assertEqual(status_kind("нет фото с кешем"), "warn")
        self.assertEqual(status_kind("SAVE: пресет «a»"), "info")

    def test_status_items(self):
        win = window()
        items = win._status_items()
        self.assertTrue(any("BPM" in s for s in items))


class LidTests(unittest.TestCase):
    def test_powered_text(self):
        from smena.ui.body import POWERED, POWERED_COLOR, Lid
        self.assertEqual(POWERED, "powered by Unknown Tone")
        self.assertEqual(POWERED_COLOR.lower(), "#bcc544")
        self.assertFalse(Lid.powered_font().italic())


class EmptyScreenTests(unittest.TestCase):
    def test_message_below_eye(self):
        win = window()
        hud = win.view.hud
        hud.idle, hud.message = True, "нет фото с кешем — вкладка ФОТО → «Подготовить фото»"
        hud.resize(1000, 560)
        hud.grab()                                        # paintEvent ставит _eye_bottom
        self.assertIsNotNone(hud._eye_bottom)
        self.assertGreater(hud.message_rect(1000, 560).top(), hud._eye_bottom)
        hud.idle, hud.message = False, ""


if __name__ == "__main__":
    unittest.main()
