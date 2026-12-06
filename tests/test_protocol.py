"""Protocol sanity test: the organizer's reference output must score Q=1 locally.

If this fails, our local evaluator no longer matches the official arithmetic and
every other number we produce is suspect.

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor" / "protocol"))

from quality import metric  # noqa: E402

KIT = Path(os.environ["O2_KIT_DIR"]) if os.environ.get("O2_KIT_DIR") else (ROOT / "O2_AI商品审核官_资料包")
DEV = KIT / "03_公开开发集"


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class ProtocolSanity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not (DEV / "inputs" / "audit_inputs.jsonl").exists():
            raise unittest.SkipTest("公开开发集不存在（提交包不含资料包，可设置 O2_KIT_DIR 运行此组）")
        cls.tasks = rows(DEV / "inputs" / "audit_inputs.jsonl")
        cls.refs = rows(DEV / "references" / "audit_gold.jsonl")
        cls.preds = rows(DEV / "reference_predictions.jsonl")
        cls.m = metric(cls.refs, cls.preds, cls.tasks)

    def test_dev_set_size(self) -> None:
        self.assertEqual(len(self.refs), 64)
        self.assertEqual(len(self.tasks), 64)

    def test_reference_scores_one(self) -> None:
        self.assertEqual(self.m["invalid"], 0)
        self.assertEqual(self.m["missing"], 0)
        self.assertAlmostEqual(self.m["accuracy"], 1.0)
        self.assertAlmostEqual(self.m["quality"], 1.0)

    def test_empty_predictions_are_all_missing(self) -> None:
        empty = metric(self.refs, [], self.tasks)
        self.assertEqual(empty["missing"], 64)
        self.assertEqual(empty["correct"], 0)
        self.assertAlmostEqual(empty["accuracy"], 0.0)

    def test_duplicate_output_is_invalid(self) -> None:
        dup = self.preds + self.preds[:1]
        m = metric(self.refs, dup, self.tasks)
        self.assertEqual(m["invalid"], 1)


if __name__ == "__main__":
    unittest.main()
