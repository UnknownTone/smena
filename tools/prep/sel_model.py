"""Модель отбора элементов — применение (0.3.1). Общий код для программы (редактор, smena/editor/train.py) и
подготовки фото (auto_select.py, окружение .venv-prep): чистый Python, без numpy — работает в обоих окружениях.

Виды модели (поле "kind" в data/labels/model.json):
  logreg — логистическая регрессия (до 0.3.1, поля features / mean / std / weights / bias);
  gbt    — градиентный бустинг деревьев (0.3.1): поля features, trees (у каждого дерева — f, t, l, r, v), base, lr.
Порог: "threshold" — лучший по F1 на проверке; "curve" — [порог, сколько нужного находит, доля лишнего] —
по нему ручка ОТБОР (строже ↔ щедрее) выбирает другой порог: pick_threshold(model, bias).
"""
import math


def _sig(z):
    return 1.0 / (1.0 + math.exp(-max(min(z, 30.0), -30.0)))


def _x(feats, names):
    return [float(feats.get(n, 0.0) or 0.0) for n in names]


def _tree(tr, x):
    i = 0
    f, t, l, r, v = tr["f"], tr["t"], tr["l"], tr["r"], tr["v"]
    while f[i] >= 0:
        i = l[i] if x[f[i]] <= t[i] else r[i]
    return v[i]


def proba(feats, model):
    """Вероятность «элемент» для признаков одного кандидата (dict имя → число)."""
    x = _x(feats, model["features"])
    if model.get("kind") == "gbt":
        z = model["base"] + model["lr"] * sum(_tree(tr, x) for tr in model["trees"])
        return _sig(z)
    xs = [(xi - mu) / (sd or 1.0) for xi, mu, sd in zip(x, model["mean"], model["std"])]
    return _sig(model["bias"] + sum(w * xi for w, xi in zip(model["weights"], xs)))


def pick_threshold(model, bias=50):
    """Порог по ручке ОТБОР: 50 — как обучено (лучший F1), 0 — строже (почти без лишнего), 100 — щедрее
    (почти всё нужное). Без кривой (старые модели) — сдвиг порога ±0.25."""
    thr = float(model.get("threshold", 0.5))
    b = max(0.0, min(100.0, float(bias))) / 50.0 - 1.0          # −1 … +1
    curve = model.get("curve")
    if abs(b) < 1e-6:
        return thr
    if not curve:
        return min(0.95, max(0.05, thr - 0.25 * b))
    if b < 0:                                                    # строже: порог, где лишнего меньше всего
        ok = [c for c in curve if c[1] >= 0.35] or curve        # (но находит хотя бы треть нужного)
        end = min(ok, key=lambda c: (c[2], -c[1]))[0]
    else:                                                        # щедрее: порог, где находит ≥ 95 % нужного
        ok = [c for c in curve if c[1] >= 0.95] or [max(curve, key=lambda c: c[1])]
        end = max(ok, key=lambda c: c[0])[0]
    return thr + (end - thr) * abs(b)


def at_threshold(model, thr):
    """(находит нужного, доля лишнего) при пороге — по кривой проверки (линейно между точками) или None."""
    curve = sorted(model.get("curve") or [])
    if not curve:
        return None
    if thr <= curve[0][0]:
        return curve[0][1], curve[0][2]
    for a, b in zip(curve, curve[1:]):
        if a[0] <= thr <= b[0]:
            u = (thr - a[0]) / ((b[0] - a[0]) or 1.0)
            return a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u
    return curve[-1][1], curve[-1][2]


def bias_text(model, bias):
    """Подпись ручки ОТБОР: что будет при этом положении."""
    thr = pick_threshold(model, bias)
    r = at_threshold(model, thr)
    word = "как обучено" if abs(bias - 50) < 3 else ("строже" if bias < 50 else "щедрее")
    if not r:
        return f"{word}: порог {thr:.2f}"
    return f"{word}: найдёт ≈ {r[0]:.0%} нужного, лишнего ≈ {r[1]:.0%} (порог {thr:.2f})"
