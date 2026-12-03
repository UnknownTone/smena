"""Правки 0.9.3 — надёжность (docs/build/16_PRAVKI_093.md)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401


# ------------------------------------------------------------------ п. 1: REC при отказе ffmpeg
class _Rec:
    """Recorder с поддельным ffmpeg (python -c …) и папкой записи во временной папке."""

    def __init__(self, code):
        from smena.render import recorder as R
        self.R = R
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []
        self.p = [mock.patch.object(R, "rec_dir", lambda: Path(self.tmp.name)),
                  mock.patch.object(R, "encoder", lambda: ["-c:v", "libx264"]),
                  mock.patch.object(R.Recorder, "_video_cmd", lambda *_a: [sys.executable, "-c", code])]
        for p in self.p:
            p.start()
        self.rec = R.Recorder(self.events.append)

    def close(self):
        for p in self.p:
            p.stop()
        if self.rec._mux:
            self.rec._mux.join(5)
        self.rec._close_err()
        self.tmp.cleanup()


class RecFailTests(unittest.TestCase):
    def test_ffmpeg_dies(self):
        """ffmpeg сразу вышел с ошибкой: check() гасит запись, причина в журнале, stop() не виснет."""
        r = _Rec("import sys; sys.stderr.write('Unknown encoder boom'); sys.exit(3)")
        try:
            rec = r.rec
            rec.start((64, 36))
            t0 = time.perf_counter()
            while rec._proc.poll() is None and time.perf_counter() - t0 < 10:
                time.sleep(0.05)
            frame = bytes(64 * 36 * 3)
            for _ in range(40):                       # очередь встаёт: поток записи вышел на ошибке канала
                rec._push(frame, 1)
            self.assertFalse(rec.check())
            self.assertFalse(rec.active)
            self.assertIn("boom", rec.error)
            self.assertTrue(any("ffmpeg остановился" in e and "boom" in e for e in r.events), r.events)
            t0 = time.perf_counter()
            rec.stop()                                # уже не активна — ничего не делает и не ждёт
            self.assertLess(time.perf_counter() - t0, 1.0)
        finally:
            r.close()

    def test_stop_with_full_queue(self):
        """Очередь полная, поток записи мёртв: stop() возвращается сразу (было put() — вечное ожидание)."""
        r = _Rec("import sys, time; time.sleep(30)")
        try:
            rec = r.rec
            rec.start((64, 36))
            rec._end_writer()                         # поток записи выходит, очередь больше никто не читает
            rec._thread.join(5)
            for _ in range(rec._q.maxsize):
                rec._q.put_nowait(b"x")
            rec._push(b"x", 3)
            self.assertEqual(rec.dropped, 3)
            t0 = time.perf_counter()
            rec.stop()
            self.assertLess(time.perf_counter() - t0, 1.0)
            self.assertFalse(rec.active)
            rec._proc.kill()
        finally:
            r.close()

    def test_slow_disk_counts_dropped(self):
        """Медленный «ffmpeg»: кадры, что не влезли в очередь, считаются; в журнал — пропуски; итог с ними."""
        r = _Rec("import sys, time\nwhile sys.stdin.buffer.read(65536):\n    time.sleep(0.2)")
        try:
            rec = r.rec
            rec.start((256, 144))
            frame = bytes(256 * 144 * 3)
            for _ in range(60):
                rec._push(frame, 2)
            self.assertGreater(rec.dropped, 0)
            rec._drop_t -= 60
            self.assertTrue(rec.check())
            self.assertTrue(any("пропущено" in e for e in r.events), r.events)
            t0 = time.perf_counter()
            rec.stop()
            self.assertLess(time.perf_counter() - t0, 1.0)
            rec._proc.kill()
        finally:
            r.close()



# ------------------------------------------------------------------ п. 2: два потока звука
class _FakeSC:
    """Поддельный soundcard: устройство «hang» в первом record() спит 2 с, потом отдаёт 0.5; остальные — 0.25."""

    def __init__(self):
        import numpy as np
        self.np = np
        sc = self

        class Rec:
            def __init__(self, mic):
                self.mic, self.first = mic, True

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def record(self, numframes):
                if self.mic.id == "hang" and self.first:
                    self.first = False
                    time.sleep(2.0)
                    return sc.np.full((numframes, 2), 0.5, sc.np.float32)
                time.sleep(numframes / 48000)
                return sc.np.full((numframes, 2), 0.25, sc.np.float32)

        class Mic:
            def __init__(self, i):
                self.id = self.name = i

            def recorder(self, **_k):
                return Rec(self)

        class Player:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def play(self, data):
                time.sleep(len(data) / 48000 * 0.2)

        class Spk:
            name = "spk"

            def player(self, **_k):
                return Player()

        self.Mic, self.Spk = Mic, Spk

    def get_microphone(self, id, include_loopback=False):      # noqa: A002
        return self.Mic(id)

    def default_speaker(self):
        return self.Spk()


def _wav(path, sec=1.0):
    import wave
    import numpy as np
    t = np.arange(int(48000 * sec)) / 48000
    x = (np.sin(2 * np.pi * 220 * t) * 0.3 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(x.tobytes())


class AudioThreadTests(unittest.TestCase):
    def setUp(self):
        from smena.audio import capture
        self.capture = capture
        self.p = mock.patch.object(capture, "_sc", lambda: _FakeSC())
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_old_thread_blocks_ignored(self):
        """Старый поток висит в record() дольше таймаута: его блок после пробуждения в анализ не попадает."""
        eng = self.capture.AudioEngine()
        seen = []
        real = eng._process
        eng._process = lambda data, now: (seen.append(float(data[0, 0])), real(data, now))
        eng.start("hang")
        time.sleep(0.1)
        eng.start("ok")
        self.assertTrue(any("не ответил" in e[2] for e in eng.events), list(eng.events))
        time.sleep(1.0)                                 # старый поток проснулся (2 с) и отдал 0.5
        eng.stop()
        self.assertIn(0.25, seen)
        self.assertNotIn(0.5, seen)

    def test_twenty_switches(self):
        """20 переключений устройство ↔ файл: один живой поток звука, ни одного висящего ffmpeg."""
        import subprocess
        procs = []
        real_popen = subprocess.Popen

        def popen(*a, **k):
            p = real_popen(*a, **k)
            procs.append(p)
            return p

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.wav"
            _wav(f)
            eng = self.capture.AudioEngine()
            with mock.patch.object(self.capture.subprocess, "Popen", popen), \
                    mock.patch.object(self.capture, "probe_duration", lambda _p: 1.0):
                for i in range(20):
                    if i % 2:
                        eng.start_file(f)
                    else:
                        eng.start("ok")
                    time.sleep(0.05)
                time.sleep(0.3)
                alive = [t for t in __import__("threading").enumerate() if t.name.startswith("audio-") and t.is_alive()]
                self.assertEqual(len(alive), 1, alive)
                eng.stop()
            time.sleep(0.2)
            self.assertTrue(procs)
            self.assertTrue(all(p.poll() is not None for p in procs), [p.poll() for p in procs])



# ------------------------------------------------------------------ п. 3: закрытие и дочерние процессы
def _sleeper(parent, sec=30):
    from PySide6.QtCore import QProcess
    p = QProcess(parent)
    p.start(sys.executable, ["-c", f"import time; time.sleep({sec})"])
    assert p.waitForStarted(5000)
    return p


class CloseTests(unittest.TestCase):
    def test_close_kills_children(self):
        """Корпус рисуется, подготовка идёт, склейка REC идёт → close(): процессов нет, склейку дождались,
        предупреждений Qt «Destroyed while process is still running» нет."""
        import gc
        import threading
        from PySide6.QtCore import QProcess
        from tests.qtmsg import QtMessages
        from tests.ui_harness import make_window, pump
        win = make_window()
        with QtMessages() as m:
            shell = _sleeper(win.body)
            win.body._proc = shell
            runner = win.photos_tab.runner
            prep = _sleeper(runner)
            runner.proc = prep
            asked = []
            win._ask_quit_prep = lambda: asked.append(1) or True
            win.recorder._mux = threading.Thread(target=time.sleep, args=(0.6,))
            win.recorder._mux.start()
            win.close()
            self.assertEqual(asked, [1])
            self.assertFalse(win.recorder.muxing)
            self.assertEqual(shell.state(), QProcess.NotRunning)
            self.assertEqual(prep.state(), QProcess.NotRunning)
            del shell, prep
            win.deleteLater()
            pump(20)
            gc.collect()
            pump(5)
        self.assertEqual(m.bad, [])

    def test_close_cancel_keeps_prep(self):
        """«Нет» на вопрос о подготовке — окно не закрывается, подготовка идёт."""
        from PySide6.QtCore import QProcess
        from tests.ui_harness import make_window, pump
        win = make_window()
        runner = win.photos_tab.runner
        prep = _sleeper(runner)
        runner.proc = prep
        win._ask_quit_prep = lambda: False
        win.close()
        pump(3)
        self.assertTrue(win.isVisible())
        self.assertEqual(prep.state(), QProcess.Running)
        win._ask_quit_prep = lambda: True
        win.close()
        self.assertEqual(prep.state(), QProcess.NotRunning)
        win.deleteLater()
        pump(5)



# ------------------------------------------------------------------ п. 4: противофазное стерео
def _music(sec=6.0, bpm=120, seed=1):
    """Синус 220 Гц + шумовая бочка на каждую долю — моно-сигнал (n,)."""
    import numpy as np
    sr = 48000
    n = int(sr * sec)
    t = np.arange(n) / sr
    x = 0.1 * np.sin(2 * np.pi * 220 * t)
    rng = np.random.default_rng(seed)
    step = int(sr * 60 / bpm)
    env = np.exp(-np.arange(4000) / 600)
    for i in range(0, n - 4000, step):
        x[i:i + 4000] += 0.6 * env * (np.sin(2 * np.pi * 55 * np.arange(4000) / sr) + 0.3 * rng.standard_normal(4000))
    return x.astype(np.float32)


def _feed(eng, st):
    """Стерео (n, 2) блоками по HOP через _process; → [(silent, flux, side)]."""
    from smena.audio.features import HOP
    out = []
    for k in range(len(st) // HOP):
        eng._process(st[k * HOP:(k + 1) * HOP], k * HOP / 48000)
        f = eng.features
        out.append((f.silent, f.flux, f.raw.get("side", 0.0)))
    return out


class AntiphaseTests(unittest.TestCase):
    def test_antiphase_not_silent(self):
        """L = −R: после 2 с — режим противофазы, предупреждение; не тишина, атаки и бит есть; side в пределах."""
        import math
        import numpy as np
        from smena.audio.capture import ANTIPHASE_WARN, AudioEngine
        from smena.audio.features import SIDE_MAX
        x = _music()
        eng = AudioEngine()
        res = _feed(eng, np.stack([x, -x], axis=1))
        self.assertTrue(eng.antiphase)
        self.assertTrue(any(e[2] == ANTIPHASE_WARN for e in eng.events))
        tail = res[len(res) * 2 // 3:]                  # после включения режима
        self.assertFalse(any(s for s, _, _ in tail))
        self.assertGreater(max(fl for _, fl, _ in tail), 1.0)
        self.assertTrue(all(math.isfinite(sd) and 0 <= sd <= SIDE_MAX for _, _, sd in res))
        self.assertGreater(eng.beat.bpm, 0)

    def test_normal_stereo_and_mono_unchanged(self):
        """Обычное стерео и моно: противофазы нет, признаки те же, что по прямому (L+R)/2."""
        import numpy as np
        from smena.audio.capture import AudioEngine
        from smena.audio.features import HOP, Features
        x, y = _music(3.0, seed=1), _music(3.0, bpm=128, seed=2)
        for st in (np.stack([x, 0.6 * x + 0.4 * y], axis=1), np.stack([x, x], axis=1)):
            eng = AudioEngine()
            got = _feed(eng, st)
            self.assertFalse(eng.antiphase)
            ref = Features(48000)
            want = []
            for k in range(len(st) // HOP):
                b = st[k * HOP:(k + 1) * HOP]
                ref.process(b.mean(axis=1), (b[:, 0] - b[:, 1]) * 0.5)
                want.append((ref.silent, ref.flux, ref.raw["side"]))
            self.assertEqual([g[:2] for g in got], [w[:2] for w in want])
            np.testing.assert_allclose([g[2] for g in got], [w[2] for w in want], rtol=1e-6)



# ------------------------------------------------------------------ п. 5: корпус и OpenCV
class ShellOpenCVTests(unittest.TestCase):
    def _wait(self, cond, sec=20):
        from tests.ui_harness import pump
        t0 = time.perf_counter()
        while not cond() and time.perf_counter() - t0 < sec:
            pump(2)
            time.sleep(0.02)

    def test_no_opencv_once(self):
        """python без OpenCV (.venv-smena): одна запись в журнал, процесс корпуса больше не запускается."""
        from smena.ui import body as B
        from tests.ui_harness import app
        app()
        B._CV.clear()
        b = B.TinBody(sys.executable)                 # в .venv-smena OpenCV нет — как на чужой машине
        b.resize(400, 300)
        try:
            with self.assertLogs("smena.body", "WARNING") as cm:
                b._want = ("t", {}, 400, 300)
                b._render_shell()
                self._wait(lambda: B._CV.get(sys.executable) is not None)
                self.assertIs(B._CV[sys.executable], False)
                for _ in range(3):
                    b._want = ("t", {}, 400, 300)
                    b._render_shell()
                    self.assertIsNone(b._proc)        # без повторных попыток
            self.assertEqual(len([r for r in cm.output if "OpenCV" in r]), 1, cm.output)
        finally:
            b.stop()
            B._CV.clear()

    def test_shell_error_text_logged(self):
        """Процесс корпуса упал — текст ошибки (stderr) попадает в журнал."""
        from PySide6.QtCore import QProcess
        from smena.ui import body as B
        from tests.ui_harness import app
        app()
        b = B.TinBody(sys.executable)
        p = QProcess()
        p.start(sys.executable, ["-c", "import sys; sys.stderr.write('Traceback\\nValueError: плохая маска\\n'); "
                                       "sys.exit(1)"])
        self.assertTrue(p.waitForFinished(10000))
        with tempfile.TemporaryDirectory() as d:
            with self.assertLogs("smena.body", "WARNING") as cm:
                b._shell_done(p.exitCode(), Path(d) / "x.png", Path(d) / "x.json", p)
        self.assertTrue(any("ValueError: плохая маска" in r for r in cm.output), cm.output)



# ------------------------------------------------------------------ п. 6: setGeometry и мониторы
class _FakeScreen:
    def __init__(self, w, h, real):
        from PySide6.QtCore import QRect
        self._av = QRect(0, 0, w, h - 40)            # панель задач
        self.real = real

    def availableGeometry(self):
        return self._av

    def __getattr__(self, k):
        return getattr(self.real, k)


class GeometryTests(unittest.TestCase):
    def test_min_size_fits_screen(self):
        """Экран 1920 / 1536 / 1366 / 1280: минимум окна не больше экрана, предупреждений setGeometry нет."""
        from tests.qtmsg import QtMessages
        from tests.ui_harness import pump, window
        win = window()
        real = win.screen()
        size = win.size()
        try:
            with QtMessages() as m:
                for w, h in ((1920, 1080), (1536, 864), (1366, 768), (1280, 720)):
                    fake = _FakeScreen(w, h, real)
                    with mock.patch.object(type(win), "screen", lambda _s, fake=fake: fake):
                        win._fit_top()
                        self.assertLessEqual(win.minimumWidth(), w, (w, h))
                        self.assertLessEqual(win.minimumHeight(), h - 40, (w, h))
                        rav = real.availableGeometry()       # настоящий экран меньше — не просить больше него
                        win.resize(min(w, rav.width()), min(h - 80, rav.height() - 60))
                        pump(3)
                        win._fit_top()
            self.assertEqual(m.bad, [])
        finally:
            win._fit_top()
            win.resize(size)
            win.move(-2400, 40)
            pump(3)

    def test_offscreen_window_comes_back(self):
        """Сохранённое место — за пределами всех экранов (монитора больше нет): окно ставится на основной."""
        from PySide6.QtGui import QGuiApplication
        from tests.ui_harness import pump, window
        win = window()
        pos = win.pos()
        try:
            win.move(20000, 20000)
            pump(3)
            win._ensure_visible()
            pump(3)
            fg = win.frameGeometry()
            self.assertTrue(any(sc.availableGeometry().intersects(fg) for sc in QGuiApplication.screens()))
        finally:
            win.move(pos)
            pump(3)


# ------------------------------------------------------------------ п. 7: QFont::setPointSize
class QtWarningsTests(unittest.TestCase):
    def test_window_tabs_tips_clean(self):
        """Новое окно, все вкладки, подсказки: ни одного setPointSize / setGeometry / «QProcess: Destroyed»."""
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QApplication, QWidget
        from tests.qtmsg import QtMessages
        from tests.ui_harness import make_window, pump
        with QtMessages() as m:
            win = make_window()
            for i in range(win.tabs.count()):
                win.tabs.setCurrentIndex(i)
                pump(3)
            for w in [w for w in win.findChildren(QWidget) if w.toolTip()][:300]:
                QApplication.sendEvent(w, QHelpEvent(QEvent.ToolTip, QPoint(2, 2), w.mapToGlobal(QPoint(2, 2))))
            pump(3)
            win.close()
            win.deleteLater()
            pump(5)
        self.assertEqual(m.bad, [])


if __name__ == "__main__":
    unittest.main()
