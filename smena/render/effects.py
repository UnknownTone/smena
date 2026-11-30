"""Пост-эффекты кадра (0.2, вкладка ЭФФЕКТЫ): работают на текстуре сцены после элементов, до выхода (HDMI / REC).

Порядок: СЛИТ-СКАН (время) → ДАТАМОШ (течение) → ФИДБЕК (коридор) → ХРОНОФОТО (следы) → МОЗАИКА (деление)
→ СОРТИРОВКА (потёки) → РАЗВОД КАНАЛОВ → 1-БИТ (растр).
ДИФФУЗИЯ — не здесь: это поведение элементов (scene/clock.py, scene/elements.py).

Ресурсы (текстуры истории) создаются, когда эффект впервые включён, и живут до смены размера вывода.
СЛИТ-СКАН — атлас 4×4 кадров по ½ размера (16 моментов прошлого); ДАТАМОШ — прошлый готовый кадр;
ХРОНОФОТО — накопитель копий (две текстуры по очереди).
"""
import time

import moderngl
import numpy as np

from smena.triggers_table import MAX_FLASH_HZ

VS = """
#version 330
in vec2 corner;
out vec2 uv;
void main() { uv = corner; gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""
HEAD = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D cur;
uniform vec2 size;
float lum(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
"""
FS_COPY = HEAD + "void main() { color = vec4(texture(cur, uv).rgb, 1.0); }"

# СЛИТ-СКАН: строка кадра берётся из своего момента прошлого (атлас 4×4, head — свежий кадр)
FS_SLIT = HEAD + """
uniform sampler2D atlas;
uniform int head;
uniform int filled;
uniform float amt;
vec3 tile(int age, vec2 p) {
    int t = (head - age + 32) % 16;
    vec2 o = vec2(float(t % 4), float(t / 4));
    return texture(atlas, (o + clamp(p, 0.002, 0.998)) / 4.0).rgb;
}
void main() {
    vec3 c = texture(cur, uv).rgb;
    float depth = amt * float(max(filled - 1, 0));
    float a = (1.0 - uv.y) * depth;              // сверху — сейчас, книзу — всё глубже в прошлое
    int a0 = int(floor(a));
    vec3 s = mix(a0 == 0 ? c : tile(a0, uv), tile(min(a0 + 1, filled - 1), uv), fract(a));
    color = vec4(mix(c, s, min(1.0, amt * 1.6)), 1.0);
}
"""
# ДАТАМОШ: прошлый кадр течёт по «движению» (градиент яркости по блокам 16 px), сильнее на смене фото
FS_MOSH = HEAD + """
uniform sampler2D prev;
uniform float amt;
uniform float change;
uniform float hit;
uniform float t;
void main() {
    vec3 c = texture(cur, uv).rgb;
    vec2 px = 1.0 / size;
    vec2 b = (floor(uv * size / 16.0) + 0.5) * 16.0 / size;       // макроблок
    float gx = lum(texture(cur, b + vec2(px.x * 6.0, 0.0)).rgb) - lum(texture(cur, b - vec2(px.x * 6.0, 0.0)).rgb);
    float gy = lum(texture(cur, b + vec2(0.0, px.y * 6.0)).rgb) - lum(texture(cur, b - vec2(0.0, px.y * 6.0)).rgb);
    float wob = sin(b.x * 37.0 + b.y * 23.0 + t * 1.7);
    vec2 flow = (vec2(gx, gy) * 26.0 + vec2(wob, -wob) * 0.6) * px * (1.0 + 3.0 * change + hit);
    vec3 p = texture(prev, uv - flow).rgb;
    float hold = amt * (0.55 + 0.42 * max(change, 0.6 * hit));
    color = vec4(mix(c, p, clamp(hold, 0.0, 0.96)), 1.0);
}
"""
# ХРОНОФОТО: накопитель копий; на экран — «светлее из двух» с силой
FS_CHRONO_ACC = HEAD + """
uniform sampler2D acc;
uniform float decay;
void main() { color = vec4(mix(texture(cur, uv).rgb, texture(acc, uv).rgb, decay), 1.0); }
"""
FS_CHRONO = HEAD + """
uniform sampler2D acc;
uniform float amt;
void main() {
    vec3 c = texture(cur, uv).rgb;
    vec3 g = texture(acc, uv).rgb;
    color = vec4(mix(c, max(c, g * 0.94), amt), 1.0);
}
"""
# СОРТИРОВКА: светлые пиксели выше порога стекают вниз полосами (берём самый светлый сверху в пределах длины)
FS_SORT = HEAD + """
uniform float amt;
uniform float hit;
void main() {
    vec3 c = texture(cur, uv).rgb;
    float k = amt * (0.25 + 0.75 * hit);
    if (k <= 0.001) { color = vec4(c, 1.0); return; }
    float thr = 0.82 - 0.42 * k;
    float len = (12.0 + 260.0 * k) / size.y;
    vec3 best = c;
    float bl = lum(c);
    for (int i = 1; i <= 32; i++) {
        vec3 s = texture(cur, uv + vec2(0.0, len * float(i) / 32.0)).rgb;
        float l = lum(s);
        if (l > thr && l > bl) { best = s; bl = l; }
    }
    color = vec4(mix(c, best, min(1.0, k * 1.5)), 1.0);
}
"""
# 1-БИТ: растр Байера 4×4 в два цвета, инверсия на ударах
FS_BIT = HEAD + """
uniform float amt;
uniform float inv;
const float B[16] = float[16](0.0, 8.0, 2.0, 10.0, 12.0, 4.0, 14.0, 6.0, 3.0, 11.0, 1.0, 9.0, 15.0, 7.0, 13.0, 5.0);
void main() {
    vec3 c = texture(cur, uv).rgb;
    ivec2 q = ivec2(gl_FragCoord.xy) % 4;
    float th = (B[q.y * 4 + q.x] + 0.5) / 16.0;
    float v = step(th, lum(c));
    vec3 b = mix(vec3(0.04, 0.04, 0.035), vec3(0.93, 0.92, 0.88), v);
    if (inv > 0.5) b = vec3(1.0) - b;
    color = vec4(mix(c, b, amt), 1.0);
}
"""

