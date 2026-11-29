"""感知层提示词自检：模板替换必须干净（曾因 str.format 与 JSON 花括号冲突全量报错）。"""
from __future__ import annotations

import sys
import json
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.policies import POLICIES  # noqa: E402
from audit.build.compile_rules import compile_rule  # noqa: E402
from audit.engine.decision import decide  # noqa: E402
from audit.perceive.vlm import DEFAULT_FIELDS, VlmPerceiver, build_prompt  # noqa: E402


class PromptBuild(unittest.TestCase):
    def test_no_placeholders_left(self):
        for key, policy in POLICIES.items():
            text = build_prompt(policy)
            for token in ("__FIELDS__", "__FIRST_FIELD__", "__HINT__", "__EXTRA_VISUAL__",
                          "__RULE_TEXT__"):
                self.assertNotIn(token, text, f"{key} left {token}")

    def test_keeps_json_example_intact(self):
        text = build_prompt(POLICIES["B001@3.0"])
        self.assertIn('"fields":', text)
        self.assertIn('"visual":', text)

    def test_default_fields_for_b001(self):
        text = build_prompt(POLICIES["B001@3.0"])
        for field in DEFAULT_FIELDS:
            self.assertIn(field, text)

    def test_rule_specific_fields(self):
        text = build_prompt(POLICIES["R014@3.0"])
        self.assertIn("批次号", text)
        self.assertNotIn("覆盖型号", text)

    def test_r021_uses_exact_rule_without_other_label_checks(self):
        rule_text = "“型号”和“材料编号”须位于同一张具有可辨认边界的标签中。分散在两张标签上，即使同框也不满足要求。"
        artifact = compile_rule({"rule_id": "R021", "version": "3.0", "rule_text": rule_text})
        prompt = build_prompt(artifact["policy"])
        self.assertIn(rule_text, prompt)
        self.assertNotIn("tag_on_outer_package", prompt)
        self.assertNotIn("label_connected", prompt)
        self.assertNotIn("label_obstructed", prompt)
        self.assertEqual(artifact["policy"]["extract"]["source_rule_text"], rule_text)


class StructuredFieldValue(unittest.TestCase):
    def test_r050_accepts_array_and_json_string_from_model(self):
        rows = [{"component_id": "a", "model": "EDU-753"},
                {"component_id": "b", "model": "EDU-268"}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "material.bin").write_bytes(b"test material")
            task = {
                "audit_unit_id": "test-r050", "sample_id": "test-sample",
                "rule_id": "R050", "rule_version": "3.0", "review_date": "2026-06-15",
                "metadata": {"declared_components": rows},
                "materials": [{"material_id": "m1", "role": "certificate_pages",
                               "relative_path": "material.bin", "media_type": "application/octet-stream",
                               "page_index": 1}],
            }
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            for value in (rows, json.dumps(rows)):
                with self.subTest(value_type=type(value).__name__):
                    response = {"fields": [{"material_id": "m1", "key": "组件表",
                                            "value": value, "readable": True}],
                                "visual": {"component_table_complete": True}}
                    with patch.object(perceiver, "_post", return_value={
                        "choices": [{"message": {"content": json.dumps(response)}}]}):
                        observed = perceiver.read(task, POLICIES["R050@3.0"])
                    self.assertEqual(json.loads(observed.get("组件表").value), rows)
                    self.assertEqual(decide(task, POLICIES["R050@3.0"], observed).label, "pass")


class PerceptionCache(unittest.TestCase):
    def test_reuses_identical_task_but_not_different_material_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "material.bin").write_bytes(b"same image bytes")
            task = {
                "rule_id": "R021", "rule_version": "3.0", "review_date": "2026-06-15",
                "metadata": {},
                "materials": [{"material_id": "m1", "role": "package_photos",
                               "relative_path": "material.bin", "media_type": "application/octet-stream",
                               "page_index": 1}],
            }
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model",
                                     root, cache_dir=root / "cache")

            def respond(payload):
                material_line = payload["messages"][0]["content"][2]["text"]
                material_id = material_line.split(" ")[0].split("=", 1)[1]
                answer = {"fields": [{"material_id": material_id, "key": "型号",
                                      "value": "EDU-753", "readable": True}]}
                return {"choices": [{"message": {"content": json.dumps(answer)}}]}

            with patch.object(perceiver, "_post", side_effect=respond) as post:
                first = perceiver.read(task, POLICIES["R021@3.0"])
                repeated = perceiver.read(task, POLICIES["R021@3.0"])
                changed = deepcopy(task)
                changed["materials"][0]["material_id"] = "m2"
                second = perceiver.read(changed, POLICIES["R021@3.0"])
                changed["materials"][0]["page_index"] = 2
                third = perceiver.read(changed, POLICIES["R021@3.0"])

            self.assertEqual(post.call_count, 3)
            self.assertEqual([entry["cache_hit"] for entry in perceiver.call_log],
                             [False, True, False, False])
            self.assertEqual(first.fields[0].material_id, "m1")
            self.assertEqual(repeated.fields[0].material_id, "m1")
            self.assertEqual(second.fields[0].material_id, "m2")
            self.assertEqual(third.fields[0].page_index, 2)


