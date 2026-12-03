"""Скриншоты окна для проверки правок (не тест): python -m tests.shot <папка> [что ...].
что: top, window, faders, sound, output, output_all — окно за краем экрана, ширины 1920 и 1536."""
import sys
import time
from pathlib import Path

import tests  # noqa: F401
from tests.ui_harness import app, pump, window


def grab(w, path):
    w.grab().save(str(path))


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    what = sys.argv[2:] or ["top", "window"]
    win = window()
    a = app()
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end:
        a.processEvents()
        win.frame()
        time.sleep(0.02)
    for W, H in ((1920, 1040), (1536, 864)):
        win.resize(W, H)
        pump(40)
        win._fit_top()
        pump(20)
        for kind in what:
            if kind == "top":
                win.set_playing(True)
                pump(5)
                grab(win.topbar, out / f"top_{W}_play.png")
                win.set_playing(False)
                pump(5)
                grab(win.topbar, out / f"top_{W}_stop.png")
                win.set_playing(True)
            elif kind == "window":
                grab(win, out / f"window_{W}.png")
            elif kind in ("faders", "sound", "output", "effects", "log", "triggers", "presets"):
                tab = {"faders": win.faders_tab, "sound": win.sound_tab.parentWidget().parentWidget(),
                       "output": win.output_tab, "effects": win.effects_tab, "log": win.log_tab,
                       "triggers": win.triggers_tab, "presets": win.presets_tab}[kind]
                win.tabs.setCurrentWidget(tab)
                pump(30)
                grab(win.tabs.parentWidget(), out / f"{kind}_{W}.png")
            elif kind == "output4":                      # 0.9.2: ВЫВОД в 4 состояниях панелей (как в макете)
                ot = win.output_tab
                win.tabs.setCurrentWidget(ot)
                for tag, g, pr in (("a", False, False), ("b", False, True), ("c", True, False), ("d", True, True)):
                    ot.geom_panel.set_open(g, animate=False, save=False)
                    ot.proj_panel.set_open(pr, animate=False, save=False)
                    ot.update_state()
                    pump(30)
                    grab(win.tabs.parentWidget(), out / f"output_{tag}_{W}.png")
            elif kind == "shutter":
                win.shutter_w.prerender()
                win.shutter_w.slide_in()
                t_end = time.monotonic() + 0.6
                while time.monotonic() < t_end:
                    a.processEvents()
                    time.sleep(0.01)
                grab(win.view, out / f"shutter_{W}.png")
                win.shutter_w.hide()
            elif kind == "banks":
                win.set_bank("l", True)
                win.set_bank("r", True)
                pump(20)
                grab(win, out / f"banks_{W}.png")
    print("ok", out)


if __name__ == "__main__":
    main()
