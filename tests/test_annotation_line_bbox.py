"""Regression checks for whole-field-line annotation boxes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.commands.annotate import _merge_same_line, _whole_line_target  # noqa: E402
from audit.perceive.vlm import VlmPerceiver  # noqa: E402


class WholeLineBox(unittest.TestCase):
    def test_value_only_box_expands_to_include_field_name(self):
        value = [0.22, 0.26, 0.37, 0.29]
        name = [0.115, 0.255, 0.215, 0.292]
        self.assertEqual(_merge_same_line(value, name), [0.115, 0.255, 0.37, 0.292])

    def test_other_row_is_not_merged(self):
        value = [0.22, 0.26, 0.37, 0.29]
        self.assertEqual(_merge_same_line(value, [0.11, 0.32, 0.21, 0.35]), value)

    def test_official_target_requests_whole_line(self):
        self.assertTrue(_whole_line_target({"target": "提取材料编号完整文本行，包含字段名"}))
        self.assertFalse(_whole_line_target({"target": "只提取材料编号的值"}))

    def test_field_name_box_cache_is_scoped_to_material_and_image(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "one.bin").write_bytes(b"same image")
            (root / "two.bin").write_bytes(b"same image")
            task = {"materials": [
                {"material_id": "m1", "page_index": 1, "relative_path": "one.bin",
                 "media_type": "application/octet-stream"},
                {"material_id": "m2", "page_index": 1, "relative_path": "two.bin",
                 "media_type": "application/octet-stream"}]}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model",
                                     root, cache_dir=root / "cache")
            response = {"choices": [{"message": {"content": json.dumps(
                {"bbox": [0.1, 0.2, 0.2, 0.25]})}}]}
            with patch.object(perceiver, "_post", return_value=response) as post:
                self.assertEqual(perceiver.field_name_bbox(task, "材料编号", "m1", 1),
                                 [0.1, 0.2, 0.2, 0.25])
                perceiver.field_name_bbox(task, "材料编号", "m1", 1)
                perceiver.field_name_bbox(task, "材料编号", "m2", 1)
                self.assertEqual(post.call_count, 2)
            self.assertEqual([c["cache_hit"] for c in perceiver.call_log],
                             [False, True, False])


if __name__ == "__main__":
    unittest.main()
