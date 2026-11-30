"""Обучение модели выбора элементов по разметке автора (06_LABELING_TOOL.yaml → training_later).

Признаки кандидата — те же, что видят правила auto_select.py. Две модели (numpy, без сторонних библиотек):
логистическая регрессия (до 0.3.1) и градиентный бустинг деревьев (0.3.1: учитывает сочетания признаков —
«узкий и длинный и не у края»). Сохраняется та, что лучше по F1 на проверке.
Данные — data/labels/labels.jsonl: для каждого (набор, фото, кандидат/маска) берётся последнее решение.
Качество — перекрёстная проверка по фото (фото целиком в обучении или в проверке), сравнение с правилами
(поле auto — был ли кандидат в авто-выборе). Модель — data/labels/model.json; применяет её tools/prep/sel_model.py
(редактор и auto_select.py --model). Кривая «порог → находит / лишнего» — для ручки ОТБОР (строже ↔ щедрее).
"""
import datetime
import json
import math

import numpy as np

from smena.editor.data import LABELS_PATH, atomic_write
import sel_model                                      # tools/prep (путь добавляет smena.editor.data)

MODEL_PATH = LABELS_PATH.parent / "model.json"
FEATS = ["score", "area", "edges", "fill", "made", "detail", "orient", "axis", "log_ratio", "rect_fill",
         "straight", "contrast", "color", "alone", "base", "cx", "cy", "w_rel", "h_rel"]
MIN_LABELS = 30


def vec(f, names):
    return [float(f.get(n, 0.0) or 0.0) for n in names]


def proba(f, m):
    return sel_model.proba(f, m)


def load_model(path=MODEL_PATH):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except Exception:
        return None


KIND_NAMES = {"logreg": "регрессия", "gbt": "бустинг деревьев"}


def describe(m):
    cv, rules = m["cv"], m.get("rules", {})
    kind = KIND_NAMES.get(m.get("kind", "logreg"), m.get("kind"))
    s = (f"модель от {m['date']} ({kind}): {m['n']} меток ({m['n_pos']} «элемент»), {m['n_photos']} фото\n"
         f"проверка по фото: точность {cv['acc']:.0%}, F1 {cv['f1']:.2f}, находит {cv['recall']:.0%} нужного, "
         f"лишнего {1 - cv['precision']:.0%}")
    for k, v in (m.get("compare") or {}).items():
        if k != m.get("kind"):
            s += f"\n{KIND_NAMES.get(k, k)} на тех же метках: F1 {v['f1']:.2f}"
    if rules:
        s += f"\nправила на тех же метках: точность {rules['acc']:.0%}, F1 {rules['f1']:.2f}"
    return s


def load_labels(path=LABELS_PATH):
    """Последнее решение по каждому кандидату/маске."""
    last = {}
    if not path.is_file():
        return []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("features") is None or r.get("label") is None:
            continue
        key = (r.get("set"), r.get("photo"), r.get("cand"), r.get("mask"))
        last[key] = r
    return list(last.values())


def fit(X, y, lam=0.01, iters=3000, lr=0.2):
    """Логистическая регрессия с L2 и балансом классов (градиентный спуск)."""
    n, d = X.shape
    w, b = np.zeros(d), 0.0
    pos = max(y.sum(), 1)
    wt = np.where(y == 1, n / (2 * pos), n / (2 * max(n - pos, 1)))
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(X @ w + b)))
        g = (p - y) * wt
        w -= lr * (X.T @ g / n + lam * w)
        b -= lr * g.mean()
    return w, b


# ------------------------------------------------------------------ бустинг деревьев (0.3.1)
GBT = dict(trees=160, depth=3, lr=0.1, bins=32, min_leaf=20, l2=1.0, subsample=0.8)


def _bins(X, nb):
    """Пороги разбиения по каждому признаку — квантили (не больше nb − 1)."""
    edges = []
    for j in range(X.shape[1]):
        q = np.unique(np.quantile(X[:, j], np.linspace(0, 1, nb + 1)[1:-1]))
        edges.append(q)
    return edges


