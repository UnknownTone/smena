"""Мост к Claude (0.2): локальный API SMENA для MCP-сервера tools/claude_bridge/smena_mcp.py.

Слушает только 127.0.0.1, каждый запрос — с токеном из <папка данных>/bridge.json (его читает MCP-сервер).
Снимки и звук через мост не ходят — только ручки, пресеты и статус. По умолчанию выключен (тумблер на вкладке
ПРЕСЕТЫ). Запросы приходят в поток HTTP-сервера, а выполняются в главном потоке Qt (poll() из таймера окна) —
параметры меняются так же, как от руки.

Протокол: POST /rpc {"token": "...", "method": "...", "params": {...}} → {"ok": true, "result": ...} | {"ok": false,
"error": "..."}. Методы — METHODS ниже (их же отдаёт MCP-сервер как инструменты).
"""
import json
import logging
import queue
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from smena.params import DEFAULTS, PRESET_KEYS, TRIGGER_KEYS, Params
from smena.settings import DATA_DIR
from smena.triggers_table import (EFFECTS, GAIN_RANGE, GLOBALS, LFO_SYNC_KEYS, SCENE_BY_KEY, SENS_RANGE, TRIGGERS,
                                  TRANSITIONS)

log = logging.getLogger("smena.bridge")
BRIDGE_FILE = DATA_DIR / "bridge.json"
MAX_BODY = 256 * 1024

METHODS = {
    "describe_params": "все ручки SMENA: ключ, название, диапазон, единицы, что делает (для пресетов по заданию)",
    "get_state": "текущие значения всех ручек, пресет, фото, темп",
    "set_params": "поменять ручки: {values: {ключ: значение}} — значения проверяются и ограничиваются диапазоном",
    "list_presets": "имена пресетов",
    "load_preset": "загрузить пресет {name}",
    "save_preset": "сохранить текущие ручки в пресет {name, overwrite?}",
    "next_photo": "следующее фото на ближайшей сильной доле",
    "goto_photo": "к фото номер {index} (с 1)",
}


def describe():
    """Описание всех ключей пресета и таблицы триггеров — из той же таблицы, что фейдеры программы."""
    out = []
    by_key = {g.key: g for g in GLOBALS}
    by_key.update(SCENE_BY_KEY)
    for k in PRESET_KEYS:
        d = DEFAULTS[k]
        g = by_key.get(k)
        if g:
            item = {"key": k, "label": g.label, "type": "number", "min": g.lo, "max": g.hi, "step": g.step,
                    "unit": g.unit, "default": g.default, "hint": g.hint}
            if k == "tr.kind":
                item["values"] = {i: n for i, n in enumerate(TRANSITIONS)}
        elif isinstance(d, bool):
            item = {"key": k, "type": "bool", "default": d}
            if k == "tr.rev":
                item["hint"] = "ИНВЕРСИЯ: показ от последнего фото к первому (порядок «по папке» и «туда-обратно»)"
        elif k.startswith("lfo") and k != "lfo.wires":
            item = {"key": k, "type": "number" if not k.endswith(".sync") else "bool", "default": d,
                    "hint": "LFO: wave 0 синус · 1 треугольник · 2 пила · 3 меандр · 4 S&H; rate — скорость; "
                            "depth — глубина 0–100; sync — с темпом"}
        elif k == "lfo.wires":
            item = {"key": k, "type": "list", "default": d,
                    "hint": "провода [[номер LFO 1–4, ключ фейдера], …] — LFO качает этот фейдер; ключ lfo<j>.rate / "
                            "lfo<j>.depth — LFO качает скорость / глубину другого LFO, lfo<j>.sync_in — сбрасывает "
                            "его фазу на каждом своём цикле"}
        else:
            item = {"key": k, "type": type(d).__name__, "default": d}
        out.append(item)
    for e in EFFECTS:
        for item in out:
            if item["key"] in (f"fx.{e.id}.on", f"fx.{e.id}.amt"):
                item["effect"] = {"name": e.name, "hint": e.hint, "roots": e.roots, "music": e.music}
    for t in TRIGGERS:
        out.append({"key": f"t{t.n}.on", "type": "bool", "default": True, "trigger": t.n, "label": t.short,
                    "hint": f"триггер №{t.n} {t.short}: {t.name} → {t.action}"})
        out.append({"key": f"t{t.n}.gain", "type": "number", "min": GAIN_RANGE[0], "max": GAIN_RANGE[1],
                    "unit": "%", "default": 100.0, "trigger": t.n, "hint": f"сила действия триггера №{t.n}"})
        out.append({"key": f"t{t.n}.sens", "type": "number", "min": SENS_RANGE[0], "max": SENS_RANGE[1],
                    "unit": "%", "default": 100.0, "trigger": t.n, "hint": f"чувствительность триггера №{t.n}"})
    return out


