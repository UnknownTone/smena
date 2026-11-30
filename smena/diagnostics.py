"""Подсказка для статуса (0.2.1): какие ручки выкручены в крайние положения — «где искать», если с картинкой
что-то не так (мерцает, пусто, дёргается, темно). Только чтение Params, без побочных эффектов."""
from smena.triggers_table import EFFECTS, GLOBAL_BY_KEY, RANGES, SCENE_BY_KEY, TRIGGERS

# ключ → (условие «край», короткий текст для строки). x — значение, lo/hi — диапазон
RULES = {
    "bright": (lambda x, lo, hi: x <= 25 or x >= 180, "ЯРКОСТЬ {v:.0f} %"),
    "strength": (lambda x, lo, hi: x <= 10, "СИЛА ЭФФ. {v:.0f} % — фото почти без элементов"),
    "orig": (lambda x, lo, hi: x >= 95, "ОРИГИНАЛ {v:.0f} % — фото как есть"),
    "gran": (lambda x, lo, hi: x <= 1, "ЭЛЕМЕНТЫ {v:.0f} — двигать нечего"),
    "fx": (lambda x, lo, hi: x >= 180 or x <= 5, "FX {v:.0f} %"),
    "flicker_in": (lambda x, lo, hi: x >= 80, "МЕРЦ {v:.0f} % — почти всё мерцает"),
    "pwm": (lambda x, lo, hi: x >= 90, "ПРОВАЛ {v:.0f} % — элементы пропадают на обрывах"),
    "strips": (lambda x, lo, hi: x >= 180, "СКОЛЬЖ. {v:.0f} %"),
    "ks_max": (lambda x, lo, hi: x <= 1, "ЗАМЕДЛ. 1 — без замедления"),
    "T": (lambda x, lo, hi: x <= 4, "ПЕРИОД {v:.0f} — фото меняются очень часто"),
    "tr.dur": (lambda x, lo, hi: x <= 0.5, "ДЛИТ. {v:g} — смена кадра рывком"),
    "orig.flash": (lambda x, lo, hi: x >= 80, "ВСПЫШКА {v:.0f} % — вспышки почти у каждого фото"),
    "sync_ms": (lambda x, lo, hi: abs(x) >= 150, "ЗАДЕРЖКА {v:+.0f} мс"),
    "geom": (lambda x, lo, hi: x >= 90, "ГЕОМЕТРИЯ {v:.0f} % — элементы почти круглые"),
}


def _label(key):
    g = GLOBAL_BY_KEY.get(key) or SCENE_BY_KEY.get(key)
    return g.label if g else key


def extremes(p, limit=6):
    """Список коротких строк «что выкручено» (не больше limit), самое подозрительное — первым."""
    out = []
    for key, (cond, text) in RULES.items():
        lo, hi = RANGES.get(key, (0.0, 1.0))
        try:
            x = float(p[key])
        except (KeyError, TypeError, ValueError):
            continue
        if cond(x, lo, hi):
            out.append(text.format(v=x))
    for e in EFFECTS:                                   # эффекты на полной силе
        if p[f"fx.{e.id}.on"] and p[f"fx.{e.id}.amt"] >= 90:
            out.append(f"{e.name} {p[f'fx.{e.id}.amt']:.0f} %")
    hot = [t for t in TRIGGERS if p[f"t{t.n}.on"] and (p[f"t{t.n}.gain"] >= 190 or p[f"t{t.n}.sens"] >= 190)]
    if hot:
        out.append("триггеры на пределе: " + ", ".join(f"№{t.n} {t.short}" for t in hot[:4]))
    off = [t for t in TRIGGERS if not p[f"t{t.n}.on"]]
    if len(off) >= 15:
        out.append(f"выключено {len(off)} из 20 триггеров")
    return out[:limit]