def _fit_tree(B, edges, g, h, rows, depth, cfg):
    """Одно дерево по гистограммам: B — номера корзин (n × d), g / h — градиент / гессиан. Узлы — массивами."""
    f, t, l, r, v = [], [], [], [], []

    def leaf(idx):
        f.append(-1), t.append(0.0), l.append(-1), r.append(-1)
        v.append(float(-g[idx].sum() / (h[idx].sum() + cfg["l2"])))
        return len(f) - 1

    def grow(idx, d):
        if d >= depth or len(idx) < 2 * cfg["min_leaf"]:
            return leaf(idx)
        G, H = g[idx].sum(), h[idx].sum()
        parent = G * G / (H + cfg["l2"])
        best = (0.0, None, None)
        for j, e in enumerate(edges):
            nb = len(e) + 1
            if nb < 2:
                continue
            gb = np.bincount(B[idx, j], weights=g[idx], minlength=nb)
            hb = np.bincount(B[idx, j], weights=h[idx], minlength=nb)
            cb = np.bincount(B[idx, j], minlength=nb)
            gl, hl, cl = np.cumsum(gb)[:-1], np.cumsum(hb)[:-1], np.cumsum(cb)[:-1]
            ok = (cl >= cfg["min_leaf"]) & (len(idx) - cl >= cfg["min_leaf"])
            if not ok.any():
                continue
            gain = gl ** 2 / (hl + cfg["l2"]) + (G - gl) ** 2 / (H - hl + cfg["l2"]) - parent
            gain[~ok] = -1.0
            k = int(np.argmax(gain))
            if gain[k] > best[0]:
                best = (float(gain[k]), j, k)
        if best[1] is None:
            return leaf(idx)
        _, j, k = best
        node = len(f)
        f.append(j), t.append(float(edges[j][k])), l.append(-1), r.append(-1), v.append(0.0)
        go_left = B[idx, j] <= k
        l[node] = grow(idx[go_left], d + 1)
        r[node] = grow(idx[~go_left], d + 1)
        return node

    grow(rows, 0)
    return {"f": f, "t": t, "l": l, "r": r, "v": v}


def _tree_np(tr, X):
    """Значения дерева для всех строк X (numpy)."""
    out = np.zeros(len(X))
    node = np.zeros(len(X), int)
    f, t, l, r, v = (np.array(tr[k]) for k in ("f", "t", "l", "r", "v"))
    for _ in range(16):
        inner = f[node] >= 0
        if not inner.any():
            break
        ni = node[inner]
        go = X[inner, f[ni]] <= t[ni]
        node[inner] = np.where(go, l[ni], r[ni])
    out[:] = v[node]
    return out


def fit_gbt(X, y, cfg=GBT, seed=0):
    """Градиентный бустинг (логистическая потеря, баланс классов). Возвращает (base, trees)."""
    rng = np.random.default_rng(seed)
    n = len(y)
    pos = max(y.sum(), 1)
    wt = np.where(y == 1, n / (2 * pos), n / (2 * max(n - pos, 1)))
    p0 = float(np.clip((wt * y).sum() / wt.sum(), 1e-3, 1 - 1e-3))
    base = math.log(p0 / (1 - p0))
    edges = _bins(X, cfg["bins"])
    B = np.stack([np.searchsorted(e, X[:, j], side="left") for j, e in enumerate(edges)], 1)
    # searchsorted(left): корзина k ⇔ x ≤ edges[k] — так же решает дерево (x ≤ t → влево)
    F = np.full(n, base)
    trees = []
    for _ in range(cfg["trees"]):
        p = 1 / (1 + np.exp(-F))
        g, h = (p - y) * wt, np.maximum(p * (1 - p), 1e-6) * wt
        rows = np.flatnonzero(rng.random(n) < cfg["subsample"])
        tr = _fit_tree(B, edges, g, h, rows, cfg["depth"], cfg)
        trees.append(tr)
        F += cfg["lr"] * _tree_np(tr, X)
    return base, trees


