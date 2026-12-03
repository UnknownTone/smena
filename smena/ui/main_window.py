"""Главное окно SMENA: верхняя панель в одну линию (SMENA, VOL OUT, ЗАДЕРЖКА / FX / RUN FX, ⏮ ПУСК/СТОП, ИНВЕРСИЯ,
◀ счётчик ▶, BPM, HUD, SAVE, REC; 0.9.5: источник и TAP / RESET — только на вкладке ЗВУК), видоискатель, экран
с вкладками, фейдербанк под катом внизу.
Таймер 30 Гц обновляет индикаторы, 60 Гц — сцену и превью; после кадра — выходной проход (HDMI), запись REC.

Клавиши: Пробел — пуск / стоп, ← → — фото, Home — к первому фото, T — tap, H — HUD, B — фейдербанк,
M — беззвучно, Ctrl+S — SAVE, Ctrl+Z / Ctrl+Y — отмена / повтор действия, Ctrl+R — перечитать тему.
"""
import logging
import os
import time

from PySide6.QtCore import QByteArray, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget)

from smena import VERSION
from smena.perfmon import MON
from smena.render.mapping import Mapping
from smena.render.recorder import Recorder
from smena.scene.actions import Actions
from smena.scene.assets import AssetLoader
from smena.scene.clock import MasterClock
from smena.scene.modulation import Modulation, ModView, Overlay
from smena.triggers_table import TRIGGERS
from smena.ui.body import Lid, TinBody
from smena.ui.instruments import StatusScope
from smena.ui.shutter import Shutter
from smena.ui.faderbank import GlobalBank, TriggerBank
from smena.ui.tabs.effects import EffectsTab
from smena.ui.tabs.faders import FadersTab, PatchLayer
from smena.ui.tabs.log import LogTab
from smena.ui.tabs.output import OutputTab
from smena.ui.tabs.photos import PhotosTab
from smena.ui.tabs.presets import PresetsTab
from smena.ui.tabs.triggers import TriggersTab
from smena.ui.tabs.sound import SoundTab
from smena.ui.theme import THEME
from smena.ui.viewfinder import Viewfinder
from smena.ui.widgets import BeatIndicator, FrameCounter, Knob, PlateButton, Scanlines, ToggleSwitch

log = logging.getLogger("smena.ui")

BANK_H = 282
PRESET_LBL_W = 64                 # 0.9.5: ширина подписи пресета под SAVE (верхняя панель — в одну линию)
MIN_W, MIN_H = 1560, 900          # минимум окна (макет 1920×1080); меньше экран — app.fit_screen уменьшает масштаб
def status_prio(text, kind):
    """0.9.2: приоритет события в окне статуса (None — не показывать). Смену фото в показе не писать."""
    from smena.ui.instruments import StatusScope as S
    if text.startswith("смена фото") or text.startswith("мастер-клок"):
        return None
    if text.startswith("№"):                           # срабатывания триггеров (ручной ▶ — действие человека)
        return S.PRIO_TRIG
    if text.startswith("редактор"):
        return S.PRIO_EDITOR
    if kind in ("warn", "alarm"):
        return S.PRIO_WARN
    return S.PRIO_HUMAN


def status_kind(text):
    """Вид события для бегущей строки: rec / alarm / warn / info."""
    t = text.lower()
    if t.startswith("rec"):
        return "rec"
    if t.startswith("⚠"):
        return "warn"
    if "ошибк" in t or "не запуст" in t or "не удалось" in t:
        return "alarm"
    if "нет " in t or "тишина" in t or "предупр" in t:
        return "warn"
    return "info"


TAB_TIPS = {
    "ЗВУК": "Откуда звук, уровни полос, темп, эквалайзер и громкость.",
    "ФОТО": "Папка фото и кеша, подготовка фото, редактор элементов.",
    "ФЕЙДЕРЫ": "Как выглядит картинка и как меняются фото. Четыре LFO с проводами.",
    "ЭФФЕКТЫ": "12 приёмов из кино и видеоарта. У каждого кнопка и фейдер.",
    "ВЫВОД": "Окно на проектор, BLACKOUT, калибровка сеткой и маска.",
    "ПРЕСЕТЫ": "Сохранить и загрузить все ручки. SAVE наверху пишет в текущий пресет.",
    "ТРИГГЕРЫ": "20 каналов: что слышат, что делают, когда крутить. У каждого набора фото своя таблица.",
    "ЖУРНАЛ": "Что произошло: смены фото, срабатывания, сохранения, ошибки.",
}


def engrave(text, role="engrave"):
    lb = QLabel(text)
    lb.setProperty("role", role)
    return lb


def button(text, tip, fn=None, w=None, h=40, checkable=False, name=None):
    b = QPushButton(text)
    b.setToolTip(tip)
    b.setFocusPolicy(Qt.NoFocus)
    b.setCheckable(checkable)
    if w:
        b.setFixedWidth(w)
    b.setFixedHeight(h)
    if name:
        b.setObjectName(name)
    if fn:
        (b.toggled if checkable else b.clicked).connect(fn)
    return b


class CutHandle(QFrame):
    """Полоса «▲ ГЛОБАЛЬНЫЕ» над правым фейдербанком — клик раскрывает / прячет его."""
    clicked = Signal()

    def __init__(self, title, sub, key):
        super().__init__()
        self.setObjectName("CutHandle")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{title}: открыть или спрятать (клавиша {key}).")
        self.setFixedHeight(30)
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 2, 6, 2)
        self.arrow = engrave("▲", "engrave_red")
        h.addWidget(self.arrow)
        h.addWidget(engrave(title, "engrave_red"))
        grip = QFrame()
        grip.setFixedHeight(6)
        grip.setStyleSheet(f"background: {THEME.colors.get('olive', '#3e3c1c')}; border-radius: 3px;")
        h.addWidget(grip, 1)
        if sub:
            h.addWidget(engrave(sub, "engrave_dim"))
        self.arrow2 = engrave("▲", "engrave_red")
        h.addWidget(self.arrow2)

    def set_open(self, on):
        for a in (self.arrow, self.arrow2):
            a.setText("▼" if on else "▲")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


