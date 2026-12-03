"""0.9.2 (15_PRAVKI_PROEKTOR.md): коррекция под проектор в зале — КОНТР., ЧЁРНОЕ, ГАММА, НАСЫЩ. и ВКЛ / ВЫКЛ.
Действует только на то, что уходит на проектор: окно вывода и дубль экрана на вкладке ВЫВОД (проход FS_WARP).
Видоискатель и REC — без коррекции. В пресеты сцены не входит; LFO не вешаются.

Площадки — `<папка данных>\\venues\\<имя>.json`, хранят только ПРОЕКТОР (4 ручки + ВКЛ); выбранная — `venue`
в settings.json. Встроенная «— без коррекции —» — все ручки на нуле, удалить нельзя."""
import json
import logging
import re

import numpy as np

from smena.settings import DATA_DIR

log = logging.getLogger("smena.projector")

VENUE_DIR = DATA_DIR / "venues"
NONE_VENUE = "— без коррекции —"
# ключ: (подпись, мин, макс, по умолчанию, шаг)
KNOBS = {
    "con": ("КОНТР.", 0.0, 100.0, 0.0, 1.0),
    "black": ("ЧЁРНОЕ", -30.0, 10.0, 0.0, 1.0),
    "gam": ("ГАММА", 0.5, 2.0, 1.0, 0.01),
    "sat": ("НАСЫЩ.", -50.0, 50.0, 0.0, 1.0),
}
TIPS = {
    "con": "Контраст мягкой S-кривой: середина ярче, светлое не выгорает, тени не тонут. 0 — как есть",
    "black": "Вниз — тёмное становится по-настоящему чёрным: небо и туман без молочной дымки. Вверх — тени светлее "
             "для светлого зала",
    "gam": "Тени и середина светлее или темнее. Белое не меняется. 1.0 — как есть",
    "sat": "Цвет сочнее для бледного проектора. Вниз — спокойнее",
}
GLSL = """
uniform float black;   // −0.30…+0.10
uniform float gam;     // 0.5…2.0
uniform float con;     // 0…1
uniform float sat;     // −0.5…+0.5
uniform float cc_on;   // 0 / 1
vec3 projector(vec3 c) {
    c = black >= 0.0 ? mix(vec3(black), vec3(1.0), c)
                     : clamp((c + black) / (1.0 + black), 0.0, 1.0);
    c = pow(max(c, vec3(0.0)), vec3(1.0 / gam));
    vec3 s = c * c * (3.0 - 2.0 * c);
    c = mix(c, s, con);
    float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
    return clamp(mix(vec3(l), c, 1.0 + sat), 0.0, 1.0);
}
"""


def defaults():
    d = {k: v[3] for k, v in KNOBS.items()}
    d["on"] = True
    return d


def uniforms(d):
    """Ручки → значения шейдера (black / gam / con / sat — в единицах GLSL, cc_on)."""
    return {"black": d["black"] / 100.0, "gam": float(d["gam"]), "con": d["con"] / 100.0, "sat": d["sat"] / 100.0,
            "cc_on": 1.0 if d.get("on", True) else 0.0}


def neutral(d):
    return not d.get("on", True) or all(abs(d[k] - KNOBS[k][3]) < 1e-6 for k in KNOBS)


def apply_np(c, d):
    """То же, что GLSL projector(), для numpy (тесты и экран-кривая). c — массив 0..1."""
    u = uniforms(d)
    c = np.asarray(c, np.float64)
    if not u["cc_on"]:
        return c
    b = u["black"]
    c = b + (1 - b) * c if b >= 0 else np.clip((c + b) / (1 + b), 0, 1)
    c = np.power(np.maximum(c, 0), 1 / u["gam"])
    c = c + (c * c * (3 - 2 * c) - c) * u["con"]
    if c.ndim and c.shape[-1] == 3:
        lum = (c * np.array([0.2126, 0.7152, 0.0722])).sum(-1, keepdims=True)
        c = lum + (c - lum) * (1 + u["sat"])
    return np.clip(c, 0, 1)


def summary(d):
    """«контр. +18 · чёрное −6» — для строки под закрытыми панелями."""
    if not d.get("on", True):
        return "выкл."
    parts = []
    for k, (name, *_rest) in KNOBS.items():
        v, z = d[k], KNOBS[k][3]
        if abs(v - z) > 1e-6:
            parts.append(f"{name.lower()} " + (f"{v:.2f}" if k == "gam" else f"{v:+.0f}".replace("-", "−")))
    return " · ".join(parts) or "без коррекции"


# ------------------------------------------------------------------ площадки
def _file(name):
    return VENUE_DIR / (re.sub(r'[\\/:*?"<>|]', "_", name).strip() + ".json")


def venues():
    names = sorted(p.stem for p in VENUE_DIR.glob("*.json")) if VENUE_DIR.is_dir() else []
    return [NONE_VENUE] + names


def load_venue(name):
    """Ручки площадки или None (нет файла / битый файл — не падать)."""
    if name == NONE_VENUE:
        return defaults()
    try:
        data = json.loads(_file(name).read_text(encoding="utf-8"))
    except Exception as e:                    # noqa: BLE001
        log.info("площадка %s: %s", name, e)
        return None
    d = defaults()
    for k, (_, lo, hi, *_r) in KNOBS.items():
        if k in data:
            d[k] = max(lo, min(hi, float(data[k])))
    d["on"] = bool(data.get("on", True))
    return d


def save_venue(name, d):
    if name == NONE_VENUE or not name.strip():
        raise ValueError("имя площадки")
    VENUE_DIR.mkdir(parents=True, exist_ok=True)
    data = {k: d[k] for k in KNOBS}
    data["on"] = bool(d.get("on", True))
    _file(name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def delete_venue(name):
    if name != NONE_VENUE:
        _file(name).unlink(missing_ok=True)
