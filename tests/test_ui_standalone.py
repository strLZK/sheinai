"""验证提交包解压后（不含 O2_AI商品审核官_资料包）Web UI 仍可正常启动与操作。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui import server as ui_server  # noqa: E402

BUILD = ROOT / "build"


class StandaloneWebUI(unittest.TestCase):
    def setUp(self):
        if not (BUILD / "artifact_manifest.json").exists():
            self.skipTest("build/ 不存在")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        missing_kit = self.root / "nonexistent_kit"

        self.patches = [
            patch.object(ui_server, "STATE", self.root / "ui" / "state.json"),
            patch.object(ui_server, "RUNS", self.root / "ui" / "runs"),
            patch.object(ui_server, "JOBS_DIR", self.root / "ui" / "jobs"),
            patch.object(ui_server, "VERSIONS", self.root / "ui" / "versions"),
            patch.object(ui_server, "KIT_DIR", missing_kit),
            patch.object(ui_server, "DEFAULT_RULES", missing_kit / "rules.jsonl"),
            patch.object(ui_server, "DEFAULT_CONFIG", missing_kit / "config.json"),
            patch.object(ui_server, "DEFAULT_DATA", missing_kit / "inputs"),
            patch.object(ui_server, "DEFAULT_GOLD", missing_kit / "gold.jsonl"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _call(self, method: str, path: str, body: dict | None = None) -> tuple[int, bytes]:
        raw_in = json.dumps(body).encode("utf-8") if body is not None else b""
        handler = object.__new__(ui_server.Handler)
        handler.path = path
        handler.headers = {"Content-Length": str(len(raw_in))}
        handler.rfile = io.BytesIO(raw_in)
        captured: dict = {}

        def _capture_send(code: int, payload: bytes, ctype: str = "application/json; charset=utf-8"):
            captured["code"] = code
            captured["body"] = payload
            captured["ctype"] = ctype

        handler._send = _capture_send
        if method == "GET":
            handler.do_GET()
        else:
            handler.do_POST()
        return captured["code"], captured["body"]

    def test_web_serves_without_data_kit(self):
        code, html = self._call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"<html", html.lower())

        code, raw = self._call("GET", "/api/rules")
        self.assertEqual(code, 200)
        rules = json.loads(raw.decode("utf-8"))
        self.assertEqual(rules["count"], 62)
        self.assertEqual(rules["built"], 62)

        code, raw = self._call("POST", "/api/rules/import", {})
        self.assertEqual(code, 200)
        imp = json.loads(raw.decode("utf-8"))
        self.assertEqual(imp["unique"], 62)
        self.assertEqual(imp["errors"], [])

        code, raw = self._call("GET", "/api/versions")
        self.assertEqual(code, 200)
        vers = json.loads(raw.decode("utf-8"))
        self.assertEqual(vers["baseline"], "baseline")

        code, raw = self._call("POST", "/api/build", {"rule_id": "R013", "version": "3.0"})
        self.assertEqual(code, 200)
        built = json.loads(raw.decode("utf-8"))
        self.assertTrue(built["ok"])

        code, raw = self._call("POST", "/api/infer", {"perceiver": "null", "limit": 2})
        self.assertEqual(code, 400)
        err = json.loads(raw.decode("utf-8"))
        self.assertEqual(err["error"], "input_not_found")

    def test_configure_paths_overrides_defaults(self):
        custom = self.root / "my_kit"
        ui_server.configure_paths(kit=str(custom))
        self.assertEqual(ui_server.DEFAULT_RULES, custom.resolve() / "04_最小对接样例" / "rules.jsonl")
        self.assertEqual(ui_server.DEFAULT_DATA, custom.resolve() / "03_公开开发集" / "inputs")
        self.assertEqual(ui_server.DEFAULT_GOLD,
                         custom.resolve() / "03_公开开发集" / "references" / "audit_gold.jsonl")


if __name__ == "__main__":
    unittest.main()
