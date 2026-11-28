"""iterate 决策与引用索引的回归测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.citations import build_index, resolve  # noqa: E402
from audit.build.policies import POLICIES  # noqa: E402
from audit.commands.iterate import _cite, _judge  # noqa: E402
from audit.build.compile_rules import build  # noqa: E402
from audit.commands.iterate import iterate  # noqa: E402
from artifact_hash import path_digest  # noqa: E402
from audit.version.artifacts import content_version, write_json  # noqa: E402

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

    def test_no_change_when_threshold_already_matches(self):
        artifact = {"rule_text": "包装最长边不小于 100 毫米。",
                    "policy": {"params": {"small_package_threshold_mm": 100}}}
        decision, _, _, code = _judge({"teacher_proposal": "阈值应为 100 mm。"}, artifact, {})
        self.assertEqual((decision, code), ("no_change", "already_satisfied"))

    def test_unrelated_six_digits_cannot_authorize_six_millimetres(self):
        artifact = {
            "rule_text": ("材料编号须为 QLAB- 后接 6 位数字。"
                          "包装最长边不小于 100 毫米时贴在外包装；小于 100 毫米时可用附签。"),
            "policy": {"params": {"small_package_threshold_mm": 100}},
        }
        decision, reason, patch, code = _judge(
            {"teacher_proposal": "把包装最长边阈值改为 6 毫米"}, artifact, {})
        self.assertEqual((decision, code), ("reject", "no_rule_basis"))
        self.assertIn("100 mm", reason)
        self.assertIsNone(patch)

    def test_threshold_uses_requested_version_and_explicit_new_value(self):
        artifact = {"rule_text": "包装最长边不小于 80 毫米；小于 80 毫米可用附签。",
                    "policy": {"params": {"small_package_threshold_mm": 100}}}
        decision, _, patch, code = _judge(
            {"teacher_proposal": "把阈值从 100 mm 改为 80 mm"}, artifact, {})
        self.assertEqual((decision, code), ("accept", "param_patch"))
        self.assertEqual(patch, {"param": "small_package_threshold_mm", "value": 80})

    def test_conflicting_or_missing_threshold_evidence_is_deferred(self):
        artifact = {"rule_text": "包装最长边不小于 100 毫米；小于 80 毫米可用附签。",
                    "policy": {"params": {"small_package_threshold_mm": 100}}}
        decision, _, patch, code = _judge(
            {"teacher_proposal": "把包装阈值改为 80 毫米"}, artifact, {})
        self.assertEqual((decision, code), ("defer", "threshold_evidence_unclear"))
        self.assertIsNone(patch)

    def test_negative_threshold_is_not_reinterpreted_as_positive(self):
        decision, _, patch, code = _judge(
            {"teacher_proposal": "把阈值改为 -100 毫米"}, ARTIFACT, {})
        self.assertEqual((decision, code), ("defer", "threshold_evidence_unclear"))
        self.assertIsNone(patch)

    def test_no_change_when_capability_already_implemented(self):
        artifact = {"rule_text": "证明文件页码齐全。",
                    "policy": {"params": {}, "checks": [{"type": "pages"}]}}
        decision, _, _, code = _judge({"teacher_proposal": "记得检查证明文件页码。"}, artifact, {})
        self.assertEqual((decision, code), ("no_change", "already_implemented"))

    def test_no_change_when_rule_has_no_such_check(self):
        artifact = {"rule_text": "包装主视图完整性。", "policy": {"params": {}, "checks": []}}
        decision, _, _, code = _judge({"teacher_proposal": "记得检查页码。"}, artifact, {})
        self.assertEqual((decision, code), ("defer", "advisory_only"))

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
        real = ROOT / "O2_AI商品审核官_资料包" / "04_最小对接样例" / "rules.jsonl"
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

    def test_wrong_threshold_cites_size_clause_not_six_digit_clause(self):
        rules = [{"rule_id": "B001", "version": "3.0",
                  "rule_text": ("1. 材料编号须为 6 位数字。\n"
                                "2. 包装最长边不小于 100 毫米时贴外包装。") }]
        index = build_index("", "", rules)
        cites = _cite(index, "B001", "3.0", "把阈值改为 6 毫米")
        self.assertEqual(cites[0]["cite"], "B001@3.0#2")


class IterateCandidateSafety(unittest.TestCase):
    def test_bad_threshold_feedback_preserves_baseline_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rule = {"rule_id": "B001", "version": "3.0",
                    "rule_text": ("材料编号须有 6 位数字。"
                                  "包装最长边不小于 100 毫米时须贴外包装；"
                                  "包装最长边小于 100 毫米时可用附签。")}
            (root / "rules.jsonl").write_text(json.dumps(rule, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
            (root / "config.json").write_text("{}", encoding="utf-8")
            baseline = root / "baseline"
            build(root / "rules.jsonl", root / "config.json", baseline)
            before = path_digest(baseline)
            feedback = {"schema_version": "1.3.1", "feedback_id": "fb-1",
                        "base_artifact_sha256": before,
                        "items": [{"packet_id": "p1", "audit_unit_id": "u1",
                                   "teacher_proposal": "把阈值改为 6 毫米",
                                   "teacher_source": "organizer"},
                                  {"packet_id": "p2", "audit_unit_id": "u1",
                                   "teacher_proposal": "阈值应为 100 毫米",
                                   "teacher_source": "organizer"}]}
            (root / "feedback.json").write_text(json.dumps(feedback, ensure_ascii=False),
                                                 encoding="utf-8")
            repair = {"audit_unit_id": "u1", "rule_id": "B001", "rule_version": "3.0"}
            (root / "repair.jsonl").write_text(json.dumps(repair) + "\n", encoding="utf-8")
            report = iterate(baseline, root / "feedback.json", root / "repair.jsonl",
                             root / "candidate")
            self.assertEqual(report["action"], "no_change")
            self.assertEqual(report["decisions"][0]["decision"], "reject")
            self.assertEqual(report["decisions"][0]["teacher_source"], "organizer")
            self.assertFalse(report["decisions"][0]["change_applied"])
            self.assertEqual(report["decisions"][1]["decision"], "accept")
            self.assertFalse(report["decisions"][1]["change_applied"])
            self.assertEqual(path_digest(baseline), before)
            manifest = json.loads((baseline / "artifact_manifest.json").read_text(encoding="utf-8"))
            relative = manifest["entries"][0]["path"]
            self.assertEqual((baseline / relative).read_bytes(),
                             (root / "candidate" / relative).read_bytes())

    def test_correct_feedback_repairs_only_candidate_parameter(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rule = {"rule_id": "B001", "version": "3.0",
                    "rule_text": "包装最长边不小于 100 毫米时须贴外包装。"}
            (root / "rules.jsonl").write_text(json.dumps(rule, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
            (root / "config.json").write_text("{}", encoding="utf-8")
            baseline = root / "baseline"
            build(root / "rules.jsonl", root / "config.json", baseline)
            manifest_path = baseline / "artifact_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entry = manifest["entries"][0]
            artifact_path = baseline / entry["path"]
            artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
            artifact["policy"]["params"]["small_package_threshold_mm"] = 110
            artifact["artifact_version"] = content_version({
                k: v for k, v in artifact.items() if k not in ("artifact_version", "runtime_sha256")})
            write_json(artifact_path, artifact)
            entry["artifact_version"] = artifact["artifact_version"]
            entry["sha256"] = path_digest(artifact_path)
            write_json(manifest_path, manifest)
            before = path_digest(baseline)
            feedback = {"schema_version": "1.3.1", "feedback_id": "fb-repair",
                        "base_artifact_sha256": before,
                        "items": [{"packet_id": "p1", "audit_unit_id": "u1",
                                   "teacher_proposal": "阈值应为 100 毫米",
                                   "teacher_source": "organizer"}]}
            write_json(root / "feedback.json", feedback)
            (root / "repair.jsonl").write_text(json.dumps({
                "audit_unit_id": "u1", "rule_id": "B001", "rule_version": "3.0"}) + "\n",
                encoding="utf-8")
            report = iterate(baseline, root / "feedback.json", root / "repair.jsonl",
                             root / "candidate")
            self.assertEqual(report["action"], "changed")
            self.assertEqual(report["decisions"][0]["decision"], "accept")
            self.assertTrue(report["decisions"][0]["change_applied"])
            candidate = json.loads((root / "candidate" / entry["path"]).read_text(encoding="utf-8"))
            self.assertEqual(candidate["policy"]["params"]["small_package_threshold_mm"], 100)
            self.assertEqual(json.loads(artifact_path.read_text(encoding="utf-8"))
                             ["policy"]["params"]["small_package_threshold_mm"], 110)
            new_manifest = json.loads((root / "candidate" / "artifact_manifest.json")
                                      .read_text(encoding="utf-8"))
            self.assertEqual(new_manifest["entries"][0]["sha256"],
                             path_digest(root / "candidate" / entry["path"]))
            self.assertEqual(path_digest(baseline), before)


if __name__ == "__main__":
    unittest.main()
