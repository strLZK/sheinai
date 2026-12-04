"""annotate：按标注目标输出 8 字段。

复用同一套感知（缓存命中，不重复花钱）与判定树：
  value / status / label / bbox 都来自“读到了什么”和“这条规则怎么判”。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from audit.engine.decision import decide as decide_outcome
from audit.engine.normalize import material_number_ok, nfkc, parse_date
from audit.perceive.base import NullPerceiver
from audit.perceive.vlm import DEFAULT_FIELDS
from audit.protocol import annotation_errors
from audit.version.artifacts import read_jsonl, write_jsonl

def _matrix_cell_target(task: dict, target: dict) -> bool:
    text = str(target.get("target", ""))
    return (task["rule_id"] == "R050"
            and any(term in text for term in ("矩阵", "交叉格", "单元格", "格子")))


def _field_status(key: str | None, value: str, policy: dict) -> str:
    """Only use format rules present in the selected executable policy."""
    if key == "材料编号" and "material_number_format" in policy.get("requirements", []):
        return "value" if material_number_ok(value) else "invalid_value"
    for check in policy.get("checks", []):
        if check.get("type") == "field_regex" and check.get("field") == key:
            match = re.match(check["pattern"], nfkc(value))
            if not match:
                return "invalid_value"
            if check.get("date_part"):
                date = match.group(1)
                if parse_date(f"{date[:4]}-{date[4:6]}-{date[6:8]}") is None:
                    return "invalid_value"
            return "value"
        if (check.get("type") == "date_pair"
                and key in (check.get("start"), check.get("end"))):
            return "value" if parse_date(value) is not None else "invalid_value"
        if check.get("type") == "withdrawal" and key in check.get("issue_fields", []):
            return "value" if parse_date(value) is not None else "invalid_value"
    if (key in ("有效起始日", "有效截止日")
            and "certificate_validity_contains_review_date" in policy.get("requirements", [])):
        return "value" if parse_date(value) is not None else "invalid_value"
    return "value"


def _whole_line_target(target: dict) -> bool:
    text = str(target.get("target", ""))
    return any(term in text for term in ("完整文本行", "完整字段行", "包含字段名", "含字段名"))


def _merge_same_line(field_bbox: list, name_bbox: list | None) -> list:
    """Combine name and value boxes only when they plausibly share a text row."""
    if name_bbox is None:
        return field_bbox
    fy1, fy2 = field_bbox[1], field_bbox[3]
    ny1, ny2 = name_bbox[1], name_bbox[3]
    overlap = min(fy2, ny2) - max(fy1, ny1)
    height = min(fy2 - fy1, ny2 - ny1)
    horizontal_gap = max(0, name_bbox[0] - field_bbox[2], field_bbox[0] - name_bbox[2])
    if overlap < 0.25 * height or horizontal_gap > 0.08:
        return field_bbox
    return [min(field_bbox[0], name_bbox[0]), min(fy1, ny1),
            max(field_bbox[2], name_bbox[2]), max(fy2, ny2)]


def _pick_field(percept, target: dict, policy: dict):
    """目标文字里出现哪个字段名，就用哪个；只在该材料范围内找，不跨材料兜底。"""
    keys = list((policy.get("extract", {}) or {}).get("fields") or DEFAULT_FIELDS)
    text = str(target.get("target", ""))
    candidates = [k for k in keys if k in text]
    candidates.sort(key=len, reverse=True)
    if candidates:
        key = candidates[0]
        matches = [f for f in percept.by_key(key)
                   if f.material_id == target["material_id"]
                   and f.page_index == target["page_index"]]
        return key, matches[0] if len(matches) == 1 else None
    return None, None


def annotate(input_path: Path, targets_path: Path, build_dir: Path, out_path: Path,
             perceiver=None, data_root: Path | None = None) -> dict:
    from audit.commands.infer import load_manifest

    index = load_manifest(build_dir)
    perceiver = perceiver or NullPerceiver()
    tasks = {t["audit_unit_id"]: t for t in read_jsonl(input_path)}
    targets = read_jsonl(targets_path)
    outputs, failures = [], []
    seen_targets: set[str] = set()
    task_observations: dict[str, tuple] = {}
    trace_path = Path(str(out_path) + ".trace.jsonl")
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    trace_path.write_text("", encoding="utf-8")

    def trace(target, error, image_check, reused_from):
        from audit.jobs import append_jsonl

        calls = list(getattr(perceiver, "call_log", []) or [])
        usage = 0
        for c in calls:
            usage += int(((c.get("usage") or {}).get("total_tokens") or 0))
        append_jsonl(trace_path, {
            "annotation_id": target.get("annotation_id"),
            "calls": len(calls),
            "cache_hits": sum(1 for c in calls if c.get("cache_hit")),
            "attempts": sum(int(c.get("attempts") or 0) for c in calls),
            "usage_total_tokens": usage,
            "bbox_only_calls": sum(1 for c in calls if c.get("kind") == "bbox"),
            "field_name_calls": sum(1 for c in calls if c.get("kind") == "field_name"),
            "image_check": image_check,
            "perception_reused_from": reused_from,
            "raw": (calls[0].get("raw") or "")[:2000] if calls else "",
            "raw_reads": [str(c.get("raw") or "")[:1000] for c in calls if c.get("kind") == "read"],
            "raw_bbox": [str(c.get("raw") or "")[:500] for c in calls if c.get("kind") == "bbox"],
            "raw_targets": [str(c.get("raw") or "")[:500] for c in calls
                            if c.get("kind") == "annotation_target"],
            "error": error,
        })

    for target in targets:
        if hasattr(perceiver, "reset_calls"):
            perceiver.reset_calls()
        error = None
        image_check = None
        reused_from = None
        try:
            annotation_id = target["annotation_id"]
            if annotation_id in seen_targets:
                raise ValueError("duplicate_annotation_id")
            seen_targets.add(annotation_id)
            task = tasks.get(target["audit_unit_id"])
            if task is None:
                error = "task_not_found"
                raise LookupError(error)
            if (target["material_id"], target["page_index"]) not in {
                    (m["material_id"], m["page_index"]) for m in task["materials"]}:
                raise ValueError("target_material_page_not_in_task")
            entry = index.get(f"{task['rule_id']}@{task['rule_version']}")
            if entry is None:
                error = "artifact_missing"
                raise LookupError(error)
            policy = entry["artifact"].get("policy") or {}
            if task["audit_unit_id"] in task_observations:
                percept, outcome, reused_from = task_observations[task["audit_unit_id"]]
            else:
                percept = perceiver.read(task, policy)
                outcome = decide_outcome(task, policy, percept)
                task_observations[task["audit_unit_id"]] = (percept, outcome, annotation_id)
            image_check = (percept.meta or {}).get("image_check")
            key, field = _pick_field(percept, target, policy)

            # Whole-line transcription must preserve the source punctuation and
            # internal spaces. A parsed field value cannot reconstruct them.
            if _matrix_cell_target(task, target) or _whole_line_target(target) or field is None:
                if not hasattr(perceiver, "annotation_target"):
                    raise ValueError("target_specific_extractor_unavailable")
                observed = perceiver.annotation_target(task, target)
                status, value, bbox = (observed["status"], observed["value"],
                                       observed["bbox"])
                if status in ("not_present", "uncertain"):
                    raise ValueError(f"target_{status}")
                if _matrix_cell_target(task, target):
                    if status == "invalid_value" or (status == "value" and value not in
                                                     ("有记录", "无记录")):
                        raise ValueError("invalid_matrix_cell_value")
                elif status != "unreadable":
                    check_value = value
                    if key and _whole_line_target(target):
                        match = re.match(rf"^{re.escape(key)}\s*[：:]\s*(.*)$", value)
                        if match is None:
                            raise ValueError("target_line_missing_field_name")
                        check_value = match.group(1)
                    status = _field_status(key, check_value, policy)
                if (bbox is not None and key and _whole_line_target(target)
                        and hasattr(perceiver, "field_name_bbox")):
                    try:
                        name_bbox = perceiver.field_name_bbox(
                            task, key, target["material_id"], target["page_index"])
                        bbox = _merge_same_line(bbox, name_bbox)
                    except Exception:  # noqa: BLE001 —— 定位失败保留已有框
                        pass
                row = {
                    "annotation_id": target["annotation_id"],
                    "audit_unit_id": target["audit_unit_id"],
                    "material_id": target["material_id"],
                    "page_index": target["page_index"],
                    "value": value if status != "unreadable" else None,
                    "status": status,
                    "label": outcome.label,
                    "bbox": bbox,
                }
                problems = annotation_errors(row, target, task)
                if problems:
                    raise ValueError(str(problems))
                outputs.append(row)
                continue

            # bbox 是标注硬要求：缺框时用“强制要框”的提示重试一次（缓存键随之变化）
            if not field.bbox and hasattr(perceiver, "read"):
                retry_policy = dict(policy)
                extract = dict(policy.get("extract") or {})
                extract["hint"] = (extract.get("hint", "") +
                                   " 必须为目标行输出 bbox，归一化 xyxy 坐标。").strip()
                retry_policy["extract"] = extract
                try:
                    percept2 = perceiver.read(task, retry_policy)
                    key2, field2 = _pick_field(percept2, target, retry_policy)
                    if (field2 is not None and field2.bbox and key2 == key
                            and field2.value == field.value
                            and field2.readable == field.readable):
                        field = field2
                except Exception:  # noqa: BLE001 —— 重试失败沿用第一次结果
                    pass

            if field is None or not field.readable or not field.value:
                value, status = None, "unreadable"
            else:
                status = _field_status(key, field.value, policy)
                value = field.value
                if _whole_line_target(target):
                    value = f"{key}：{field.value}"

            bbox = list(field.bbox) if field and field.bbox else None
            if bbox is None and key and hasattr(perceiver, "bbox_only"):
                try:
                    bbox = perceiver.bbox_only(task, key, target["material_id"])
                except Exception:  # noqa: BLE001 —— 兜底失败按缺失处理
                    bbox = None
            elif bbox is not None and key and _whole_line_target(target) and hasattr(perceiver, "field_name_bbox"):
                try:
                    name_bbox = perceiver.field_name_bbox(task, key, target["material_id"],
                                                          target["page_index"])
                    bbox = _merge_same_line(bbox, name_bbox)
                except Exception:  # noqa: BLE001 —— 定位失败保留已有框
                    pass
            if bbox is None:
                error = "bbox_missing"
                raise ValueError(error)

            row = {
                "annotation_id": target["annotation_id"],
                "audit_unit_id": target["audit_unit_id"],
                "material_id": target["material_id"],
                "page_index": target["page_index"],
                "value": value if status != "unreadable" else None,
                "status": status,
                "label": outcome.label,
                "bbox": bbox,
            }
            problems = annotation_errors(row, target, task)
            if problems:
                error = str(problems)
                raise ValueError(error)
            outputs.append(row)
        except Exception as exc:  # noqa: BLE001 —— 单个目标失败不污染整批
            error = error or f"{type(exc).__name__}: {exc}"[:200]
            failures.append({"annotation_id": target.get("annotation_id"), "error": error})
        finally:
            trace(target, error, image_check, reused_from)

    write_jsonl(out_path, outputs)
    errors_path = Path(str(out_path) + ".errors.json")
    errors_path.write_text(json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"targets": len(targets), "written": len(outputs), "failed": len(failures)}
