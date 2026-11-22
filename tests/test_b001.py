"""B001 判定树回归测试：不接模型，用假感知造事实。

重点锁住两件事：
1. 同一张 90 mm 附签图，3.0 判 pass、3.1 判 reject（官方公开例子）。
2. 冲突优先、日期越界、编号格式、证据缺口各自落到正确的三态。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.policies import policy_for  # noqa: E402
from audit.engine.decision import decide  # noqa: E402
from audit.perceive.base import ExtractedField as F  # noqa: E402
from audit.perceive.base import Perception  # noqa: E402


def make_task(edge=90, version="3.0", declared="EDU-753", review="2026-06-15"):
    return {
        "audit_unit_id": "u-test",
        "sample_id": "s-test",
        "rule_id": "B001",
        "rule_version": version,
        "review_date": review,
        "metadata": {
            "market": "Q",
            "category": "桌面灯",
            "power_mode": "可充电",
            "declared_model": declared,
            "package_longest_edge_mm": edge,
        },
        "materials": [
            {"material_id": "pkg", "role": "package_photos", "relative_path": "a.png",
             "media_type": "image/png", "page_index": 1},
            {"material_id": "cert", "role": "certificate_pages", "relative_path": "b.png",
             "media_type": "image/png", "page_index": 1},
        ],
    }


def good_perception(tag_model="EDU-753", tag_number="QLAB-753826", covered="EDU-753",
                    start="2025-01-01", end="2027-01-01",
                    on_package=False, connected=True, cert_number="QLAB-753826"):
    return Perception(
        fields=[
            F("pkg", 1, "型号", tag_model),
            F("pkg", 1, "材料编号", tag_number),
            F("cert", 1, "材料编号", cert_number),
            F("cert", 1, "覆盖型号", covered),
            F("cert", 1, "有效起始日", start),
            F("cert", 1, "有效截止日", end),
        ],
        visual={"tag_on_outer_package": on_package, "label_connected": connected},
    )


class B001Decision(unittest.TestCase):
    def run_case(self, task, percept):
        return decide(task, policy_for("B001", task["rule_version"]), percept)

    def test_same_90mm_flips_between_versions(self):
        p = good_perception(on_package=False, connected=True)
        self.assertEqual(self.run_case(make_task(90, "3.0"), p).label, "pass")
        self.assertEqual(self.run_case(make_task(90, "3.1"), p).label, "reject")

    def test_150mm_attached_label_rejected_in_both(self):
        p = good_perception(on_package=False, connected=True)
        for v in ("3.0", "3.1"):
            self.assertEqual(self.run_case(make_task(150, v), p).label, "reject")

    def test_model_mismatch_rejects(self):
        out = self.run_case(make_task(), good_perception(tag_model="EDU-999"))
        self.assertEqual(out.label, "reject")
        self.assertEqual(out.reason_code, "model_mismatch")

    def test_number_format_rejects(self):
        out = self.run_case(make_task(), good_perception(tag_number="QLAB-75382"))
        self.assertEqual(out.reason_code, "number_format_invalid")

    def test_certificate_number_mismatch_rejects(self):
        out = self.run_case(make_task(), good_perception(cert_number="QLAB-999999"))
        self.assertEqual(out.reason_code, "certificate_number_mismatch")

    def test_model_coverage_requires_full_model(self):
        out = self.run_case(make_task(), good_perception(covered="EDU-75"))
        self.assertEqual(out.reason_code, "certificate_model_not_covered")

    def test_expired_certificate_rejects(self):
        out = self.run_case(make_task(), good_perception(start="2024-01-01", end="2025-01-01"))
        self.assertEqual(out.reason_code, "certificate_date_invalid")

    def test_impossible_calendar_date_rejects(self):
        out = self.run_case(make_task(), good_perception(start="2029-02-30", end="2029-12-01"))
        self.assertEqual(out.reason_code, "certificate_date_invalid")

    def test_missing_date_is_unknown_not_reject(self):
        p = good_perception()
        p.fields = [f for f in p.fields if f.key not in ("有效起始日", "有效截止日")]
        out = self.run_case(make_task(), p)
        self.assertEqual((out.label, out.applicability), ("ambiguous", "applicable"))

    def test_occluded_field_is_ambiguous_not_reject(self):
        p = good_perception()
        p.fields = [f for f in p.fields if f.key != "型号"]
        p.fields.append(F("pkg", 1, "型号", None, readable=False))
        p.unreadable.add(("pkg", "型号"))
        out = self.run_case(make_task(), p)
        self.assertEqual((out.label, out.applicability), ("ambiguous", "applicable"))

    def test_field_absent_in_visible_region_rejects(self):
        p = good_perception()
        p.fields = [f for f in p.fields if f.key != "型号"]
        p.absent.add(("pkg", "型号"))
        out = self.run_case(make_task(), p)
        self.assertEqual(out.reason_code, "tag_field_missing")

    def test_obstructed_label_is_ambiguous_not_missing(self):
        p = good_perception()
        p.fields = [f for f in p.fields if f.key != "型号"]
        p.absent.add(("pkg", "型号"))
        p.visual["label_obstructed"] = True
        out = self.run_case(make_task(), p)
        self.assertEqual((out.label, out.applicability), ("ambiguous", "applicable"))
        self.assertEqual(out.reason_code, "tag_field_obstructed")

    def test_split_across_materials_rejects(self):
        p = good_perception()
        p.fields = [f for f in p.fields if not (f.material_id == "pkg" and f.key == "材料编号")]
        p.fields.append(F("pkg2", 1, "材料编号", "QLAB-753826"))
        task = make_task()
        task["materials"].append({"material_id": "pkg2", "role": "package_photos",
                                  "relative_path": "c.png", "media_type": "image/png", "page_index": 1})
        out = self.run_case(task, p)
        self.assertEqual(out.reason_code, "tag_fields_split")

    def test_duplicate_numbers_are_conflict_not_reject(self):
        p = good_perception()
        p.fields.append(F("pkg2", 1, "型号", "EDU-753"))
        p.fields.append(F("pkg2", 1, "材料编号", "QLAB-111111"))
        out = self.run_case(make_task(), p)
        self.assertEqual((out.label, out.reason_code), ("ambiguous", "material_conflict"))

    def test_applicability_not_applicable(self):
        task = make_task()
        task["metadata"]["market"] = "Q2"
        out = self.run_case(task, good_perception())
        self.assertEqual((out.label, out.applicability), ("pass", "not_applicable"))

    def test_applicability_unknown(self):
        task = make_task()
        del task["metadata"]["power_mode"]
        out = self.run_case(task, good_perception())
        self.assertEqual((out.label, out.applicability), ("ambiguous", "unknown"))

    def test_unreadable_stays_applicable(self):
        out = self.run_case(make_task(), Perception())
        self.assertEqual((out.label, out.applicability), ("ambiguous", "applicable"))
        self.assertTrue(out.evidence, "completed+applicable 必须带真实材料引用")

    def test_every_completed_has_evidence_when_applicable(self):
        cases = [
            good_perception(on_package=True, connected=False),
            good_perception(start="2025-01-01", end="2025-02-01"),
        ]
        for p in cases:
            out = self.run_case(make_task(150), p)
            if out.applicability == "applicable":
                self.assertTrue(out.evidence)


if __name__ == "__main__":
    unittest.main()