# МОЗАИКА (0.3.0): 0–50 % — кадр просто множится квадратами (n клеток — дробное, растёт непрерывно);
# 50–100 % — переход в калейдоскоп: клетки зеркалятся, затем радиальная симметрия 4 → 8 секторов
FS_MOSAIC = HEAD + """
uniform float n;          // клеток по короткой стороне (дробное)
uniform float mirror;     // 0..1 — доля зеркальных клеток
uniform float kal;        // 0..1 — доля радиального калейдоскопа
uniform float sectors;    // число секторов калейдоскопа
vec2 tiled(vec2 p, float m) {
    vec2 nn = vec2(n);                                // клетки — копии кадра (его пропорции)
    vec2 q = (p - 0.5) * nn;                          // от центра: целая клетка всегда в середине
    vec2 cell = floor(q + 0.5);
    vec2 f = q + 0.5 - cell;
    vec2 fm = f;
    if (mod(cell.x, 2.0) > 0.5) fm.x = 1.0 - fm.x;
    if (mod(cell.y, 2.0) > 0.5) fm.y = 1.0 - fm.y;
    f = mix(f, fm, m);
    return f;
}
vec2 kaleido(vec2 p) {
    float asp = size.x / size.y;
    vec2 d = (p - 0.5) * vec2(asp, 1.0);
    float r = length(d);
    float a = atan(d.y, d.x);
    float seg = 6.2831853 / sectors;
    a = mod(a, seg);
    a = min(a, seg - a);                              // зеркало внутри сектора
    vec2 q = vec2(cos(a), sin(a)) * r;
    return clamp(q / vec2(asp, 1.0) + 0.5, 0.0, 1.0);
}
void main() {
    vec3 c = texture(cur, tiled(uv, mirror)).rgb;
    if (kal > 0.0) {
        vec3 k = texture(cur, tiled(kaleido(uv), mirror)).rgb;
        c = mix(c, k, kal);
    }
    color = vec4(c, 1.0);
}
"""
# ФИДБЕК: прошлый готовый кадр, увеличенный и чуть повёрнутый, светлее из двух — «коридор»
FS_FEEDBACK = HEAD + """
uniform sampler2D prev;
uniform float amt;
uniform float hit;
uniform float t;
void main() {
    vec3 c = texture(cur, uv).rgb;
    float zoom = 1.0 + 0.012 + 0.03 * amt + 0.05 * hit;
    float ang = (0.004 + 0.01 * amt) * sin(t * 0.13);
    vec2 d = (uv - 0.5) / zoom;
    d = vec2(cos(ang) * d.x - sin(ang) * d.y, sin(ang) * d.x + cos(ang) * d.y);
    vec3 p = texture(prev, d + 0.5).rgb * (0.80 + 0.17 * amt);
    color = vec4(mix(c, max(c, p), min(1.0, 0.35 + 0.65 * amt)), 1.0);
}
"""
# РАЗВОД КАНАЛОВ: красный и синий расходятся (постоянно чуть-чуть, на ударах — сильно)
FS_RGB = HEAD + """
uniform float amt;
uniform float hit;
uniform float t;
void main() {
    float w = (2.0 + 26.0 * amt * (0.25 + 0.75 * hit)) / size.x;
    vec2 dir = vec2(cos(t * 0.7), sin(t * 0.7) * 0.35);
    float r = texture(cur, uv + dir * w).r;
    float g = texture(cur, uv).g;
    float b = texture(cur, uv - dir * w).b;
    color = vec4(r, g, b, 1.0);
}
"""
def mosaic_params(a):
    """Сила 0..1 → (n клеток, доля зеркала, доля калейдоскопа, секторов) — непрерывно, без скачков.
    До 10 % — целый кадр; 10–50 % — n от 1 до 4; 50–100 % — зеркало, затем калейдоскоп 4 → 8 секторов."""
    if a <= 0.10:
        return 1.0, 0.0, 0.0, 4.0
    if a <= 0.50:
        u = (a - 0.10) / 0.40
        return 1.0 + 3.0 * u, 0.0, 0.0, 4.0
    u = (a - 0.50) / 0.50
    mirror = min(1.0, u / 0.3)
    kal = max(0.0, min(1.0, (u - 0.2) / 0.6))
    kal = kal * kal * (3 - 2 * kal)
    return 4.0 - 2.0 * kal, mirror, kal, 4.0 + 4.0 * u


