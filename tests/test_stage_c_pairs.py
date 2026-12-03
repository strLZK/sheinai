"""C 阶段成对变体：只改变一个事实，并检查结论及证据来源。"""
from __future__ import annotations

import unittest

from audit.build.policies import policy_for
from audit.engine.decision import decide
from audit.perceive.base import ExtractedField as Field, Perception


def task(rule_id: str, materials: tuple[str, ...]) -> dict:
    return {
        "audit_unit_id": "paired-probe", "sample_id": "paired-probe",
        "rule_id": rule_id, "rule_version": "3.0", "review_date": "2029-07-12",
        "metadata": {},
        "materials": [
            {"material_id": mid, "role": "package_photos", "relative_path": f"{mid}.png",
             "media_type": "image/png", "page_index": 1}
            for mid in materials
        ],
    }


def judge(rule_id: str, perception: Perception, materials: tuple[str, ...] = ("pkgA",)):
    return decide(task(rule_id, materials), policy_for(rule_id, "3.0"), perception)


class PairedRuleChecks(unittest.TestCase):
    def test_r013_value_change_and_model_return_order(self):
        valid = Field("pkgA", 1, "材料编号", "QLAB-753826")
        invalid = Field("pkgB", 1, "材料编号", "QLAB-75382")
        self.assertEqual(judge("R013", Perception(fields=[valid])).label, "pass")

        for fields in ([valid, invalid], [invalid, valid]):
            for materials in (("pkgA", "pkgB"), ("pkgB", "pkgA")):
                out = judge("R013", Perception(fields=fields), materials)
                self.assertEqual((out.label, out.reason_code),
                                 ("reject", "number_format_invalid"))
                self.assertEqual([item["material_id"] for item in out.evidence],
                                 ["pkgB", "pkgA"])

    def test_r021_same_words_with_boundary_changed(self):
        fields = [
            Field("pkgA", 1, "型号", "EDU-753", bbox=(0.2, 0.2, 0.4, 0.3)),
            Field("pkgA", 1, "材料编号", "QLAB-753826",
                  bbox=(0.2, 0.4, 0.55, 0.5)),
        ]
        region = {"material_id": "pkgA", "bbox": [0.1, 0.1, 0.7, 0.6],
                  "keys": ["型号", "材料编号"]}
        base = {"labels": [region], "label_count": 1,
                "label_boundary_evidence": "上下左右边线连续可见"}
        confirmed = judge("R021", Perception(
            fields=fields, visual={**base, "label_relation": "confirmed_same"}))
        obscured = judge("R021", Perception(
            fields=fields, visual={**base, "label_relation": "uncertain",
                                   "label_boundary_evidence": "关键边线被遮挡"}))
        self.assertEqual(confirmed.label, "pass")
        self.assertEqual({item["material_id"] for item in confirmed.evidence}, {"pkgA"})
        self.assertEqual((obscured.label, obscured.reason_code),
                         ("ambiguous", "boundary_unclear"))

    def test_r021_two_visible_labels_are_rejected(self):
        fields = [
            Field("pkgA", 1, "型号", "EDU-753", bbox=(0.2, 0.2, 0.4, 0.3)),
            Field("pkgA", 1, "材料编号", "QLAB-753826",
                  bbox=(0.2, 0.6, 0.55, 0.7)),
        ]
        visual = {
            "label_relation": "confirmed_separate",
            "label_boundary_evidence": "两张标签各有独立可见边线",
            "label_count": 2,
            "labels": [
                {"material_id": "pkgA", "bbox": [0.1, 0.1, 0.7, 0.4], "keys": ["型号"]},
                {"material_id": "pkgA", "bbox": [0.1, 0.5, 0.7, 0.8], "keys": ["材料编号"]},
            ],
        }
        out = judge("R021", Perception(fields=fields, visual=visual))
        self.assertEqual((out.label, out.reason_code), ("reject", "fields_split"))


if __name__ == "__main__":
    unittest.main()
