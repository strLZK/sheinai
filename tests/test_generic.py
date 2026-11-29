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
    policy = policy_for(rid, "3.0")
    if rid == "R021":
        # Original checker remains supported for existing partner artifacts.
        policy = {**policy, "checks": [{"type": "same_material",
                                        "fields": ["型号", "材料编号"],
                                        "same_label_key": "fields_on_same_label",
                                        "boundary_key": "tag_boundary_clear"}]}
    return decide(t, policy, p)


class Occlusion(unittest.TestCase):
    def _p(self, main_masked=True, sup_link="QLAB-1", main_link="QLAB-1"):
        return Perception(fields=[
            F("main", 1, "型号", None if main_masked else "EDU-9", readable=not main_masked),
            F("main", 1, "材料编号", main_link),
            F("sup", 1, "型号", "EDU-9"),
            F("sup", 1, "材料编号", sup_link),
        ])

    def test_supplement_with_same_key_passes(self):
        t = task("R005", {"target_field": "型号"},
                 materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
        self.assertEqual(run("R005", t, self._p()).label, "pass")

    def test_supplement_with_other_key_rejects(self):
        t = task("R005", {"target_field": "型号"},
                 materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
        self.assertEqual(run("R005", t, self._p(sup_link="QLAB-2")).label, "reject")

    def test_missing_key_is_ambiguous(self):
        t = task("R005", {"target_field": "型号"},
                 materials=[("main", "package_photos", 1), ("sup", "package_photos", 1)])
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

    def test_label_bbox_confirms_same_label(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9", bbox=(0.2, 0.2, 0.4, 0.3)),
                               F("m1", 1, "材料编号", "QLAB-1", bbox=(0.2, 0.35, 0.4, 0.45))],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_bbox": [0.15, 0.15, 0.5, 0.5]})
        self.assertEqual(run("R021", task("R021"), p).label, "pass")

    def test_label_bbox_mismatch_downgrades(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9", bbox=(0.6, 0.2, 0.8, 0.3)),
                               F("m1", 1, "材料编号", "QLAB-1", bbox=(0.2, 0.35, 0.4, 0.45))],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_bbox": [0.15, 0.15, 0.5, 0.5]})
        self.assertEqual(run("R021", task("R021"), p).reason_code, "label_bbox_mismatch")

    def test_labels_split_across_entries_rejects(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "labels": [{"bbox": [0.1, 0.1, 0.5, 0.3], "keys": ["型号"]},
                                          {"bbox": [0.1, 0.4, 0.5, 0.6], "keys": ["材料编号"]}]})
        self.assertEqual(run("R021", task("R021"), p).reason_code, "fields_split")

    def test_multiple_labels_downgrades(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_count": 2})
        self.assertEqual(run("R021", task("R021"), p).reason_code, "multiple_labels")

    def test_label_count_zero_conflicts(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_count": 0})
        self.assertEqual(run("R021", task("R021"), p).reason_code, "label_signal_conflict")

    def test_labels_single_entry_passes(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "labels": [{"bbox": [0.1, 0.1, 0.6, 0.6],
                                           "keys": ["型号", "材料编号"]}]})
        self.assertEqual(run("R021", task("R021"), p).label, "pass")

    def test_labels_and_count_conflict_downgrades(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_count": 2,
                               "labels": [{"bbox": [0.1, 0.1, 0.6, 0.6],
                                           "keys": ["型号", "材料编号"]}]})
        self.assertEqual(run("R021", task("R021"), p).reason_code, "label_signal_conflict")

    def test_second_label_without_fields_is_fine(self):
        p = Perception(fields=[F("m1", 1, "型号", "EDU-9"), F("m1", 1, "材料编号", "QLAB-1")],
                       visual={"fields_on_same_label": True, "tag_boundary_clear": True,
                               "label_count": 2,
                               "labels": [{"bbox": [0.1, 0.1, 0.6, 0.6],
                                           "keys": ["型号", "材料编号"]},
                                          {"bbox": [0.7, 0.1, 0.9, 0.3], "keys": []}]})
        self.assertEqual(run("R021", task("R021"), p).label, "pass")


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


class NewPrimitives(unittest.TestCase):
    def test_r001_boundary_cut_rejects(self):
        p = Perception(visual={"boundary_visible": False})
        self.assertEqual(run("R001", task("R001"), p).reason_code, "boundary_cut")

    def test_r008_set_mismatch(self):
        meta = {"declared_component_models": ["A-1", "A-2"]}
        p = Perception(fields=[F("m1", 1, "组件型号", "A-1, A-3")],
                       visual={"model_list_complete": True})
        self.assertEqual(run("R008", task("R008", meta), p).reason_code, "set_mismatch")

    def test_r009_duplicate_serial(self):
        meta = {"declared_quantity": 2}
        p = Perception(fields=[F("m1", 1, "序列号", "SN01"), F("m2", 1, "序列号", "SN01")])
        t = task("R009", meta, materials=[("m1", "product_photos", 1),
                                          ("m2", "product_photos", 1)])
        self.assertEqual(run("R009", t, p).reason_code, "serial_duplicate")

    def test_r015_bad_quantity_formats(self):
        for value in ("0件", "一套", "1.5件"):
            p = Perception(fields=[F("m1", 1, "件数", value)])
            self.assertEqual(run("R015", task("R015"), p).label, "reject", value)

    def test_r017_disorder_and_one_sided(self):
        p = Perception(fields=[F("m1", 1, "启用日", "2030-01-01"),
                               F("m1", 1, "截止日", "2029-01-01")])
        self.assertEqual(run("R017", task("R017"), p).label, "reject")
        p2 = Perception(fields=[F("m1", 1, "启用日", "2029-01-01")])
        self.assertEqual(run("R017", task("R017"), p2).label, "reject")

    def test_r023_cut_line_through_label(self):
        meta = {"opening_cut_lines": [{"material_id": "m1",
                                       "points": [[0.1, 0.5], [0.9, 0.5]]}]}
        p = Perception(fields=[
            F("m1", 1, "型号", "EDU-1", bbox=(0.2, 0.45, 0.4, 0.55)),
            F("m1", 1, "材料编号", "QLAB-1", bbox=(0.2, 0.6, 0.4, 0.7)),
        ])
        self.assertEqual(run("R023", task("R023", meta), p).reason_code, "cut_through_label")

    def test_r029_star_count(self):
        p = Perception(visual={"star_count": 2, "front_complete": True,
                                "star_bboxes": [[0.1, 0.1, 0.2, 0.2], [0.3, 0.1, 0.4, 0.2]]})
        self.assertEqual(run("R029", task("R029"), p).reason_code, "star_count")

    def test_r032_conflicting_copy(self):
        p = Perception(fields=[F("m1", 1, "文案", "仅供室内使用\n本产品适合室外长期放置")])
        self.assertEqual(run("R032", task("R032"), p).reason_code, "text_conflict")

    def test_r033_step_order(self):
        p = Perception(fields=[F("m1", 1, "步骤", "2 固定主体\n1 连接底座\n3 检查连接")])
        self.assertEqual(run("R033", task("R033"), p).reason_code, "step_error")

    def test_r037_unit_conversion(self):
        meta = {"declared_capacity_ml": 1000}
        self.assertEqual(run("R037", task("R037", meta),
                             Perception(fields=[F("m1", 1, "容量", "1 L")])).label, "pass")
        self.assertEqual(run("R037", task("R037", meta),
                             Perception(fields=[F("m1", 1, "容量", "900 mL")])).label, "reject")

    def test_r038_net_over_gross(self):
        p = Perception(fields=[F("m1", 1, "净重", "1.2 kg"), F("m1", 1, "总重", "900 g")])
        self.assertEqual(run("R038", task("R038"), p).reason_code, "net_over_gross")

    def test_r039_range_contains(self):
        meta = {"declared_height_cm": 25}
        self.assertEqual(run("R039", task("R039", meta),
                             Perception(fields=[F("m1", 1, "高度区间", "100~300 mm")])).label, "pass")
        self.assertEqual(run("R039", task("R039", {"declared_height_cm": 35}),
                             Perception(fields=[F("m1", 1, "高度区间", "10~30 cm")])).label, "reject")

    def test_r040_percent_sum(self):
        ok = Perception(fields=[F("m1", 1, "填充物A", "50%"), F("m1", 1, "填充物B", "30%"),
                                F("m1", 1, "填充物C", "20%")])
        bad = Perception(fields=[F("m1", 1, "填充物A", "50%"), F("m1", 1, "填充物B", "30%"),
                                 F("m1", 1, "填充物C", "30%")])
        self.assertEqual(run("R040", task("R040"), ok).label, "pass")
        self.assertEqual(run("R040", task("R040"), bad).reason_code, "percent_sum")

    def test_r042_window(self):
        meta = {"production_date": "2026-01-01"}
        self.assertEqual(run("R042", task("R042", meta, review="2026-03-01"),
                             Perception()).reason_code, "window_expired")

    def test_r046_void_marker(self):
        p = Perception(visual={"void_marker": True})
        self.assertEqual(run("R046", task("R046"), p).reason_code, "voided")
        self.assertEqual(run("R046", task("R046"), Perception()).label, "ambiguous")

    def test_r051_batch_range(self):
        p = Perception(fields=[F("m1", 1, "批次号", "250"),
                               F("m1", 1, "区间下限", "100"),
                               F("m1", 1, "区间上限", "200")])
        self.assertEqual(run("R051", task("R051"), p).reason_code, "batch_out_of_range")

    def test_r055_not_applicable(self):
        p = Perception(fields=[F("m1", 1, "说明", "充电前阅读说明")])
        self.assertEqual(run("R055", task("R055", {"category": "玩具", "power_mode": "电池"}),
                             p).applicability, "not_applicable")
        self.assertEqual(run("R055", task("R055", {"category": "桌面灯", "power_mode": "可充电"}),
                             p).label, "pass")

    def test_r056_quantity_condition(self):
        p = Perception(fields=[F("m1", 1, "内含物清单", "灯体 x1")])
        self.assertEqual(run("R056", task("R056", {"declared_quantity": 1}), p).applicability,
                         "not_applicable")
        self.assertEqual(run("R056", task("R056", {"declared_quantity": 3}), p).label, "pass")

    def test_r058_prefix_by_production_date(self):
        meta = {"production_date": "2025-12-31"}
        self.assertEqual(run("R058", task("R058", meta),
                             Perception(fields=[F("m1", 1, "型号", "OLD-753")])).label, "pass")
        self.assertEqual(run("R058", task("R058", meta),
                             Perception(fields=[F("m1", 1, "型号", "NEW-753")])).label, "reject")


class LabelRelationEvidence(unittest.TestCase):
    def outcome(self, relation, labels, description="可见标签边线", fields=None):
        fields = fields or [F("m1", 1, "型号", "EDU-9", bbox=(0.2, 0.2, 0.4, 0.3)),
                            F("m1", 1, "材料编号", "QLAB-1", bbox=(0.2, 0.35, 0.5, 0.45))]
        p = Perception(fields=fields, visual={"label_relation": relation,
                                              "label_boundary_evidence": description,
                                              "labels": labels, "label_count": len(labels)})
        return decide(task("R021"), policy_for("R021", "3.0"), p)

    def test_confirmed_same_passes_with_matching_region(self):
        labels = [{"material_id": "m1", "bbox": [0.1, 0.1, 0.6, 0.6],
                   "keys": ["型号", "材料编号"]}]
        self.assertEqual(self.outcome("confirmed_same", labels).label, "pass")

    def test_confirmed_separate_rejects(self):
        labels = [{"material_id": "m1", "bbox": [0.1, 0.1, 0.6, 0.32], "keys": ["型号"]},
                  {"material_id": "m1", "bbox": [0.1, 0.33, 0.6, 0.6], "keys": ["材料编号"]}]
        self.assertEqual(self.outcome("confirmed_separate", labels).reason_code, "fields_split")

    def test_uncertain_remains_ambiguous(self):
        outcome = self.outcome("uncertain", [])
        self.assertEqual(outcome.label, "ambiguous")
        self.assertIn("边界", outcome.evidence[0]["fact"])

    def test_relation_conflicting_with_regions_is_ambiguous(self):
        labels = [{"material_id": "m1", "bbox": [0.1, 0.1, 0.6, 0.6],
                   "keys": ["型号", "材料编号"]}]
        self.assertEqual(self.outcome("confirmed_separate", labels).label, "ambiguous")

    def test_no_boundary_description_cannot_pass(self):
        labels = [{"material_id": "m1", "bbox": [0.1, 0.1, 0.6, 0.6],
                   "keys": ["型号", "材料编号"]}]
        self.assertEqual(self.outcome("confirmed_same", labels, "").reason_code,
                         "boundary_unverified")


class GeometryEvidence(unittest.TestCase):
    def test_r024_upper_half(self):
        ok = Perception(visual={"mark_bbox": [0.2, 0.1, 0.4, 0.2]})
        bad = Perception(visual={"mark_bbox": [0.2, 0.7, 0.4, 0.8]})
        self.assertEqual(run("R024", task("R024"), ok).label, "pass")
        self.assertEqual(run("R024", task("R024"), bad).reason_code, "mark_not_upper")

    def test_r027_left_of(self):
        ok = Perception(visual={"circle_bbox": [0.1, 0.2, 0.2, 0.3],
                                "square_bbox": [0.4, 0.2, 0.5, 0.3]})
        bad = Perception(visual={"circle_bbox": [0.4, 0.2, 0.5, 0.3],
                                 "square_bbox": [0.1, 0.2, 0.2, 0.3]})
        self.assertEqual(run("R027", task("R027"), ok).label, "pass")
        self.assertEqual(run("R027", task("R027"), bad).reason_code, "order_wrong")

    def test_r030_height_ratio(self):
        ok = Perception(visual={"mark_bbox": [0.2, 0.2, 0.3, 0.35],
                                "model_text_bbox": [0.4, 0.2, 0.6, 0.3]})
        bad = Perception(visual={"mark_bbox": [0.2, 0.2, 0.3, 0.25],
                                 "model_text_bbox": [0.4, 0.2, 0.6, 0.3]})
        self.assertEqual(run("R030", task("R030"), ok).label, "pass")
        self.assertEqual(run("R030", task("R030"), bad).reason_code, "mark_too_small")

    def test_r029_count_must_match_boxes(self):
        good = Perception(visual={"star_count": 3, "front_complete": True,
                                  "star_bboxes": [[0.1, 0.1, 0.2, 0.2], [0.3, 0.1, 0.4, 0.2],
                                                  [0.5, 0.1, 0.6, 0.2]]})
        bad = Perception(visual={"star_count": 2, "front_complete": True,
                                 "star_bboxes": [[0.1, 0.1, 0.2, 0.2], [0.3, 0.1, 0.4, 0.2]]})
        self.assertEqual(run("R029", task("R029"), good).label, "pass")
        self.assertEqual(run("R029", task("R029"), bad).reason_code, "star_count")

    def test_r026_single_dot_inside_triangle(self):
        ok = Perception(visual={"dot_count": 1, "dot_bboxes": [[0.45, 0.45, 0.55, 0.55]],
                                "triangle_bbox": [0.3, 0.3, 0.7, 0.7]})
        outside = Perception(visual={"dot_count": 1, "dot_bboxes": [[0.8, 0.8, 0.9, 0.9]],
                                     "triangle_bbox": [0.3, 0.3, 0.7, 0.7]})
        two = Perception(visual={"dot_count": 2,
                                 "dot_bboxes": [[0.4, 0.4, 0.45, 0.45], [0.5, 0.5, 0.55, 0.55]],
                                 "triangle_bbox": [0.3, 0.3, 0.7, 0.7]})
        self.assertEqual(run("R026", task("R026"), ok).label, "pass")
        self.assertEqual(run("R026", task("R026"), outside).reason_code, "triangle_bad")
        self.assertEqual(run("R026", task("R026"), two).reason_code, "triangle_bad")

    def test_missing_geometry_is_ambiguous(self):
        for rid in ("R024", "R027", "R030", "R029", "R026"):
            self.assertEqual(run(rid, task(rid), Perception()).label, "ambiguous", rid)


class MultiMaterialAndEvidence(unittest.TestCase):
    def test_r013_order_independent_and_lists_contrast_evidence(self):
        t = task("R013", materials=[("pkgA", "package_photos", 1),
                                    ("pkgB", "package_photos", 1)])
        fa = F("pkgA", 1, "材料编号", "QLAB-753826")
        fb = F("pkgB", 1, "材料编号", "QLAB-75382")
        out_ab = run("R013", t, Perception(fields=[fa, fb]))
        out_ba = run("R013", t, Perception(fields=[fb, fa]))

        for out in (out_ab, out_ba):
            self.assertEqual(out.label, "reject")
            self.assertEqual(out.reason_code, "number_format_invalid")
            self.assertEqual([e["material_id"] for e in out.evidence], ["pkgB", "pkgA"])
            self.assertIn("QLAB-75382", out.evidence[0]["fact"])
            self.assertIn("QLAB-753826", out.evidence[1]["fact"])
            self.assertIn("对照", out.evidence[1]["fact"])
        self.assertEqual(out_ab.evidence, out_ba.evidence)

    def test_r014_order_independent_across_materials(self):
        t = task("R014", materials=[("m1", "package_photos", 1),
                                    ("m2", "package_photos", 1)])
        good = F("m1", 1, "批次号", "20240229-001")
        bad = F("m2", 1, "批次号", "20230229-001")
        out1 = run("R014", t, Perception(fields=[good, bad]))
        out2 = run("R014", t, Perception(fields=[bad, good]))
        self.assertEqual(out1.label, "reject")
        self.assertEqual(out2.label, "reject")
        self.assertEqual([e["material_id"] for e in out1.evidence], ["m2", "m1"])
        self.assertEqual(out1.evidence, out2.evidence)

    def test_r041_lists_both_sides_evidence_not_fallback(self):
        t = task("R041", materials=[("front", "package_photos", 1),
                                    ("back", "package_photos", 1)])
        p = Perception(fields=[
            F("front", 1, "正面重量", "500 g"),
            F("back", 1, "背面重量", "510 g"),
        ])
        out = run("R041", t, p)
        self.assertEqual(out.label, "reject")
        self.assertEqual(out.reason_code, "weight_mismatch")
        self.assertEqual([e["material_id"] for e in out.evidence], ["front", "back"])
        self.assertIn("500 g", out.evidence[0]["fact"])
        self.assertIn("510 g", out.evidence[1]["fact"])

    def test_r038_and_r039_emit_real_evidence(self):
        t38 = task("R038", materials=[("m1", "package_photos", 1),
                                      ("m2", "package_photos", 1)])
        out38 = run("R038", t38, Perception(fields=[
            F("m1", 1, "净重", "1.2 kg"),
            F("m2", 1, "总重", "900 g"),
        ]))
        self.assertEqual(out38.label, "reject")
        self.assertEqual([e["material_id"] for e in out38.evidence], ["m1", "m2"])

        t39 = task("R039", {"declared_height_cm": 35},
                   materials=[("m1", "package_photos", 1), ("m2", "package_photos", 1)])
        out39 = run("R039", t39, Perception(fields=[
            F("m1", 1, "高度区间", "10~40 cm"),
            F("m2", 1, "高度区间", "10~30 cm"),
        ]))
        self.assertEqual(out39.label, "reject")
        self.assertEqual([e["material_id"] for e in out39.evidence], ["m2", "m1"])
        self.assertIn("对照", out39.evidence[1]["fact"])

    def test_r035_and_r050_order_independent(self):
        t35 = task("R035", {"language_mode": "英文"},
                   materials=[("m1", "package_photos", 1), ("m2", "package_photos", 1)])
        ok = F("m1", 1, "英文语句", "Keep dry")
        bad = F("m2", 1, "英文语句", "Keep Dry")
        self.assertEqual(run("R035", t35, Perception(fields=[ok, bad])).label, "reject")
        out35 = run("R035", t35, Perception(fields=[ok, bad]))
        self.assertEqual([e["material_id"] for e in out35.evidence], ["m2", "m1"])

        meta50 = {"declared_components": [{"component_id": "C1", "model": "A-1"},
                                          {"component_id": "C2", "model": "A-2"}]}
        t50 = task("R050", meta50,
                   materials=[("c1", "certificate_pages", 1), ("c2", "certificate_pages", 1)])
        good_tbl = F("c1", 1, "组件表", json.dumps([{"component_id": "C1", "model": "A-1"},
                                                   {"component_id": "C2", "model": "A-2"}]))
        bad_tbl = F("c2", 1, "组件表", json.dumps([{"component_id": "C1", "model": "A-2"},
                                                  {"component_id": "C2", "model": "A-1"}]))
        out50_a = run("R050", t50, Perception(fields=[good_tbl, bad_tbl],
                                              visual={"component_table_complete": True}))
        out50_b = run("R050", t50, Perception(fields=[bad_tbl, good_tbl],
                                              visual={"component_table_complete": True}))
        self.assertEqual(out50_a.label, "reject")
        self.assertEqual(out50_a.evidence, out50_b.evidence)
        self.assertEqual([e["material_id"] for e in out50_a.evidence], ["c2", "c1"])

    def test_r054_cert_conflict_lists_both_materials(self):
        t54 = task("R054", materials=[("c1", "certificate_pages", 1),
                                      ("c2", "certificate_pages", 1)])
        p = Perception(fields=[
            F("c1", 1, "材料编号", "QLAB-123456"),
            F("c1", 1, "联系方名称", "甲方"),
            F("c2", 1, "材料编号", "QLAB-123456"),
            F("c2", 1, "联系方名称", "乙方"),
        ])
        out = run("R054", t54, p)
        self.assertEqual(out.label, "ambiguous")
        self.assertEqual(out.reason_code, "same_number_conflict")
        mids = {e["material_id"] for e in out.evidence}
        self.assertEqual(mids, {"c1", "c2"})


if __name__ == "__main__":
    unittest.main()