class MainWindow(QMainWindow):
    def __init__(self, app, settings, engine, params):  # noqa: C901
        super().__init__()
        self.app, self.settings, self.engine, self.params = app, settings, engine, params
        self.setWindowTitle(f"SMENA {VERSION}")
        self.setMinimumSize(800, 600)                    # окончательный минимум — _fit_top (по содержимому)
        self._device_ids = []
        from smena.tips import Descriptions
        from smena.ui.perf import PerfControl
        self.descriptions = Descriptions(settings.v.get("status_desc", "cycle"))   # 0.9.2: описания в статусе
        self.perf = PerfControl(self)                    # 0.9.2: профиль качества, видеокарта, питание
        size = self.perf.size
        self.mod = Modulation(params)
        self.overlay = Overlay(params, self.mod)
        self.mapping = Mapping(int(settings["output_monitor"]))
        self.recorder = Recorder(engine.log_event)
        self.output_win = None
        self._snap_t = 0.0
        self.loader = AssetLoader()
        self.mview = ModView(params, self.mod)            # сцена видит фейдеры с учётом проводов LFO
        self.clock = MasterClock(engine, self.mview, size, self.mod)
        if getattr(engine, "triggers", None) is not None:
            engine.triggers.ks_cap = lambda: self.mod.v("ks_max")     # 0.9.2: DRAG с проводом LFO
        self.clock.fill = bool(settings["photo_fill"])
        self.actions = Actions(self.clock, engine.triggers, self.mview)
        self.actions.loader = self.loader                 # №18: круглость элементов — из подгрузки
        self._flash_seen = {}

        body = TinBody(settings["prep_python"])           # жестяная коробка с вырезами
        self.body = body
        self.setCentralWidget(body)
        self.patch = PatchLayer(body, params)             # провода LFO поверх всего окна
        root = QVBoxLayout(body)
        root.setContentsMargins(42, 32, 42, 58)          # поля по краю коробки — снизу шире («от дна»)
        root.setSpacing(34)

        self.topbar = QFrame()                            # верхняя панель — тёмная плашка в вырезе жести
        self.topbar.setObjectName("TopBar")
        self.topbar.setAttribute(Qt.WA_StyledBackground)
        tb = self._top_bar()
        tb.setContentsMargins(0, 0, 0, 0)
        self._row1 = tb
        tbv = QVBoxLayout()                               # 0.3.1: второй ряд — сюда переезжают EQ / VOL и
        tbv.setContentsMargins(12, 7, 12, 7)              # ЗАДЕРЖКА / FX / RUN FX, если в один ряд не влезают
        tbv.setSpacing(4)
        tbv.addLayout(tb)
        self._row2w = QWidget()
        self._row2 = QHBoxLayout(self._row2w)
        self._row2.setContentsMargins(0, 0, 0, 0)
        self._row2.setSpacing(24)
        self._row2.addStretch(1)
        self._row2.addStretch(1)
        self._row2w.hide()
        tbv.addWidget(self._row2w)
        self.topbar.setLayout(tbv)
        root.addWidget(self.topbar)

        mid = QHBoxLayout()
        mid.setSpacing(44)
        left = QVBoxLayout()
        left.setSpacing(34)
        right = QVBoxLayout()
        right.setSpacing(34)
        self.view = Viewfinder(self.clock, self.loader, size)
        self.view.hud.show_hud = bool(settings["hud"])
        self.view.gl.ready.connect(self._gl_ready)
        self.view.gl.host = self
        from smena.ui.viewfinder import SideTab              # 0.9.2: ТИТРЫ — под катом слева, язычок, клавиша L
        self.titles_tab = SideTab("ТИТРЫ", self.toggle_titles)
        self.titles_tab.setToolTip("Титры поверх показа: картинка, логотип, афиша. Клик — открыть панель. Клавиша L.")
        self.view.set_side(self._overlay_panel(), tab=self.titles_tab, open_=bool(settings.v.get("titles_open")))
        left.addWidget(self.view, 1)

        screen = QFrame()
        screen.setObjectName("PipScreen")
        sv = QVBoxLayout(screen)
        sv.setContentsMargins(10, 8, 10, 10)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("ScreenTabs")
        self.sound_tab = SoundTab(self)
        self.faders_tab = FadersTab(self)
        self.effects_tab = EffectsTab(self)
        self.output_tab = OutputTab(self)
        self.presets_tab = PresetsTab(self)
        self.triggers_tab = TriggersTab(self)
        self.log_tab = LogTab(self)
        self.photos_tab = PhotosTab(self)      # сразу сканирует папку и ставит счётчик кадров
        self.photos_tab.setMinimumHeight(600)  # при поднятом правом банке — прокрутка вниз
        photos_scroll = QScrollArea()
        photos_scroll.setWidgetResizable(True)
        photos_scroll.setFrameShape(QFrame.NoFrame)
        photos_scroll.setWidget(self.photos_tab)
        sound_scroll = QScrollArea()                   # ЗВУК — с прокруткой (эквалайзер внизу)
        sound_scroll.setWidgetResizable(True)
        sound_scroll.setFrameShape(QFrame.NoFrame)
        self.sound_tab.devices.hide()              # 0.9.3 п. 7: видимый список устройств при вставке в прокрутку —
        sound_scroll.setWidget(self.sound_tab)     # Qt пишет «QFont::setPointSize: Point size <= 0 (-1)»
        self.sound_tab.devices.show()
        self.tabs.addTab(sound_scroll, "ЗВУК")
        self.tabs.addTab(photos_scroll, "ФОТО")
        self.tabs.addTab(self.faders_tab, "ФЕЙДЕРЫ")
        self.tabs.addTab(self.effects_tab, "ЭФФЕКТЫ")
        self.tabs.addTab(self.output_tab, "ВЫВОД")
        self.tabs.addTab(self.presets_tab, "ПРЕСЕТЫ")
        self.tabs.addTab(self.triggers_tab, "ТРИГГЕРЫ")
        self.tabs.addTab(self.log_tab, "ЖУРНАЛ")
        for name, tip in TAB_TIPS.items():
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == name:
                    self.tabs.setTabToolTip(i, tip)
        sv.addWidget(self.tabs)
        reset = QPushButton("↺")                         # сброс вкладки ФЕЙДЕРЫ — в строке вкладок (место по высоте)
        reset.setToolTip("Вернуть вкладку ФЕЙДЕРЫ к заводской: фейдеры, переключатели, LFO и провода. Банки и "
                         "таблица триггеров останутся как есть.")
        reset.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        reset.clicked.connect(self.faders_tab._reset)
        self.tabs.setCornerWidget(reset)
        self.tabs.currentChanged.connect(lambda i: reset.setVisible(self.tabs.widget(i) is self.faders_tab))
        import smena.ui.shutter as shutter_mod            # 0.2.1: оформление текста правил (настройка shutter_style)
        if settings.v.get("shutter_style") in shutter_mod.TEXT_STYLES:
            shutter_mod.TEXT_STYLE = settings.v["shutter_style"]
        self.shutter_w = Shutter(self.view)              # шторка с правилами — при первом открытии ВЫВОДА
        QTimer.singleShot(2500, self.shutter_w.prerender)  # 0.9.2: рисунок шторки — заранее, один раз
        self._shutter_done = False
        self.shutter_btn = PlateButton("down", w=46, h=20, parent=self.view)   # вызов шторки — сверху по центру
        self.shutter_btn.setToolTip("Шторка с правилами подключения и руководством. Ещё клик поднимает её.")
        self.shutter_btn.clicked.connect(self.toggle_shutter)
        self.shutter_w.closed.connect(lambda: self.shutter_btn.setIcon("down"))
        self.view.top_btn = self.shutter_btn
        self.tabs.currentChanged.connect(self._tab_changed)
        reset.setVisible(False)
        self.scan = Scanlines(screen) if settings["theme_effects"] else None
        screen.setMinimumWidth(600)
        right.addWidget(screen, 1)

        # два фейдербанка, у каждого своя крышка: левый — триггеры (под кадром), правый — глобальные (под консолью)
        self.lid_l = Lid(version=VERSION)
        self.lid_l.clicked.connect(lambda: self.toggle_bank("l"))
        from smena.bridge import Bridge
        self.bridge = Bridge(self)                         # мост к Claude (0.2), по тумблеру на вкладке ПРЕСЕТЫ
        self.status_scope = StatusScope()                  # мини-осциллограф статуса на крышке (0.2)
        self.status_scope.status = self._status_items
        from smena.tips import Tips
        self._tips = Tips()
        self.status_scope.tip = lambda: self._tips.next(self)
        self.status_scope.desc = self.descriptions.next
        self.status_scope.last = lambda: (f"последнее: {self.log_tab.last_change}"
                                          if self.log_tab.last_change else None)
        self.status_scope.clicked.connect(lambda: self.tabs.setCurrentWidget(self.log_tab))
        self.lid_l.set_scope(self.status_scope)
        self._ev_seen = 0
        self._last_trig = None
        self.bank_l = TriggerBank(params, self.patch)
        self.bank_l.setFixedHeight(BANK_H)
        self.bank_l.manual.connect(self.manual_trigger)
        self.lid_r = CutHandle("ОТСЕК УПРАВЛЕНИЯ", "", "N")
        self.lid_r.clicked.connect(lambda: self.toggle_bank("r"))
        self.bank_r = GlobalBank(params, self.patch)
        self.bank_r.setFixedHeight(BANK_H)
        self.lid_r.setFixedHeight(self.lid_l.height())
        for col, lid, bank in ((left, self.lid_l, self.bank_l), (right, self.lid_r, self.bank_r)):
            box = QVBoxLayout()                            # крышка вплотную к банку
            box.setSpacing(0)
            box.addWidget(lid)
            box.addWidget(bank)
            col.addLayout(box)
        mid.addLayout(left, 7)
        mid.addLayout(right, 4)
        root.addLayout(mid, 1)
        body.add_hole(self.topbar)
        body.add_hole(self.view)
        body.add_hole(screen)
        body.add_hole(self.lid_l, self.bank_l)
        body.add_hole(self.lid_r, self.bank_r)
        self.set_bank("l", bool(settings.v.get("bank_open_l", settings["bank_open"])))
        self.set_bank("r", bool(settings.v.get("bank_open_r", settings["bank_open"])))
        self.patch.raise_()
        if params.current:
            self._show_preset(params.current)

        params.changed.connect(self._param)
        self._param("sync_ms")
        # «звук» пресета (0.2): SAVE пишет EQ, громкость и темп; загрузка ставит их на место
        params.sound_get = self.sound_tab.sound_state
        params.sound_set = self.sound_tab.apply_sound
        if params.loaded_sound:                            # пресет загружен до окна (последний пресет при запуске)
            self.sound_tab.apply_sound(params.loaded_sound)
        self.set_bridge(bool(settings.v.get("claude_bridge")), save=False)
        self.sound_tab.devices.activated.connect(lambda i: self.select_device(self._device_ids[i]))
        self.refresh_devices()
        cfg = settings["trigger_config"]
        # 0.3.0: каналы триггеров уже пришли из пресета — таблица набора их не перебивает
        if cfg and cfg in params.trigger_names(settings["cache_dir"]) and not params.preset_has_triggers:
            self.triggers_tab.load_cfg(cfg)

        for key, fn in (("Ctrl+R", self.reload_theme), ("Ctrl+S", self.save_all), ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                        ("Ctrl+Shift+Z", self.redo)):
            QShortcut(QKeySequence(key), self, activated=fn)
        self._fps_n, self._fps_t, self.fps = 0, time.perf_counter(), 0.0
        self.ui_timer = QTimer(self, timeout=self.tick)
        self.ui_timer.start(33)
        self.gl_timer = QTimer(self, timeout=self.frame)
        self.gl_timer.setTimerType(Qt.PreciseTimer)
        self.gl_timer.start(16)
        self.perf.apply()

        geo = settings["window_geometry"]
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
            self._ensure_visible()               # 0.9.3: сохранённое место — на мониторе, которого сейчас нет
        else:
            self._first_size()
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.instance().screenRemoved.connect(self._screen_removed)

    # ------------------------------------------------------------- верх корпуса
    def _top_bar(self):
        """Верхняя полоса — узкая, в одну строку; группы разделены тонкими линиями."""
        top = QHBoxLayout()
        top.setSpacing(0)                                # 0.9.5: промежутки — только у линий (было 4 px у каждого)

        self._folds = []                                 # 0.2.1: группы, которые прячутся в узком окне

        def sep():                                       # равные промежутки: растяжка · линия · растяжка
            top.addStretch(1)
            self._last_sep = self._vsep()
            top.addWidget(self._last_sep)
            top.addStretch(1)

        def fold(lay, prio):
            """Группа в своей коробке: в узком окне (уже 1536) переезжает во второй ряд — сначала меньший prio.
            prio ≥ 3 (ЗАДЕРЖКА / FX / RUN FX, VOL OUT) — переезжают (0.3.1: FX и RUN FX есть только здесь);
            prio 1–2 (дубли вкладки ЗВУК) — прятались; в 0.9.5 их сверху нет."""
            w = QWidget()
            lay.setContentsMargins(0, 0, 0, 0)
            w.setLayout(lay)
            self._folds.append((prio, w, self._last_sep))
            return w

        def group(*items, spacing=6, vertical=False):
            lay = QVBoxLayout() if vertical else QHBoxLayout()
            lay.setSpacing(spacing)
            for it in items:
                if isinstance(it, QWidget):
                    lay.addWidget(it)
                else:
                    lay.addLayout(it)
            return lay

        # SMENA, под ним глаз и ЛОМО · VJ
        brand = QVBoxLayout()
        brand.setSpacing(0)
        name = engrave("SMENA", "brand")
        name.setToolTip(f"SMENA {VERSION}: живой визуал из элементов фотографий под музыку.")
        brand.addWidget(name)
        sub = QHBoxLayout()
        sub.setSpacing(6)
        eye = QLabel()
        pm = QPixmap(str(THEME.dir / THEME.textures.get("eye", ""))) if THEME.textures.get("eye") else QPixmap()
        if not pm.isNull():
            eye.setPixmap(pm.scaledToHeight(18, Qt.SmoothTransformation))
        sub.addWidget(eye)
        sub.addWidget(engrave("ЛОМО · VJ", "engrave_red"))
        sub.addStretch()
        brand.addLayout(sub)
        top.addLayout(brand)
        sep()

        # 0.9.5: источник звука — только на вкладке ЗВУК (был дублем наверху: панель не влезала в одну линию)
        # 0.9.2: эквалайзер — только на вкладке ЗВУК; наверху — VOL OUT
        self.eq_knobs = []
        st = self.settings
        self.vol_knob = Knob(0, 100, 100, 1, label="VOL OUT", unit="%", size=24, ring=True, compact="under",
                             text_w=70, lamp=True,
                             hint="Громкость выхода SMENA: звук в режиме «файл» и в записи REC. На то, что слышит "
                                  "анализ, не влияет.")
        self.vol_knob.set_value(float(st["volume"]), emit=False)
        self.vol_knob.valueChanged.connect(lambda x: self.sound_tab.vol.set_value(x))
        top.addWidget(fold(group(self.vol_knob, spacing=0), 9))   # VOL OUT виден всегда (второй ряд)
        sep()

        self.sync_ring = Knob(-200, 200, 0, 1, label="ЗАДЕРЖКА", unit="мс", size=24, ring=True, compact="under",
                              text_w=80, hint="Сдвиг картинки относительно звука. Крутите, пока вспышки не совпадут "
                                              "с бочкой. Плюс: картинка раньше.")
        self.sync_ring.valueChanged.connect(lambda x: self.params.set("sync_ms", x))
        self.fx_ring = Knob(0, 200, 100, 1, label="FX", unit="%", size=24, ring=True, compact="under", text_w=58,
                            hint="Общая сила всех движений от триггеров: сдвиги, повороты, встряски, вращение, "
                                 "приближение.")
        self.fx_ring.valueChanged.connect(lambda x: self.params.set("fx", x))
        sync_box = QFrame()                              # ЗАДЕРЖКА и FX — одна группа в рамке
        sync_box.setObjectName("KnobGroup")
        sb = QHBoxLayout(sync_box)
        sb.setContentsMargins(6, 2, 6, 2)
        sb.setSpacing(2)
        sb.addWidget(self.sync_ring)
        sb.addWidget(self.fx_ring)
        from smena.ui.fxin import FxInControl              # 0.3.0 п. 2: RUN FX — кросс-фейдер старта эффектов
        self.fxin = FxInControl(self.params, self.patch)
        sb.addWidget(self.fxin)
        sync_lay = QHBoxLayout()
        sync_lay.addWidget(sync_box)
        top.addWidget(fold(sync_lay, 3))
        sep()

        first = PlateButton("first", w=40, h=34)
        first.setToolTip("К первому фото папки.")
        first.clicked.connect(self.go_first)
        # 0.2.1: ▶ и ■ — две кнопки, как на деке: горит та, что сейчас действует (▶ — идёт показ, ■ — стоит)
        self.play_btn = PlateButton("play", w=100, h=34, lamp=True, lamp_color="#3dff7a", glow=True, press=True)
        self.play_btn.setToolTip("Пуск показа. Вдавлена — показ идёт.")
        self.play_btn.clicked.connect(lambda: self.set_playing(True))
        self.stop_btn = PlateButton("stop", w=46, h=34, lamp=True, press=True)
        self.stop_btn.setToolTip("Стоп: картинка замирает на текущем фото. Вдавлена — показ стоит.")
        self.stop_btn.clicked.connect(lambda: self.set_playing(False))
        self.playing = True
        self.play_btn.setChecked(True)
        fwd = PlateButton("next", w=40, h=34)                 # 0.9.2: ⏭ — к последнему фото папки
        fwd.setToolTip("К последнему фото папки. ИНВЕРСИЯ на это не влияет.")
        fwd.clicked.connect(self.go_last)
        sp = PlateButton("set_prev", w=30, h=34)             # 0.3.0: ◀◀ / ▶▶ — знакомые наборы фото
        sp.setToolTip("Предыдущий набор фото из тех, что вы уже открывали. Сменится на ближайшей смене фото.")
        sp.clicked.connect(lambda: self.photos_tab.step_set(-1))
        sn = PlateButton("set_next", w=30, h=34)
        sn.setToolTip("Следующий набор фото из тех, что вы уже открывали. Сменится на ближайшей смене фото.")
        sn.clicked.connect(lambda: self.photos_tab.step_set(1))
        top.addLayout(group(sp, first, self.play_btn, self.stop_btn, fwd, sn, spacing=4))
        sep()
        self.rev_sw = ToggleSwitch("ИНВЕРСИЯ")              # 0.9.2: показ от последнего фото к первому
        self.rev_sw.setToolTip("Показ задом наперёд: от последнего фото к первому. Лампа горит — включено. "
                               "Сохраняется в пресет.")
        self.rev_sw.setChecked(bool(self.params["tr.rev"]), emit=False)
        self.rev_sw.toggled.connect(lambda on: self.params.set("tr.rev", on))
        top.addWidget(self.rev_sw, 0, Qt.AlignVCenter)
        sep()

        self.counter = FrameCounter()
        self.counter.setFixedSize(124, 36)
        tip = "Фото назад и вперёд по ходу показа. При ИНВЕРСИИ «вперёд» ведёт к меньшему номеру."
        top.addLayout(group(button("◀", tip, self.go_prev, w=30, h=34), self.counter,
                            button("▶", tip, self.go_next, w=30, h=34), spacing=4))
        sep()

        bpm = QVBoxLayout()
        bpm.setSpacing(0)
        self.bpm_label = engrave("---.-", "digits")
        self.bpm_label.setToolTip("Темп трека. Полоски показывают доли такта, яркая сейчас.")
        bpm.addWidget(self.bpm_label, 0, Qt.AlignRight)
        self.top_beats = BeatIndicator("body")
        bpm.addWidget(self.top_beats, 0, Qt.AlignRight)
        top.addLayout(bpm)
        top.addSpacing(4)
        top.addWidget(engrave("BPM", "engrave_dim"), 0, Qt.AlignVCenter)   # 0.9.5: TAP / RESET — на вкладке ЗВУК
        sep()

        self.hud_btn = button("HUD", "HUD — служебные подписи поверх превью (клавиша H); на HDMI не идут",
                              self.set_hud, w=52, h=34, checkable=True)
        self.hud_btn.blockSignals(True)                  # видоискателя ещё нет — HUD ставит он сам
        self.hud_btn.setChecked(bool(self.settings["hud"]))
        self.hud_btn.blockSignals(False)
        sv_col = QVBoxLayout()
        sv_col.setSpacing(1)
        sv_col.addWidget(button("SAVE", "SAVE — сохранить всё в текущий пресет (подпись снизу): все фейдеры и ручки, "
                                        "фейдеры 20 триггеров (ВКЛ / VALUE / ЧУВСТВ.), верхний ряд (EQ, VOL, ЗАДЕРЖКА, FX), темп (ручной BPM или авто), LFO, "
                                        "провода, переходы и эффекты; таблицу триггеров — в её файл (Ctrl+S). "
                                        "Имя спрашивается, только если пресет ещё не выбран", self.save_all, w=64, h=30))
        self.preset_lbl = engrave("пресет —", "engrave_dim")
        self.preset_lbl.setToolTip("Текущий пресет. SAVE пишет в него.")
        self.preset_lbl.setFixedWidth(PRESET_LBL_W)      # 0.9.5: длинное имя не раздвигает панель — «…»
        self.preset_lbl.setAlignment(Qt.AlignCenter)
        sv_col.addWidget(self.preset_lbl, 0, Qt.AlignHCenter)
        self.params.preset_changed.connect(self._show_preset)
        self.rec_btn = PlateButton("", "REC", w=84, h=34, checkable=True, lamp=True)
        self.rec_btn.toggled.connect(self.set_rec)
        self.update_rec_tip()
        top.addLayout(group(self.hud_btn, sv_col, self.rec_btn, spacing=6))
        return top

    @staticmethod
    def _vsep():
        f = QFrame()
        f.setFixedWidth(1)
        f.setStyleSheet(f"background: {THEME.colors.get('olive', '#3e3c1c')};")
        return f

    def toggle_titles(self):
        """0.9.2: панель ТИТРЫ — открыть / закрыть (язычок, клавиша L); положение — в настройках."""
        on = not self.view.side_open
        self.view.set_side_open(on)
        self.settings.v["titles_open"] = on
        self.settings.save()

    def _overlay_panel(self):
        """ТИТРЫ (бывш. ВЕРХНЕЕ ФОТО) — в чёрной полосе слева от картинки: ВКЛ, ФАЙЛ, ДЕРЖАТЬ / ПРОЯВЛ. / РАЗМЕР."""
        from smena.triggers_table import SCENE_BY_KEY
        panel = QWidget()
        panel.setObjectName("OverlayPanel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(6, 10, 4, 10)
        v.setSpacing(6)
        title = engrave("ТИТРЫ", "engrave_dim")
        title.setAlignment(Qt.AlignLeft)
        v.addWidget(title)
        self.ov_btn = button("ВКЛ", "Показать титры. Сохраняется в пресет.", lambda x: self.params.set("ov.on", x),
                             w=86, h=26, checkable=True)
        v.addWidget(self.ov_btn)
        v.addWidget(button("ФАЙЛ…", "Картинка для титров: PNG с прозрачностью (логотип, надпись, афиша) или "
                                    "любое фото.", lambda: self.faders_tab._choose_overlay(), w=86, h=26))
        self.ov_knobs = {}
        for key in ("ov.hold", "ov.fade", "ov.size", "ov.alpha"):
            g = SCENE_BY_KEY[key]
            k = Knob(g.lo, g.hi, g.default, g.step, label=g.label, unit=g.unit, size=22, ring=True, compact=True,
                     hint=g.hint)
            k.set_value(self.params[key], emit=False)
            k.valueChanged.connect(lambda x, key=key: self.params.set(key, x))
            self.ov_knobs[key] = k
            v.addWidget(k)
        self.ov_name = engrave("", "engrave_dim")
        self.ov_name.setWordWrap(True)
        self.ov_name.setFixedWidth(88)
        v.addWidget(self.ov_name)
        v.addStretch()
        self.params.changed.connect(self._overlay_param)
        for k in ("ov.on", "ov.file"):
            self._overlay_param(k)
        return panel

    def _overlay_param(self, k):
        if k == "ov.on":
            self.ov_btn.blockSignals(True)
            self.ov_btn.setChecked(bool(self.params["ov.on"]))
            self.ov_btn.blockSignals(False)
        elif k in self.ov_knobs:
            self.ov_knobs[k].set_value(self.params[k], emit=False)
        elif k == "ov.file":
            f = self.params["ov.file"]
            name = f.replace("\\", "/").split("/")[-1] if f else "файл не выбран"
            self.ov_name.setText(name[:28])

    # ------------------------------------------------------------- фейдербанк
    def toggle_shutter(self):
        if self.shutter_w.isVisible():
            self.shutter_w.slide_out()
        else:
            self.shutter_w.slide_in()
            self.shutter_btn.setIcon("up")
            self.shutter_btn.raise_()

    def _tab_changed(self, i):
        if self.tabs.widget(i) is self.output_tab and not self._shutter_done:
            self._shutter_done = True
            self.toggle_shutter()
            self.engine.log_event("ВЫВОД: шторка с правилами подключения")

    def sync_eq_knobs(self):
        """Вкладка ЗВУК изменила эквалайзер / громкость — повернуть ручки наверху."""
        st = self.settings
        for k, v in zip(getattr(self, "eq_knobs", []), st["eq"]):
            k.set_value(float(v), emit=False)
        if hasattr(self, "vol_knob"):
            self.vol_knob.set_value(float(st["volume"]), emit=False)

    def set_bank(self, side, on):
        bank, lid = (self.bank_l, self.lid_l) if side == "l" else (self.bank_r, self.lid_r)
        bank.setVisible(on)
        lid.set_open(on)
        self.settings.v[f"bank_open_{side}"] = on
        self.body.update()

    def toggle_bank(self, side):
        bank = self.bank_l if side == "l" else self.bank_r
        self.set_bank(side, not bank.isVisible())
        self.settings.save()                             # 0.9.5: «фейдербанк открыт / закрыт» в журнал не пишется

    def _bank_ghosts(self):
        """«Призраки» LFO на фейдерах банков (глобальные и VALUE каналов)."""
        off = self.mod.offsets
        if not off and not getattr(self, "_ghosted", None):
            return
        shown = set()
        for key in off:
            if key.startswith("t") and key.endswith(".gain"):
                f = self.bank_l.channels[int(key[1:-5])].gain
            elif key in self.bank_r.globals and key != "pwm":
                f = self.bank_r.globals[key].fader
            else:
                continue
            f.auto_value = self.mod.v(key)
            f.update()
            shown.add(f)
        for f in getattr(self, "_ghosted", set()) - shown:
            f.auto_value = None
            f.update()
        self._ghosted = shown

    def undo(self):
        """Ctrl+Z / ↶ в ЖУРНАЛЕ: отменить последнее действие (ручка, пресет, СБРОС / RND, провода)."""
        n = self.params.undo()
        self.engine.log_event(f"отменено: {n}" if n else "отменять нечего")

    def redo(self):
        """Ctrl+Y / ↷: повторить отменённое."""
        n = self.params.redo()
        self.engine.log_event(f"повторено: {n}" if n else "повторять нечего")

    def undo_bank(self):
        if self.params.undo_bank():
            self.engine.log_event("фейдербанк: отмена СБРОС / RANDOM")

    # ------------------------------------------------------------------ звук
    def refresh_devices(self):
        devs = self.engine.list_devices()
        self._device_ids = [None] + [d[0] for d in devs]
        labels = [self.engine.default_label()] + [d[1] for d in devs]
        cur = self.settings["audio_device"]
        if cur not in self._device_ids:
            cur = None
        for combo in (self.sound_tab.devices,):           # 0.9.5: сверху источника больше нет
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(labels)
            combo.setCurrentIndex(self._device_ids.index(cur))
            combo.blockSignals(False)

    def select_device(self, dev_id):
        self.settings["audio_device"] = dev_id
        self.settings.save()
        i = self._device_ids.index(dev_id)
        for combo in (self.sound_tab.devices,):
            combo.blockSignals(True)
            combo.setCurrentIndex(i)
            combo.blockSignals(False)
        self.engine.start(dev_id)

    def tap(self):
        n = self.engine.beat.tap(time.perf_counter())
        if n >= 4:
            self.engine.log_event(f"tap: {self.engine.beat.bpm:.1f} BPM")

    def tap_reset(self):
        self.engine.beat.set_auto()
        self.engine.log_event("tap сброшен — авто-BPM")

    def downbeat(self):
        self.engine.beat.align_downbeat(time.perf_counter())
        self.engine.log_event("сильная доля выровнена")

    # ---------------------------------------------------------------- показ
    def go_first(self):
        self.clock.goto(0)
        self.engine.log_event("к первому фото")

    def go_last(self):
        """0.9.2 ⏭: к последнему фото папки (ИНВЕРСИЯ не влияет)."""
        if self.clock.entries:
            self.clock.goto(len(self.clock.entries) - 1)
            self.engine.log_event("к последнему фото")

    def _step(self):
        """◀ ▶ у счётчика — по направлению показа (ИНВЕРСИЯ — к меньшему номеру)."""
        return -1 if self.params["tr.rev"] else 1

    def go_prev(self):
        if self.clock.master:
            self.clock.goto(self.clock.master.index - self._step())

    def go_next(self):
        """▶ у счётчика: следующее фото на ближайшей доле; на СТОПЕ или при повторном нажатии до смены — сразу
        (каждое нажатие — +1 фото, ничего не теряется)."""
        c = self.clock
        if not c.master:
            return
        n = len(c.entries)
        if c.paused or c.shutter_pending:
            c.shutter_pending = False
            c.goto(c.master.index + self._step())
        else:
            c.shutter()
        nxt = c.future.index if (c.shutter_pending and c.future) else c.master.index
        self.counter.set(nxt % max(n, 1) + 1, n)

    def set_playing(self, on):
        """ПУСК / СТОП: горит кнопка текущего состояния."""
        if on == self.playing:
            return
        self.playing = on
        if on:
            self._drop_stopped_triggers()               # 0.9.5: накопленное за СТОП не выполняется на ПУСК
        self.clock.set_paused(not on)
        tr = getattr(self.engine, "triggers", None)
        if tr is not None:
            tr.paused = not on
        self.play_btn.setChecked(on)
        self.stop_btn.setChecked(not on)
        self.engine.log_event("ПУСК" if on else "СТОП — кадр замер")
        n = getattr(self, "_stop_dropped", 0)
        if on and n:
            MON.event("за СТОП не выполнено срабатываний триггеров: %d", n)
        self._stop_dropped = 0

    def save_all(self):
        """SAVE: пресет (все ручки) + таблица триггеров (её файл в кеше набора)."""
        n = self.presets_tab.save()
        if not n:
            return
        cfg = self.triggers_tab.cfg.currentText()
        if cfg:
            self.triggers_tab.save_cfg()
        else:
            self.params.save_triggers(self.settings["cache_dir"], n)
            self.settings["trigger_config"] = n
            self.triggers_tab.refresh_cfg()
            cfg = n
        self.settings.save()
        self.engine.log_event(f"SAVE: пресет «{n}», таблица триггеров «{cfg}»")

    def set_rec(self, on):
        if on:
            try:
                self.recorder.start(self.view.gl.render_size)
            except Exception as e:
                self.engine.log_event(f"REC: не запустилась — {e}")
                self.rec_btn.blockSignals(True)
                self.rec_btn.setChecked(False)
                self.rec_btn.blockSignals(False)
                return
            self.engine.rec_tap = self.recorder.audio
        else:
            self.engine.rec_tap = None
            self.recorder.stop()
            self.rec_btn.setText("REC")
        self.update_rec_tip()

    def set_bridge(self, on, save=True):
        """Мост к Claude: включить / выключить (локальный API для MCP-сервера tools/claude_bridge)."""
        port = None
        if on:
            try:
                port = self.bridge.start()
            except OSError as e:
                self.engine.log_event(f"мост к Claude: не запустился — {e}")
                on = False
        else:
            self.bridge.stop()
        self.presets_tab.show_bridge(on, port)
        if save:
            self.settings["claude_bridge"] = on
            self.settings.save()
            self.engine.log_event("мост к Claude: " + (f"включён, 127.0.0.1:{port}" if on else "выключен"))

    def _status_items(self):
        """Строки статуса для мини-осциллографа (в покое бегут по кругу)."""
        m = self.clock.master
        n = len(self.clock.entries)
        from smena.quality import five_minutes
        out = [f"фото {m.index + 1}/{n}" if m else "нет фото", f"{self.engine.beat.grid_bpm:.0f} BPM",
               f"пресет {self.params.current}" if self.params.current else "пресет —",
               five_minutes(self.params, self.mod.v, self.engine.beat.grid_bpm, n,
                            paused=not getattr(self, "playing", True)),
               self.perf.gpu_line(), self.perf.status_line()]
        if self.recorder.active:
            t = int(self.recorder.elapsed)
            out.insert(0, f"REC {t // 60:02d}:{t % 60:02d}")
        if self._last_trig:
            out.append(f"триггер {self._last_trig}")
        if getattr(self, "playing", True):                # 0.2.1: при показе — что выкручено (где искать проблему)
            from smena.diagnostics import extremes
            ex = extremes(self.params)
            if ex:
                out.append("⚠ крайние: " + " · ".join(ex))
        return out

    def update_rec_tip(self):
        """Подсказка REC: куда пишется запись (папка), во время записи — имя файла."""
        from smena.render.recorder import rec_dir
        tip = ("REC — запись того, что идёт на HDMI, в mp4 со звуком; повторное нажатие — стоп. Лампочка горит, "
               f"пока идёт запись.\nПапка записи: {rec_dir()}")
        if self.recorder.active and self.recorder.path:
            tip += f"\nСейчас пишется: {self.recorder.path.name}"
        self.rec_btn.setToolTip(tip)

    # ------------------------------------------------------------------ вывод
    def set_output(self, on):
        if on:
            if self.output_win is None:
                from smena.render.output import OutputWindow
                self.output_win = OutputWindow(self.view.gl)
                self.output_win.closed.connect(self._output_closed)
            self.place_output()
        elif self.output_win:
            w, self.output_win = self.output_win, None
            w.closed.disconnect()
            w.close()
            w.deleteLater()

    def _output_closed(self):
        self.output_win = None
        self.output_tab.show_btn.blockSignals(True)
        self.output_tab.show_btn.setChecked(False)
        self.output_tab.show_btn.blockSignals(False)

    def place_output(self):
        if self.output_win:
            self.output_win.place(int(self.settings["output_monitor"]), bool(self.settings["output_fullscreen"]))

    def set_blackout(self, on):
        r = self.view.gl.renderer
        if r:
            r.blackout = on
        self.engine.log_event("BLACKOUT" if on else "BLACKOUT снят")

    # -------------------------------------------- кадр GL (вызывает GLPreview)
    def overlay_args(self, renderer):
        renderer.set_overlay(self.params["ov.file"])
        return self.overlay.alpha * self.mod.v("ov.alpha") / 100.0, self.mod.v("ov.size") / 100.0

    def brightness(self):
        return self.clock.bright

    def after_render(self, renderer):
        """Выходной проход (сетка, маска, яркость, ПРОЕКТОР) → запись REC → снимок для холста калибровки.
        0.9.2: REC — без коррекции ПРОЕКТОРА (кадр берётся до неё), окно вывода и дубль ВЫВОДА — с ней."""
        now = time.perf_counter()
        b, cc = self.brightness(), self.output_tab.cc()
        if cc and self.recorder.active:
            renderer.output(self.mapping, b)
            self.recorder.tick(renderer, now)
            renderer.output(self.mapping, b, cc=cc)
        else:
            renderer.output(self.mapping, b, cc=cc)
            self.recorder.tick(renderer, now)
        if self.output_tab.isVisible() and now - self._snap_t > 0.3:
            self._snap_t = now
            self.output_tab.canvas.set_snapshot(*renderer.snapshot(self.mapping, b, cc=cc))

    def frame(self):
        """60 Гц: LFO → мастер-клок → действия триггеров → подгрузка фото → превью и окно вывода."""
        now = time.perf_counter()
        self.mod.update(self.clock.beat, now)
        self.engine.beat.sync_ms = float(self.mod.v("sync_ms"))     # 0.9.2: СДВИГ с проводом LFO
        if not self.clock.paused:
            self.clock.update(now)
            self.actions.update(now)
        else:
            self._drop_stopped_triggers()
        self.overlay.update(now)
        need = self.clock.needed()
        for e in need:
            self.loader.request(e)
        self.loader.keep_only(need)
        self.perf.frame(now)
        self.view.gl.render_frame()                      # 0.9.5: кадр — здесь, а не в отрисовке превью
        self.view.gl.update()
        if self.output_win:
            self.output_win.update()

    def _drop_stopped_triggers(self):
        """0.9.5: на СТОПе срабатывания не копятся (было: до 256 событий, на ПУСК — все разом в одном кадре).
        Лампы и журнал показывают, что триггеры слышат; выполнять их некуда — кадр замер."""
        tr = getattr(self.engine, "triggers", None)
        if tr is None:
            return
        n = len(tr.events)
        if n:
            tr.events.clear()
            self._stop_dropped = getattr(self, "_stop_dropped", 0) + n
        seen = getattr(self.actions, "_entry_seen", None)
        if seen is not None:                             # въезды future тоже не копятся
            seen.update({k: tr.entry[k] for k in seen})

    def open_editor(self):
        """Редактор элементов — отдельное окно (можно на второй монитор, показ не прерывается)."""
        from smena.editor.window import EditorWindow
        if getattr(self, "editor", None) is None or not self.editor.isVisible():
            self.editor = EditorWindow(self)
            self.editor.status.changed.connect(lambda t: t and self.status_scope.add_event(f"редактор: {t}"))
        self.editor.show()
        self.editor.raise_()
        self.editor.activateWindow()

    def set_render_size(self, size):
        self.clock.set_size(size)
        self.view.set_render_size(size)                 # событие и видеопамять — в perf.log (render/host.py)

    # ------------------------------------------------- 0.9.5: события окна
    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange:
            s = self.windowState()
            MON.event("главное окно: %s", "свёрнуто" if s & Qt.WindowMinimized else
                      "развёрнуто" if s & Qt.WindowMaximized else "полный экран" if s & Qt.WindowFullScreen
                      else "восстановлено")
        super().changeEvent(e)

    def manual_trigger(self, n):
        self.engine.triggers.manual(n)

    def set_hud(self, on):
        self.view.hud.show_hud = on
        self.view.hud.update()
        self.settings["hud"] = on
        self.settings.save()

    def reload_theme(self):
        THEME.load(self.app, self.settings["theme"])
        for w in self.findChildren(QWidget):
            w.update()
        self.engine.log_event(f"тема перезагружена: {THEME.name}")

    def library_changed(self, entries):
        self.clock.set_library(entries)
        from pathlib import Path
        s = self.settings
        lib = (s["photos_dir"], s["cache_dir"], len(self.clock.entries))
        if lib != getattr(self, "_lib_seen", None):        # 0.9.2: папка и кеш — в окно статуса
            if getattr(self, "_lib_seen", None) is None or lib[:2] != self._lib_seen[:2]:
                d = Path(lib[0])
                self.engine.log_event(f"папка фото: {d.parent.name + chr(92) if d.parent.name else ''}{d.name} · "
                                      f"{lib[2]} фото")
                self.engine.log_event(f"кеш: {Path(lib[1]).name}")
            self._lib_seen = lib
        self.counter.set(None, len(self.clock.entries))
        has_new = any(e.ready for e in entries)
        if not self.clock.entries:
            self.view.hud.message = "нет фото с кешем — вкладка ФОТО → «Подготовить фото»"
        elif not has_new:
            self.view.hud.message = "в выбранной папке нет фото с кешем — показ продолжается"
        else:
            self.view.hud.message = ""

    def _gl_ready(self, renderer):
        self.output_tab.set_renderer(renderer)
        self.engine.log_event(f"GL_RENDERER: {renderer}")
        self.perf.gl_ready(renderer)

    def _param(self, k):
        if k == "sync_ms":
            self.engine.beat.sync_ms = float(self.params["sync_ms"])
            self.sync_ring.set_value(self.params["sync_ms"], emit=False)
            self.settings["sync_ms"] = self.params["sync_ms"]
        elif k == "fx":
            self.fx_ring.set_value(self.params["fx"], emit=False)
        elif k == "tr.rev":                                # 0.9.2: ИНВЕРСИЯ — тумблер и следующее фото
            self.rev_sw.setChecked(bool(self.params["tr.rev"]), emit=False)
            self.clock.redirect()

    def keyPressEvent(self, e):
        # сюда доходят только клавиши, не занятые полем ввода; вторые коды — те же клавиши в русской раскладке
        k, mods = e.key(), e.modifiers()
        if mods & ~Qt.KeypadModifier:
            super().keyPressEvent(e)
        elif k in (Qt.Key_T, 0x0415):
            self.tap()
        elif k in (Qt.Key_H, 0x0420):
            self.hud_btn.toggle()
        elif k in (Qt.Key_B, 0x0418):
            self.toggle_bank("l")
        elif k in (Qt.Key_N, 0x0422):
            self.toggle_bank("r")
        elif k in (Qt.Key_M, 0x042C):
            self.sound_tab.toggle_mute()
        elif k == Qt.Key_Space:
            self.set_playing(not self.playing)
        elif k == Qt.Key_Left:
            self.go_prev()
        elif k == Qt.Key_Right:
            self.go_next()
        elif k == Qt.Key_Home:
            self.go_first()
        elif k == Qt.Key_End:
            self.go_last()
        elif k in (Qt.Key_L, 0x0414):                      # L / Д — панель ТИТРЫ
            self.toggle_titles()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------------ такт UI
    def tick(self):
        now = time.perf_counter()
        eng = self.engine
        f = eng.features
        bt = eng.beat
        b = bt.position(now)
        self.bpm_label.setText(f"{bt.grid_bpm:5.1f}")
        self.top_beats.set(b["in_bar"], b["phase"], bt.conditional)

        # каналы: индикатор — уровень признака, лампа — срабатывание / активность
        tr = eng.triggers
        for t in TRIGGERS:
            n = t.n
            x = tr.levels.get(n, 0.0)
            on = self.params[f"t{n}.on"]
            flash = tr.flash[n] > self._flash_seen.get(n, -1e9)
            if flash:
                self._flash_seen[n] = tr.flash[n]
            if flash and on:
                self._last_trig = f"№{n:02d} {t.short}"
            ch = self.bank_l.channels[n]
            if self.bank_l.isVisible():
                ch.meter.set_value(x)
                if flash:
                    ch.lamp.flash()
                ch.lamp.set_level((1.0 if n in tr.active else 0.35 * x) if on else 0.0)
        self._bank_ghosts()
        self.fxin.tick(self.clock, self.mod)
        pwm = self.bank_r.globals["pwm"].fader
        if pwm.auto_value != self.actions.pwm_display:
            pwm.auto_value = self.actions.pwm_display
            pwm.update()

        self.sound_tab.tick(now)
        self.status_scope.push(f.level.get("bass", 0.0) * 0.6 + (f.rms_db + 60.0) / 60.0 * 0.4)
        for seq, _, text in eng.events_since(self._ev_seen):   # новые события журнала → бегущая строка
            self._ev_seen = seq
            kind = status_kind(text)
            prio = status_prio(text, kind)
            if prio is not None:
                self.status_scope.add_event(text, kind, prio)
        self.status_scope.tick(now)
        if self.bridge.running:
            self.bridge.poll()
        self.log_tab.tick()
        self.patch.tick()
        if self.faders_tab.isVisible():
            self.faders_tab.tick(self.mod)
        if self.effects_tab.isVisible():
            self.effects_tab.tick(self.mod)
        if self.triggers_tab.isVisible():
            self.triggers_tab.tick(tr, now)
        if self.recorder.active:
            t = int(self.recorder.elapsed)
            self.rec_btn.setText(f"{t // 60:02d}:{t % 60:02d}")
        elif self.rec_btn.isChecked():                 # запись остановилась сама
            self.rec_btn.setChecked(False)

        # fps превью
        gl = self.view.gl
        if now - self._fps_t >= 1.0:
            self.fps = (gl.frames - self._fps_n) / (now - self._fps_t)
            self._fps_n, self._fps_t = gl.frames, now
            self.output_tab.tick(self.fps)
            self.perf.second(now, self.fps)
            MON.second(now)                              # 0.9.5: строка в perf.log
        clk = self.clock
        nxt = 1 if clk.shutter_pending else 0               # ▶ нажат — счётчик уже показывает, куда идём
        self.counter.set((clk.master.index + nxt) % max(1, len(clk.entries)) + 1 if clk.master else None, len(clk.entries))
        hud = self.view.hud
        idle = self.clock.master is None
        if idle or hud.idle:
            hud.idle = idle
            hud.update()
        if hud.show_hud:
            hud.info = {"in_bar": b["in_bar"], "bar": b["bar"], "bpm": f"{bt.grid_bpm:.1f}",
                        "fps": round(self.fps), **clk.hud()}
            hud.update()

    # -------------------------------------------- 0.2.1: узкое окно — без наездов
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_top()

    def showEvent(self, e):
        super().showEvent(e)
        h = self.windowHandle()
        if h is not None and not getattr(self, "_screen_hooked", False):   # 0.9.3: другой экран / масштаб
            self._screen_hooked = True
            h.screenChanged.connect(self._screen_changed)
            self._screen_changed(h.screen())
        self._fit_top()

    def _screen_changed(self, sc):
        if sc is None:
            return
        old = getattr(self, "_dpi_screen", None)
        if old is not sc:
            MON.event("главное окно: экран %s, %dx%d, масштаб %.2f", sc.name(), sc.size().width(),
                      sc.size().height(), sc.devicePixelRatio())
            if old is not None:
                try:
                    old.logicalDotsPerInchChanged.disconnect(self._dpi_slot)
                except (RuntimeError, TypeError):
                    pass
            if not hasattr(self, "_dpi_slot"):
                self._dpi_slot = lambda *_a: self._fit_top()
            sc.logicalDotsPerInchChanged.connect(self._dpi_slot)
            self._dpi_screen = sc
        self._fit_top()

    def _first_size(self):
        """0.9.3: первый запуск — окно по размеру основного экрана (по подсказке раскладки оно бывает больше экрана,
        и Windows ругается setGeometry)."""
        from PySide6.QtGui import QGuiApplication
        sc = QGuiApplication.primaryScreen()
        if sc is None:
            return
        av = sc.availableGeometry()
        hint = self.sizeHint()
        w, h = min(max(hint.width(), MIN_W), av.width()), min(max(hint.height(), MIN_H), av.height() - 40)
        self.resize(w, h)
        self.move(av.x() + (av.width() - w) // 2, av.y() + max(0, (av.height() - 40 - h) // 2))

    def _ensure_visible(self):
        """0.9.3: окно не пересекается ни с одним экраном — по центру основного."""
        from PySide6.QtGui import QGuiApplication
        fg = self.frameGeometry()
        if any(sc.availableGeometry().intersects(fg) for sc in QGuiApplication.screens()):
            return
        sc = QGuiApplication.primaryScreen()
        if sc is None:
            return
        av = sc.availableGeometry()
        w, h = min(self.width(), av.width()), min(self.height(), av.height())
        self.resize(w, h)
        self.move(av.x() + (av.width() - w) // 2, av.y() + (av.height() - h) // 2)
        log.info("окно было за пределами экранов — поставлено по центру основного")

    def _screen_removed(self, sc):
        """0.9.3: монитор отключили на ходу. Окно вывода было на нём — в обычное окно на основном экране."""
        from PySide6.QtGui import QGuiApplication
        if self.output_win is not None:
            left = [x for x in QGuiApplication.screens() if x is not sc]
            n = int(self.settings["output_monitor"] or 1)
            if self.output_win.screen() is sc or n > len(left):
                self.output_win.place(1, False)
                self.engine.log_event("⚠ монитор вывода отключён — окно вывода на основном экране, в окне")
        QTimer.singleShot(0, self._ensure_visible)

    def _show_preset(self, name):
        """Подпись под SAVE: имя пресета, длинное — с «…» (полное — в подсказке)."""
        text = name or "пресет —"                        # имя — без «пресет:», чтобы влезало в ширину SAVE
        fm = self.preset_lbl.fontMetrics()
        self.preset_lbl.setText(fm.elidedText(text, Qt.ElideRight, PRESET_LBL_W))
        self.preset_lbl.setToolTip(f"Текущий пресет: {name}. SAVE пишет в него." if name
                                   else "Текущий пресет. SAVE пишет в него.")

    def _fit_top(self):
        """Верхняя полоса по ширине окна: 0.9.5 — в одну линию от 1536 логических px (1920 при масштабе 125 %);
        уже — ЗАДЕРЖКА / FX / RUN FX, затем VOL OUT переезжают во второй ряд плашки (0.3.1), видны при любой
        ширине. Минимум окна — по содержимому, чтобы ничего не наезжало друг на друга."""
        if not getattr(self, "_folds", None) or getattr(self, "_fitting", False):
            return
        self._fitting = True
        try:
            m = self.centralWidget().layout().contentsMargins()
            tm = self.topbar.layout().contentsMargins()
            avail = self.width() - m.left() - m.right() - tm.left() - tm.right()
            order = sorted(self._folds, key=lambda f: f[0])
            for prio, w, sep in sorted(self._folds, key=lambda f: -f[0]):   # всё вернуть в первый ряд
                if self._row2.indexOf(w) >= 0:
                    self._row2.removeWidget(w)
                    self._row1.insertWidget(self._row1.indexOf(sep) + 2, w)   # после линии и растяжки
                w.setVisible(True)
                if sep:
                    sep.setVisible(True)
            self._row2w.hide()

            def need(lay):                                   # минимум раскладки — заново (кэш после скрытия)
                self._row1.invalidate()
                self.topbar.layout().invalidate()
                self.topbar.updateGeometry()
                lay.invalidate()
                return lay.minimumSize()

            moved = []
            for prio, w, sep in order:
                if need(self._row1).width() <= avail:
                    break
                if sep:
                    sep.setVisible(False)
                if prio >= 3:
                    self._row1.removeWidget(w)
                    moved.append((self._folds.index((prio, w, sep)), w))
                else:
                    w.setVisible(False)
            for _, w in sorted(moved, key=lambda x: x[0]):   # во втором ряду — в прежнем порядке, по центру
                self._row2.insertWidget(self._row2.count() - 1, w)
                w.setVisible(True)
            self._row2w.setVisible(bool(moved))
            if moved:                                        # место освободилось — вернуть дубли, что влезают
                for prio, w, sep in sorted(order, key=lambda f: -f[0]):
                    if prio < 3 and not w.isVisible():
                        w.setVisible(True)
                        if sep:
                            sep.setVisible(True)
                        if need(self._row1).width() > avail:
                            w.setVisible(False)
                            if sep:
                                sep.setVisible(False)
            # минимум окна: первый ряд без всех убираемых групп (второй ряд всегда короче) + поля
            hidden = [(w, w.isVisible()) for _, w, _ in order]
            for w, _ in hidden:
                w.setVisible(False)
            min_w = need(self.centralWidget().layout()).width()
            for w, vis in hidden:
                w.setVisible(vis)
            min_h = min(need(self.centralWidget().layout()).height(), MIN_H)
            sc = self.screen()
            if sc is not None:                 # 0.9.3: минимум не больше экрана (масштаб 125–150 %, панель задач)
                av = sc.availableGeometry()
                frame = max(0, self.frameGeometry().height() - self.height())
                min_w = min(min_w, av.width())
                min_h = min(min_h, max(200, av.height() - frame))
            self.setMinimumSize(min_w, min_h)
        finally:
            self._fitting = False

    def closeEvent(self, e):
        if not os.environ.get("SMENA_SMOKE"):             # пробный запуск (окно за краем экрана) — не запоминать
            self.settings["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode()
            self.settings.save()
        runner = self.photos_tab.runner
        if runner.running:                       # 0.9.3: подготовка фото идёт — спросить
            if not self._ask_quit_prep():
                e.ignore()
                return
            log.info("закрытие: подготовка фото прервана")
            runner.stop(wait=True)
        if self.recorder.active:
            self.set_rec(False)
        if self.recorder.muxing:                 # 0.9.3: склейка REC — дождаться, иначе mp4 не будет
            self._wait_mux()
        self.body.stop()                         # 0.9.3: процесс отрисовки корпуса
        self.bridge.stop()
        if self.output_win:
            self.set_output(False)
        if getattr(self, "editor", None):
            self.editor.close()                  # остановить SAM-сервер
        self.engine.stop()
        super().closeEvent(e)

    def _ask_quit_prep(self):
        r = QMessageBox.question(self, "SMENA", "Идёт подготовка фото. Прервать подготовку и выйти?\n"
                                 "Готовые фото сохранены, остальные можно подготовить позже.")
        return r == QMessageBox.Yes

    def _wait_mux(self, timeout=180.0):
        """0.9.3: окно «сохраняю запись…» до конца склейки; «выйти без склейки» — части остаются, путь — в журнал."""
        from PySide6.QtWidgets import QProgressDialog
        dlg = QProgressDialog("Сохраняю запись REC…", "Выйти без склейки", 0, 0, self)
        dlg.setWindowTitle("SMENA")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.show()
        t0 = time.perf_counter()
        while self.recorder.muxing and not dlg.wasCanceled() and time.perf_counter() - t0 < timeout:
            QApplication.processEvents()
            self.recorder.wait_mux(0.05)
        dlg.close()
        if self.recorder.muxing:
            log.warning("закрытие без склейки REC — части записи в %s", self.recorder.path.parent)
