"""Рендер сцены в FBO размера вывода (1920×1080 по умолчанию) и показ FBO в окне (превью; на M4 — вывод).

Фон и элементы — текстурированные квады с альфа-маской. Содержимое элемента движется полосами
вдоль полярности прямо в шейдере: силуэт (альфа) стоит, RGB сдвигается, за краем — зеркальное повторение
(эталон — render_demo.draw_element). Газетная вырезка (SPEC §4.6) — тот же шейдер: квад шире на поле каймы,
под элементом тень и бумага (текстура из scene/assets.paper), лёгкое обесцвечивание.
0.3.0: газета в показе выключена (фейдер ГАЗЕТА заменён на ГЕОМЕТРИЮ — силуэт по мип-уровням маски);
№12 — масштаб элемента вокруг центра, №16 — поворот содержимого внутри контура (crot).

0.1.2: смена кадра с фоном (наплыв, шторка, мерцание, через чёрное), непрозрачность элементов («ОРИГИНАЛ»),
верхнее фото, выходной проход (ЯРКОСТЬ, калибровка сеткой, маски) → текстура выхода для HDMI и записи REC.
"""
import logging
import math

import moderngl
import numpy as np

from smena.render.projector import GLSL as PROJECTOR_GLSL

CC_OFF = {"black": 0.0, "gam": 1.0, "con": 0.0, "sat": 0.0, "cc_on": 0.0}   # ПРОЕКТОР выключен

log = logging.getLogger("smena.gl")

MAX_STRIPS = 8
TEX_TTL = 600              # кадров без использования — текстура освобождается

