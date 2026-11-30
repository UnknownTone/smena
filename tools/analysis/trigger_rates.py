r"""Замер срабатываний 20 триггеров детектором SMENA на треках (как в 0.2.1 п. 7): сколько раз и сколько в минуту.

Звук подаётся блоками по 512 сэмплов с «виртуальным» временем — как в офлайн-рендере, быстрее реального.
Все каналы ВКЛ, СИЛА и ЧУВСТВ. по умолчанию (или таблица триггеров --triggers ФАЙЛ.json).

Запуск (.venv-smena):  python tools/analysis/trigger_rates.py ТРЕК [ТРЕК …] [--dur 0] [--triggers файл.json]
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SMENA_DATA_DIR", str(Path(os.environ.get("TEMP", ".")) / "smena_rates"))

import numpy as np  # noqa: E402

SR, HOP = 48000, 512


def decode(track, dur):
    import subprocess
    from smena.audio.capture import ffmpeg_exe
    cmd = [ffmpeg_exe(), "-v", "error", "-i", str(track)] + (["-t", str(dur)] if dur else []) + \
          ["-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]
    p = subprocess.run(cmd, capture_output=True, check=True)
    return np.frombuffer(p.stdout, np.float32).reshape(-1, 2)


def measure(audio, table=None):
    from smena.audio.capture import AudioEngine
    from smena.audio.triggers import Triggers
    from smena.params import Params
    p = Params()
    if table:
        data = json.loads(Path(table).read_text(encoding="utf-8"))
        for k, v in data.items():
            if k in p.v:
                p.v[k] = v
    eng = AudioEngine()
    eng.log_event = lambda *a, **k: None
    tr = eng.triggers = Triggers(eng, p)
    tr.t0 = 0.0
    n = len(audio) // HOP
    for i in range(n):
        eng._process(audio[i * HOP:(i + 1) * HOP], (i + 1) * HOP / SR)
    tr.count_t0 = 0.0
    return dict(tr.counts), n * HOP / SR


def main():
    from smena.triggers_table import TRIGGERS
    ap = argparse.ArgumentParser()
    ap.add_argument("tracks", nargs="+")
    ap.add_argument("--dur", type=float, default=0.0, help="секунд с начала каждого трека (0 — целиком)")
    ap.add_argument("--triggers", default=None)
    a = ap.parse_args()
    total, total_s = {t.n: 0 for t in TRIGGERS}, 0.0
    rows = []
    for tr in a.tracks:
        counts, sec = measure(decode(tr, a.dur), a.triggers)
        rows.append((Path(tr).stem, counts, sec))
        for k, v in counts.items():
            total[k] += v
        total_s += sec
    head = "№   триггер  " + "".join(f"{name[:14]:>16}" for name, _, _ in rows) + f"{'всего':>16}"
    print(head)
    for t in TRIGGERS:
        cells = "".join(f"{c[t.n]:>7d} {c[t.n] / (s / 60):6.1f}/м" for _, c, s in rows)
        print(f"{t.n:<3d} {t.short:<8s} {cells}{total[t.n]:>7d} {total[t.n] / (total_s / 60):6.1f}/м")
    print(f"длительность: {total_s / 60:.1f} мин")


if __name__ == "__main__":
    main()
