"""Правки 0.9.5 — сбой 0.9.3: рендер не зависит от окна, REC без потери кадров, логирование (18_PRAVKI_095.md)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tests  # noqa: F401


def _win():
    from tests.ui_harness import app, window
    win, a = window(), app()
    t_end = time.monotonic() + 15
    while win.view.gl.renderer is None and time.monotonic() < t_end:
        a.processEvents()
        time.sleep(0.02)
    return win, a


class RenderIndependentTests(unittest.TestCase):
    def test_render_runs_with_preview_hidden(self):
        """Превью скрыто (как при свёрнутом окне): кадры рендера идут, REC получил бы их."""
        win, a = _win()
        gl = win.view.gl
        if gl.renderer is None:
            self.skipTest("нет OpenGL")
        gl.hide()
        try:
            f0, p0 = gl.frames, gl.paints
            for _ in range(10):
                win.frame()
                a.processEvents()
            self.assertGreaterEqual(gl.frames - f0, 10)
            self.assertEqual(gl.paints, p0)                   # превью не рисовалось
        finally:
            gl.show()

    def test_resize_changes_key(self):
        """Смена разрешения: ключ текстур меняется — вывод и превью берут новые."""
        win, a = _win()
        rh = win.view.gl.rh
        if rh.renderer is None:
            self.skipTest("нет OpenGL")
        k0 = rh.key()
        old = rh.renderer.size
        win.set_render_size((640, 360))
        try:
            self.assertNotEqual(rh.key(), k0)
            self.assertEqual(rh.renderer.size, (640, 360))
        finally:
            win.set_render_size(old)

    def test_resize_keeps_photo(self):
        """Смена разрешения (и автоснижение АВТО) не отбрасывает показ к фото 1: то же фото, новая раскладка."""
        win, a = _win()
        c = win.clock
        if len(c.entries) < 3:
            self.skipTest("нет фото")
        for _ in range(5):
            win.frame()
            a.processEvents()
        c.goto(2)
        old = (c.W, c.H)
        log = []
        c.log = log.append
        try:
            win.set_render_size((1280, 720))
            win.frame()
            self.assertEqual(c.master.index, 2)
            from smena.scene.elements import fit_rect
            pw, ph = c.master.entry.meta["size"]
            self.assertAlmostEqual(c.master.s, fit_rect(pw, ph, 1280, 720, c.fill)[2])   # раскладка под 1280×720
            self.assertFalse(any("старт" in m for m in log), log)
        finally:
            c.log = win.engine.log_event
            win.set_render_size(old)

    def test_fence_roundtrip(self):
        win, _a = _win()
        rh = win.view.gl.rh
        if rh.renderer is None or not rh.glx.fences:
            self.skipTest("нет fence")
        win.frame()
        rh.make_current()
        try:
            s = rh.glx.fence()
            rh.ctx.finish()
            self.assertTrue(rh.glx.ready(s))
            rh.glx.delete(s)
        finally:
            rh.done()


class _GLRec:
    """Recorder с поддельным ffmpeg: всё, что пришло в канал, — в файл (или медленно и только счёт байт)."""

    def __init__(self, slow=False):
        from smena.render import recorder as R
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "raw.bin"
        if slow:
            code = ("import sys, time\nn = 0\nwhile True:\n    b = sys.stdin.buffer.read(65536)\n    if not b: break\n"
                    "    n += len(b)\n    time.sleep(0.01)\nopen(r'%s', 'w').write(str(n))" % self.out)
        else:
            code = "import sys; open(r'%s', 'wb').write(sys.stdin.buffer.read())" % self.out
        self.p = [mock.patch.object(R, "rec_dir", lambda: Path(self.tmp.name)),
                  mock.patch.object(R, "encoder", lambda: ["-c:v", "libx264"]),
                  mock.patch.object(R.Recorder, "_video_cmd", lambda *_a: [sys.executable, "-c", code])]
        for p in self.p:
            p.start()
        self.events = []
        self.rec = R.Recorder(self.events.append)

    def close(self):
        if self.rec._mux:
            self.rec._mux.join(30)
        for p in self.p:
            p.stop()
        self.rec._close_err()
        self.tmp.cleanup()


class RecGLTests(unittest.TestCase):
    def test_yuv_on_gpu_orientation_and_colors(self):
        """Кадр → I420 на видеокарте: верх кадра — первые строки, цвета BT.709 ТВ-диапазона."""
        import moderngl
        win, _a = _win()
        rh = win.view.gl.rh
        if rh.renderer is None:
            self.skipTest("нет OpenGL")
        W, H = 64, 36
        r = _GLRec()
        rec = r.rec
        rh.make_current()
        try:
            ctx = rh.ctx
            tex = ctx.texture((W, H), 4)
            fbo = ctx.framebuffer(color_attachments=[tex])
            fbo.use()
            ctx.scissor = (0, H // 2, W, H // 2)               # верх кадра — красный
            ctx.clear(1.0, 0.0, 0.0, 1.0)
            ctx.scissor = (0, 0, W, H // 2)                    # низ — синий
            ctx.clear(0.0, 0.0, 1.0, 1.0)
            ctx.scissor = None
            fake = SimpleNamespace(ctx=ctx, size=(W, H), out_fbo=fbo, out_color=tex)
            rec.start((W, H))
            self.assertTrue(rec.yuv)
            now = time.perf_counter()
            rec.tick(fake, now)
            for i in range(20):
                rec.tick(fake, now + 0.001 * (i + 1))
                if rec._last is not None:
                    break
                ctx.finish()
            rec.tick(fake, now + 0.5)                          # застрявший кадр читается с ожиданием
            self.assertIsNotNone(rec._last)
            y = rec._last
            self.assertEqual(len(y), W * H * 3 // 2)
            self.assertAlmostEqual(y[0], 63, delta=1)             # красный: Y ≈ 63
            self.assertAlmostEqual(y[W * (H - 1)], 32, delta=1)   # синий: Y ≈ 32 (последняя строка Y)
            u0, v0 = W * H, W * H + W * H // 4
            self.assertAlmostEqual(y[u0], 102, delta=1)           # U верхней строки — красный
            self.assertAlmostEqual(y[v0], 240, delta=1)           # V верхней строки — красный
            rec.stop()
            rec.tick(fake, now + 1.0)                          # не активна — буферы освобождены
            self.assertFalse(rec._pbo or rec._inflight or rec._yuv_res)
            fbo.release()
            tex.release()
            rh.done()
            rec._mux.join(30)
            raw = r.out.read_bytes()
            self.assertGreater(len(raw), 0)
            self.assertEqual(len(raw) % (W * H * 3 // 2), 0)
        finally:
            rh.done()
            r.close()

    def test_queue_full_repeats_not_drops(self):
        """Очередь полна (медленный «кодировщик»): шаги не теряются — уходят повтором, длина видео = числу шагов."""
        W, H = 256, 144
        r = _GLRec(slow=True)
        rec = r.rec
        try:
            rec.start((W, H))
            frame = bytes(W * H * 3 // 2)
            for _ in range(60):
                rec._push(frame, 1)
            self.assertGreater(rec.dropped, 0)                  # были повторы
            self.assertGreater(sum(rec.reasons.values()), 0)
            rec.stop()
            rec._mux.join(60)
            n = int(r.out.read_text())
            self.assertEqual(n, 60 * W * H * 3 // 2)            # все 60 шагов записаны
        finally:
            r.close()


class StopTriggersTests(unittest.TestCase):
    def test_stop_does_not_accumulate(self):
        win, a = _win()
        tr = win.engine.triggers
        if tr is None:
            self.skipTest("нет триггеров")
        calls = []
        old = win.actions.handle
        win.actions.handle = lambda *a_, **k: calls.append(a_)
        try:
            win.set_playing(False)
            self.assertTrue(tr.paused)
            for i in range(30):
                tr.events.append((1, time.perf_counter(), 1.0))
            win.frame()
            self.assertEqual(len(tr.events), 0)
            tr.events.append((14, time.perf_counter(), 1.0))
            win.set_playing(True)                              # ПУСК: накопленное не выполняется
            self.assertEqual(len(tr.events), 0)
            win.frame()
            self.assertEqual(calls, [])
            self.assertFalse(tr.paused)
        finally:
            win.actions.handle = old
            win.set_playing(True)


class PerfMonTests(unittest.TestCase):
    def test_second_line(self):
        from smena import perfmon
        win, a = _win()
        if win.view.gl.renderer is None:
            self.skipTest("нет OpenGL")
        perfmon.MON.second()
        for _ in range(5):
            win.frame()
        d = perfmon.MON.second()
        self.assertGreater(d["fps_render"], 0)
        self.assertIn("cpu_frame", d["stats"])
        self.assertGreater(d["gl"]["live"]["texture"], 0)
        s = perfmon.line(d)
        self.assertIn("fps R", s)
        self.assertIn("gl tex", s)
        if sys.platform == "win32":
            sy = perfmon.system()
            self.assertGreater(sy.get("ws", 0), 0)
            self.assertGreater(sy.get("threads", 0), 0)

    def test_gl_track_release_counts(self):
        from smena import perfmon
        win, _a = _win()
        rh = win.view.gl.rh
        if rh.renderer is None:
            self.skipTest("нет OpenGL")
        rh.make_current()
        try:
            s0 = perfmon.GL.snapshot()
            t = rh.ctx.texture((16, 16), 4)
            s1 = perfmon.GL.snapshot()
            t.release()
            t.release()                                        # второй release не считается
            s2 = perfmon.GL.snapshot()
        finally:
            rh.done()
        self.assertEqual(s1["live"]["texture"], s0["live"]["texture"] + 1)
        self.assertEqual(s2["live"]["texture"], s0["live"]["texture"])


class TopBarTests(unittest.TestCase):
    """0.9.5: верхняя панель в одну линию при 1536 логических px (1920 при 125 %); источник и TAP / RESET — во вкладке ЗВУК."""

    def test_one_line(self):
        from tests.ui_harness import app, window
        win, a = window(), app()
        self.assertFalse(hasattr(win, "top_devices"))
        for w, two in ((1920, False), (1536, False), (1280, True)):
            win.setMinimumWidth(0)
            win.resize(w, 900)
            for _ in range(20):
                a.processEvents()
            win._fit_top()
            self.assertEqual(not win._row2w.isHidden(), two, w)
            self.assertTrue(all(not f[1].isHidden() for f in win._folds), w)


class EventsRaceTests(unittest.TestCase):
    """0.9.5: журнал событий пишут два потока — чтение без «deque mutated during iteration»; видеокарта — одна строка."""

    def test_events_since_under_writer(self):
        import threading
        from smena.audio.capture import AudioEngine
        eng = AudioEngine()
        stop = threading.Event()

        def writer():
            while not stop.is_set():
                eng.log_event("СТОП, не выполняется — №1")
        th = threading.Thread(target=writer)
        th.start()
        try:
            seen, t_end = 0, time.monotonic() + 1.0
            while time.monotonic() < t_end:
                for seq, _, _ in eng.events_since(seen):
                    self.assertGreater(seq, seen)
                    seen = seq
        finally:
            stop.set()
            th.join()
        self.assertGreater(seen, 0)

    def test_clip_meter_read_while_pushing(self):
        """Ошибка со скриншота: лампа CLIP (главный поток) читает историю, поток звука её пополняет."""
        import threading
        import numpy as np
        from smena.audio.clip import ClipMeter
        m, stop, blk = ClipMeter(), threading.Event(), np.zeros((512, 2), np.float32)

        def writer():
            t = 0.0
            while not stop.is_set():
                t += 512 / 48000
                m.push(blk, t)
        th = threading.Thread(target=writer)
        th.start()
        try:
            t_end = time.monotonic() + 1.0
            while time.monotonic() < t_end:
                m.frac(1e9)
                m.shelves(1e9)
        finally:
            stop.set()
            th.join()

    def test_gpu_one_line(self):
        from smena import gpu
        from smena.ui.perf import PerfControl
        ads = [gpu.Adapter("NVIDIA GeForce RTX 3050 Laptop GPU", 0x10DE, 3962),
               gpu.Adapter("AMD Radeon(TM) Graphics", 0x1002, 495),
               gpu.Adapter("Microsoft Basic Render Driver", 0x1414, 0, True)]
        events = []
        win = SimpleNamespace(engine=SimpleNamespace(log_event=events.append), view=SimpleNamespace(gl=None),
                              output_tab=SimpleNamespace(set_gpu=lambda s: None))
        pc = PerfControl.__new__(PerfControl)
        pc.win, pc.need_bench = win, False
        with mock.patch.object(gpu, "adapters", return_value=ads), mock.patch.object(gpu, "on_battery", return_value=False):
            pc.gl_ready("NVIDIA GeForce RTX 3050 Laptop GPU/PCIe/SSE2")
        gpu_lines = [e for e in events if e.startswith("видеокарт") or e.startswith("рисует")]
        self.assertEqual(gpu_lines, ["видеокарта: NVIDIA GeForce RTX 3050 Laptop GPU"])


class MacTests(unittest.TestCase):
    """0.9.5 macOS: App Nap и память. На Windows — только то, что можно проверить без мака."""

    def test_noop_off_mac(self):
        from smena import macos
        if macos.IS_MAC:
            self.skipTest("macOS — проверяется на маке")
        self.assertFalse(macos.keep_awake())
        self.assertEqual(macos.memory(), {})

    def test_task_info_layout(self):
        from smena import macos
        self.assertEqual(ctypes_sizeof(macos._BasicInfo), 48)       # MACH_TASK_BASIC_INFO_COUNT = 12 слов

    def test_plist_app_nap(self):
        spec = (Path(__file__).resolve().parents[1] / "packaging" / "smena.spec").read_text(encoding="utf-8")
        self.assertIn('"NSAppSleepDisabled": True', spec)


def ctypes_sizeof(t):
    import ctypes
    return ctypes.sizeof(t)


if __name__ == "__main__":
    unittest.main()
