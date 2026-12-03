"""Правки 0.9.2 (docs/build/14_PRAVKI_092.md, 15_PRAVKI_PROEKTOR.md)."""
import time
import unittest

import tests  # noqa: F401
from tests.ui_harness import app, window
from tests.test_new_fx import wait_gl


def lfo_wire(p, key, wave=3, depth=100.0):
    """LFO 1 (по умолчанию меандр, глубина 100) → гнездо key."""
    p.set("lfo1.wave", wave)
    p.set("lfo1.depth", depth)
    p.set("lfo1.sync", False)
    p.set("lfo1.rate", 100.0)
    p.set("lfo.wires", [[1, key]])


class EchoShrinkTests(unittest.TestCase):
    """п. 1: число копий ЭХО уменьшилось (LFO, RUN FX, фейдер) — не падать (было complex в float())."""

    def test_echo_n_shrinks(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        p.set("fx.echo.on", True)
        p.set("fx.echo.amt", 100.0)
        try:
            for k in range(60):
                for e in c.master.elements:
                    e.dx = k * 5.0
                c.draw_list()
            p.set("fx.echo.amt", 0.0)                    # копий 12 → 2 за один кадр
            for k in range(5):
                out = c.draw_list()
                for item in out:
                    for v in item[2:]:
                        self.assertIsInstance(float(v), float)
                        self.assertNotIsInstance(v, complex)
        finally:
            for e in c.master.elements:
                e.dx = 0.0
            p.set("fx.echo.on", False)

    def test_every_range_key_with_square_lfo(self):
        """Каждый фейдер с проводом LFO (меандр, глубина 100): кадры сцены без исключений."""
        from smena.triggers_table import RANGES
        win = window()
        wait_gl(win)
        p = win.params
        saved = {k: p[k] for k in RANGES}
        try:
            p.set("fx.echo.on", True)
            for key in RANGES:
                if key.startswith("lfo"):
                    continue
                lfo_wire(p, key)
                for _ in range(6):
                    win.frame()
                    out = win.clock.draw_list()
                    win.clock.fx_state()
                    for item in out:
                        for v in item[2:]:
                            self.assertNotIsInstance(v, complex, key)
        finally:
            p.set("lfo.wires", [])
            p.set("fx.echo.on", False)
            for k, v in saved.items():
                p.set(k, v)


class LfoDragShiftTests(unittest.TestCase):
    """п. 1: провод LFO на DRAG меняет ks, на СДВИГ — сдвиг бита."""

    def test_drag_and_shift(self):
        win = window()
        p, eng = win.params, win.engine
        try:
            p.set("ks_max", 11.0)
            lfo_wire(p, "ks_max")
            seen = set()
            for _ in range(40):
                win.frame()
                seen.add(round(eng.triggers.ks_cap()))
                time.sleep(0.01)
            self.assertGreater(len(seen), 1, "DRAG не качается")
            p.set("sync_ms", 0.0)
            lfo_wire(p, "sync_ms")
            seen = set()
            for _ in range(40):
                win.frame()
                seen.add(round(eng.beat.sync_ms))
                time.sleep(0.01)
            self.assertGreater(len(seen), 1, "СДВИГ не качается")
            self.assertTrue(all(-200 <= s <= 200 for s in seen))
        finally:
            p.set("lfo.wires", [])
            win.frame()
        self.assertEqual(eng.beat.sync_ms, p["sync_ms"])


class RunFxTests(unittest.TestCase):
    """п. 2: RUN FX — режим СТАРТ «чистый старт», КАДР как раньше."""

    def test_level_start(self):
        from smena.scene.fxin import level
        vals = {"fxin": 0.0, "tr.dur": 4.0, "fxin.curve": 3, "fxin.mode": 1}
        v = vals.__getitem__
        for b in (0.0, 5.0, 15.9):                              # RUN FX 0: первое фото исходное
            self.assertEqual(level(vals, v, b, 0.0, 0.0, start_end=16.0)[0], 0.0)
        prev = 0.0
        for b in (16.0, 16.5, 17.0, 18.0, 19.0, 20.0, 24.0):    # второе фото: без скачка к полной силе
            k = level(vals, v, b, 16.0, 0.0, start_done=16.0)[0]
            self.assertGreaterEqual(k, prev)
            self.assertLessEqual(k - prev, 0.6)
            prev = k
        self.assertEqual(prev, 1.0)
        vals["fxin"] = 100.0
        ks = [level(vals, v, b, 0.0, 0.0, start_end=16.0)[0] for b in (0.0, 8.0, 16.0)]
        self.assertEqual(ks[0], 0.0)
        self.assertAlmostEqual(ks[1], 0.5)
        self.assertAlmostEqual(ks[2], 1.0)

    def test_clean_start_in_scene(self):
        """СТАРТ, RUN FX 0: после ▶ и после запуска первое фото — ровно исходное (сила эффекта 0)."""
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        old = (p["fxin"], p["fxin.mode"])
        try:
            p.set("fxin", 0.0)
            p.set("fxin.mode", 1)
            c.set_paused(True)
            c.set_paused(False)                                # ▶
            win.frame()
            self.assertIsNone(c.start_done)
            self.assertEqual(c.clean, 0.0)
            self.assertEqual(c.effect, 0.0)
            self.assertEqual(c.geom, 0.0)
            for inst, e, x, y, ang, news, a, k in c.draw_list():
                if inst is c.master:
                    self.assertEqual((x, y, ang), (e.home[0], e.home[1], 0.0))
            p.set("fxin.mode", 0)                              # КАДР: сила эффекта не зависит от RUN FX
            win.frame()
            self.assertEqual(c.clean, 1.0)
        finally:
            p.set("fxin", old[0])
            p.set("fxin.mode", old[1])

    def test_old_preset_mode_start(self):
        from smena.params import Params
        p = Params()
        p.set("fxin.mode", 1)
        self.assertEqual(int(p["fxin.mode"]), 1)


class InverseTests(unittest.TestCase):
    """п. 3: ИНВЕРСИЯ, ⏮ / ⏭, ▶ / ■ вдавлены, верх без EQ."""

    def test_next_index_reverse(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        saved = (c.entries, p["tr.rev"], p["tr.order"])
        try:
            c.entries = c.entries[:3] if len(c.entries) >= 3 else c.entries
            if len(c.entries) < 3:
                self.skipTest("нужно 3 фото")
            p.set("tr.order", 0.0)
            p.set("tr.rev", True)
            seq, i = [], 2
            for _ in range(4):
                seq.append(i)
                i = c._next_index(i)
            self.assertEqual(seq, [2, 1, 0, 2])                  # 3 → 2 → 1 → 3
            p.set("tr.rev", False)
            self.assertEqual(c._next_index(2), 0)
        finally:
            c.entries = saved[0]
            p.set("tr.rev", saved[1])
            p.set("tr.order", saved[2])

    def test_first_last_ignore_reverse(self):
        win = window()
        wait_gl(win)
        c, p = win.clock, win.params
        try:
            p.set("tr.rev", True)
            self.assertTrue(win.rev_sw.isChecked())
            win.go_last()
            self.assertEqual(c.master.index, len(c.entries) - 1)
            win.go_first()
            self.assertEqual(c.master.index, 0)
        finally:
            p.set("tr.rev", False)
        self.assertFalse(win.rev_sw.isChecked())

    def test_rev_in_preset_and_undo(self):
        from smena.params import PRESET_KEYS, SCENE_KEYS
        self.assertIn("tr.rev", PRESET_KEYS)
        self.assertIn("tr.rev", SCENE_KEYS)
        win = window()
        p = win.params
        p.set("tr.rev", True)
        p.undo()
        self.assertFalse(p["tr.rev"])

    def test_top_bar(self):
        win = window()
        self.assertEqual(win.eq_knobs, [])
        self.assertIn("VOL OUT", win.vol_knob.label)
        win.set_playing(False)
        self.assertTrue(win.stop_btn.checked and win.stop_btn.press)
        win.set_playing(True)
        self.assertTrue(win.play_btn.checked and not win.stop_btn.checked)
        self.assertGreaterEqual(win.play_btn.width(), 96)


class TitlesTests(unittest.TestCase):
    """п. 4: ТИТРЫ — под катом слева, L, ВКЛ и ручки — в пресете, панель обновляется при загрузке."""

    def test_titles_panel_and_preset(self):
        from smena.params import Params
        win = window()
        p = win.params
        win.view.set_side_open(False)
        self.assertFalse(win.ov_btn.isVisible())
        win.toggle_titles()
        self.assertTrue(win.view.side_open)
        win.toggle_titles()
        self.assertFalse(win.view.side_open)
        name = "_test_titles_092"
        try:
            p.set("ov.on", True)
            p.set("ov.size", 33.0)
            p.set("ov.file", "Z:/нет/такого/файла.png")
            p.save_preset(name)
            p.set("ov.on", False)
            p.set("ov.size", 70.0)
            p.set("ov.file", "")
            p.load_preset(name)
            self.assertTrue(p["ov.on"])
            self.assertEqual(p["ov.size"], 33.0)
            self.assertTrue(win.ov_btn.isChecked())
            self.assertEqual(win.ov_knobs["ov.size"].value, 33.0)
            self.assertIn("файла.png", win.ov_name.text())
            for _ in range(3):
                win.frame()                                # файла нет — не падает
        finally:
            p.set("ov.on", False)
            p.set("ov.file", "")
            Params.delete_preset(name)


class ShutterTests(unittest.TestCase):
    """п. 5: шторка рисуется заранее, открытие без перерисовки, едет целиком за 0,35 с."""

    def test_prerender_and_fast_open(self):
        win = window()
        sh = win.shutter_w
        sh.prerender()
        pm = sh._pm
        self.assertIsNotNone(pm)
        t = time.perf_counter()
        sh.slide_in()
        dt = time.perf_counter() - t
        self.assertIs(sh._pm, pm)                          # тот же рисунок
        self.assertLess(dt, 0.05)
        self.assertEqual(sh.anim.duration(), 350)
        self.assertEqual(sh.width(), win.view.width())     # окно шторки — во всю ширину, едет целиком
        sh.anim.stop()
        sh.hide()


class TabsLayoutTests(unittest.TestCase):
    """п. 8–9: ФЕЙДЕРЫ без T и без горизонтальной прокрутки, ЗВУК с EQ справа — влезают на 1536."""

    def test_t_wire_goes_to_cycle(self):
        win = window()
        self.assertNotIn("T", win.faders_tab.faders)
        j = win.patch.jack("T")
        self.assertIsNotNone(j)
        self.assertIs(j, win.bank_r.globals["T"].jack)       # провод LFO на T из старого пресета — на CYCLE

    def test_tabs_fit_1536(self):
        from tests.ui_harness import pump
        win = window()
        old = win.size()
        try:
            for W, H in ((1920, 1040), (1536, 864)):
                win.resize(W, H)
                pump(30)
                ft = win.faders_tab
                self.assertLessEqual(ft.widget().minimumSizeHint().width(), ft.viewport().width(), W)
                st = win.sound_tab
                self.assertLessEqual(st.minimumSizeHint().width(), st.parentWidget().width(), W)
        finally:
            win.resize(old)


class StatusTests(unittest.TestCase):
    """п. 10: очередь с приоритетом, склейка триггеров, «за 5 мин», описания и последнее действие."""

    def test_queue_priority(self):
        from smena.ui.instruments import StatusScope as S
        sc = S()
        for i in range(20):
            sc.add_event("№14 KICK: рывок", "info", S.PRIO_TRIG)
        self.assertEqual(len(sc.events), 1)
        for i in range(15):
            sc.add_event(f"описание {i}", "info", S.PRIO_DESC)
        sc.add_event("к первому фото")
        sc.add_event("⚠ подключите питание", "warn", S.PRIO_WARN)
        self.assertLessEqual(len(sc.events), S.MAX_EVENTS)
        self.assertEqual(sc._pop_event()[0], "к первому фото")
        self.assertEqual(sc._pop_event()[0], "⚠ подключите питание")
        self.assertEqual(sc._pop_event()[0], "№14 KICK: рывок ×20")

    def test_prio_of_log_events(self):
        from smena.ui.instruments import StatusScope as S
        from smena.ui.main_window import status_kind, status_prio
        self.assertIsNone(status_prio("смена фото: master 3.png (3/9)", "info"))
        self.assertEqual(status_prio("№4 SHAKE: тряска", "info"), S.PRIO_TRIG)
        t = "⚠ рендер снижен до 1280×720 — видеокарта не успевает"
        self.assertEqual(status_kind(t), "warn")
        self.assertEqual(status_prio(t, "warn"), S.PRIO_WARN)

    def test_five_minutes(self):
        from smena.quality import beats_per_photo, five_minutes
        vals = {"tr.on": True, "T": 16.0, "tr.quant": 1}
        v = vals.__getitem__
        self.assertEqual(beats_per_photo(vals, v), 64)
        self.assertEqual(five_minutes(vals, v, 120.0, 71), "за 5 мин ≈ 9 фото (из 71 — круг за ~38 мин)")
        self.assertIn("пройдёт 2 раза", five_minutes(vals, v, 120.0, 5))
        self.assertEqual(five_minutes(vals, v, 120.0, 71, paused=True), "показ остановлен")
        vals["tr.quant"], vals["T"] = 2, 5.0                   # 20 долей → до кратного 16 — 32
        self.assertEqual(beats_per_photo(vals, v), 32)

    def test_status_items_and_last(self):
        win = window()
        items = win._status_items()
        self.assertTrue(any(s.startswith("за 5 мин") or s == "показ остановлен" for s in items))
        self.assertTrue(any(s.startswith("профиль:") for s in items))
        d = win.descriptions
        d.mode, d.i = "cycle", 0
        first = [d.next() for _ in range(3)]
        self.assertTrue(first[0].startswith("№1 HALF"))
        self.assertNotIn("куски", " ".join(d.lines))
        win.params.set("t4.gain", 65.0)
        win.log_tab._pending["t4.gain"] = (40.0, 0.0)
        win.log_tab.tick()
        self.assertIn("40 → 65", win.status_scope.last())


class GpuTests(unittest.TestCase):
    """п. 11: какая карта рисует — без ложной тревоги на машине с одной картой."""

    def test_diagnose(self):
        from smena import gpu
        nv = gpu.Adapter("NVIDIA GeForce RTX 3050 Laptop GPU", 0x10DE, 3964)
        amd = gpu.Adapter("AMD Radeon(TM) Graphics", 0x1002, 495)
        sw = gpu.Adapter("Microsoft Basic Render Driver", 0x1414, 0, True)
        st = gpu.diagnose("AMD Radeon(TM) Graphics", "ATI Technologies Inc.", [nv, amd, sw])
        self.assertTrue(st.weak)
        self.assertIs(st.strong, nv)
        st = gpu.diagnose("NVIDIA GeForce RTX 3050 Laptop GPU/PCIe/SSE2", "NVIDIA Corporation", [nv, amd, sw])
        self.assertFalse(st.weak)
        intel = gpu.Adapter("Intel(R) UHD Graphics 620", 0x8086, 128)
        st = gpu.diagnose("Intel(R) UHD Graphics 620", "Intel", [intel, sw])   # одна встроенная — тревоги нет
        self.assertFalse(st.weak)
        self.assertEqual(st.name, "Intel(R) UHD Graphics 620")
        self.assertFalse(gpu.diagnose("x", "", []).weak)                      # DXGI не ответил

    def test_output_button(self):
        from smena import gpu
        win = window()
        nv = gpu.Adapter("NVIDIA GeForce RTX", 0x10DE, 4000)
        amd = gpu.Adapter("AMD Radeon(TM) Graphics", 0x1002, 495)
        win.output_tab.set_gpu(gpu.diagnose("AMD Radeon(TM) Graphics", "", [nv, amd]))
        self.assertFalse(win.output_tab.gpu_btn.isHidden())
        win.output_tab.set_gpu(gpu.diagnose("NVIDIA GeForce RTX", "", [nv, amd]))
        self.assertTrue(win.output_tab.gpu_btn.isHidden())


class QualityTests(unittest.TestCase):
    """п. 12: профили, РЕНДЕР «авто» / руками, автоснижение, замер."""

    def test_limit_heavy(self):
        from smena.quality import limit_heavy, pick
        amt = {"feedback": 0.3, "mosh": 0.8, "slit": 0.0, "chrono": 0.5, "sort": 0.4}
        self.assertEqual(limit_heavy(amt, "all"), amt)
        one = limit_heavy(amt, "one")
        self.assertEqual([e for e in ("feedback", "mosh", "chrono") if one[e] > 0], ["mosh"])
        self.assertEqual(one["sort"], 0.4)
        self.assertTrue(all(limit_heavy(amt, "none")[e] == 0 for e in ("feedback", "mosh", "chrono")))
        self.assertEqual((pick(60), pick(41), pick(20)), ("full", "medium", "light"))

    def test_autoscale(self):
        from smena.quality import AutoScale
        a = AutoScale()
        size, top = (1920, 1080), (1920, 1080)
        self.assertIsNone(a.update(30, 60, size, top, 0.0))
        self.assertEqual(a.update(30, 60, size, top, 3.1), (1600, 900))
        size = (1280, 720)
        self.assertIsNone(a.update(60, 60, size, top, 10.0))
        self.assertEqual(a.update(60, 60, size, top, 25.1), (1600, 900))
        self.assertIsNone(a.update(60, 60, (1920, 1080), top, 50.0))
        self.assertIsNone(a.update(60, 60, (1920, 1080), top, 70.0))     # выше профиля — нет

    def test_profiles_in_window(self):
        win = window()
        perf, c = win.perf, win.clock
        saved = (perf.key, perf.manual)
        try:
            perf.set_profile("light")
            self.assertEqual((c.gran_cap, c.heavy, c.need_offsets), (12, "none", (0, 1)))
            self.assertEqual(win.view.gl.render_size, (1280, 720))
            self.assertEqual(win.gl_timer.interval(), 33)
            self.assertTrue(win.output_tab.q_btns["light"].isChecked())
            self.assertEqual(win.output_tab.size.currentIndex(), 0)
            self.assertTrue(win.effects_tab.cards["mosh"]._dimmed)
            win.output_tab.size.setCurrentIndex(1)                      # 1920×1080 руками
            self.assertEqual(perf.manual, (1920, 1080))
            self.assertEqual(win.view.gl.render_size, (1920, 1080))
            self.assertTrue(win.output_tab.q_btns["light"].isChecked())  # профиль остаётся
            self.assertIn("(вручную)", perf.status_line())
            perf.set_profile("light")                                    # повторно — снова «авто»
            self.assertIsNone(perf.manual)
            self.assertEqual(win.view.gl.render_size, (1280, 720))
            perf.set_profile("full")
            self.assertEqual((c.gran_cap, c.heavy, win.gl_timer.interval()), (32, "all", 16))
            gl = win.view.gl
            gl.makeCurrent()
            err = gl.ctx.error                                           # смена размера — без ошибок GL
            gl.doneCurrent()
            self.assertEqual(err, "GL_NO_ERROR")
            self.assertFalse(win.effects_tab.cards["mosh"]._dimmed)
        finally:
            perf.key = saved[0]
            perf.set_manual(saved[1], log_it=False)
            perf.apply()

    def test_bench(self):
        win = window()
        perf = win.perf
        saved = (perf.key, perf.manual)
        try:
            perf.start_bench()
            self.assertTrue(win.clock.bench)
            self.assertTrue(all(win.clock.fx_state()["amt"][e] >= 0.5 for e in ("feedback", "mosh", "slit", "chrono")))
            perf.bench.t0 -= 10                                          # время вышло
            perf.frame(time.perf_counter())
            self.assertIsNone(perf.bench)
            self.assertFalse(win.clock.bench)
            self.assertIn(perf.key, ("full", "medium", "light"))
        finally:
            perf.key = saved[0]
            perf.set_manual(saved[1], log_it=False)
            perf.apply()


def sine(amp, n=512, k=0, sr=48000, f=220.0, clip=True):
    import numpy as np
    t = (np.arange(n) + k * n) / sr
    x = amp * np.sin(2 * np.pi * f * t)
    if clip:
        x = np.clip(x, -1.0, 1.0)
    return np.stack([x, x], axis=1).astype(np.float32)


class AudioOverloadTests(unittest.TestCase):
    """п. 17: CLIP, режим «перегруз», мягкий ограничитель REC, GAIN IN."""

    def test_clip_meter(self):
        from smena.audio.clip import ClipMeter
        m = ClipMeter()
        for k in range(20):
            m.push(sine(1.2, k=k), k * 0.01)
        self.assertTrue(m.lamp(0.2))
        self.assertGreater(m.frac(0.2), 0)
        self.assertGreater(m.shelves(0.2), 0)
        q = ClipMeter()
        for k in range(20):
            q.push(sine(0.5, k=k), k * 0.01)
        self.assertFalse(q.lamp(0.2))
        self.assertEqual(q.frac(0.2), 0.0)

    def test_overload_mode(self):
        from smena.audio.clip import ClipMeter, Overload
        m, o = ClipMeter(), Overload()
        t, states = 0.0, []
        for k in range(300):                                     # 3 с перегруза
            m.push(sine(1.5, k=k), t)
            o.update(m, t)
            t += 512 / 48000
        self.assertTrue(o.on)
        for k in range(300, 300 + int(9.0 * 48000 / 512)):         # 9 с чистого — ещё держится (не мигает)
            m.push(sine(0.3, k=k), t)
            o.update(m, t)
            states.append(o.on)
            t += 512 / 48000
        self.assertTrue(all(states))
        for k in range(2000):
            m.push(sine(0.3, k=k), t)
            o.update(m, t)
            t += 512 / 48000
        self.assertFalse(o.on)
        o.mode = "off"
        for k in range(300):
            m.push(sine(1.5, k=k), t)
            o.update(m, t)
            t += 512 / 48000
        self.assertFalse(o.on)

    def test_triggers_in_overload(self):
        win = window()
        tr = win.engine.triggers
        p = win.params
        try:
            for n in (8, 10, 13):
                p.set(f"t{n}.on", True)
            tr.overload = True
            for n in (8, 10, 13):
                self.assertFalse(tr.on(n))
            self.assertAlmostEqual(tr.sens(3), p["t3.sens"] / 200.0)
            before = tr.counts[8]
            tr.fire(8, time.perf_counter())
            self.assertEqual(tr.counts[8], before)
        finally:
            tr.overload = False
        self.assertTrue(tr.on(8))

    def test_beat_by_bass_in_overload(self):
        win = window()
        eng = win.engine
        got = []
        old = eng.beat.push
        eng.beat.push = lambda a, b, now: got.append((a, b))
        try:
            eng.overload.on = True
            eng._process(sine(0.5)[:, :2], time.perf_counter())
            f = eng.features
            self.assertEqual(got[-1], (f.bass_flux, f.bass_flux))
        finally:
            eng.overload.on = False
            eng.beat.push = old

    def test_limiter(self):
        import numpy as np
        from smena.audio.clip import SoftLimiter, shelves
        lim = SoftLimiter()
        out = np.concatenate([lim.process(sine(1.5, k=k, clip=False)) for k in range(40)])
        ceil = 10 ** (-1 / 20)
        self.assertLessEqual(float(np.abs(out).max()), ceil + 1e-6)
        self.assertEqual(shelves(np.abs(out[:, 0]) >= np.abs(out).max() - 1e-6), 0)   # без «полок»
        lim2 = SoftLimiter()
        quiet = sine(0.3, clip=False)
        self.assertTrue(np.allclose(lim2.process(quiet), quiet))

    def test_gain_in(self):
        import numpy as np
        win = window()
        eng = win.engine
        try:
            win.sound_tab.gain.set_value(-12.0)
            self.assertAlmostEqual(eng.gain_db, -12.0)
            x = sine(0.5)
            y = eng._input(x, time.perf_counter())
            db = 20 * np.log10(np.abs(y).max() / np.abs(x).max())
            self.assertAlmostEqual(db, -12.0, places=3)
            self.assertEqual(win.settings["gain_in"], -12.0)
        finally:
            win.sound_tab.gain.set_value(0.0)


class ProjectorTests(unittest.TestCase):
    """Файл 15: ПРОЕКТОР — коррекция только на выход, площадки, REC без коррекции."""

    def test_projector_math(self):
        import numpy as np
        from smena.render import projector as pj
        c = np.array([[0.0, 0.25, 0.5], [0.7, 0.9, 1.0]])
        d = pj.defaults()
        self.assertTrue(np.allclose(pj.apply_np(c, d), c))
        self.assertTrue(pj.neutral(d))
        d["black"] = -30.0
        self.assertAlmostEqual(float(pj.apply_np(np.array([0.25]), d)[0]), 0.0)
        d = pj.defaults()
        d["con"], d["on"] = 60.0, False
        self.assertTrue(np.allclose(pj.apply_np(c, d), c))
        self.assertIsNone(None if pj.neutral(d) else 1)

    def test_shader_matches_numpy(self):
        """FS_WARP с ПРОЕКТОРОМ: нули — кадр как есть; ЧЁРНОЕ −30 — тёмное в 0 (окно вывода), REC — без коррекции."""
        import numpy as np
        from smena.render import projector as pj
        win = window()
        wait_gl(win)
        gl = win.view.gl
        r = gl.renderer
        gl.makeCurrent()
        try:
            W, H = r.size
            r.color.write(np.full((H, W, 4), 64, np.uint8).tobytes())          # серое 0.25
            from smena.render.mapping import Mapping
            m = Mapping(99)
            r.output(m, 1.0)
            base = np.frombuffer(r.out_fbo.read(components=3), np.uint8).reshape(H, W, 3)[H // 2, W // 2]
            d = pj.defaults()
            r.output(m, 1.0, cc=pj.uniforms(d))
            same = np.frombuffer(r.out_fbo.read(components=3), np.uint8).reshape(H, W, 3)[H // 2, W // 2]
            self.assertTrue(np.all(np.abs(base.astype(int) - same.astype(int)) <= 1))
            d["black"] = -30.0
            r.output(m, 1.0, cc=pj.uniforms(d))
            dark = np.frombuffer(r.out_fbo.read(components=3), np.uint8).reshape(H, W, 3)[H // 2, W // 2]
            self.assertTrue(np.all(dark <= 1), dark)
            self.assertEqual(gl.ctx.error, "GL_NO_ERROR")
        finally:
            gl.doneCurrent()

    def test_rec_without_correction(self):
        from smena.render import projector as pj
        win = window()
        wait_gl(win)
        calls = []
        r = win.view.gl.renderer
        old_out, old_tick = r.output, win.recorder.tick
        r.output = lambda m, g, use_mask=True, cc=None: calls.append(("out", cc))
        win.recorder.tick = lambda rr, now: calls.append(("rec", None))
        saved = dict(win.output_tab.proj.d)
        try:
            win.output_tab.proj.d.update(pj.defaults(), con=40.0)
            win.recorder.active = True
            win.after_render(r)
            self.assertEqual([c[0] for c in calls[:3]], ["out", "rec", "out"])
            self.assertIsNone(calls[0][1])                   # REC — кадр до ПРОЕКТОРА
            self.assertIsNotNone(calls[2][1])                # окно вывода — с коррекцией
        finally:
            win.recorder.active = False
            r.output, win.recorder.tick = old_out, old_tick
            win.output_tab.proj.d = saved

    def test_venues(self):
        from smena.render import projector as pj
        win = window()
        pr = win.output_tab.proj
        name = "_test_площадка_092"
        m = win.mapping
        nodes = [list(n) for n in m.nodes]
        try:
            pr.d.update(con=18.0, black=-6.0, gam=1.2, sat=10.0, on=True)
            pj.save_venue(name, pr.d)
            self.assertIn(name, pj.venues())
            pr.zero()
            self.assertEqual(pr.d["con"], 0.0)
            self.assertTrue(pr.dirty)
            pr.select(name)
            self.assertEqual((pr.d["con"], pr.d["black"], pr.d["gam"], pr.d["sat"], pr.d["on"]),
                             (18.0, -6.0, 1.2, 10.0, True))
            self.assertFalse(pr.dirty)
            self.assertEqual(pr.knobs["con"].value, 18.0)
            self.assertEqual([list(n) for n in m.nodes], nodes)  # геометрия не тронута
            self.assertIn("контр. +18", win.output_tab.state_line.text())
            pr.knobs["con"].set_value(25.0)
            self.assertTrue(pr.dirty)
            self.assertIn(" *", pr.venues.currentText())
            pr.select("_нет_такой_площадки")                     # нет файла — не падать, ручки как были
            self.assertEqual(pr.d["con"], 25.0)
            win.params.reset_scene()                              # СБРОС сцены ПРОЕКТОР не трогает
            self.assertEqual(pr.d["con"], 25.0)
        finally:
            pj.delete_venue(name)
            pr.select(pj.NONE_VENUE)
        self.assertTrue(pj.neutral(pr.d))
        self.assertIsNone(win.output_tab.cc())

    def test_panels_remember(self):
        win = window()
        ot = win.output_tab
        ot.geom_panel.set_open(True, animate=False)
        self.assertTrue(win.settings["out_geom_open"])
        ot.geom_panel.set_open(False, animate=False)
        self.assertFalse(win.settings["out_geom_open"])


if __name__ == "__main__":
    unittest.main()
