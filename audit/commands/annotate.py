"""annotate：按标注目标输出 8 字段。

复用同一套感知（缓存命中，不重复花钱）与判定树：
  value / status / label / bbox 都来自“读到了什么”和“这条规则怎么判”。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from audit.engine.decision import decide as decide_outcome
from audit.engine.normalize import parse_date
from audit.perceive.base import NullPerceiver
from audit.perceive.vlm import DEFAULT_FIELDS
from audit.protocol import annotation_errors
from audit.version.artifacts import read_jsonl, write_jsonl

FORMAT_CHECKS = {
    "材料编号": lambda v: re.match(r"^QLAB-[0-9]{6}$", v) is not None,
    "有效起始日": lambda v: parse_date(v) is not None,
    "有效截止日": lambda v: parse_date(v) is not None,
    "启用日": lambda v: parse_date(v) is not None,
    "截止日": lambda v: parse_date(v) is not None,
    "支持地址": lambda v: v.startswith("https://"),
}


def _pick_field(percept, target: dict, policy: dict):
    """目标文字里出现哪个字段名，就用哪个；否则取该材料上第一个可读字段。"""
    keys = list((policy.get("extract", {}) or {}).get("fields") or DEFAULT_FIELDS)
    text = str(target.get("target", ""))
    candidates = [k for k in keys if k in text]
    candidates.sort(key=len, reverse=True)
    if candidates:
        key = candidates[0]
        for f in percept.by_key(key):
            if f.material_id == target["material_id"]:
                return key, f
        return key, percept.get(key)
    for f in percept.fields:
        if f.material_id == target["material_id"]:
            return f.key, f
    return None, None


def annotate(input_path: Path, targets_path: Path, build_dir: Path, out_path: Path,
             perceiver=None, data_root: Path | None = None) -> dict:
    from audit.commands.infer import load_manifest

    index = load_manifest(build_dir)
    perceiver = perceiver or NullPerceiver()
    tasks = {t["audit_unit_id"]: t for t in read_jsonl(input_path)}
    targets = read_jsonl(targets_path)
    outputs, failures = [], []

    for target in targets:
        task = tasks.get(target["audit_unit_id"])
        if task is None:
            failures.append({"annotation_id": target["annotation_id"], "error": "task_not_found"})
            continue
        entry = index.get(f"{task['rule_id']}@{task['rule_version']}")
        if entry is None:
            failures.append({"annotation_id": target["annotation_id"], "error": "artifact_missing"})
            continue
        policy = entry["artifact"].get("policy") or {}
        try:
            percept = perceiver.read(task, policy)
            outcome = decide_outcome(task, policy, percept)
            key, field = _pick_field(percept, target, policy)

            if field is None or not field.readable or not field.value:
                value, status = None, "unreadable"
            else:
                check = FORMAT_CHECKS.get(key or "")
                status = "invalid_value" if check and not check(field.value) else "value"
                value = field.value
                if "完整字段行" in str(target.get("target", "")) or "含字段名" in str(target.get("target", "")):
                    value = f"{key}：{field.value}"

            row = {
                "annotation_id": target["annotation_id"],
                "audit_unit_id": target["audit_unit_id"],
                "material_id": target["material_id"],
                "page_index": target["page_index"],
                "value": value if status != "unreadable" else None,
                "status": status,
                "label": outcome.label,
                "bbox": list(field.bbox) if field and field.bbox else [0.0, 0.0, 1.0, 1.0],
            }
            problems = annotation_errors(row, target, task)
            if problems:
                failures.append({"annotation_id": target["annotation_id"], "error": str(problems)})
                continue
            outputs.append(row)
        except Exception as exc:  # noqa: BLE001 —— 单个目标失败不污染整批
            failures.append({"annotation_id": target.get("annotation_id"), "error": f"{type(exc).__name__}: {exc}"[:200]})

    write_jsonl(out_path, outputs)
    errors_path = Path(str(out_path) + ".errors.json")
    errors_path.write_text(json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"targets": len(targets), "written": len(outputs), "failed": len(failures)}