class PostFX:
    def __init__(self, ctx):
        self.ctx = ctx
        quad = ctx.buffer(np.array([0, 0, 1, 0, 0, 1, 1, 1], np.float32).tobytes())
        self.progs = {k: ctx.program(vertex_shader=VS, fragment_shader=fs) for k, fs in (
            ("copy", FS_COPY), ("slit", FS_SLIT), ("mosh", FS_MOSH), ("chrono_acc", FS_CHRONO_ACC),
            ("chrono", FS_CHRONO), ("sort", FS_SORT), ("bit", FS_BIT), ("mosaic", FS_MOSAIC),
            ("feedback", FS_FEEDBACK), ("rgb", FS_RGB))}
        self.vaos = {k: ctx.vertex_array(p, [(quad, "2f", "corner")]) for k, p in self.progs.items()}
        self.size = None
        self.tmp = []                 # два рабочих буфера (по очереди)
        self.hist = {}                # история эффектов: имя → [(текстура, fbo), …]
        self.slit_head, self.slit_filled, self.slit_n = 0, 0, 0
        self.chrono_n = 0
        self.inv_on_until = 0.0       # 1-БИТ: инверсия до этого времени
        self.inv_last = -1e9          # начало последней инверсии (ограничение частоты)
        self._hit_prev = 0.0

    # ---------------------------------------------------------------- ресурсы
    def _target(self, size):
        tex = self.ctx.texture(size, 4)
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        tex.repeat_x = tex.repeat_y = False
        return tex, self.ctx.framebuffer(color_attachments=[tex])

    def release(self):
        for tex, fbo in self.tmp + [x for v in self.hist.values() for x in v]:
            fbo.release()
            tex.release()
        self.tmp, self.hist = [], {}
        self.slit_filled = self.chrono_n = 0

    def _ensure(self, size):
        if size != self.size:
            self.release()
            self.size = size
        if not self.tmp:
            self.tmp = [self._target(size), self._target(size)]

    def _hist(self, name, n=1, init=None, size=None):
        """Текстуры истории эффекта; новые — сразу с текущим кадром (init), чтобы не тянуть чёрное."""
        if name not in self.hist:
            self.hist[name] = [self._target(size or self.size) for _ in range(n)]
            if name == "slit":
                self.slit_filled = 0
            if init is not None and name != "slit":
                for _, fbo in self.hist[name]:
                    self._pass("copy", fbo, init)
        return self.hist[name]

    def _drop(self, name):
        for tex, fbo in self.hist.pop(name, []):
            fbo.release()
            tex.release()

    def _pass(self, name, fbo, tex_in, viewport=None, **u):
        prog = self.progs[name]
        fbo.use()
        self.ctx.viewport = viewport or (0, 0, *self.size)
        tex_in.use(0)
        prog["cur"].value = 0
        if prog.get("size", None) is not None:
            prog["size"].value = self.size
        unit = 1
        for k, v in u.items():
            if prog.get(k, None) is None:
                continue
            if isinstance(v, moderngl.Texture):
                v.use(unit)
                prog[k].value = unit
                unit += 1
            else:
                prog[k].value = v
        self.vaos[name].render(moderngl.TRIANGLE_STRIP)

    # ------------------------------------------------------------------ кадр
    def apply(self, src_tex, dst_fbo, size, state):
        """src_tex (сцена) → цепочка включённых эффектов → dst_fbo (FBO сцены). Ничего не включено — выход сразу."""
        amt = state["amt"]
        if any(v > 0 for v in amt.values()):
            # 0.3.0: у текстуры сцены мип-уровни — от прошлого кадра (строятся после эффектов); при сильном
            # уменьшении (МОЗАИКА, края клеток) шейдер брал их — и эффект применялся «сам к себе». Только уровень 0.
            old = src_tex.filter
            src_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            try:
                return self._apply(src_tex, dst_fbo, size, state)
            finally:
                src_tex.filter = old
        return self._apply(src_tex, dst_fbo, size, state)

    def _apply(self, src_tex, dst_fbo, size, state):
        amt = state["amt"]
        if not any(v > 0 for v in amt.values()):
            if self.hist:
                self.release()
            return False
        ctx = self.ctx
        ctx.disable(moderngl.BLEND)
        size = tuple(size)
        self._ensure(size)
        cur, k = src_tex, 0
        now = time.perf_counter()

        def nxt():
            nonlocal k
            t, f = self.tmp[k]
            k ^= 1
            return t, f

        if amt["slit"] > 0:
            atlas = self._hist("slit", 1, size=(size[0] * 2, size[1] * 2))[0]    # 4×4 кадра по ½
            t, f = nxt()
            self._pass("slit", f, cur, atlas=atlas[0], head=self.slit_head, filled=max(1, self.slit_filled),
                       amt=amt["slit"])
            # запись свежего кадра (до эффекта) в атлас — раз в несколько кадров: глубина растёт с силой
            self.slit_n += 1
            if self.slit_n % (1 + int(amt["slit"] * 5)) == 0:
                self.slit_head = (self.slit_head + 1) % 16
                self.slit_filled = min(16, self.slit_filled + 1)
                tw, th = size[0] // 2, size[1] // 2
                x, y = self.slit_head % 4 * tw, self.slit_head // 4 * th
                self._pass("copy", atlas[1], cur, viewport=(x, y, tw, th))
            cur = t
        else:
            self._drop("slit")

        if amt["mosh"] > 0:
            prev = self._hist("mosh", 1, init=cur)[0]
            t, f = nxt()
            self._pass("mosh", f, cur, prev=prev[0], amt=amt["mosh"], change=state["change"], hit=state["hit"],
                       t=now % 1000.0)
            cur = t

        else:
            self._drop("mosh")

        if amt.get("feedback", 0) > 0:
            prevf = self._hist("feedback", 1, init=cur)[0]
            t, f = nxt()
            self._pass("feedback", f, cur, prev=prevf[0], amt=amt["feedback"], hit=state["hit"], t=now % 1000.0)
            self._pass("copy", prevf[1], t)                  # готовый кадр фидбека — его «прошлое»
            cur = t
        else:
            self._drop("feedback")

        if amt["chrono"] > 0:
            accs = self._hist("chrono", 2, init=cur)
            a = amt["chrono"]
            t, f = nxt()
            self._pass("chrono", f, cur, acc=accs[0][0], amt=a)
            # копия в накопитель — раз в несколько кадров (отдельные «снимки», а не размазанный шлейф)
            self.chrono_n += 1
            if self.chrono_n % (2 + int((1 - a) * 6)) == 0:
                self._pass("chrono_acc", accs[1][1], cur, acc=accs[0][0], decay=0.55 + 0.4 * a)
                accs.reverse()
            cur = t
        else:
            self._drop("chrono")

        if amt.get("mosaic", 0) > 0:
            n, mi, ka, sec = mosaic_params(amt["mosaic"])
            t, f = nxt()
            self._pass("mosaic", f, cur, n=float(n), mirror=float(mi), kal=float(ka), sectors=float(sec))
            cur = t

        if amt["sort"] > 0:
            t, f = nxt()
            self._pass("sort", f, cur, amt=amt["sort"], hit=state["hit"])
            cur = t

        if amt.get("rgb", 0) > 0:
            t, f = nxt()
            self._pass("rgb", f, cur, amt=amt["rgb"], hit=state["hit"], t=now % 1000.0)
            cur = t

        if amt["bit"] > 0:
            # инверсия: на новом ударе, с вероятностью ~ силе, не чаще MAX_FLASH_HZ в секунду
            hit = state["hit"]
            if hit > 0.95 and self._hit_prev <= 0.95 and now - self.inv_last >= 1.0 / MAX_FLASH_HZ:
                if np.random.random() < amt["bit"]:
                    self.inv_last = now
                    self.inv_on_until = now + 0.12
            self._hit_prev = hit
            t, f = nxt()
            self._pass("bit", f, cur, amt=amt["bit"], inv=1.0 if now < self.inv_on_until else 0.0)
            cur = t

        if amt["mosh"] > 0:                        # готовый кадр — «прошлый» для датамоша
            self._pass("copy", self.hist["mosh"][0][1], cur)
        self._pass("copy", dst_fbo, cur)
        return True
