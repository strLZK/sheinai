"""感知层提示词自检：模板替换必须干净（曾因 str.format 与 JSON 花括号冲突全量报错）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.policies import POLICIES  # noqa: E402
from audit.perceive.vlm import DEFAULT_FIELDS, build_prompt  # noqa: E402


class PromptBuild(unittest.TestCase):
    def test_no_placeholders_left(self):
        for key, policy in POLICIES.items():
            text = build_prompt(policy)
            for token in ("__FIELDS__", "__FIRST_FIELD__", "__HINT__", "__EXTRA_VISUAL__"):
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


if __name__ == "__main__":
    unittest.main()
