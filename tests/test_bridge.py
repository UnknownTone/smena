"""Мост к Claude (0.2): описание ручек, проверка значений, живой API (токен, set/save), MCP-сервер по stdio,
запись конфига Claude Desktop (во временный файл — настоящий конфиг не трогается)."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import tests  # noqa: F401
from smena.bridge import BRIDGE_FILE, SPECS, check_value, describe
from smena.params import PRESET_KEYS, TRIGGER_KEYS

ROOT = Path(__file__).resolve().parents[1]


def run_in_thread(fn, timeout=20):
    """fn() в отдельном потоке, главный поток крутит события Qt (мост выполняет запросы в главном потоке)."""
    from tests.ui_harness import app
    box = {}
    t = threading.Thread(target=lambda: box.update(r=fn()), daemon=True)
    t.start()
    end = time.monotonic() + timeout
    while t.is_alive() and time.monotonic() < end:
        app().processEvents()
        time.sleep(0.01)
    if t.is_alive():
        raise TimeoutError("нет ответа")
    return box.get("r")


class SpecTests(unittest.TestCase):
    def test_describe_covers_everything(self):
        keys = {d["key"] for d in describe()}
        self.assertTrue(set(PRESET_KEYS) <= keys)
        self.assertTrue(set(TRIGGER_KEYS) <= keys)
        self.assertIn("effect", SPECS["fx.diff.amt"])
        self.assertIn("hint", SPECS["T"])

    def test_check_value(self):
        self.assertEqual(check_value("T", 999, SPECS["T"]), SPECS["T"]["max"])      # ограничение диапазоном
        self.assertEqual(check_value("fx.diff.on", True, SPECS["fx.diff.on"]), True)
        with self.assertRaises(ValueError):
            check_value("fx.diff.on", "да", SPECS["fx.diff.on"])
        with self.assertRaises(ValueError):
            check_value("T", "16", SPECS["T"])
        self.assertEqual(check_value("lfo.wires", [[2, "fx.diff.amt"]], SPECS["lfo.wires"]), [[2, "fx.diff.amt"]])
        with self.assertRaises(ValueError):
            check_value("lfo.wires", [[9, "T"]], SPECS["lfo.wires"])


class LiveBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.ui_harness import window
        cls.win = window()
        cls.win.set_bridge(True, save=False)
        cfg = json.loads(BRIDGE_FILE.read_text(encoding="utf-8"))
        cls.port, cls.token = cfg["port"], cfg["token"]

    @classmethod
    def tearDownClass(cls):
        cls.win.set_bridge(False, save=False)
        assert not BRIDGE_FILE.exists()

    def rpc(self, method, params=None, token=None):
        def go():
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
            body = json.dumps({"token": token or self.token, "method": method, "params": params or {}})
            c.request("POST", "/rpc", body.encode(), {"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read().decode("utf-8"))
        return run_in_thread(go)

    def test_wrong_token(self):
        code, resp = self.rpc("get_state", token="x" * 32)
        self.assertEqual(code, 403)
        self.assertFalse(resp["ok"])

    def test_state_and_set(self):
        code, resp = self.rpc("set_params", {"values": {"fx.diff.on": True, "fx.diff.amt": 250, "T": 8}})
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(self.win.params["fx.diff.amt"], 100.0)          # 250 → предел 100
        self.assertTrue(self.win.params["fx.diff.on"])
        _, st = self.rpc("get_state")
        self.assertEqual(st["result"]["values"]["T"], 8.0)
        _, bad = self.rpc("set_params", {"values": {"нет_такого": 1}})
        self.assertFalse(bad["ok"])
        self.win.params.reset_effects()

    def test_presets(self):
        _, r = self.rpc("save_preset", {"name": "claude-test"})
        self.assertTrue(r["ok"], r)
        _, again = self.rpc("save_preset", {"name": "claude-test"})
        self.assertFalse(again["ok"])                                     # без overwrite не перезаписывает
        _, names = self.rpc("list_presets")
        self.assertIn("claude-test", names["result"])
        _, ld = self.rpc("load_preset", {"name": "claude-test"})
        self.assertTrue(ld["ok"], ld)
        _, bad = self.rpc("save_preset", {"name": "../evil"})
        self.assertFalse(bad["ok"])

    def test_mcp_server_stdio(self):
        """MCP-сервер отдельным процессом: initialize → tools/list → tools/call get_state."""
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_state", "arguments": {}}}]
        inp = "".join(json.dumps(m) + "\n" for m in msgs).encode()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")

        def go():
            p = subprocess.run([sys.executable, str(ROOT / "tools/claude_bridge/smena_mcp.py")], input=inp,
                               capture_output=True, env=env, timeout=30)
            return [json.loads(x) for x in p.stdout.decode("utf-8").splitlines() if x.strip()]
        out = run_in_thread(go, 40)
        self.assertEqual([m["id"] for m in out], [1, 2, 3])
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "smena")
        names = {t["name"] for t in out[1]["result"]["tools"]}
        self.assertTrue({"describe_params", "set_params", "save_preset"} <= names)
        self.assertFalse(out[2]["result"]["isError"], out[2])
        self.assertIn("values", json.loads(out[2]["result"]["content"][0]["text"]))


class DesktopConfigTests(unittest.TestCase):
    def test_merge_keeps_other_servers(self):
        from smena.claude_setup import merge_desktop_config
        d = Path(tempfile.mkdtemp())
        f = d / "claude_desktop_config.json"
        f.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}), encoding="utf-8")
        backup = merge_desktop_config(f)
        data = json.loads(f.read_text(encoding="utf-8"))
        self.assertIn("other", data["mcpServers"])
        self.assertIn("smena", data["mcpServers"])
        self.assertEqual(data["theme"], "dark")
        self.assertTrue(backup and backup.is_file())


if __name__ == "__main__":
    unittest.main()