class R021Perception(unittest.TestCase):
    def test_r021_evidence_prompt_uses_one_model_call(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "material.bin").write_bytes(b"test material")
            task = {"audit_unit_id": "u", "sample_id": "s", "rule_id": "R021",
                    "rule_version": "3.0", "review_date": "2026-06-15", "metadata": {},
                    "materials": [{"material_id": "m1", "role": "package_photos",
                                   "relative_path": "material.bin", "media_type": "application/octet-stream",
                                   "page_index": 1}]}
            answer = {"fields": [{"material_id": "m1", "key": "型号", "value": "EDU-753",
                                  "bbox": [0.2, 0.2, 0.4, 0.3]},
                                 {"material_id": "m1", "key": "材料编号", "value": "QLAB-753826",
                                  "bbox": [0.2, 0.35, 0.5, 0.45]}],
                      "visual": {"label_boundary_evidence": "两行字位于可辨认的同一标签内",
                                 "label_relation": "confirmed_same", "label_count": 1,
                                 "labels": [{"material_id": "m1", "bbox": [0.1, 0.1, 0.6, 0.6],
                                             "keys": ["型号", "材料编号"]}]}}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            with patch.object(perceiver, "_post", return_value={
                "choices": [{"message": {"content": json.dumps(answer)}}]}) as post:
                observed = perceiver.read(task, POLICIES["R021@3.0"])
            self.assertEqual(post.call_count, 1)
            self.assertEqual(decide(task, POLICIES["R021@3.0"], observed).label, "pass")

    def test_r021_missing_field_accepts_model_string_and_object(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "material.bin").write_bytes(b"test material")
            task = {"audit_unit_id": "u", "sample_id": "s", "rule_id": "R021",
                    "rule_version": "3.0", "review_date": "2026-06-15", "metadata": {},
                    "materials": [{"material_id": "m1", "role": "package_photos",
                                   "relative_path": "material.bin", "media_type": "application/octet-stream",
                                   "page_index": 1}]}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            for missing_field in ("材料编号", {"material_id": "m1", "key": "材料编号"}):
                with self.subTest(missing_field=missing_field):
                    answer = {"fields": [{"material_id": "m1", "key": "型号",
                                          "value": "EDU-753", "readable": True}],
                              "missing_fields": [missing_field],
                              "visual": {"label_boundary_evidence": "完整标签仅有型号字段",
                                         "label_relation": "uncertain", "label_count": 1,
                                         "labels": [{"material_id": "m1",
                                                     "bbox": [0.1, 0.1, 0.8, 0.4],
                                                     "keys": ["型号"]}]}}
                    with patch.object(perceiver, "_post", return_value={
                        "choices": [{"message": {"content": json.dumps(answer)}}]}):
                        observed = perceiver.read(task, POLICIES["R021@3.0"])
                    self.assertIn(("m1", "材料编号"), observed.absent)
                    self.assertEqual(decide(task, POLICIES["R021@3.0"], observed).label,
                                     "reject")


class HttpRetry(unittest.TestCase):
    @staticmethod
    def _http_error(code: int, body: bytes = b"err", headers=None):
        import io
        import urllib.error
        return urllib.error.HTTPError("https://example.invalid", code, "err", headers or {}, io.BytesIO(body))

    @staticmethod
    def _ok_resp(payload: dict):
        import io

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        return _Resp(json.dumps(payload).encode("utf-8"))

    def test_retries_on_429_5xx_and_timeout(self):
        from audit.perceive.vlm import ModelError

        p = VlmPerceiver("https://example.invalid", "k", "m", Path("."), http_retries=3, backoff=0)
        effects = [
            self._http_error(429, b"rate limit"),
            self._http_error(503, b"service unavailable"),
            TimeoutError("read timed out"),
            self._ok_resp({"choices": [{"message": {"content": "{}"}}]}),
        ]
        with patch("urllib.request.urlopen", side_effect=effects) as mock_open:
            res = p._post({"model": "m"})
        self.assertEqual(mock_open.call_count, 4)
        self.assertIn("choices", res)

        # Exceeding retries raises ModelError with http_502 prefix
        p2 = VlmPerceiver("https://example.invalid", "k", "m", Path("."), http_retries=2, backoff=0)
        with patch("urllib.request.urlopen", side_effect=[self._http_error(502)] * 3) as mock_open2:
            with self.assertRaises(ModelError) as ctx:
                p2._post({"model": "m"})
        self.assertEqual(mock_open2.call_count, 3)
        self.assertIn("http_502", str(ctx.exception))

    def test_auth_error_401_does_not_retry(self):
        from audit.perceive.vlm import ModelError

        p = VlmPerceiver("https://example.invalid", "k", "m", Path("."), http_retries=3, backoff=0)
        with patch("urllib.request.urlopen", side_effect=self._http_error(401, b"unauthorized")) as mock_open:
            with self.assertRaises(ModelError) as ctx:
                p._post({"model": "m"})
        self.assertEqual(mock_open.call_count, 1)
        self.assertIn("http_401", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