def check_value(k, v, spec):
    """Значение для ключа: тип и диапазон по описанию; ошибка — ValueError с понятным текстом."""
    t = spec.get("type")
    if t == "bool":
        if not isinstance(v, bool):
            raise ValueError(f"{k}: нужно true/false")
        return v
    if t == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{k}: нужно число")
        lo, hi = spec.get("min"), spec.get("max")
        v = float(v)
        if lo is not None:
            v = max(float(lo), min(float(hi), v))
        return v
    if t == "list" and k == "lfo.wires":
        wires = []
        for w in v if isinstance(v, list) else []:
            if (isinstance(w, list) and len(w) == 2 and int(w[0]) in (1, 2, 3, 4) and isinstance(w[1], str)
                    and (w[1] in SPEC_KEYS or w[1] in LFO_SYNC_KEYS)):
                wires.append([int(w[0]), w[1]])
            else:
                raise ValueError(f"lfo.wires: неверный провод {w!r}")
        return wires
    if t == "str":
        return str(v)
    raise ValueError(f"{k}: этот ключ не меняется через мост")


SPECS = {d["key"]: d for d in describe()}
SPEC_KEYS = set(SPECS)


class Bridge:
    """HTTP-сервер в своём потоке; poll() из главного потока выполняет пришедшие запросы."""

    def __init__(self, win):
        self.win = win
        self.httpd = None
        self.thread = None
        self.token = None
        self.port = None
        self.q = queue.Queue()

    @property
    def running(self):
        return self.httpd is not None

    def start(self, port=0):
        if self.httpd:
            return self.port
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                if self.path != "/rpc":
                    return self._send(404, {"ok": False, "error": "нет такого пути"})
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    return self._send(413, {"ok": False, "error": "пустой или слишком большой запрос"})
                try:
                    req = json.loads(self.rfile.read(n).decode("utf-8"))
                except ValueError:
                    return self._send(400, {"ok": False, "error": "не JSON"})
                if not isinstance(req, dict) or not secrets.compare_digest(str(req.get("token", "")), bridge.token):
                    return self._send(403, {"ok": False, "error": "неверный токен"})
                done = threading.Event()
                box = {}
                bridge.q.put((req.get("method"), req.get("params") or {}, box, done))
                if not done.wait(10):
                    return self._send(504, {"ok": False, "error": "SMENA не ответила (окно занято?)"})
                self._send(200, box["resp"])

            def _send(self, code, obj):
                b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.token = secrets.token_hex(16)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="claude-bridge", daemon=True)
        self.thread.start()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BRIDGE_FILE.write_text(json.dumps({"port": self.port, "token": self.token}), encoding="utf-8")
        log.info("мост к Claude: 127.0.0.1:%d", self.port)
        return self.port

    def stop(self):
        if not self.httpd:
            return
        self.httpd.shutdown()
        self.httpd.server_close()
        self.httpd = None
        try:
            BRIDGE_FILE.unlink()
        except OSError:
            pass
        log.info("мост к Claude: выключен")

    # ----------------------------------------------------------- главный поток
    def poll(self):
        while True:
            try:
                method, params, box, done = self.q.get_nowait()
            except queue.Empty:
                return
            try:
                box["resp"] = {"ok": True, "result": self.call(method, params)}
            except Exception as e:                       # ошибка запроса — ответ, а не падение программы
                box["resp"] = {"ok": False, "error": str(e)}
            done.set()

    def call(self, method, a):
        win, p = self.win, self.win.params
        if method == "describe_params":
            return describe()
        if method == "get_state":
            m = win.clock.master
            return {"preset": p.current, "photo": (m.index + 1) if m else None, "photos": len(win.clock.entries),
                    "bpm": round(win.engine.beat.grid_bpm, 1),
                    "values": {k: p[k] for k in PRESET_KEYS + TRIGGER_KEYS}}
        if method == "set_params":
            vals = a.get("values")
            if not isinstance(vals, dict) or not vals:
                raise ValueError("нужно values: {ключ: значение}")
            unknown = [k for k in vals if k not in SPECS]
            if unknown:
                raise ValueError("неизвестные ключи: " + ", ".join(unknown[:10]))
            clean = {k: check_value(k, v, SPECS[k]) for k, v in vals.items()}
            for k, v in clean.items():
                p.set(k, v)
            win.engine.log_event(f"Claude: изменено {len(clean)} ручек")
            return {"set": clean}
        if method == "list_presets":
            return Params.preset_names()
        if method == "load_preset":
            n = str(a.get("name", ""))
            if n not in Params.preset_names():
                raise ValueError(f"нет пресета «{n}»")
            p.load_preset(n)
            win.presets_tab._remember(n)
            win.presets_tab.refresh()
            win.engine.log_event(f"Claude: пресет «{n}»")
            return {"preset": n}
        if method == "save_preset":
            n = str(a.get("name", "")).strip()
            if not n or any(c in n for c in '\\/:*?"<>|') or len(n) > 60:
                raise ValueError("имя пресета: 1–60 знаков, без \\ / : * ? \" < > |")
            if n in Params.preset_names() and not a.get("overwrite"):
                raise ValueError(f"пресет «{n}» уже есть — overwrite: true, чтобы перезаписать")
            win.presets_tab.save(n)
            win.engine.log_event(f"Claude: сохранён пресет «{n}»")
            return {"preset": n}
        if method == "next_photo":
            win.go_next()
            return {"ok": True}
        if method == "goto_photo":
            i = int(a.get("index", 0))
            if not 1 <= i <= len(win.clock.entries):
                raise ValueError(f"фото с 1 по {len(win.clock.entries)}")
            win.clock.goto(i - 1)
            return {"photo": i}
        raise ValueError(f"нет метода «{method}»")
