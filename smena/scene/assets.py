"""Фоновая подгрузка картинок фото (фон, размытая подложка, элементы) — без рывков рендера.

Декодирование — в отдельном потоке (QImage потокобезопасен), текстуры создаёт рендер в главном потоке.
"""
import logging
import queue
import threading

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from smena.scene.shape import roundness

log = logging.getLogger("smena.assets")

BLUR_W = 48               # ширина подложки: при растяжении билинейно выходит мягкое размытие


def _rgba(img):
    img = img.convertToFormat(QImage.Format_RGBA8888)
    return img.width(), img.height(), bytes(img.constBits())[:img.width() * img.height() * 4]


def _max_window(a, r, axis):
    """Расширение булевой маски на r пикселей вдоль оси (скользящее окно через накопленную сумму)."""
    c = np.cumsum(np.pad(a, [(r + 1, r) if i == axis else (0, 0) for i in range(2)]).astype(np.int32), axis=axis)
    n = a.shape[axis]
    hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return (hi - lo) > 0


def _box_blur(a, r, axis):
    c = np.cumsum(np.pad(a, [(r + 1, r) if i == axis else (0, 0) for i in range(2)], mode="edge"), axis=axis)
    n = a.shape[axis]
    return (np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
            - np.take(c, np.arange(0, n), axis=axis)) / (2 * r + 1)


