"""Генеративный фото-VJ: берёт фотографии из папки и обрабатывает их
шейдерами в такт музыке, которая играет в системе (foobar, Traktor, что угодно).

Запуск:   python app/photo_vj.py [--photos ПАПКА] [--no-panel]

Открываются два окна: визуал и панель управления. Клавиши в окне визуала:
  Space  следующее фото      F  полный экран / окно      H  HUD
  M      сменить режим       1-4  сила эффектов          ← / →  сдвиг бита ±10 мс
  Esc    выход
"""
import argparse
import ctypes
import math
import queue
import random
import threading
import time
import warnings
from pathlib import Path

try:  # реальные пиксели на мониторах с масштабированием (до создания окон)
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import moderngl
import numpy as np
import pygame

from audio_analyzer import AudioAnalyzer
from params import Params

MAX_SIDE = 2048
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

VERT = """
#version 330
in vec2 in_pos;
out vec2 uv;
void main() { uv = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

COMMON = """
#version 330
in vec2 uv;
out vec4 frag;
float hash(float n) { return fract(sin(n) * 43758.5453); }
float hash2(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash2(i), hash2(i + vec2(1, 0)), u.x),
               mix(hash2(i + vec2(0, 1)), hash2(i + vec2(1, 1)), u.x), u.y);
}
"""

# --- 1. сцена: фото с деформациями и переходом -----------------------------
SCENE = COMMON + """
uniform sampler2D texA, texB;    // текущее и предыдущее фото
uniform vec2 res, sizeA, sizeB;
uniform float time, trans, bass, mid, high, kick, energy, phase, seedA, seedB;
uniform float zoomK, warpK, glitchK, waveK, flashK, colorK;
uniform int mode;

vec2 cover(vec2 p, vec2 img, float seed) {
    float ra = res.x / res.y, ri = img.x / img.y;
    vec2 s = ra > ri ? vec2(1.0, ri / ra) : vec2(ra / ri, 1.0);
    // медленный дрейф (Ken Burns), у каждого фото свой
    float zoom = 1.08 + 0.05 * sin(time * 0.07 + seed * 6.3) + 0.07 * kick * zoomK;
    vec2 pan = 0.03 * vec2(sin(time * 0.05 + seed * 10.0), cos(time * 0.04 + seed * 7.0));
    return (p - 0.5) * s / zoom + 0.5 + pan;
}

vec2 warp(vec2 p) {
    if (mode == 1) p = 0.5 - abs(p - 0.5);                       // зеркало
    if (mode == 2) p = fract(p * 2.0 + vec2(0.0, floor(p.x * 2.0) * 0.5 * phase)); // сетка
    // жидкая деформация от середины спектра
    float n1 = noise(p * 3.0 + time * 0.3), n2 = noise(p * 3.0 - time * 0.27 + 17.0);
    p += (vec2(n1, n2) - 0.5) * 0.04 * mid * warpK;
    // слайс-глитч: горизонтальные полосы сдвигаются на ударах
    float rows = 24.0 + 40.0 * hash(floor(time * 8.0));
    float row = floor(p.y * rows);
    float g = step(0.6, hash(row + floor(time * 12.0))) * kick * high;
    p.x += (hash(row * 3.1 + floor(time * 20.0)) - 0.5) * 0.15 * g * glitchK;
    // slit-scan волна от баса
    p.x += sin(p.y * 12.0 + time * 2.0) * 0.012 * bass * bass * waveK;
    return p;
}

vec3 grade(vec3 c) {
    float l = dot(c, vec3(0.299, 0.587, 0.114));
    c = mix(vec3(l), c, mix(1.0, mix(0.25, 1.25, energy), colorK));          // насыщенность
    c = (c - 0.5) * mix(1.0, mix(0.9, 1.25, energy), min(colorK, 1.0)) + 0.5; // контраст
    return c * (1.0 + 0.35 * kick * flashK);                                 // вспышка
}

