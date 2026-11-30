"""Форма элемента по его маске (0.3.0): круглость для №18 (вращаются круглые и почти круглые).

Круглость = 4π·площадь / периметр² (1 — круг, квадрат ≈ 0.79, вытянутое и рваное — меньше). Периметр — по формуле
коплощади: сумма |∇m| по слегка размытой маске, — одинаково для всех направлений, без «лесенки» пикселей.
Считается в потоке подгрузки (scene/assets.py) по уменьшенной до ~128 px маске — доли миллисекунды на элемент.
"""
import math

import numpy as np

ROUND_MIN = 0.86            # с какой круглости элемент считается круглым (эллипс 1.5:1 ≈ 0.92, квадрат ≈ 0.8)
SHAPE_PX = 128              # сторона уменьшенной маски


def _small_alpha(rgba, w, h, side=SHAPE_PX):
    a = np.frombuffer(rgba, np.uint8).reshape(h, w, 4)[..., 3].astype(np.float32) / 255.0
    s = max(1, math.ceil(max(w, h) / side))
    if s > 1:
        hh, ww = h // s * s, w // s * s
        a = a[:hh, :ww].reshape(hh // s, s, ww // s, s).mean(axis=(1, 3))
    return a


def _blur3(a):
    p = np.pad(a, 1, mode="edge")
    a = (p[:-2, 1:-1] + p[1:-1, 1:-1] + p[2:, 1:-1]) / 3.0
    p = np.pad(a, 1, mode="edge")
    return (p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]) / 3.0


def roundness_alpha(a):
    """Круглость маски a (2D, 0..1)."""
    a = np.pad(a, 3)
    area = float(a.sum())
    if area < 4:
        return 0.0
    b = _blur3(_blur3(a))
    gy, gx = np.gradient(b)
    per = float(np.hypot(gx, gy).sum())
    return 0.0 if per <= 0 else min(1.0, 4 * math.pi * area / per ** 2)


def roundness(rgba, w, h):
    """Круглость элемента по байтам RGBA картинки элемента (w × h)."""
    return roundness_alpha(_small_alpha(rgba, w, h))
