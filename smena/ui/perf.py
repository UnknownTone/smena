"""0.9.2 п. 11–12: видеокарта, питание и профили качества — связка с главным окном.

Профиль (ПОЛНЫЙ / СРЕДНИЙ / ЛЁГКИЙ) задаёт размер рендера при РЕНДЕР «авто», потолок элементов, тяжёлые
эффекты, ограничение кадров и подгрузку фото. Размер, выбранный руками, профиль не трогает. При первом
запуске (в настройках нет `quality`) — замер 4 с в ПОЛНОМ с тяжёлыми эффектами. Автоснижение (галочка АВТО) —
на смене фото и не во время REC. Сообщения — через журнал (`engine.log_event`) в окно статуса."""
import logging
import time

from smena import gpu, quality

log = logging.getLogger("smena.perf")

POWER_EVERY = 10.0         # с — проверка питания
WARN_EVERY = 240.0         # с — повтор предупреждений (встроенная карта, батарея)
SLOW_EVERY = 60.0          # с — «видеокарта не успевает» (размер вручную или идёт REC)


def size_text(s):
    return f"{s[0]}×{s[1]}"


class PerfControl:
    def __init__(self, win):
        self.win = win
        s = win.settings
        self.key = s.v.get("quality") if s.v.get("quality") in quality.PROFILES else "full"
        self.need_bench = s.v.get("quality") not in quality.PROFILES
        self.auto = bool(s.v.get("quality_auto", True))
        rs = s.v.get("render_size", "auto")
        if self.need_bench and rs == [1920, 1080]:      # до 0.9.2 это был просто размер по умолчанию
            rs = "auto"
        self.manual = tuple(rs) if isinstance(rs, (list, tuple)) else None
        self.size = self.manual or quality.get(self.key).size
        self.reduced = False
        self.scale = quality.AutoScale()
        self.pending = None                 # размер, ждущий смены фото
        self._change = None
        self.bench = None
        self.bench_fps = None
        self.state = None                   # gpu.State после GL
        self.battery = None
        self._power_t = self._weak_t = self._bat_t = self._slow_t = -1e9
        self._frames = 0

    # ------------------------------------------------------------- профиль
    @property
    def profile(self):
        return quality.get(self.key)

    def apply(self, log_it=False):
        """Применить профиль к сцене, таймеру и вкладкам (размер — отдельно)."""
        w, pr = self.win, self.profile
        c = w.clock
        c.gran_cap, c.heavy, c.need_offsets = pr.gran, pr.heavy, pr.need
        if hasattr(w, "gl_timer"):
            w.gl_timer.setInterval(33 if pr.fps <= 30 else 16)
        if hasattr(w, "effects_tab"):
            w.effects_tab.set_profile(pr)
        if hasattr(w, "output_tab"):
            w.output_tab.sync_quality()
        if log_it:
            w.engine.log_event(f"профиль качества: {pr.name}")

    def set_profile(self, key):
        """Кнопка профиля: размер рендера снова «авто» (повторное нажатие того же — тоже вернуть «авто»)."""
        self.key = key
        self._save("quality", key)
        self.set_manual(None, log_it=False)
        self.apply(log_it=True)

    def set_auto(self, on):
        self.auto = bool(on)
        self._save("quality_auto", self.auto)
        if not on and self.reduced:
            self._resize(self.profile.size)

    def set_manual(self, size, log_it=True):
        """РЕНДЕР: размер руками или None — «авто» (по профилю)."""
        self.manual = tuple(size) if size else None
        self._save("render_size", list(self.manual) if self.manual else "auto")
        self.scale.reset()
        self.pending = None
        self._resize(self.manual or self.profile.size)
        if log_it:
            self.win.engine.log_event(f"рендер: {size_text(self.size)}" + (" (вручную)" if self.manual else " (авто)"))
        if hasattr(self.win, "output_tab"):
            self.win.output_tab.sync_quality()

    def _resize(self, size):
        self.size = tuple(size)
        top = self.manual or self.profile.size
        self.reduced = self.size[0] * self.size[1] < top[0] * top[1]
        self.win.set_render_size(self.size)

    def _save(self, k, v):
        s = self.win.settings
        s[k] = v
        s.save()

    def status_line(self):
        r = (f"рендер {size_text(self.size)} (вручную)" if self.manual else
             f"рендер авто {size_text(self.size)}" + (" (снижен)" if self.reduced else ""))
        return f"профиль: {self.profile.name} · {r}"

    def gpu_line(self):
        return f"видеокарта: {self.state.name}" if self.state and self.state.name else ""

    # ------------------------------------------------------------- видеокарта
    def gl_ready(self, renderer):
        w = self.win
        ctx = getattr(w.view.gl, "ctx", None)
        vendor = ctx.info.get("GL_VENDOR", "") if ctx else ""
        self.state = gpu.diagnose(renderer, vendor)
        # 0.9.5: в статус — только та, что рисует; список адаптеров DXGI — лишь в файл журнала
        for a in self.state.adapters:
            log.info("адаптер: %s%s", a.text(), " — программный" if a.software else "")
        w.engine.log_event(f"видеокарта: {self.state.name or renderer}")
        self.battery = gpu.on_battery()
        w.engine.log_event("питание: " + {True: "от батареи", False: "от сети", None: "не известно"}[self.battery])
        w.output_tab.set_gpu(self.state)
        if self.need_bench and not __import__("os").environ.get("SMENA_SMOKE"):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1500, self.start_bench)

    def switch_to_strong(self):
        """Кнопка на ВЫВОДЕ: прописать «высокая производительность» и перезапуститься."""
        import sys
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMessageBox
        w = self.win
        if w.recorder.active or w.output_win:
            what = "идёт запись" if w.recorder.active else "открыто окно вывода"
            if QMessageBox.question(w, "SMENA", f"Сейчас {what}. Перезапустить программу?") != QMessageBox.Yes:
                return False
        try:
            paths = gpu.prefer_strong()
        except Exception as e:                 # noqa: BLE001
            w.engine.log_event(f"видеокарта: не удалось переключить — {e}")
            return False
        w.engine.log_event("видеокарта: мощная прописана для " + ", ".join(p.name for p in paths) + " — перезапуск")
        if w.recorder.active:
            w.recorder.stop()
        args = sys.argv[1:] if getattr(sys, "frozen", False) else ["-m", "smena", *sys.argv[1:]]
        if QProcess.startDetached(sys.executable, args):
            w.close()
        return True

    # ------------------------------------------------------------- замер
    def start_bench(self):
        """Замер BENCH_S секунд в ПОЛНОМ с тяжёлыми эффектами (кнопка «Замерить заново» — тоже сюда)."""
        if self.bench:
            return
        w = self.win
        self._saved = (self.key, self.manual)
        self.key = "full"
        self.apply()
        w.clock.bench = True
        self._resize(quality.PROFILES["full"].size)
        self.bench = quality.Bench(time.perf_counter())
        self._frames = w.view.gl.frames
        w.engine.log_event("профиль качества: замер видеокарты 4 с…")

    def _bench_done(self):
        w = self.win
        fps, p95 = self.bench.result()
        self.bench = None
        w.clock.bench = False
        self.bench_fps = fps
        self.need_bench = False
        self.key, self.manual = quality.pick(fps), self._saved[1]
        self._save("quality", self.key)
        self._save("render_size", list(self.manual) if self.manual else "auto")
        self.apply()
        self._resize(self.manual or self.profile.size)
        w.engine.log_event(f"профиль качества: {self.profile.name} (замер {fps:.0f} fps, 95 % кадров ≥ {p95:.0f} fps)")

    # ------------------------------------------------------------- такт
    def frame(self, now):
        """Каждый кадр: замер; отложенный размер — на смене фото."""
        w = self.win
        if self.bench:
            g = w.view.gl.frames
            if g != self._frames:
                self._frames = g
                if self.bench.frame(now):
                    self._bench_done()
            elif now - self.bench.t0 > quality.BENCH_S + 2:      # окно не рисуется (за краем экрана)
                self._bench_done()
            return
        ch = w.clock.change_beat
        if self.pending and ch != self._change and not w.recorder.active:
            size, self.pending = self.pending, None
            self._resize(size)
            w.engine.log_event((f"⚠ рендер снижен до {size_text(size)} — видеокарта не успевает" if self.reduced
                                else f"рендер возвращён: {size_text(size)}"))
        self._change = ch

    def second(self, now, fps):
        """Раз в секунду: автоснижение, питание, повтор предупреждений."""
        w = self.win
        if self.bench:
            return
        pr = self.profile
        if getattr(w, "playing", True) and fps >= 1.0:          # 0 — окно не рисуется (свёрнуто, за краем)
            if self.manual is None and self.auto and not w.recorder.active:
                want = self.scale.update(fps, pr.fps, self.pending or self.size, pr.size, now)
                if want:
                    self.pending = want
            elif fps < pr.fps * 0.8 and now - self._slow_t >= SLOW_EVERY:
                self._slow_t = now
                w.engine.log_event(f"⚠ видеокарта не успевает: {fps:.0f} fps из {pr.fps}")
        if now - self._power_t >= POWER_EVERY:
            self._power_t = now
            bat = gpu.on_battery()
            if bat and (not self.battery or now - self._bat_t >= WARN_EVERY):
                self._bat_t = now
                w.engine.log_event("⚠ подключите питание — на батарее Windows снижает частоты и может переключить "
                                   "на встроенную видеокарту")
            elif self.battery and bat is False:
                w.engine.log_event("питание: от сети")
            self.battery = bat
        st = self.state
        if st and st.weak and now - self._weak_t >= WARN_EVERY:
            self._weak_t = now
            w.engine.log_event(f"⚠ визуал на встроенной видеокарте — переключить на {st.strong.name}: вкладка ВЫВОД")
