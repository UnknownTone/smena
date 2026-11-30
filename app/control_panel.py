"""Панель управления фото-VJ (customtkinter). Работает в своём потоке,
с движком общается через Params: значения ползунков + очередь команд."""
import time
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from audio_analyzer import AudioAnalyzer
from params import DEFAULTS, EFFECTS, Params

ACCENT = "#ff6a3d"
GREEN = "#3ddc97"
BG_DARK = "#1a1a1a"

SWITCH_OPTS = {"Авто": 0, "1": 1, "2": 2, "4": 4, "8": 8, "16": 16, "32": 32}
TRANS_OPTS = {"Авто": 0.0, "¼": 0.25, "½": 0.5, "1": 1.0, "2": 2.0, "4": 4.0}
MODES = ["Кадр", "Зеркало", "Сетка"]
ORDERS = {"Случайно": "random", "По порядку": "sequential"}


def key_of(d, v):
    return next((k for k, x in d.items() if x == v), next(iter(d)))


class ControlPanel:
    def __init__(self, vj, params: Params):
        self.vj, self.P = vj, params
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        self.root = ctk.CTk()
        self.root.title("Photo VJ — управление")
        self.root.geometry("460x900+20+20")
        self.root.minsize(420, 700)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.bind("<KeyPress-t>", lambda e: self.P.send("tap"))
        self.sliders = {}       # ключ -> (slider, label со значением)
        self._note, self._note_until = "", 0.0
        self.devices = []

        self._build_status()
        tabs = ctk.CTkTabview(self.root, height=520)
        tabs.pack(fill="both", expand=True, padx=10, pady=(4, 0))
        self._build_effects(tabs.add("Эффекты"))
        self._build_photos(tabs.add("Фото"))
        self._build_scene(tabs.add("Сцена"))
        self._build_output(tabs.add("Вход/выход"))
        self._build_presets()

    # ---------------------------------------------------------- виджеты-хелперы
    def _slider(self, parent, key, label, lo, hi, fmt="{:.2f}", steps=None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=3)
        head = ctk.CTkFrame(row, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text=label, anchor="w").pack(side="left")
        val = ctk.CTkLabel(head, text=fmt.format(self.P[key]), text_color="gray70", width=50,
                           anchor="e")
        val.pack(side="right")

        def changed(v):
            self.P[key] = float(v)
            val.configure(text=fmt.format(float(v)))
        s = ctk.CTkSlider(row, from_=lo, to=hi, command=changed, number_of_steps=steps,
                          progress_color=ACCENT, button_color=ACCENT)
        s.set(self.P[key])
        s.pack(fill="x")
        self.sliders[key] = (s, val, fmt)

    def _switch(self, parent, key, text, on_change=None):
        sw = ctk.CTkSwitch(parent, text=text, progress_color=ACCENT,
                           command=lambda: (self.P.__setitem__(key, bool(sw.get())),
                                            on_change and on_change()))
        sw.select() if self.P[key] else sw.deselect()
        sw.pack(anchor="w", pady=4)
        return sw

    def _section(self, parent, text):
        ctk.CTkLabel(parent, text=text, font=ctk.CTkFont(size=13, weight="bold"),
                     anchor="w").pack(fill="x", pady=(10, 2))

    # ---------------------------------------------------------------- статус
    def _build_status(self):
        top = ctk.CTkFrame(self.root, corner_radius=12)
        top.pack(fill="x", padx=10, pady=10)

        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(10, 0))
        self.bpm_lbl = ctk.CTkLabel(row, text="---.-", font=ctk.CTkFont(size=40, weight="bold"))
        self.bpm_lbl.pack(side="left")
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", padx=10)
        ctk.CTkLabel(info, text="BPM", text_color="gray60", anchor="w").pack(anchor="w")
        self.bpm_src = ctk.CTkLabel(info, text="авто", text_color="gray60", anchor="w")
        self.bpm_src.pack(anchor="w")

        beats = ctk.CTkFrame(row, fg_color="transparent")
        beats.pack(side="right")
        self.beat_boxes = []
        for i in range(4):
            b = ctk.CTkFrame(beats, width=26, height=26, corner_radius=6, fg_color="gray20")
            b.pack(side="left", padx=3)
            self.beat_boxes.append(b)

        self.meter = tk.Canvas(top, height=78, bg=BG_DARK, highlightthickness=0)
        self.meter.pack(fill="x", padx=12, pady=8)

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.pack(fill="x", padx=12, pady=(0, 6))
        for text, cmd, w in (("TAP (T)", ("tap",), 80), ("×2", ("bpm_scale", 2.0), 44),
                             ("÷2", ("bpm_scale", 0.5), 44), ("Авто", ("bpm_auto",), 60),
                             ("Сильная доля", ("downbeat",), 110)):
            ctk.CTkButton(btns, text=text, width=w, command=lambda c=cmd: self.P.send(*c),
                          fg_color="gray25", hover_color="gray35").pack(side="left", padx=2)

        self._slider(top, "sync_ms", "Сдвиг бита, мс", -200, 200, "{:+.0f}", steps=40)
        self.sliders["sync_ms"][0].master.pack_configure(padx=12, pady=(0, 6))

        self.status_lbl = ctk.CTkLabel(top, text="", text_color="gray60", anchor="w",
                                       justify="left", wraplength=400)
        self.status_lbl.pack(fill="x", padx=12, pady=(0, 8))

    # -------------------------------------------------------------- эффекты
    def _build_effects(self, tab):
        box = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        box.pack(fill="both", expand=True)
        for key, (_, label, lo, hi) in EFFECTS.items():
            self._slider(box, key, label, lo, hi)
            if key == "fx":
                ctk.CTkFrame(box, height=2, fg_color="gray25").pack(fill="x", pady=6)

        def reset():
            for k in EFFECTS:
                self.P[k] = DEFAULTS[k]
            self.sync_widgets()
        ctk.CTkButton(box, text="Сбросить эффекты", command=reset, fg_color="gray25",
                      hover_color="gray35").pack(pady=10)

    # ----------------------------------------------------------------- фото
    def _build_photos(self, tab):
        self._section(tab, "Папка")
        self.folder_lbl = ctk.CTkLabel(tab, text="", anchor="w", justify="left", wraplength=380)
        self.folder_lbl.pack(fill="x")
        ctk.CTkButton(tab, text="Выбрать папку…", command=self.pick_folder).pack(anchor="w", pady=4)

        self._section(tab, "Смена фото каждые N долей")
        self.switch_seg = ctk.CTkSegmentedButton(
            tab, values=list(SWITCH_OPTS), selected_color=ACCENT,
            command=lambda v: self.P.__setitem__("switch_every", SWITCH_OPTS[v]))
        self.switch_seg.set(key_of(SWITCH_OPTS, self.P["switch_every"]))
        self.switch_seg.pack(fill="x")

        self._section(tab, "Длина перехода, долей")
        self.trans_seg = ctk.CTkSegmentedButton(
            tab, values=list(TRANS_OPTS), selected_color=ACCENT,
            command=lambda v: self.P.__setitem__("trans_beats", TRANS_OPTS[v]))
        self.trans_seg.set(key_of(TRANS_OPTS, self.P["trans_beats"]))
        self.trans_seg.pack(fill="x")

        self._section(tab, "Порядок")
        self.order_seg = ctk.CTkSegmentedButton(
            tab, values=list(ORDERS), selected_color=ACCENT,
            command=lambda v: self.P.send("order", ORDERS[v]))
        self.order_seg.set(key_of(ORDERS, self.P["order"]))
        self.order_seg.pack(fill="x")

        ctk.CTkFrame(tab, height=2, fg_color="gray25").pack(fill="x", pady=12)
        ctk.CTkButton(tab, text="Следующее фото  ▶", height=40, fg_color=ACCENT,
                      hover_color="#e0552b", command=lambda: self.P.send("next")).pack(fill="x")
        self.freeze_sw = self._switch(tab, "freeze", "Заморозить (не менять фото)")
        self.photo_lbl = ctk.CTkLabel(tab, text="", text_color="gray60", anchor="w")
        self.photo_lbl.pack(fill="x", pady=4)

    def pick_folder(self):
        d = filedialog.askdirectory(initialdir=str(self.vj.folder), title="Папка с фотографиями")
        if d:
            self.P.send("folder", d)

    # ---------------------------------------------------------------- сцена
    def _build_scene(self, tab):
        self._section(tab, "Режим кадра")
        self.mode_seg = ctk.CTkSegmentedButton(
            tab, values=MODES, selected_color=ACCENT,
            command=lambda v: self.P.send("mode", MODES.index(v)))
        self.mode_seg.set(MODES[0])
        self.mode_seg.pack(fill="x")
        self.auto_sw = self._switch(tab, "auto_mode", "Авто-смена режимов на пиках")
        self.drop_sw = self._switch(tab, "drop_react", "Реакция на дроп (вспышка + смена)")
        self.hud_sw = self._switch(tab, "hud", "HUD в окне визуала")

        ctk.CTkFrame(tab, height=2, fg_color="gray25").pack(fill="x", pady=12)
        self.black_btn = ctk.CTkButton(tab, text="Затемнение (blackout)", height=44,
                                       fg_color="gray25", hover_color="gray35",
                                       command=self.toggle_blackout)
        self.black_btn.pack(fill="x")

    def toggle_blackout(self):
        self.P["blackout"] = not self.P["blackout"]

    # --------------------------------------------------------- вход / выход
    def _build_output(self, tab):
        self._section(tab, "Звук: откуда слушать")
        ctk.CTkLabel(tab, text="🔊 — то, что играет в колонки/выход карты (foobar, Traktor)\n"
                               "🎤 — вход звуковой карты", text_color="gray60",
                     anchor="w", justify="left").pack(fill="x")
        self.dev_combo = ctk.CTkComboBox(tab, values=["По умолчанию (колонки)"],
                                         command=self.pick_device, state="readonly")
        self.dev_combo.set("По умолчанию (колонки)")
        self.dev_combo.pack(fill="x", pady=4)
        ctk.CTkButton(tab, text="Обновить список", command=self.refresh_devices,
                      fg_color="gray25", hover_color="gray35").pack(anchor="w")

        self._section(tab, "Вывод изображения")
        self.mon_combo = ctk.CTkComboBox(tab, values=[], state="readonly")
        self.mon_combo.pack(fill="x", pady=4)
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x")
        ctk.CTkButton(row, text="На весь монитор", command=self.go_fullscreen,
                      fg_color=ACCENT, hover_color="#e0552b").pack(side="left", padx=(0, 4))
        ctk.CTkButton(row, text="В окно", command=lambda: self.P.send("output", None),
                      fg_color="gray25", hover_color="gray35").pack(side="left")
        ctk.CTkLabel(tab, text="В окне визуала: F — полный экран, Esc — выход",
                     text_color="gray60", anchor="w").pack(fill="x", pady=6)

        self.refresh_devices()
        self.refresh_monitors()

    def refresh_devices(self):
        try:
            self.devices = AudioAnalyzer.list_devices()
        except Exception as e:
            self.devices = []
            self.note(f"Не удалось получить устройства: {e}")
        self.dev_combo.configure(values=["По умолчанию (колонки)"] + [n for _, n in self.devices])

    def pick_device(self, name):
        dev = next((i for i, n in self.devices if n == name), None)
        self.P.send("device", dev)

    def refresh_monitors(self):
        mons = self.vj.list_monitors()
        self.mon_names = [f"Монитор {i + 1}: {w}×{h}" + (" (основной)" if x == 0 and y == 0 else "")
                          for i, (x, y, w, h) in enumerate(mons)]
        self.mon_combo.configure(values=self.mon_names)
        self.mon_combo.set(self.mon_names[-1])   # обычно проектор — последний

    def go_fullscreen(self):
        self.refresh_monitors() if self.mon_combo.get() not in self.mon_names else None
        self.P.send("output", self.mon_names.index(self.mon_combo.get()))

    # -------------------------------------------------------------- пресеты
    def _build_presets(self):
        bar = ctk.CTkFrame(self.root, corner_radius=12)
        bar.pack(fill="x", padx=10, pady=10)
        ctk.CTkLabel(bar, text="Пресет", font=ctk.CTkFont(weight="bold")).pack(side="left",
                                                                                padx=(12, 6))
        self.preset_combo = ctk.CTkComboBox(bar, values=Params.preset_names(), width=170,
                                            command=self.load_preset)
        self.preset_combo.set("")
        self.preset_combo.pack(side="left", pady=10)
        ctk.CTkButton(bar, text="Сохранить", width=90, command=self.save_preset,
                      fg_color="gray25", hover_color="gray35").pack(side="left", padx=6)

    def save_preset(self):
        name = self.preset_combo.get().strip()
        if not name:
            dlg = ctk.CTkInputDialog(text="Название пресета:", title="Сохранить пресет")
            name = (dlg.get_input() or "").strip()
        if not name:
            return
        name = "".join(c for c in name if c not in '\\/:*?"<>|')
        self.P.save_preset(name)
        self.preset_combo.configure(values=Params.preset_names())
        self.preset_combo.set(name)
        self.note(f"Пресет «{name}» сохранён")

    def load_preset(self, name):
        try:
            self.P.load_preset(name)
        except Exception as e:
            self.note(f"Не удалось загрузить пресет: {e}")
            return
        self.P.send("order", self.P["order"])
        self.sync_widgets()

    def sync_widgets(self):
        """Привести виджеты к значениям в Params (после пресета/горячих клавиш)."""
        for key, (s, val, fmt) in self.sliders.items():
            if abs(s.get() - self.P[key]) > 1e-6:
                s.set(self.P[key])
                val.configure(text=fmt.format(self.P[key]))
        for sw, key in ((self.freeze_sw, "freeze"), (self.auto_sw, "auto_mode"),
                        (self.drop_sw, "drop_react"), (self.hud_sw, "hud")):
            if bool(sw.get()) != bool(self.P[key]):
                sw.select() if self.P[key] else sw.deselect()
        self.switch_seg.set(key_of(SWITCH_OPTS, self.P["switch_every"]))
        self.trans_seg.set(key_of(TRANS_OPTS, self.P["trans_beats"]))
        self.order_seg.set(key_of(ORDERS, self.P["order"]))

    # ------------------------------------------------------- живое обновление
    def tick(self):
        vj, a = self.vj, self.vj.audio
        if not vj.running:
            self.root.destroy()
            return

        self.bpm_lbl.configure(text=f"{a.bpm:5.1f}" if a.bpm > 0 else "---.-")
        self.bpm_src.configure(text="ручной" if a.manual_bpm > 0 else
                               f"авто · {min(a.confidence, 1) * 100:.0f}%")
        pos = vj.beat_total % 4
        hot = a.bpm > 0 and vj.phase < 0.25
        for i, b in enumerate(self.beat_boxes):
            color = (ACCENT if i == 0 else GREEN) if (i == pos and hot) else \
                    ("gray35" if i == pos else "gray20")
            b.configure(fg_color=color)

        self._draw_meters(a, vj)

        if a.error:
            st = f"Ошибка звука: {a.error}"
        elif vj.message:
            st = vj.message
        elif a.silent:
            st = f"Тишина · {a.device_name}"
        else:
            st = f"{a.device_name} · бочек {a.kick_count} · дропов {a.drop_count}"
        if time.time() < self._note_until:
            st = self._note
        self.status_lbl.configure(text=f"{st}\n{vj.fps:.0f} fps")

        self.folder_lbl.configure(text=f"{vj.folder}  ·  {vj.photo_count} фото")
        self.photo_lbl.configure(text=f"Сейчас: {vj.photo_name}")
        if self.mode_seg.get() != MODES[vj.mode]:
            self.mode_seg.set(MODES[vj.mode])
        self.black_btn.configure(fg_color="#b3261e" if self.P["blackout"] else "gray25",
                                 text="ЗАТЕМНЕНО — нажмите, чтобы вернуть" if self.P["blackout"]
                                 else "Затемнение (blackout)")
        self.sync_widgets()
        self.root.after(33, self.tick)

    def _draw_meters(self, a, vj):
        c = self.meter
        c.delete("all")
        w = max(c.winfo_width(), 100)
        items = (("Бас", a.bass), ("Середина", a.mid), ("Верх", a.high),
                 ("Энергия", a.energy), ("Сцена", a.energy_slow))
        bar_h, gap, lx = 11, 4, 72
        for i, (name, v) in enumerate(items):
            y = 4 + i * (bar_h + gap)
            c.create_text(4, y + bar_h / 2, text=name, anchor="w", fill="#9a9a9a",
                          font=("Segoe UI", 9))
            c.create_rectangle(lx, y, w - 30, y + bar_h, fill="#2a2a2a", width=0)
            col = ACCENT if i == 4 else GREEN
            c.create_rectangle(lx, y, lx + (w - 30 - lx) * max(0.0, min(v, 1.0)), y + bar_h,
                               fill=col, width=0)
        r = 9 + 5 * vj.kick           # точка «бочка»
        c.create_oval(w - 15 - r, 39 - r, w - 15 + r, 39 + r,
                      fill=ACCENT if vj.kick > 0.3 else "#333333", width=0)

    def note(self, text, secs=3.0):
        self._note, self._note_until = text, time.time() + secs

    def quit(self):
        self.P.send("quit")

    def run(self):
        self.root.after(100, self.tick)
        self.root.mainloop()
