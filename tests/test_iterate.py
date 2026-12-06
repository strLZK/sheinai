"""iterate 决策与引用索引的回归测试。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.citations import build_index, resolve  # noqa: E402
from audit.build.policies import POLICIES  # noqa: E402
from audit.commands.iterate import _cite, _judge  # noqa: E402

ARTIFACT = {
    "rule_text": "包装最长边不小于 100 毫米时，标签应印制或粘贴在外包装上。",
    "policy": {"params": {"small_package_threshold_mm": 110}},
}


class IterateDecisions(unittest.TestCase):
    def test_accept_when_proposal_matches_rule_text(self):
        decision, _, patch, code = _judge({"teacher_proposal": "小包装阈值应为 100 mm。"}, ARTIFACT, {})
        self.assertEqual(decision, "accept")
        self.assertEqual(code, "param_patch")
        self.assertEqual(patch, {"param": "small_package_threshold_mm", "value": 100})

    def test_reject_when_number_not_in_rule(self):
        decision, reason, patch, code = _judge({"teacher_proposal": "建议把阈值改成 90 mm。"}, ARTIFACT, {})
        self.assertEqual(decision, "reject")
        self.assertEqual(code, "no_rule_basis")
        self.assertIn("90", reason)
        self.assertIsNone(patch)

    def test_version_and_old_value_are_not_target(self):
        for proposal in ("3.0 版包装阈值应为 100 mm", "将包装阈值从 110 mm 修正为 100 mm"):
            with self.subTest(proposal=proposal):
                decision, _, patch, _ = _judge({"teacher_proposal": proposal}, ARTIFACT, {})
                self.assertEqual(decision, "accept")
                self.assertEqual(patch, {"param": "small_package_threshold_mm", "value": 100})

    def test_no_change_when_threshold_already_matches(self):
        artifact = {"rule_text": "包装最长边不小于 100 毫米。",
                    "policy": {"params": {"small_package_threshold_mm": 100}}}
        decision, _, _, code = _judge({"teacher_proposal": "阈值应为 100 mm。"}, artifact, {})
        self.assertEqual((decision, code), ("no_change", "already_satisfied"))

    def test_no_change_when_capability_already_implemented(self):
        artifact = {"rule_text": "证明文件页码齐全。",
                    "policy": {"params": {}, "checks": [{"type": "pages"}]}}
        decision, _, _, code = _judge({"teacher_proposal": "记得检查证明文件页码。"}, artifact, {})
        self.assertEqual((decision, code), ("no_change", "already_implemented"))

    def test_no_change_when_rule_has_no_such_check(self):
        artifact = {"rule_text": "包装主视图完整性。", "policy": {"params": {}, "checks": []}}
        decision, _, _, code = _judge({"teacher_proposal": "记得检查页码。"}, artifact, {})
        self.assertEqual((decision, code), ("defer", "unverifiable_proposal"))

    def test_defer_when_proposal_not_locatable(self):
        decision, _, _, code = _judge({"teacher_proposal": "建议加一点日志方便排查。"}, ARTIFACT, {})
        self.assertEqual((decision, code), ("defer", "unverifiable_proposal"))


class CitationIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        rules = [{"rule_id": "B001", "version": "3.0",
                  "rule_text": "1. 第一个要求。\n2. 第二个要求。"},
                 {"rule_id": "R014", "version": "3.0", "rule_text": "批次号须为日期加流水号。"}]
        cls.index = build_index("总则第一段。\n\n总则第二段。", "补充一段。", rules)
        kit = Path(os.environ["O2_KIT_DIR"]) if os.environ.get("O2_KIT_DIR") else (ROOT / "O2_AI商品审核官_资料包")
        real = kit / "04_最小对接样例" / "rules.jsonl"
        cls.real_index = {}
        if real.exists():
            rows = [json.loads(x) for x in real.read_text(encoding="utf-8").splitlines() if x.strip()]
            cls.real_index = build_index("", "", rows)

    def test_numbered_rule_split(self):
        self.assertIn("B001@3.0#1", self.index)
        self.assertIn("B001@3.0#2", self.index)

    def test_resolve_and_hash(self):
        text = resolve(self.index, "R014@3.0#1")
        self.assertIn("批次号", text)
        self.assertEqual(len(self.index["R014@3.0#1"]["sha256"]), 16)

    def test_every_policy_has_a_resolvable_first_clause(self):
        if not self.real_index:
            self.skipTest("公开规则包不在预期位置")
        for key, policy in POLICIES.items():
            cite = f"{policy['rule_id']}@{policy['version']}#1"
            self.assertIn(cite, self.real_index, f"{key} 缺少可解析的首条条款")

    def test_relevant_citation_selection(self):
        rules = [{"rule_id": "B001", "version": "3.0",
                  "rule_text": "1. 型号字段。\n2. 包装最长边不小于 100 毫米。"}]
        index = build_index("", "", rules)
        cites = _cite(index, "B001", "3.0", "阈值应为 100 mm")
        self.assertEqual(cites[0]["cite"], "B001@3.0#2")


if __name__ == "__main__":
    unittest.main()