def paper(rgba_bytes, w, h, seed):
    """0.3.0: в показе не вызывается — газетные вырезки убраны (вместо фейдера ГАЗЕТА — ГЕОМЕТРИЯ); шейдер их
    по-прежнему умеет, эталон — tools/render/render_demo.py.
    Бумага газетной вырезки (SPEC §4.6): кайма вокруг силуэта с неровным краем «как от ножниц»
    и её размытая копия для тени. → (поле M, W2, H2, байты RG: R — бумага, G — размытая бумага)."""
    alpha = np.frombuffer(rgba_bytes, np.uint8).reshape(h, w, 4)[..., 3] > 127
    r = int(min(max(round(0.035 * min(w, h)), 3), 14))         # ширина каймы
    r2 = int(r * 1.8)
    M = r2 + r + 2                                             # поле: кайма + место для тени
    A = np.pad(alpha, M)
    small = _max_window(_max_window(A, r, 0), r, 1)
    big = _max_window(_max_window(A, r2, 0), r2, 1)
    rng = np.random.default_rng(seed)
    H2, W2 = A.shape
    g = rng.random((H2 // 6 + 2, W2 // 6 + 2))                 # крупные выступы края
    noise = np.kron(g, np.ones((6, 6)))[:H2, :W2] > 0.55
    p = small | (big & noise)
    pf = p.astype(np.float32)
    rb = max(2, r // 2)
    blur = _box_blur(_box_blur(pf, rb, 0), rb, 1)
    rg = np.dstack([(pf * 255).astype(np.uint8), (np.clip(blur, 0, 1) * 255).astype(np.uint8)])
    return M, W2, H2, rg.tobytes()


def light_patches(img, n_max=10):
    """ПРОЕКЦИИ СВЕТА: самые яркие места фото — фотографическими кусками с мягкой альфой.
    img — QImage фото. → [(cx, cy, w, h — доли фото), (w, h, байты RGBA)]."""
    if img.width() > 960:
        img = img.scaledToWidth(960, Qt.SmoothTransformation)
    W, H, data = _rgba(img)
    a = np.frombuffer(data, np.uint8).reshape(H, W, 4).astype(np.float32) / 255
    lum = a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114
    thr = max(0.62, float(np.percentile(lum, 97.5)))
    c = max(8, W // 40)                                   # клетка поиска
    gh, gw = H // c, W // c
    if gh < 2 or gw < 2:
        return []
    cell = lum[:gh * c, :gw * c].reshape(gh, c, gw, c)
    bright = np.clip(cell - (thr - 0.12), 0, None).mean(axis=(1, 3))
    cm = cell.mean(axis=(1, 3))
    k = 3                                                 # фон вокруг: среднее по 7×7 клеток
    pad = np.pad(cm, k, mode="edge")
    around = sum(pad[k + dy:k + dy + gh, k + dx:k + dx + gw] for dy in range(-k, k + 1) for dx in range(-k, k + 1))
    around = around / (2 * k + 1) ** 2
    # огни, а не небо: яркое на тёмном окружении; большие ровные светлые области (небо, стена) — штраф
    excess = bright * np.clip((cm - around) * 4 + 0.15, 0, 1.5)
    excess[around > thr - 0.18] = 0                        # вокруг тоже светло — это небо / стена, не огонь
    out, taken = [], np.zeros_like(excess, bool)
    for _ in range(n_max):
        j, i = np.unravel_index(np.argmax(np.where(taken, -1, excess)), excess.shape)
        if excess[j, i] <= 0.01:
            break
        r = 1                                              # кусок: 3×3 клетки вокруг, растёт по яркости
        while r < 3 and excess[max(0, j - r - 1):j + r + 2, max(0, i - r - 1):i + r + 2].mean() > 0.6 * excess[j, i] * 0.3:
            r += 1
        taken[max(0, j - r):j + r + 1, max(0, i - r):i + r + 1] = True
        y0, y1 = max(0, (j - r) * c), min(H, (j + r + 1) * c)
        x0, x1 = max(0, (i - r) * c), min(W, (i + r + 1) * c)
        crop = a[y0:y1, x0:x1].copy()
        cl = lum[y0:y1, x0:x1]
        yy, xx = np.mgrid[0:y1 - y0, 0:x1 - x0]
        edge = np.clip(1 - np.hypot((xx / max(1, x1 - x0 - 1) - 0.5) * 2, (yy / max(1, y1 - y0 - 1) - 0.5) * 2), 0, 1)
        al = np.clip((cl - (thr - 0.2)) / 0.2, 0, 1) * edge ** 0.7
        crop[..., 3] = al
        rgba = (crop * 255).astype(np.uint8)
        out.append((((x0 + x1) / 2 / W, (y0 + y1) / 2 / H, (x1 - x0) / W, (y1 - y0) / H),
                    (x1 - x0, y1 - y0, rgba.tobytes())))
    return out


class PhotoAssets:
    def __init__(self, key):
        self.key = key
        self.images = {}          # имя → (w, h, байты RGBA)
        self.papers = {}          # имя элемента → (поле M, w, h, байты RG) — газетные вырезки
        self.patches = []         # ПРОЕКЦИИ СВЕТА: яркие куски фото (light_patches)
        self.shapes = {}          # 0.3.0: имя элемента → {"round": круглость 0..1} (scene/shape.py)


class AssetLoader:
    def __init__(self):
        self.ready = {}           # ключ (папка кеша) → PhotoAssets
        self._pending = set()
        self._q = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, name="assets", daemon=True).start()

    @staticmethod
    def key(entry):
        return str(entry.cache)

    def request(self, entry):
        k = self.key(entry)
        with self._lock:
            if k in self.ready or k in self._pending:
                return
            self._pending.add(k)
        self._q.put(entry)

    def get(self, entry):
        return self.ready.get(self.key(entry))

    def keep_only(self, entries):
        """Освободить память фото, которые больше не нужны."""
        keep = {self.key(e) for e in entries}
        with self._lock:
            for k in [k for k in self.ready if k not in keep]:
                del self.ready[k]

    def _loop(self):
        while True:
            entry = self._q.get()
            k = self.key(entry)
            a = PhotoAssets(k)
            try:
                bg = QImage(str(entry.cache / "background.png"))
                if bg.isNull():
                    raise IOError("background.png не читается")
                a.images["background.png"] = _rgba(bg)
                small = bg.scaledToWidth(BLUR_W, Qt.SmoothTransformation)
                a.images["_blur"] = _rgba(small)
                for el in entry.meta.get("elements", []):
                    im = QImage(str(entry.cache / el["file"]))
                    if not im.isNull():
                        a.images[el["file"]] = w, h, data = _rgba(im)
                        a.shapes[el["file"]] = {"round": roundness(data, w, h)}
                src = QImage()
                if entry.source and entry.source.exists():          # исходное фото (с элементами), поворот EXIF
                    from PySide6.QtGui import QImageReader
                    rd = QImageReader(str(entry.source))
                    rd.setAutoTransform(True)
                    src = rd.read()
                if src.isNull() or abs(src.width() / max(1, src.height()) - bg.width() / max(1, bg.height())) > 0.02:
                    src = bg                                         # нет фото или другой кадр — фон кеша
                a.patches = light_patches(src)
            except Exception:
                log.exception("фото не загружено: %s", entry.cache)
            with self._lock:
                self.ready[k] = a
                self._pending.discard(k)