def gbt_predict(base, trees, X, lr=GBT["lr"]):
    F = np.full(len(X), base)
    for tr in trees:
        F += lr * _tree_np(tr, X)
    return 1 / (1 + np.exp(-F))


def scores(y, yhat):
    tp = int(((yhat == 1) & (y == 1)).sum())
    fp = int(((yhat == 1) & (y == 0)).sum())
    fn = int(((yhat == 0) & (y == 1)).sum())
    prec = tp / max(tp + fp, 1)
    rec = tp / max(tp + fn, 1)
    return {"acc": float((yhat == y).mean()), "precision": prec, "recall": rec,
            "f1": 2 * prec * rec / max(prec + rec, 1e-9)}


def train(labels_path=LABELS_PATH, model_path=MODEL_PATH, folds=5):
    recs = load_labels(labels_path)
    if len(recs) < MIN_LABELS:
        raise ValueError(f"мало меток: {len(recs)} (нужно ≥ {MIN_LABELS}). Разметьте ещё фото: выбор + Space.")
    y = np.array([int(r["label"]) for r in recs])
    if y.min() == y.max():
        raise ValueError("все метки одного класса — нужны и «элемент», и «не элемент» (Space на проверенных фото)")
    X = np.array([vec(r["features"], FEATS) for r in recs])
    mean, std = X.mean(0), X.std(0) + 1e-6
    Xs = (X - mean) / std
    photos = sorted({(r.get("set"), r.get("photo")) for r in recs})
    fold_of = {p: i % folds for i, p in enumerate(photos)}
    fid = np.array([fold_of[(r.get("set"), r.get("photo"))] for r in recs])
    k = min(folds, len(photos))
    oof = {"logreg": np.zeros(len(y)), "gbt": np.zeros(len(y))}
    for f in range(k):
        tr, te = fid != f, fid == f
        if te.sum() == 0 or len(set(y[tr])) < 2:
            continue
        w, b = fit(Xs[tr], y[tr])
        oof["logreg"][te] = 1 / (1 + np.exp(-(Xs[te] @ w + b)))
        base, trees = fit_gbt(X[tr], y[tr], seed=f)
        oof["gbt"][te] = gbt_predict(base, trees, X[te])
    grid = np.round(np.arange(0.05, 0.951, 0.05), 2)
    best_thr = {}
    compare = {}
    for kind, pr in oof.items():
        thr = max(grid[(grid >= 0.2) & (grid <= 0.8)], key=lambda t: scores(y, (pr >= t).astype(int))["f1"])
        best_thr[kind] = float(thr)
        compare[kind] = scores(y, (pr >= thr).astype(int))
    kind = max(compare, key=lambda c: compare[c]["f1"])
    pr = oof[kind]
    curve = []
    for t in grid:
        s = scores(y, (pr >= t).astype(int))
        curve.append([float(t), round(s["recall"], 3), round(1 - s["precision"], 3)])
    rules = scores(y, np.array([int(r.get("auto", 0)) for r in recs]))
    model = {"version": 2, "kind": kind, "date": datetime.date.today().isoformat(), "features": FEATS,
             "threshold": best_thr[kind], "curve": curve, "n": int(len(y)), "n_pos": int(y.sum()),
             "n_photos": len(photos), "cv": compare[kind], "rules": rules, "compare": compare}
    if kind == "logreg":
        w, b = fit(Xs, y)
        model.update(mean=mean.tolist(), std=std.tolist(), weights=w.tolist(), bias=float(b),
                     top_features=sorted(zip(FEATS, w.tolist()), key=lambda t: -abs(t[1]))[:6])
    else:
        base, trees = fit_gbt(X, y)
        use = np.zeros(len(FEATS))
        for tr in trees:
            for j in tr["f"]:
                if j >= 0:
                    use[j] += 1
        model.update(base=base, lr=GBT["lr"], trees=trees,
                     top_features=[[FEATS[j], int(use[j])] for j in np.argsort(-use)[:6]])
    atomic_write(model_path, json.dumps(model, ensure_ascii=False, indent=1))
    return model
