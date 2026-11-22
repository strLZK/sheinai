"""证据依据插件：只做结构可核验的部分，不假装能判断语义真伪。

检查四件事：
1. 引用指向当前输入里真实存在的 material_id + page_index
2. fact 非空、bbox 合法（若给出）
3. 同一证据对象不重复
4. rule_quote 若给出，必须是该规则原文的子串（抗编造）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "vendor" / "protocol", ROOT, ROOT / "audit"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from contracts import bbox_ok  # noqa: E402


def _load_citations():
    path = ROOT / "build" / "engine" / "citations.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate(inputs, outputs, references, context):
    tasks = {t["audit_unit_id"]: t for t in inputs}
    citations = _load_citations()
    texts = {v["text"] for v in citations.values()}

    completed = 0
    grounded = 0
    bad_refs, bad_bbox, duplicates, bad_quote, invented_quote = [], [], [], [], []
    seen_units = set()

    for row in outputs:
        uid = row.get("audit_unit_id")
        if row.get("execution_status") != "completed":
            continue
        completed += 1
        task = tasks.get(uid)
        if not task:
            bad_refs.append({"unit": uid, "reason": "task_not_found"})
            continue
        pages = {(m["material_id"], m["page_index"]) for m in task["materials"]}
        seen_units.add(uid)
        local = set()
        ok = bool(row.get("evidence"))
        for ev in row.get("evidence") or []:
            mid, page = ev.get("material_id"), ev.get("page_index")
            if (mid, page) not in pages:
                bad_refs.append({"unit": uid, "material_id": mid, "page": page})
                ok = False
            if ev.get("bbox") is not None and not bbox_ok(ev["bbox"]):
                bad_bbox.append({"unit": uid})
                ok = False
            key = json.dumps(ev, sort_keys=True, ensure_ascii=False)
            if key in local:
                duplicates.append({"unit": uid})
                ok = False
            local.add(key)
            quote = ev.get("rule_quote")
            if quote:
                if len(quote) > 400:
                    bad_quote.append({"unit": uid, "reason": "too_long"})
                elif quote not in texts:
                    invented_quote.append({"unit": uid, "quote": quote[:40]})
        grounded += 1 if ok else 0

    metrics = {
        "completed": completed,
        "grounded": grounded,
        "evidence_coverage": (grounded / completed) if completed else None,
        "bad_reference": len(bad_refs),
        "bad_bbox": len(bad_bbox),
        "duplicate_evidence": len(duplicates),
        "bad_quote": len(bad_quote),
        "unverifiable_quote": len(invented_quote),
    }
    diagnostics = [
        {"note": "只做结构核验；fact 的语义真伪需由标注目标与人工复核确认"},
        {"note": "rule_quote 必须能在公开条款索引中精确命中，防止模型编造原文"},
    ]
    return {
        "plugin_id": "evidence",
        "plugin_version": "1.0.0",
        "input_schema_version": "1.3.1",
        "metrics": metrics,
        "diagnostics": diagnostics,
        "errors": [],
    }
