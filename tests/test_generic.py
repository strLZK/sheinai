"""通用检查器回归测试：不接模型，用假感知验证规则语义。

每条都对应规则原文里的一个可判定分支。
"""
from __future__ import annotations

import json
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


def task(rid, meta=None, roles=("package_photos",), review="2029-07-12", materials=None):
    ms = materials or [("m1", roles[0], 1)]
    return {
        "audit_unit_id": "u",
        "sample_id": "s",
        "rule_id": rid,
        "rule_version": "3.0",
        "review_date": review,
        "metadata": meta or {},
        "materials": [{"material_id": mid, "role": role, "relative_path": f"{mid}.png",
                       "media_type": "image/png", "page_index": page} for mid, role, page in ms],
    }


def run(rid, t, p):
    return decide(t, policy_for(rid, "3.0"), p)


class Occlusion(unittest.TestCase):
    def _p(self, main_masked=True, sup_link="QLAB-1", main_link="QLAB-1"):
        return Perception(fields=[
            F("main", 1, "型号", None if main_masked else "EDU-9", readable=not main_masked),
            F("main", 1, "材料编号", main_link),
            F("sup", 1, "型号", "EDU-9"),
            F("sup", 1, "材料编号", sup_link),
        ])

    def test_supplement_with_same_key_passes(self):
        t = task("R005", {"target_field": "型号"}, materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
        self.assertEqual(run("R005", t, self._p()).label, "pass")

    def test_supplement_with_other_key_rejects(self):
        t = task("R005", {"target_field": "型号"}, materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
        self.assertEqual(run("R005", t, self._p(sup_link="QLAB-2")).label, "reject")

    def test_missing_key_is_ambiguous(self):
        t = task("R005", {"target_field": "型号"}, materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
        self.assertEqual(run("R005", t, self._p(main_link=None)).label, "ambiguous")

    def test_single_view_readable_passes(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")])
        self.assertEqual(run("R005", task("R005", {"target_field": "型号"}), p).label, "pass")


class BatchDate(unittest.TestCase):
    def test_leap_day_ok(self):
        p = Perception(fields=[F("m1", 1, "批次号", "20240229-001")])
        self.assertEqual(run("R014", task("R014"), p).label, "pass")

    def test_non_leap_day_rejects(self):
        p = Perception(fields=[F("m1", 1, "批次号", "20230229-001")])
        self.assertEqual(run("R014", task("R014"), p).reason_code, "batch_format_invalid")

    def test_missing_serial_rejects(self):
        p = Perception(fields=[F("m1", 1, "批次号", "20240229-01")])
        self.assertEqual(run("R014", task("R014"), p).label, "reject")


class SameLabel(unittest.TestCase):
    def test_split_across_materials_rejects(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m2", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True})
        t = task("R021", materials=[("m1", "package_photos", 1), ("m2", "package_photos", 1)])
        self.assertEqual(run("R021", t, p).reason_code, "fields_split")

    def test_boundary_unknown_is_ambiguous(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": None})
        self.assertEqual(run("R021", task("R021"), p).label, "ambiguous")


class Language(unittest.TestCase):
    def test_exact_case_required(self):
        p = Perception(fields=[F("m1", 1, "英文语句", "Keep Dry")])
        out = run("R035", task("R035", {"language_mode": "英文"}), p)
        self.assertEqual(out.reason_code, "language_case")

    def test_bilingual_needs_both(self):
        p = Perception(fields=[F("m1", 1, "中文语句", "请保持干燥")])
        self.assertEqual(run("R035", task("R035", {"language_mode": "双语"}), p).label, "ambiguous")


class Weight(unittest.TestCase):
    def test_exactly_one_percent_passes(self):
        p = Perception(fields=[F("m1", 1, "正面重量", "505 g"), F("m1", 1, "背面重量", "500 g")])
        self.assertEqual(run("R041", task("R041"), p).label, "pass")

    def test_over_one_percent_rejects(self):
        p = Perception(fields=[F("m1", 1, "正面重量", "510 g"), F("m1", 1, "背面重量", "500 g")])
        self.assertEqual(run("R041", task("R041"), p).reason_code, "weight_mismatch")

    def test_unit_conversion(self):
        p = Perception(fields=[F("m1", 1, "正面重量", "0.5 kg"), F("m1", 1, "背面重量", "500 g")])
        self.assertEqual(run("R041", task("R041"), p).label, "pass")


class Withdrawal(unittest.TestCase):
    def test_on_withdrawal_day_rejects(self):
        p = Perception(fields=[F("m1", 1, "有效起始日", "2025-01-01")])
        t = task("R048", {"withdrawal_date": "2029-07-12"}, roles=("certificate_pages",), review="2029-07-12")
        self.assertEqual(run("R048", t, p).label, "reject")

    def test_withdrawal_before_issue_is_ambiguous(self):
        p = Perception(fields=[F("m1", 1, "有效起始日", "2030-01-01")])
        t = task("R048", {"withdrawal_date": "2029-07-12"}, roles=("certificate_pages",), review="2029-07-13")
        self.assertEqual(run("R048", t, p).label, "ambiguous")


class Components(unittest.TestCase):
    def test_swapped_pair_rejects(self):
        meta = {"declared_components": [{"component_id": "C1", "model": "A-1"},
                                        {"component_id": "C2", "model": "A-2"}]}
        rows = json.dumps([{"component_id": "C1", "model": "A-2"},
                           {"component_id": "C2", "model": "A-1"}])
        p = Perception(fields=[F("m1", 1, "组件表", rows)],
                       visual={"component_table_complete": True})
        self.assertEqual(run("R050", task("R050", meta), p).reason_code, "component_mismatch")

    def test_incomplete_but_no_mismatch_is_ambiguous(self):
        meta = {"declared_components": [{"component_id": "C1", "model": "A-1"},
                                        {"component_id": "C2", "model": "A-2"}]}
        rows = json.dumps([{"component_id": "C1", "model": "A-1"}])
        p = Perception(fields=[F("m1", 1, "组件表", rows)],
                       visual={"component_table_complete": False})
        self.assertEqual(run("R050", task("R050", meta), p).label, "ambiguous")


if __name__ == "__main__":
    unittest.main()