void main() {
    vec2 p = warp(uv);
    vec3 a = texture(texA, cover(p, sizeA, seedA)).rgb;
    vec3 b = texture(texB, cover(p + (1.0 - trans) * 0.02, sizeB, seedB)).rgb;
    // переход: «прожиг» по шуму
    float n = noise(uv * 5.0 + seedA * 10.0) * 0.8 + noise(uv * 23.0) * 0.2;
    float m = smoothstep(n - 0.08, n + 0.08, trans * 1.2 - 0.1);
    vec3 c = mix(b, a, m);
    c += vec3(1.0, 0.6, 0.3) * smoothstep(0.08, 0.0, abs(m - 0.5)) * (1.0 - trans) * 0.6;
    frag = vec4(grade(c), 1.0);
}
"""

# --- 2. feedback: шлейфы от предыдущих кадров --------------------------------
FEEDBACK = COMMON + """
uniform sampler2D scene, prev;
uniform float amount, time, bass;
void main() {
    vec2 p = uv - 0.5;
    float a = 0.004 * sin(time * 0.3);
    p = mat2(cos(a), -sin(a), sin(a), cos(a)) * p * (0.985 - 0.02 * bass) + 0.5;
    vec3 fb = texture(prev, p).rgb * 0.97;
    vec3 sc = texture(scene, uv).rgb;
    frag = vec4(mix(sc, max(sc, fb), amount), 1.0);
}
"""

# --- 3. пост-обработка и HUD -------------------------------------------------
POST = COMMON + """
uniform sampler2D img;
uniform vec2 res;
uniform float time, high, kick, flash, phase, hud_on, rgbK, grainK, vigK, dark;
uniform float hud[6];
void main() {
    vec2 d = (uv - 0.5);
    float s = (0.002 + 0.01 * high + 0.012 * kick) * rgbK;        // RGB-сдвиг
    vec3 c = vec3(texture(img, uv + d * s).r, texture(img, uv).g, texture(img, uv - d * s).b);
    c *= 1.0 - dot(d, d) * 0.9 * vigK;                            // виньетка
    c += (hash2(uv * res + time) - 0.5) * 0.06 * grainK;          // зерно
    c = mix(c, vec3(1.0), flash);
    c *= 1.0 - dark;                                              // затемнение
    if (hud_on > 0.5) {
        vec2 q = uv * res / res.y;
        for (int i = 0; i < 6; i++) {
            vec2 o = vec2(0.03 + float(i) * 0.03, 0.03);
            if (q.x > o.x && q.x < o.x + 0.02 && q.y > o.y && q.y < o.y + 0.2) {
                bool on = q.y < o.y + 0.2 * hud[i];
                c = mix(c, on ? vec3(0.2, 1.0, 0.6) : vec3(0.1), 0.85);
            }
        }
        vec2 o = vec2(0.03, 0.25);                                // индикатор доли
        if (q.x > o.x && q.x < o.x + 0.17 && q.y > o.y && q.y < o.y + 0.02)
            c = mix(c, vec3(1.0, 0.4, 0.2), 0.2 + 0.8 * pow(1.0 - phase, 4.0));
    }
    frag = vec4(c, 1.0);
}
"""


def monitors():
    """[(x, y, w, h)] всех мониторов Windows."""
    class RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                    ("r", ctypes.c_long), ("b", ctypes.c_long)]
    res = []
    CB = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.POINTER(RECT), ctypes.c_ssize_t)

    def cb(_h, _dc, r, _d):
        rr = r.contents
        res.append((rr.l, rr.t, rr.r - rr.l, rr.b - rr.t))
        return 1
    try:
        ctypes.windll.user32.EnumDisplayMonitors(None, None, CB(cb), 0)
    except Exception:
        pass
    return res or [(0, 0, *pygame.display.get_desktop_sizes()[0])]


class PhotoLoader(threading.Thread):
    """Готовит фото заранее в фоне: декодирование + уменьшение."""

    def __init__(self, folder, order="random"):
        super().__init__(daemon=True)
        self.folder = Path(folder)
        self.files = sorted(p for p in self.folder.iterdir() if p.suffix.lower() in EXTS)
        if not self.files:
            raise ValueError(f"В папке нет фотографий: {folder}")
        self.order = order
        self.q = queue.Queue(maxsize=4)
        self.stopped = False

    def run(self):
        while not self.stopped:
            files = self.files[:]
            if self.order == "random":
                random.shuffle(files)
            for f in files:
                if self.stopped:
                    return
                try:
                    surf = pygame.image.load(str(f))
                    w, h = surf.get_size()
                    k = MAX_SIDE / max(w, h)
                    if k < 1:
                        surf = pygame.transform.smoothscale(surf, (int(w * k), int(h * k)))
                    item = (pygame.image.tobytes(surf, "RGB", True), surf.get_size(), f.name)
                except Exception as e:
                    print("не удалось загрузить", f.name, e)
                    continue
                while not self.stopped:
                    try:
                        self.q.put(item, timeout=0.2)
                        break
                    except queue.Full:
                        pass


class PhotoVJ:
    def __init__(self, args, params):
        self.P = params
        pygame.init()
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 3)
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 3)
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_PROFILE_MASK,
                                        pygame.GL_CONTEXT_PROFILE_CORE)
        pygame.display.set_mode((1280, 720), pygame.OPENGL | pygame.DOUBLEBUF | pygame.RESIZABLE,
                                vsync=1)
        pygame.display.set_caption("Photo VJ")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            self.window = pygame.Window.from_display_module()
        x, y, w, h = monitors()[0]
        if w >= 1280 + 480:                  # справа от панели управления
            self.window.position = (x + 480, y + 60)
        self.list_monitors = monitors
        self.monitors = monitors()
        self.out_monitor = None            # None — обычное окно

        self.ctx = moderngl.create_context()
        quad = self.ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], "f4").tobytes())
        self.progs = {n: self.ctx.program(vertex_shader=VERT, fragment_shader=src)
                      for n, src in (("scene", SCENE), ("feedback", FEEDBACK), ("post", POST))}
        self.vaos = {n: self.ctx.vertex_array(p, [(quad, "2f", "in_pos")])
                     for n, p in self.progs.items()}
        self.fb_size = None

        self.message = ""
        self.folder = None
        self.loader = None
        self.texA = self.texB = None
        self.set_folder(args.photos)
        if self.loader is None:
            raise SystemExit(self.message)

        self.audio = AudioAnalyzer()
        self.audio.start()

        self.trans = 1.0
        self.trans_dur = 1.0
        self.last_switch = time.perf_counter()
        self.beats_since_switch = 0
        self.last_beat_n = None
        self.last_beat_t = 0.0
        self.beat_total = 0
        self.phase = 0.0
        self.kick = 0.0
        self.kick_seen = 0
        self.drop_seen = 0
        self.flash = 0.0
        self.dark = 0.0
        self.mode = 0
        self.fps = 0.0
        self.running = True

    # ------------------------------------------------------------- ресурсы
    def _texture(self, data, size):
        t = self.ctx.texture(size, 3, data)
        t.build_mipmaps()
        t.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        t.repeat_x = t.repeat_y = False
        return t

    def _ensure_fbos(self, size):
        if size == self.fb_size:
            return
        if self.fb_size:
            for o in [self.scene_fbo, self.scene_tex, *self.fb_fbo, *self.fb_tex]:
                o.release()
        self.fb_size = size
        self.scene_tex = self.ctx.texture(size, 3, dtype="f2")
        self.scene_fbo = self.ctx.framebuffer([self.scene_tex])
        self.fb_tex = [self.ctx.texture(size, 3, dtype="f2") for _ in range(2)]
        self.fb_fbo = [self.ctx.framebuffer([t]) for t in self.fb_tex]
        for t in [self.scene_tex] + self.fb_tex:
            t.repeat_x = t.repeat_y = False
        self.fb_i = 0

    def set_folder(self, folder):
        try:
            loader = PhotoLoader(folder, self.P["order"])
        except FileNotFoundError:
            self.message = f"Папка не найдена: {folder}"
            return
        except Exception as e:
            self.message = str(e)
            return
        if self.loader:
            self.loader.stopped = True
        self.loader, self.folder = loader, loader.folder
        self.photo_count = len(loader.files)
        try:                                   # запомнить папку до следующего запуска
            import json
            SETTINGS.write_text(json.dumps({"photos": str(loader.folder.resolve())}, ensure_ascii=False),
                                encoding="utf-8")
        except Exception:
            pass
        self.message = ""
        loader.start()
        if self.texA is None:                 # самое первое фото — ждём загрузки
            data, sz, name = loader.q.get()
            self.texA, self.texB = self._texture(data, sz), self._texture(data, sz)
            self.sizeA = self.sizeB = sz
            self.seedA, self.seedB = random.random(), random.random()
            self.photo_name = name
        else:
            self.pending_switch = True

    def next_photo(self, now, duration):
        try:
            data, sz, name = self.loader.q.get_nowait()
        except queue.Empty:
            return False
        self.texB.release()
        self.texB, self.sizeB, self.seedB = self.texA, self.sizeA, self.seedA
        self.texA, self.sizeA, self.seedA = self._texture(data, sz), sz, random.random()
        self.photo_name = name
        self.trans, self.trans_dur = 0.0, max(duration, 0.05)
        self.last_switch = now
        self.beats_since_switch = 0
        return True

    # -------------------------------------------------------------- вывод
    def output_to(self, idx):
        """idx — номер монитора (окно без рамки на весь экран) или None — окно."""
        self.monitors = monitors()
        w = self.window
        if idx is None or idx >= len(self.monitors):
            w.borderless = False
            w.size = (1280, 720)
            w.position = pygame.WINDOWPOS_CENTERED
            self.out_monitor = None
        else:
            x, y, mw, mh = self.monitors[idx]
            w.borderless = True
            w.position = (x, y)
            w.size = (mw, mh)
            self.out_monitor = idx

    def toggle_fullscreen(self):
        if self.out_monitor is not None:
            self.output_to(None)
            return
        # тот монитор, на котором сейчас окно
        cx = self.window.position[0] + self.window.size[0] // 2
        cy = self.window.position[1] + self.window.size[1] // 2
        idx = 0
        for i, (x, y, w, h) in enumerate(self.monitors):
            if x <= cx < x + w and y <= cy < y + h:
                idx = i
        self.output_to(idx)

    # ------------------------------------------------------- команды панели
    def handle_commands(self, now):
        P = self.P
        while True:
            try:
                cmd, *arg = P.commands.get_nowait()
            except queue.Empty:
                break
            if cmd == "next":
                self.next_photo(now, 0.4)
            elif cmd == "folder":
                self.set_folder(arg[0])
            elif cmd == "order":
                P["order"] = arg[0]
                self.set_folder(self.folder)
            elif cmd == "mode":
                self.mode = arg[0]
            elif cmd == "output":
                self.output_to(arg[0])
            elif cmd == "device":
                self.audio.start(arg[0])
            elif cmd == "tap":
                self.audio.tap(now)
            elif cmd == "bpm_scale":
                self.audio.scale_bpm(arg[0])
            elif cmd == "bpm_auto":
                self.audio.auto_bpm()
            elif cmd == "downbeat":
                self.beat_total = 0 if self.phase < 0.5 else -1
            elif cmd == "quit":
                self.running = False
        if getattr(self, "pending_switch", False) and self.next_photo(now, 0.6):
            self.pending_switch = False

    # -------------------------------------------------------------- логика
    def update(self, now, dt):
        a, P = self.audio, self.P
        period = 60.0 / a.bpm if a.bpm > 0 else 0.0
        phase, n = a.beat_phase(now + P["sync_ms"] / 1000.0)
        self.phase = phase

        # событие «доля»: номер доли сменился и прошло хотя бы полпериода
        beat = False
        if n is not None and n != self.last_beat_n:
            if self.last_beat_n is not None and now - self.last_beat_t > period * 0.5:
                beat = True
                self.last_beat_t = now
            self.last_beat_n = n

        if a.kick_count != self.kick_seen:
            self.kick_seen = a.kick_count
            self.kick = 1.0
        self.kick *= math.exp(-dt * 9.0)
        self.flash *= math.exp(-dt * 6.0)
        self.dark += (float(P["blackout"]) - self.dark) * min(1.0, dt * 4.0)

        e = a.energy_slow
        auto_trans = period * (2.0 if e < 0.4 else 1.0 if e < 0.75 else 0.5)
        trans = period * P["trans_beats"] if P["trans_beats"] else auto_trans
        if beat:
            self.beat_total += 1
            self.beats_since_switch += 1
            every = P["switch_every"]
            if not P["freeze"]:
                if every:      # фиксированный ритм — по сетке тактов
                    due = self.beat_total % every == 0
                else:          # авто: чем энергичнее музыка, тем чаще
                    every = 16 if e < 0.3 else 8 if e < 0.55 else 4 if e < 0.8 else 2
                    due = self.beats_since_switch >= every
                if due:
                    self.next_photo(now, trans)
            # раз в 16 долей (4 такта) — новый режим, если музыка «в пике»
            if P["auto_mode"] and self.beat_total % 16 == 0:
                self.mode = random.choice([0, 0, 1, 2]) if e > 0.6 else 0

        if a.drop_count != self.drop_seen:            # дроп: вспышка + новое фото
            self.drop_seen = a.drop_count
            if P["drop_react"]:
                self.flash = 0.8 * min(P["flash"], 1.0)
                if not P["freeze"]:
                    self.next_photo(now, 0.05)
                if P["auto_mode"]:
                    self.mode = random.choice([1, 2])

        if period == 0.0 and not P["freeze"] and now - self.last_switch > 10.0:
            self.next_photo(now, 2.5)                 # нет темпа — просто слайдшоу

        self.trans = min(1.0, self.trans + dt / self.trans_dur)

    # -------------------------------------------------------------- рендер
    def render(self, now):
        a, P = self.audio, self.P
        fx = P["fx"]
        size = pygame.display.get_window_size()
        self._ensure_fbos(size)

        def setu(prog, **kw):
            for k, v in kw.items():
                if k in prog:
                    prog[k].value = v

        s = self.progs["scene"]
        self.texA.use(0)
        self.texB.use(1)
        setu(s, texA=0, texB=1, res=size, sizeA=self.sizeA, sizeB=self.sizeB, time=now % 10000,
             trans=self.trans, bass=a.bass, mid=a.mid, high=a.high, kick=self.kick,
             energy=a.energy, phase=self.phase, seedA=self.seedA, seedB=self.seedB, mode=self.mode,
             zoomK=P["zoom"] * fx, warpK=P["warp"] * fx, glitchK=P["glitch"] * fx,
             waveK=P["wave"] * fx, flashK=P["flash"] * fx, colorK=P["color"])
        self.scene_fbo.use()
        self.vaos["scene"].render(moderngl.TRIANGLE_STRIP)

        f = self.progs["feedback"]
        src, dst = self.fb_i, 1 - self.fb_i
        self.scene_tex.use(0)
        self.fb_tex[src].use(1)
        amount = min(0.95, (0.35 + 0.5 * a.energy_slow) * P["trails"])
        setu(f, scene=0, prev=1, amount=amount, time=now % 10000, bass=a.bass)
        self.fb_fbo[dst].use()
        self.vaos["feedback"].render(moderngl.TRIANGLE_STRIP)
        self.fb_i = dst

        p = self.progs["post"]
        self.ctx.screen.use()
        self.ctx.viewport = (0, 0, *size)
        self.fb_tex[dst].use(0)
        setu(p, img=0, res=size, time=now % 1000, high=a.high, kick=self.kick, flash=self.flash,
             phase=self.phase, hud_on=float(P["hud"]), rgbK=P["rgb"] * fx, grainK=P["grain"],
             vigK=P["vignette"], dark=self.dark)
        if "hud" in p:
            p["hud"].value = [a.bass, a.mid, a.high, a.energy, a.energy_slow, a.centroid]
        self.vaos["post"].render(moderngl.TRIANGLE_STRIP)

    def handle_key(self, k, now):
        P = self.P
        if k == pygame.K_ESCAPE:
            self.running = False
        elif k == pygame.K_SPACE:
            self.next_photo(now, 0.4)
        elif k == pygame.K_f:
            self.toggle_fullscreen()
        elif k == pygame.K_h:
            P["hud"] = not P["hud"]
        elif k == pygame.K_m:
            self.mode = (self.mode + 1) % 3
        elif k in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
            P["fx"] = {pygame.K_1: 0.25, pygame.K_2: 0.5, pygame.K_3: 1.0, pygame.K_4: 1.5}[k]
        elif k == pygame.K_LEFT:
            P["sync_ms"] -= 10
        elif k == pygame.K_RIGHT:
            P["sync_ms"] += 10

    def run(self):
        clock = pygame.time.Clock()
        prev = time.perf_counter()
        while self.running:
            now = time.perf_counter()
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    self.running = False
                elif ev.type == pygame.KEYDOWN:
                    self.handle_key(ev.key, now)
            dt, prev = now - prev, now
            self.handle_commands(now)
            self.update(now, dt)
            self.render(now)
            pygame.display.flip()
            clock.tick(120)
            self.fps = clock.get_fps()
        self.audio.stop()
        pygame.quit()


SETTINGS = Path(__file__).resolve().parent / "settings.json"


def default_photos():
    """--photos > PHOTOVJ_PHOTOS > последняя папка из settings.json > папка над проектом."""
    import json, os
    if os.environ.get("PHOTOVJ_PHOTOS"):
        return os.environ["PHOTOVJ_PHOTOS"]
    try:
        last = json.loads(SETTINGS.read_text(encoding="utf-8")).get("photos")
        if last and Path(last).is_dir():
            return last
    except Exception:
        pass
    return str(Path(__file__).resolve().parents[2])


def has_photos(folder):
    p = Path(folder)
    return p.is_dir() and any(f.suffix.lower() in EXTS for f in p.iterdir())


def main():
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--photos", default=None, help="папка с фотографиями")
    ap.add_argument("--no-panel", action="store_true", help="без панели управления")
    args = ap.parse_args()

    args.photos = args.photos or default_photos()
    if not has_photos(args.photos):                 # нет фото — спросить папку
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk(); root.withdraw()
        args.photos = filedialog.askdirectory(title="Папка с фотографиями")
        root.destroy()
        if not args.photos:
            return
    try:
        SETTINGS.write_text(json.dumps({"photos": str(Path(args.photos).resolve())}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    params = Params()
    vj = PhotoVJ(args, params)
    if not args.no_panel:
        from control_panel import ControlPanel
        threading.Thread(target=lambda: ControlPanel(vj, params).run(), daemon=True).start()
    vj.run()


if __name__ == "__main__":
    main()
