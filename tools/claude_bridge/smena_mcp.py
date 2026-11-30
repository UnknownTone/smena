r"""MCP-сервер SMENA для Claude Desktop / Claude Code (stdio, JSON-RPC 2.0; только стандартная библиотека).

Передаёт вызовы инструментов в запущенную SMENA через её локальный мост (smena/bridge.py): адрес и токен —
в <папка данных SMENA>/bridge.json (появляется, когда на вкладке ПРЕСЕТЫ включён «МОСТ»).

Подключение (окно «ПОДКЛЮЧИТЬ К CLAUDE…» в SMENA показывает готовые строки):
  Claude Code:    claude mcp add smena -- "<python.exe>" "<путь>\tools\claude_bridge\smena_mcp.py"
  Claude Desktop: claude_desktop_config.json → "mcpServers": {"smena": {"command": ..., "args": [...]}}
Переменная SMENA_DATA_DIR — другая папка данных (тесты).
"""
import http.client
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROTOCOL = "2025-06-18"
INSTRUCTIONS = (
    "SMENA — программа живого визуала: слушает музыку и собирает картинку из элементов фотографий. "
    "Чтобы собрать пресет по описанию: 1) describe_params — все ручки с диапазонами и смыслом; 2) get_state — "
    "что стоит сейчас; 3) set_params — поменять нужные ручки (несколько за раз); 4) если автору нравится — "
    "save_preset с новым именем (существующий пресет не перезаписывать без его согласия). Медленная музыка "
    "(эмбиент, дрон): большой ПЕРИОД T, наплыв, ДИФФУЗИЯ, малые FX и СКОЛЬЖ.; быстрая (техно, спидкор): малый T, "
    "РЕЗ / МЕРЦ, СОРТИРОВКА и 1-БИТ, большие FX. Эффекты — ключи fx.<id>.on и fx.<id>.amt.")

TOOLS = [
    ("describe_params", "Все ручки SMENA: ключ, название, диапазон, единицы, что делает. Вызывать первым, "
                        "перед set_params.", {}),
    ("get_state", "Текущие значения всех ручек, имя пресета, номер фото, темп.", {}),
    ("set_params", "Поменять ручки. Значения проверяются; числа ограничиваются диапазоном.",
     {"values": {"type": "object", "description": "{ключ: значение}, ключи — из describe_params"}}),
    ("list_presets", "Имена сохранённых пресетов.", {}),
    ("load_preset", "Загрузить пресет.", {"name": {"type": "string"}}),
    ("save_preset", "Сохранить текущие ручки в пресет.",
     {"name": {"type": "string"}, "overwrite": {"type": "boolean", "description": "перезаписать существующий"}}),
    ("next_photo", "Следующее фото (на ближайшей сильной доле).", {}),
    ("goto_photo", "Перейти к фото по номеру (с 1).", {"index": {"type": "integer"}}),
]


def version():
    try:
        from smena import VERSION
        return VERSION
    except Exception:
        return "0.2"


def bridge_file():
    if os.environ.get("SMENA_DATA_DIR"):
        return Path(os.environ["SMENA_DATA_DIR"]) / "bridge.json"
    from smena.runtime import data_dir
    return data_dir() / "bridge.json"


def call_smena(method, params):
    f = bridge_file()
    if not f.is_file():
        raise RuntimeError("SMENA не слушает: запустите SMENA 0.2 и включите «МОСТ» на вкладке ПРЕСЕТЫ")
    cfg = json.loads(f.read_text(encoding="utf-8"))
    body = json.dumps({"token": cfg["token"], "method": method, "params": params}, ensure_ascii=False).encode()
    c = http.client.HTTPConnection("127.0.0.1", int(cfg["port"]), timeout=15)
    try:
        c.request("POST", "/rpc", body, {"Content-Type": "application/json"})
        resp = json.loads(c.getresponse().read().decode("utf-8"))
    except OSError as e:
        raise RuntimeError(f"SMENA не отвечает ({e}) — программа закрыта или мост выключен") from e
    finally:
        c.close()
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error", "ошибка SMENA"))
    return resp["result"]


def handle(msg):
    """Один JSON-RPC запрос → ответ (None для уведомлений)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "smena", "version": version()},
            "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": n, "description": d, "inputSchema": {"type": "object", "properties": props,
                                                          "required": [k for k in props if k in ("values", "name",
                                                                                                 "index")]}}
            for n, d, props in TOOLS]}}
    if method == "tools/call":
        p = msg.get("params", {})
        name, args = p.get("name"), p.get("arguments") or {}
        if name not in {t[0] for t in TOOLS}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"нет инструмента {name}"}}
        try:
            res = call_smena(name, args)
            text, err = json.dumps(res, ensure_ascii=False), False
        except Exception as e:
            text, err = str(e), True
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": err}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"нет метода {method}"}}


def main():
    inp = sys.stdin.buffer
    out = sys.stdout.buffer
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "не JSON"}}
        else:
            resp = handle(msg) if isinstance(msg, dict) else None
        if resp is not None:
            out.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            out.flush()


if __name__ == "__main__":
    main()