VS_QUAD = """
#version 330
in vec2 corner;
uniform vec4 rect;      // x, y, w, h — пиксели холста (y вниз)
uniform vec2 canvas;
uniform float angle;    // радианы, положительный — по часовой
out vec2 uv;
void main() {
    vec2 p = (corner - 0.5) * rect.zw;
    float c = cos(angle), s = sin(angle);
    p = vec2(c * p.x - s * p.y, s * p.x + c * p.y) + rect.xy + rect.zw * 0.5;
    uv = corner;
    gl_Position = vec4(p.x / canvas.x * 2.0 - 1.0, 1.0 - p.y / canvas.y * 2.0, 0.0, 1.0);
}
"""
FS_IMG = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D tex;
uniform float gain;
uniform float alpha;
void main() { vec4 t = texture(tex, uv); color = vec4(t.rgb * gain, t.a * alpha); }
"""
FS_EL = """
#version 330
in vec2 uv;                 // по квадрату элемента (при газете — расширенному на поле каймы)
out vec4 color;
uniform sampler2D tex;
uniform sampler2D paper;    // газетная вырезка: R — бумага, G — размытая бумага (тень)
uniform int pol;            // 0 — полярность X (полосы горизонтальные, едут по X), 1 — Y
uniform int nstrip;
uniform float offs[8];      // сдвиги полос в долях размера вдоль полярности
uniform float opacity;
uniform float news;         // сила газетного эффекта 0..1 (SPEC §4.6)
uniform vec2 inner_off;     // расширенный uv → uv элемента: (uv - inner_off) * inner_scale
uniform vec2 inner_scale;
uniform vec2 shadow_off;    // смещение тени в uv расширенного квадрата
uniform float crot;         // 0.3.0 №16: поворот содержимого внутри контура, радианы (по часовой +)
uniform vec2 esize;         // размер элемента в пикселях (поворот без искажения пропорций)
uniform float geom;         // 0.3.0 SHAPE 0..1: 0 — исходный силуэт, 0.5 — скруглён, 1 — эллипс по рамке
float mirror(float s) { float m = mod(s, 2.0); return m < 1.0 ? m : 2.0 - m; }
void main() {
    vec2 e = (uv - inner_off) * inner_scale;
    bool inside = all(greaterThanEqual(e, vec2(0.0))) && all(lessThanEqual(e, vec2(1.0)));
    vec2 c = e;                 // содержимое: силуэт (альфа) стоит, картинка поворачивается вокруг центра
    if (crot != 0.0) {
        vec2 q = (e - 0.5) * esize;
        float co = cos(crot), si = sin(crot);
        q = vec2(co * q.x + si * q.y, -si * q.x + co * q.y);
        c = q / esize + 0.5;
        c = vec2(mirror(c.x), mirror(c.y));          // за краем — зеркальное повторение
    }
    float along = pol == 0 ? c.x : c.y;
    float across = pol == 0 ? c.y : c.x;
    int j = clamp(int(across * float(nstrip)), 0, nstrip - 1);
    float s = mirror(along - offs[j]);
    vec2 suv = pol == 0 ? vec2(s, c.y) : vec2(c.x, s);
    float ea = inside ? textureLod(tex, e, 0.0).a : 0.0;
    vec3 rgb = textureLod(tex, clamp(suv, 0.0, 1.0), 0.0).rgb;
    if (geom > 0.0 && inside) {
        // силуэт: размытая маска (мип-уровень ~ радиус скругления) с порогом 0.5 — углы и линии оплывают;
        // дальше поле маски перетекает в поле эллипса, вписанного в рамку, — без скачков
        vec2 ts = vec2(textureSize(tex, 0));
        float kr = clamp(geom * 2.0, 0.0, 1.0);
        float ke = clamp(geom * 2.0 - 1.0, 0.0, 1.0);
        float lod = log2(max(kr * 0.12 * min(ts.x, ts.y), 1.0));
        float fs = textureLod(tex, e, lod).a;
        float fe = clamp(0.5 + (1.0 - length((e - 0.5) * 2.0)) * 2.0, 0.0, 1.0);
        float f = mix(fs, fe, ke);
        float aa = max(fwidth(f), 1e-3);
        ea = mix(ea, smoothstep(0.5 - aa, 0.5 + aa, f), clamp(geom * 10.0, 0.0, 1.0));
    }
    if (news <= 0.0) {
        color = vec4(rgb, ea * opacity);
        return;
    }
    // газетная вырезка: тень → светлая бумага без желтизны → элемент, очень лёгкое обесцвечивание
    float lum = dot(rgb, vec3(0.299, 0.587, 0.114));
    rgb = mix(rgb, vec3(lum), 0.22 * news);
    float sh = texture(paper, uv - shadow_off).g * 0.45 * news;
    float pa = texture(paper, uv).r * news;
    vec3 col = vec3(0.0);
    float a = sh;
    col = mix(col, vec3(0.935, 0.935, 0.925), pa);
    a = a + pa * (1.0 - a);
    col = mix(col, rgb, ea);
    a = a + ea * (1.0 - a);
    color = vec4(col, a * opacity);
}
"""
VS_BLIT = """
#version 330
in vec2 corner;
out vec2 uv;
void main() { uv = corner; gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""
FS_BLIT = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D tex;
uniform float gain;
void main() { color = vec4(texture(tex, uv).rgb * gain, 1.0); }
"""
# выходной проход: сетка калибровки (узлы — позиции в долях кадра, y вниз) и маска в координатах выхода
VS_WARP = """
#version 330
in vec2 pos;
in vec2 tuv;
out vec2 uv;
void main() { uv = vec2(tuv.x, 1.0 - tuv.y); gl_Position = vec4(pos.x * 2.0 - 1.0, 1.0 - pos.y * 2.0, 0.0, 1.0); }
"""
FS_WARP = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D tex;
uniform sampler2D mask;
uniform vec2 size;
uniform float gain;
""" + PROJECTOR_GLSL + """
void main() {
    float m = texture(mask, vec2(gl_FragCoord.x / size.x, 1.0 - gl_FragCoord.y / size.y)).r;
    vec3 c = texture(tex, uv).rgb;
    if (cc_on > 0.5) c = projector(c);          // 0.9.2: ПРОЕКТОР — до яркости и маски
    color = vec4(c * gain * m, 1.0);
}
"""
# ЗУМ-ПОГРУЖЕНИЕ: следующее фото (inner) — внутри элемента-окна (mask); k → 1 — окно раскрывается на весь кадр
FS_ZOOM = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D inner;
uniform sampler2D mask;
uniform vec4 inner_rect;     // где лежит следующее фото, пиксели холста
uniform vec2 canvas;
uniform float k;
void main() {
    vec2 p = vec2(gl_FragCoord.x, canvas.y - gl_FragCoord.y);
    vec2 iuv = (p - inner_rect.xy) / inner_rect.zw;
    vec4 c = texture(inner, clamp(iuv, 0.0, 1.0));
    float m = mix(texture(mask, uv).a, 1.0, k);
    color = vec4(c.rgb, m);
}
"""
# ПРОЕКЦИИ СВЕТА: яркий кусок фото на плоскости в 3D (поворот, глубина, перспектива), сложение света
VS_PROJ = """
#version 330
in vec2 corner;
uniform vec3 center;         // x, y — NDC, z — глубина (0 — экран, больше — дальше)
uniform vec2 half_size;      // NDC
uniform vec2 rot;            // поворот вокруг X и Y, радианы
uniform float aspect;
out vec2 uv;
void main() {
    vec2 q = (corner - 0.5) * 2.0 * half_size;
    vec3 v = vec3(q.x * aspect, q.y, 0.0);
    float cy = cos(rot.y), sy = sin(rot.y), cx = cos(rot.x), sx = sin(rot.x);
    v = vec3(cy * v.x + sy * v.z, v.y, -sy * v.x + cy * v.z);
    v = vec3(v.x, cx * v.y - sx * v.z, sx * v.y + cx * v.z);
    v += vec3(center.x * aspect, center.y, -center.z);
    float f = 2.2 / max(0.6, 2.2 - min(v.z, 1.2));      // ближе камеры не подлетает — без выворота
    gl_Position = vec4(v.x / aspect * f, v.y * f, 0.0, 1.0);
    uv = vec2(corner.x, 1.0 - corner.y);
}
"""
FS_PROJ = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D tex;
uniform float opacity;
void main() { vec4 t = texture(tex, uv); color = vec4(t.rgb, t.a * opacity); }
"""
WARP_SUB = 12              # каждая клетка сетки — 12×12 квадов (плавный изгиб)


def warp_mesh(nodes, nx, ny):
    """Треугольники (x, y, u, v) по сетке nx×ny узлов: позиция — билинейно по углам клетки, uv — ровная сетка."""
    import numpy as np
    P = np.asarray(nodes, np.float32).reshape(ny, nx, 2)
    s = np.linspace(0, 1, WARP_SUB + 1, dtype=np.float32)
    out = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            p00, p10, p01, p11 = P[j, i], P[j, i + 1], P[j + 1, i], P[j + 1, i + 1]
            a, b = np.meshgrid(s, s)                       # a — по x, b — по y
            pos = (p00 * ((1 - a) * (1 - b))[..., None] + p10 * (a * (1 - b))[..., None]
                   + p01 * ((1 - a) * b)[..., None] + p11 * (a * b)[..., None])
            uv = np.dstack([(i + a) / (nx - 1), (j + b) / (ny - 1)])
            v = np.dstack([pos, uv]).astype(np.float32)
            q00, q10, q01, q11 = v[:-1, :-1], v[:-1, 1:], v[1:, :-1], v[1:, 1:]
            out.append(np.stack([q00, q10, q11, q00, q11, q01], axis=2).reshape(-1, 4))
    return np.concatenate(out).astype(np.float32)


class Renderer:
    def __init__(self, ctx, size):
        self.ctx = ctx
        self.size = None
        self.prog_img = ctx.program(vertex_shader=VS_QUAD, fragment_shader=FS_IMG)
        self.prog_el = ctx.program(vertex_shader=VS_QUAD, fragment_shader=FS_EL)
        self.prog_blit = ctx.program(vertex_shader=VS_BLIT, fragment_shader=FS_BLIT)
        self.prog_warp = ctx.program(vertex_shader=VS_WARP, fragment_shader=FS_WARP)
        self.prog_zoom = ctx.program(vertex_shader=VS_QUAD, fragment_shader=FS_ZOOM)
        self.prog_proj = ctx.program(vertex_shader=VS_PROJ, fragment_shader=FS_PROJ)
        self.vao_warp = None
        self.mask_white = ctx.texture((1, 1), 1, b"\xff")
        self.mask_tex = None
        self.map_version = None
        self.white = ctx.texture((1, 1), 4, bytes([255, 255, 255, 255]))
        self.overlay_tex = None
        self.overlay_src = None
        self.pending_overlay = None        # (путь, w, h, байты RGBA) — текстура создаётся в кадре
        quad = ctx.buffer(np.array([0, 0, 1, 0, 0, 1, 1, 1], np.float32).tobytes())
        self.vao_img = ctx.vertex_array(self.prog_img, [(quad, "2f", "corner")])
        self.vao_el = ctx.vertex_array(self.prog_el, [(quad, "2f", "corner")])
        self.vao_blit = ctx.vertex_array(self.prog_blit, [(quad, "2f", "corner")])
        self.vao_zoom = ctx.vertex_array(self.prog_zoom, [(quad, "2f", "corner")])
        self.vao_proj = ctx.vertex_array(self.prog_proj, [(quad, "2f", "corner")])
        self.textures = {}         # (ключ фото, имя) → [текстура, кадр последнего использования]
        self.paper_none = ctx.texture((1, 1), 2, bytes(2))   # заглушка, когда газеты нет
        self.frame_no = 0
        self.blackout = False
        self.postfx = None                 # пост-эффекты вкладки ЭФФЕКТЫ (0.2) — создаются при первом включении
        self.generation = 0                # 0.9.5: +1 при каждом пересоздании текстур сцены и выхода
        self.out_mips = False              # 0.9.5: окно вывода меньше кадра — нужны мип-уровни выхода
        self.resize(size)

    def resize(self, size):
        size = tuple(int(v) for v in size)
        if size == self.size:
            return
        # 0.9.2: сначала новые буферы, потом освободить старые — иначе moderngl при создании fbo снова привязывает
        # уже удалённый (GL_INVALID_OPERATION; размер теперь меняют профиль и автоснижение на лету)
        old = (self.fbo, self.color, self.out_fbo, self.out_color) if self.size else ()
        self.size = size
        self.color = self.ctx.texture(size, 4)
        self.color.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        self.fbo = self.ctx.framebuffer(color_attachments=[self.color])
        self.out_color = self.ctx.texture(size, 4)         # выход: HDMI и запись
        # 0.9.5: без мип-уровней по умолчанию — раньше фильтр требовал мипы, а строил их только снимок калибровки
        # (без маски): окно вывода в уменьшенном виде брало старые мипы без маски. Мипы — по запросу (out_mips).
        self.out_color.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._out_mip_filter = False
        self.out_fbo = self.ctx.framebuffer(color_attachments=[self.out_color])
        self.fbo.use()
        for o in old:
            o.release()
        self.map_version = None
        self.generation += 1                               # 0.9.5: окно вывода и REC узнают о новых текстурах

    # ------------------------------------------------------------ текстуры
    def _tex(self, assets, name, mip=False):
        """Текстура картинки фото; mip — с мип-уровнями (элементы: SHAPE берёт размытую маску из них,
        сама картинка читается с уровня 0 — как без мипов)."""
        k = (assets.key, name)
        t = self.textures.get(k)
        if t is None:
            img = assets.images.get(name)
            if img is None:
                return None
            w, h, data = img
            tex = self.ctx.texture((w, h), 4, data)
            tex.repeat_x = tex.repeat_y = False
            if mip:
                tex.build_mipmaps()
                tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            else:
                tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            t = self.textures[k] = [tex, 0]
        t[1] = self.frame_no
        return t[0]

    def _paper(self, assets, name):
        """Текстура бумаги газетной вырезки (RG) → (текстура, поле M, ширина и высота картинки элемента)."""
        p = assets.papers.get(name) if assets else None
        img = assets.images.get(name) if assets else None
        if p is None or img is None:
            return None
        k = (assets.key, name + "#paper")
        t = self.textures.get(k)
        if t is None:
            M, w2, h2, data = p
            tex = self.ctx.texture((w2, h2), 2, data)
            tex.repeat_x = tex.repeat_y = False
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            t = self.textures[k] = [tex, 0]
        t[1] = self.frame_no
        return t[0], p[0], img[0], img[1]

    def _evict(self):
        old = [k for k, (_, used) in self.textures.items() if self.frame_no - used > TEX_TTL]
        for k in old:
            self.textures.pop(k)[0].release()

    # --------------------------------------------------------------- сцена
    def _background(self, inst, loader, gain=1.0, alpha=1.0):
        """Фон фото: подложка (если фото не заполняет кадр) + фон в своём прямоугольнике."""
        assets = loader.get(inst.entry)
        if not assets:
            return
        W, H = self.size
        if not inst.full:
            pw, ph = inst.entry.meta["size"]
            sc = max(W / pw, H / ph)
            self._img(self._tex(assets, "_blur"), ((W - pw * sc) / 2, (H - ph * sc) / 2, pw * sc, ph * sc),
                      0.45 * gain, alpha)
        self._img(self._tex(assets, "background.png"), inst.rect, gain, alpha)

    def _backgrounds(self, clock, loader):
        """Фон master; во время смены кадра с фоном — вместе с фоном past (наплыв, шторка, мерцание, чёрное)."""
        ctx = self.ctx
        ctx.disable(moderngl.BLEND)
        tr = clock.transition()
        if not tr:
            self._background(clock.master, loader)
            return
        kind, u = tr
        W, H = self.size
        if kind == 5:                                   # через чёрное
            if u < 0.5:
                self._background(clock.past, loader, gain=1 - 2 * u)
            else:
                self._background(clock.master, loader, gain=2 * u - 1)
            return
        if kind == 4:                                   # мерцание: доля вспышек нового фото растёт
            new = (u * 8) % 1.0 < u or u > 0.9
            self._background(clock.master if new else clock.past, loader)
            return
        self._background(clock.past, loader)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        if kind == 3:                                   # шторка слева направо
            ctx.scissor = (0, 0, max(1, int(u * W)), H)
            self._background(clock.master, loader)
            ctx.scissor = None
        else:                                           # наплыв
            self._background(clock.master, loader, alpha=u)
        ctx.disable(moderngl.BLEND)

    def set_overlay(self, path):
        """Верхнее фото: картинка (PNG с прозрачностью) читается сразу, текстура — в ближайшем кадре."""
        if path == self.overlay_src:
            return
        self.overlay_src = path
        from PySide6.QtGui import QImage
        img = QImage(path) if path else QImage()
        if img.isNull():
            self.pending_overlay = ("", 0, 0, b"")
            return
        img = img.convertToFormat(QImage.Format_RGBA8888).mirrored(False, False)
        self.pending_overlay = (path, img.width(), img.height(), bytes(img.constBits())[:img.width() * img.height() * 4])

    def _overlay(self, alpha, size):
        if self.pending_overlay is not None:
            path, w, h, data = self.pending_overlay
            self.pending_overlay = None
            if self.overlay_tex:
                self.overlay_tex.release()
                self.overlay_tex = None
            if w:
                self.overlay_tex = self.ctx.texture((w, h), 4, data)
                self.overlay_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        if not self.overlay_tex or alpha <= 0.0:
            return
        W, H = self.size
        w, h = self.overlay_tex.size
        sc = min(W * size / w, H * size / h)
        ctx = self.ctx
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        self._img(self.overlay_tex, ((W - w * sc) / 2, (H - h * sc) / 2, w * sc, h * sc), 1.0, alpha)

    def render(self, clock, loader, overlay=(0.0, 0.5)):
        """Кадр сцены в FBO. overlay — (непрозрачность, размер) верхнего фото."""
        self.frame_no += 1
        ctx = self.ctx
        self.fbo.use()
        ctx.viewport = (0, 0, *self.size)
        ctx.clear(0.0, 0.0, 0.0, 1.0)
        W, H = self.size
        if self.blackout or not clock.master:
            self._finish()
            return
        for p in (self.prog_img, self.prog_el, self.prog_zoom):
            p["canvas"].value = (W, H)
        zs = clock.zoom_state() if hasattr(clock, "zoom_state") else None
        if zs:
            self._zoom_scene(clock, loader, zs)           # ЗУМ-ПОГРУЖЕНИЕ: старое фото с камерой + новое в окне
        else:
            self._backgrounds(clock, loader)
        # элементы: past → master → future
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        pe = self.prog_el
        pe["tex"].value = 0
        pe["paper"].value = 1
        geom = getattr(clock, "geom", 0.0)
        for inst, e, x, y, ang, news, alpha, k in clock.draw_list():
            if zs:                                        # погружение: старое фото нарисовано целиком камерой,
                if inst is clock.past:                    # элементы нового проявляются к концу
                    continue
                if inst is clock.master:
                    u = zs[2]
                    alpha *= max(0.0, min(1.0, (u - 0.6) / 0.4)) ** 2
                    if alpha <= 0.01:
                        continue
            a = loader.get(inst.entry)
            tex = self._tex(a, e.file, mip=True) if a else None
            if tex is None:
                continue
            tex.use(0)
            pap = self._paper(a, e.file) if news > 0 else None
            if pap is not None:                     # газетная вырезка: квад шире на поле каймы
                ptex, M, iw, ih = pap
                ptex.use(1)
                sx, sy = e.w / iw, e.h / ih         # пиксели картинки → холста
                pe["rect"].value = (x - M * sx, y - M * sy, e.w + 2 * M * sx, e.h + 2 * M * sy)
                ew, eh = iw + 2 * M, ih + 2 * M
                pe["inner_off"].value = (M / ew, M / eh)
                pe["inner_scale"].value = (ew / iw, eh / ih)
                pe["shadow_off"].value = (0.35 * M / ew, 0.45 * M / eh)   # тень вниз-вправо
                pe["news"].value = float(news)
            else:
                self.paper_none.use(1)
                sc = getattr(e, "scale", 1.0)              # №12: масштаб вокруг центра элемента
                pe["rect"].value = (x - e.w * (sc - 1) / 2, y - e.h * (sc - 1) / 2, e.w * sc, e.h * sc)
                pe["inner_off"].value = (0.0, 0.0)
                pe["inner_scale"].value = (1.0, 1.0)
                pe["news"].value = 0.0
            pe["angle"].value = math.radians(ang)
            pe["crot"].value = math.radians(getattr(e, "crot", 0.0)) * k
            pe["geom"].value = geom * k
            pe["esize"].value = (max(e.w, 1.0), max(e.h, 1.0))
            pe["pol"].value = 0 if e.pol == "X" else 1
            pe["nstrip"].value = e.nstrip
            offs = [o * k for o in e.strip_offsets()] + [0.0] * (MAX_STRIPS - e.nstrip)
            pe["offs"].value = offs[:MAX_STRIPS]
            pe["opacity"].value = float(alpha)
            self.vao_el.render(moderngl.TRIANGLE_STRIP)
        st = clock.fx_state() if hasattr(clock, "fx_state") else None
        if st and st["amt"].get("proj", 0) > 0:
            self._projections(clock, loader, st["amt"]["proj"])
        self._overlay(*overlay)
        if clock.flash_k > 0:                       # вспышка оригинала: белая вспышка камеры, быстро гаснет
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
            self._img(self.white, (0, 0, W, H), 1.0, 0.92 * clock.flash_k ** 4)
        self._effects(clock)
        self._finish()

    def _effects(self, clock):
        """Пост-эффекты (0.2): СЛИТ-СКАН, ДАТАМОШ, ХРОНОФОТО, СОРТИРОВКА, 1-БИТ — поверх готовой сцены."""
        st = clock.fx_state() if hasattr(clock, "fx_state") else None
        if not st or not any(v > 0 for v in st["amt"].values()):
            if self.postfx and self.postfx.hist:
                self.postfx.release()
            return
        if self.postfx is None:
            from smena.render.effects import PostFX
            self.postfx = PostFX(self.ctx)
        self.postfx.apply(self.color, self.fbo, self.size, st)

    # ------------------------------------------------------- ЗУМ-ПОГРУЖЕНИЕ
    def _zoom_scene(self, clock, loader, zs):
        """Камера приближается к элементу-окну прошлого фото; в окне — следующее фото, к концу оно ровно на весь
        кадр (без склейки): точка p → C + (p − T)·z, z = S^u, C — от цели к центру экрана."""
        rect, el, u = zs
        ctx = self.ctx
        W, H = self.size
        rx, ry, rw, rh = rect
        Tx, Ty = rx + rw / 2, ry + rh / 2
        S = max(W / max(rw, 1), H / max(rh, 1))
        z = S ** u
        Cx, Cy = Tx + (W / 2 - Tx) * u, Ty + (H / 2 - Ty) * u

        def tf(x, y, w, h):
            return (Cx + (x - Tx) * z, Cy + (y - Ty) * z, w * z, h * z)

        past, master = clock.past, clock.master
        pa, ma = loader.get(past.entry), loader.get(master.entry)
        ctx.disable(moderngl.BLEND)
        if pa:
            if not past.full:
                pw, ph = past.entry.meta["size"]
                sc = max(W / pw, H / ph)
                self._img(self._tex(pa, "_blur"), tf((W - pw * sc) / 2, (H - ph * sc) / 2, pw * sc, ph * sc), 0.45)
            self._img(self._tex(pa, "background.png"), tf(*past.rect), 1.0)
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
            pe = self.prog_el
            pe["tex"].value = 0
            pe["paper"].value = 1
            self.paper_none.use(1)
            for e in past.elements:                       # старое фото целиком: элементы на местах (кроме окна)
                if e is el:
                    continue
                tex = self._tex(pa, e.file, mip=True)
                if tex is None:
                    continue
                tex.use(0)
                pe["rect"].value = tf(e.home[0], e.home[1], e.w, e.h)
                pe["inner_off"].value = (0.0, 0.0)
                pe["inner_scale"].value = (1.0, 1.0)
                pe["news"].value = 0.0
                pe["angle"].value = 0.0
                pe["crot"].value = 0.0
                pe["geom"].value = 0.0
                pe["pol"].value = 0 if e.pol == "X" else 1
                pe["nstrip"].value = e.nstrip
                pe["offs"].value = [0.0] * MAX_STRIPS
                pe["opacity"].value = 1.0
                self.vao_el.render(moderngl.TRIANGLE_STRIP)
        if ma:                                            # следующее фото — в окне
            inner = self._tex(ma, "background.png")
            mask = self._tex(pa, el.file) if (pa and el is not None) else self.white
            if inner is not None and mask is not None:
                mx, my, mw, mh = master.rect
                R = (Tx + (mx - W / 2) / S, Ty + (my - H / 2) / S, mw / S, mh / S)
                ctx.enable(moderngl.BLEND)
                ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
                inner.use(0)
                mask.use(1)
                pz = self.prog_zoom
                pz["inner"].value = 0
                pz["mask"].value = 1
                pz["inner_rect"].value = tf(*R)
                pz["k"].value = max(0.0, min(1.0, (u - 0.7) / 0.3))
                pz["rect"].value = tf(rx, ry, rw, rh)
                pz["angle"].value = 0.0
                self.vao_zoom.render(moderngl.TRIANGLE_STRIP)
        ctx.disable(moderngl.BLEND)

    # ------------------------------------------------------- ПРОЕКЦИИ СВЕТА
    def _projections(self, clock, loader, amt):
        """Яркие куски фото на плоскостях в глубине: поворот, наклон, копии уходят вдаль; 60–100 % — здание гаснет."""
        import time as _t
        m = clock.master
        a = loader.get(m.entry) if m else None
        if not a or not a.patches:
            return
        ctx = self.ctx
        W, H = self.size
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        dark = max(0.0, (amt - 0.6) / 0.4) * 0.88
        if dark > 0:
            self._img(self.white, (0, 0, W, H), 0.0, dark)     # здание гаснет
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE        # свет складывается
        pp = self.prog_proj
        pp["aspect"].value = W / H
        pp["tex"].value = 0
        t = _t.perf_counter()
        ox, oy, rw, rh = m.rect
        copies = 1 + int(3 * min(1.0, amt / 0.6))
        for i, ((cx, cy, pw, ph), img) in enumerate(a.patches):
            k = (a.key, f"#patch{i}")
            tx = self.textures.get(k)
            if tx is None:
                w, h, data = img
                tex = self.ctx.texture((w, h), 4, data)
                tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                tex.repeat_x = tex.repeat_y = False
                tx = self.textures[k] = [tex, 0]
            tx[1] = self.frame_no
            tx[0].use(0)
            px, py = ox + cx * rw, oy + cy * rh                  # место куска в кадре
            nx, ny = px / W * 2 - 1, 1 - py / H * 2
            hs = (pw * rw / W, ph * rh / H)
            for j in range(copies):
                ph_ = t * (0.11 + 0.03 * i) + i * 1.7 + j * 0.9
                depth = 0.15 + j * (0.35 + 0.5 * amt) + (0.25 + 0.4 * amt) * (0.5 + 0.5 * math.sin(ph_))
                pp["center"].value = (nx + 0.08 * j * math.sin(ph_ * 0.7), ny + 0.05 * j * math.cos(ph_), depth)
                pp["half_size"].value = (hs[0] * (1 + 0.25 * j), hs[1] * (1 + 0.25 * j))
                pp["rot"].value = (0.45 * amt * math.sin(ph_ * 0.8 + j), 0.8 * amt * math.sin(ph_ + j * 0.5))
                pp["opacity"].value = min(1.0, 0.35 + amt) * (1.0 - j / (copies + 0.5)) * 0.9
                self.vao_proj.render(moderngl.TRIANGLE_STRIP)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA

    def _img(self, tex, rect, gain, alpha=1.0):
        if tex is None:
            return
        tex.use(0)
        self.prog_img["rect"].value = rect
        self.prog_img["angle"].value = 0.0
        self.prog_img["gain"].value = gain
        self.prog_img["alpha"].value = alpha
        self.vao_img.render(moderngl.TRIANGLE_STRIP)

    # ----------------------------------------------------------- выход
    def output(self, mapping, gain, use_mask=True, cc=None):
        """Сцена → текстура выхода: калибровка сеткой, маска, яркость (HDMI и запись).
        cc — uniforms ПРОЕКТОРА (render/projector.uniforms) или None — без коррекции."""
        ctx = self.ctx
        if mapping.version != self.map_version:
            self.map_version = mapping.version
            data = warp_mesh(mapping.out_nodes(), mapping.nx, mapping.ny)
            if self.vao_warp:
                self.vao_warp.release()
                self._warp_buf.release()
            self._warp_buf = ctx.buffer(data.tobytes())
            self.vao_warp = ctx.vertex_array(self.prog_warp, [(self._warp_buf, "2f 2f", "pos", "tuv")])
            if self.mask_tex:
                self.mask_tex.release()
                self.mask_tex = None
            m = mapping.mask_bytes()
            if m is not None:
                w, h, b = m
                self.mask_tex = ctx.texture((w, h), 1, b, alignment=1)
                self.mask_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self.out_fbo.use()
        ctx.viewport = (0, 0, *self.size)
        ctx.clear(0.0, 0.0, 0.0, 1.0)
        ctx.disable(moderngl.BLEND)
        if self.blackout:
            self._out_mipmaps()                            # чёрное и в мип-уровнях
            return
        self.color.use(0)
        (self.mask_tex if use_mask and self.mask_tex else self.mask_white).use(1)
        pw = self.prog_warp
        pw["tex"].value = 0
        pw["mask"].value = 1
        pw["size"].value = self.size
        pw["gain"].value = gain
        for k, v in (cc or CC_OFF).items():
            pw[k].value = v
        self.vao_warp.render(moderngl.TRIANGLES)
        self._out_mipmaps()

    def _out_mipmaps(self):
        """0.9.5: мип-уровни выхода — только когда окно вывода меньше кадра, и всегда по свежему кадру."""
        if self.out_mips:
            self.out_color.build_mipmaps()
        if self.out_mips != self._out_mip_filter:
            self._out_mip_filter = self.out_mips
            self.out_color.filter = ((moderngl.LINEAR_MIPMAP_LINEAR if self.out_mips else moderngl.LINEAR),
                                     moderngl.LINEAR)

    def snapshot(self, mapping, gain, level=2, cc=None):
        """Уменьшенный кадр выхода без маски (чтобы видеть, что вырезаешь) для холста калибровки:
        (w, h, байты RGBA снизу вверх). Потом выход перерисовывается как обычно."""
        self.output(mapping, gain, use_mask=False, cc=cc)
        self.out_color.build_mipmaps()
        w, h = max(1, self.size[0] >> level), max(1, self.size[1] >> level)
        data = self.out_color.read(level=level)
        self.output(mapping, gain, cc=cc)
        return w, h, data

    def _finish(self):
        self.ctx.disable(moderngl.BLEND)
        self.color.build_mipmaps()
        if self.frame_no % 120 == 0:
            self._evict()

    # --------------------------------------------------------------- показ
    def blit(self, target, viewport, gain=1.0):
        """FBO сцены → превью, во весь viewport (ЯРКОСТЬ — gain)."""
        target.use()
        self.ctx.viewport = viewport
        self.ctx.disable(moderngl.BLEND)
        self.color.use(0)
        self.prog_blit["gain"].value = gain
        self.vao_blit.render(moderngl.TRIANGLE_STRIP)
