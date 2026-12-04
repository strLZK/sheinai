"""Target-specific annotation must stay separate from whole-task audit labels."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.commands.annotate import _field_status, _pick_field, annotate  # noqa: E402
from audit.perceive.base import ExtractedField, Perception  # noqa: E402
from audit.perceive.vlm import VlmPerceiver  # noqa: E402


class TargetRouting(unittest.TestCase):
    def test_whole_line_preserves_source_spacing_and_bbox(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = {"audit_unit_id": "u1", "rule_id": "R013", "rule_version": "3.0",
                    "materials": [{"material_id": "m1", "page_index": 1}]}
            target = {"annotation_id": "a1", "audit_unit_id": "u1",
                      "material_id": "m1", "page_index": 1,
                      "target": "提取材料编号完整文本行，包含字段名"}
            (root / "tasks.jsonl").write_text(json.dumps(task) + "\n", encoding="utf-8")
            (root / "targets.jsonl").write_text(json.dumps(target, ensure_ascii=False) + "\n",
                                                encoding="utf-8")

            class FakePerceiver:
                call_log = []

                def read(self, _task, _policy):
                    return Perception(fields=[ExtractedField("m1", 1, "材料编号", "QLAB-123456",
                                                             bbox=(0.2, 0.2, 0.4, 0.3))])

                def annotation_target(self, _task, _target):
                    return {"status": "value", "value": "材料编号:  QLAB-123456",
                            "bbox": [0.1, 0.2, 0.4, 0.3]}

            manifest = {"R013@3.0": {"artifact": {"policy": {
                "rule_id": "R013", "version": "3.0", "extract": {"fields": ["材料编号"]}}}}}
            with patch("audit.commands.infer.load_manifest", return_value=manifest), \
                 patch("audit.commands.annotate.decide_outcome",
                       return_value=SimpleNamespace(label="pass")), \
                 patch("audit.commands.annotate.annotation_errors", return_value=[]):
                result = annotate(root / "tasks.jsonl", root / "targets.jsonl", root,
                                  root / "out.jsonl", perceiver=FakePerceiver())
            self.assertEqual(result["written"], 1)
            output = json.loads((root / "out.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(output["value"], "材料编号:  QLAB-123456")
            self.assertEqual(output["bbox"], [0.1, 0.2, 0.4, 0.3])
            self.assertEqual(output["label"], "pass")

    def test_unreadable_whole_line_merges_visible_field_name_bbox(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = {"audit_unit_id": "u2", "rule_id": "B001", "rule_version": "3.0",
                    "materials": [{"material_id": "m1", "page_index": 1}]}
            target = {"annotation_id": "a2", "audit_unit_id": "u2",
                      "material_id": "m1", "page_index": 1,
                      "target": "提取指定材料中的型号完整文本行，包含字段名。不可读时value=null，框选该行或其遮挡区域。"}
            (root / "tasks.jsonl").write_text(json.dumps(task) + "\n", encoding="utf-8")
            (root / "targets.jsonl").write_text(json.dumps(target, ensure_ascii=False) + "\n",
                                                encoding="utf-8")

            class FakePerceiver:
                call_log = []

                def read(self, _task, _policy):
                    return Perception(fields=[ExtractedField("m1", 1, "型号", None, readable=False,
                                                             bbox=(0.184, 0.187, 0.274, 0.225))])

                def annotation_target(self, _task, _target):
                    return {"status": "unreadable", "value": None,
                            "bbox": [0.184, 0.187, 0.274, 0.225]}

                def field_name_bbox(self, _task, _key, _mid, _page):
                    return [0.118, 0.19, 0.178, 0.22]

            manifest = {"B001@3.0": {"artifact": {"policy": {"rule_id": "B001", "version": "3.0"}}}}
            with patch("audit.commands.infer.load_manifest", return_value=manifest), \
                 patch("audit.commands.annotate.decide_outcome",
                       return_value=SimpleNamespace(label="ambiguous")), \
                 patch("audit.commands.annotate.annotation_errors", return_value=[]):
                result = annotate(root / "tasks.jsonl", root / "targets.jsonl", root,
                                  root / "out.jsonl", perceiver=FakePerceiver())
            self.assertEqual(result["written"], 1)
            output = json.loads((root / "out.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(output["status"], "unreadable")
            self.assertIsNone(output["value"])
            self.assertEqual(output["bbox"], [0.118, 0.187, 0.274, 0.225])

    def test_does_not_pick_an_unrelated_first_field_or_duplicate(self):
        target = {"material_id": "m1", "page_index": 1, "target": "提取材料编号完整文本行"}
        policy = {"extract": {"fields": ["型号", "材料编号"]}}
        model = ExtractedField("m1", 1, "型号", "A")
        self.assertEqual(_pick_field(Perception(fields=[model]), target, policy),
                         ("材料编号", None))
        number = ExtractedField("m1", 1, "材料编号", "QLAB-123456")
        self.assertEqual(_pick_field(Perception(fields=[number, number]), target, policy),
                         ("材料编号", None))

    def test_status_uses_selected_rule_not_field_name_alone(self):
        self.assertEqual(_field_status("材料编号", "QLAB-12345",
                                       {"requirements": ["material_number_format"]}),
                         "invalid_value")
        self.assertEqual(_field_status("材料编号", "QLAB-12345",
                                       {"checks": [{"type": "label_relation_evidence"}]}),
                         "value")
        self.assertEqual(_field_status("材料编号", "QLAB-12345",
                                       {"checks": [{"type": "field_regex", "field": "材料编号",
                                                    "pattern": r"^QLAB-[0-9]{6}$"}]}),
                         "invalid_value")
        self.assertEqual(_field_status("支持地址", "https://example.org/help",
                                       {"checks": [{"type": "field_regex", "field": "支持地址",
                                                    "pattern": r"^https://[^\s/]+"}]}),
                         "value")
        self.assertEqual(_field_status("批次号", "20240230-001",
                                       {"checks": [{"type": "field_regex", "field": "批次号",
                                                    "pattern": r"^(\d{8})-(\d{3})$",
                                                    "date_part": True}]}),
                         "invalid_value")

    def test_matrix_cell_value_and_label_are_independent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = {"audit_unit_id": "u1", "rule_id": "R050", "rule_version": "3.0",
                    "materials": [{"material_id": "m1", "page_index": 1}]}
            target = {"annotation_id": "a1", "audit_unit_id": "u1",
                      "material_id": "m1", "page_index": 1,
                      "target": "矩阵行 T1 与列 P279 的交叉格：提取有记录/无记录"}
            (root / "tasks.jsonl").write_text(json.dumps(task) + "\n", encoding="utf-8")
            (root / "targets.jsonl").write_text(json.dumps(target, ensure_ascii=False) + "\n",
                                                encoding="utf-8")

            class FakePerceiver:
                call_log = []

                def read(self, _task, _policy):
                    return Perception()

                def annotation_target(self, _task, _target):
                    return {"status": "value", "value": "无记录",
                            "bbox": [0.6, 0.3, 0.8, 0.5]}

            manifest = {"R050@3.0": {"artifact": {"policy": {"rule_id": "R050",
                                                              "version": "3.0"}}}}
            with patch("audit.commands.infer.load_manifest", return_value=manifest), \
                 patch("audit.commands.annotate.decide_outcome",
                       return_value=SimpleNamespace(label="reject")), \
                 patch("audit.commands.annotate.annotation_errors", return_value=[]):
                result = annotate(root / "tasks.jsonl", root / "targets.jsonl",
                                  root, root / "out.jsonl", perceiver=FakePerceiver())
            self.assertEqual(result["written"], 1)
            output = json.loads((root / "out.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(output["value"], "无记录")
            self.assertEqual(output["label"], "reject")
            self.assertEqual(output["bbox"], [0.6, 0.3, 0.8, 0.5])

    def test_multiple_targets_share_one_whole_task_read_without_disk_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = {"audit_unit_id": "u1", "rule_id": "R050", "rule_version": "3.0",
                    "materials": [{"material_id": "m1", "page_index": 1}]}
            targets = [{"annotation_id": aid, "audit_unit_id": "u1", "material_id": "m1",
                        "page_index": 1, "target": f"矩阵行 {row} 与列 P279 的交叉格"}
                       for aid, row in (("a1", "T1"), ("a2", "T2"))]
            (root / "tasks.jsonl").write_text(json.dumps(task) + "\n", encoding="utf-8")
            (root / "targets.jsonl").write_text(
                "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in targets),
                encoding="utf-8")

            class FakePerceiver:
                def __init__(self):
                    self.read_calls = 0
                    self.call_log = []

                def reset_calls(self):
                    self.call_log = []

                def read(self, _task, _policy):
                    self.read_calls += 1
                    self.call_log.append({"kind": "read", "attempts": 1})
                    return Perception()

                def annotation_target(self, _task, _target):
                    return {"status": "value", "value": "无记录",
                            "bbox": [0.6, 0.3, 0.8, 0.5]}

            perceiver = FakePerceiver()
            manifest = {"R050@3.0": {"artifact": {"policy": {"rule_id": "R050",
                                                              "version": "3.0"}}}}
            with patch("audit.commands.infer.load_manifest", return_value=manifest), \
                 patch("audit.commands.annotate.decide_outcome",
                       return_value=SimpleNamespace(label="reject")) as decide, \
                 patch("audit.commands.annotate.annotation_errors", return_value=[]):
                result = annotate(root / "tasks.jsonl", root / "targets.jsonl",
                                  root, root / "out.jsonl", perceiver=perceiver)
            self.assertEqual(result["written"], 2)
            self.assertEqual(perceiver.read_calls, 1)
            self.assertEqual(decide.call_count, 1)
            rows = [json.loads(line) for line in
                    (root / "out.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([row["label"] for row in rows], ["reject", "reject"])
            traces = [json.loads(line) for line in
                      (root / "out.jsonl.trace.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertIsNone(traces[0]["perception_reused_from"])
            self.assertEqual(traces[1]["perception_reused_from"], "a1")
            self.assertEqual([trace["calls"] for trace in traces], [1, 0])


class TargetPerception(unittest.TestCase):
    def test_target_accepts_thousand_scale_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "image.bin").write_bytes(b"image")
            task = {"materials": [{"material_id": "m1", "page_index": 1,
                                    "relative_path": "image.bin", "media_type": "image/png"}]}
            target = {"material_id": "m1", "page_index": 1, "target": "矩阵 T3 P133 格"}
            response = {"choices": [{"message": {"content": json.dumps(
                {"status": "unreadable", "value": None, "bbox": [683, 264, 939, 468]},
                ensure_ascii=False)}}]}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            with patch.object(perceiver, "_post", return_value=response):
                result = perceiver.annotation_target(task, target)
            self.assertEqual(result["bbox"], [0.683, 0.264, 0.939, 0.468])

    def test_invalid_bbox_retries_and_records_both_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "image.bin").write_bytes(b"image")
            task = {"materials": [{"material_id": "m1", "page_index": 1,
                                    "relative_path": "image.bin", "media_type": "image/png"}]}
            target = {"material_id": "m1", "page_index": 1, "target": "矩阵 T1 P279 格"}
            invalid = {"choices": [{"message": {"content": json.dumps(
                {"status": "value", "value": "有记录", "bbox": [0, 0, 2, 1]},
                ensure_ascii=False)}}]}
            valid = {"choices": [{"message": {"content": json.dumps(
                {"status": "value", "value": "有记录", "bbox": [0.1, 0.2, 0.3, 0.4]},
                ensure_ascii=False)}}]}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            with patch.object(perceiver, "_post", side_effect=[invalid, valid]) as post:
                result = perceiver.annotation_target(task, target)
            self.assertEqual(result["bbox"], [0.1, 0.2, 0.3, 0.4])
            self.assertEqual(post.call_count, 2)
            self.assertEqual(len(perceiver.call_log), 2)

    def test_cache_is_scoped_to_full_target_and_source_material(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "image.bin").write_bytes(b"same bytes")
            task = {"materials": [{"material_id": "m1", "page_index": 1,
                                    "relative_path": "image.bin", "media_type": "image/png"}]}
            target = {"material_id": "m1", "page_index": 1,
                      "target": "矩阵行 T1 与列 P279 的交叉格"}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model",
                                     root, cache_dir=root / "cache")
            response = {"choices": [{"message": {"content": json.dumps(
                {"status": "value", "value": "有记录", "bbox": [0.1, 0.2, 0.3, 0.4]},
                ensure_ascii=False)}}]}
            with patch.object(perceiver, "_post", return_value=response) as post:
                perceiver.annotation_target(task, target)
                perceiver.annotation_target(task, target)
                perceiver.annotation_target(task, {**target, "target": "矩阵行 T2 与列 P279 的交叉格"})
                self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
