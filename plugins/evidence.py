"""证据插件：分别核验引用结构与独立参考事实，未知内容不计作 grounded。"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "vendor" / "protocol", ROOT, ROOT / "audit"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from contracts import bbox_ok  # noqa: E402


def _load_citations(context=None):
    root = Path(context["artifact_dir"]) if context and context.get("artifact_dir") else ROOT / "build"
    path = root / "engine" / "citations.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value))).casefold()


def _overlap(a, b):
    """预测框必须与参考文字框相交；只用于排除明显指错区域。"""
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def _field_value(text):
    """允许字段前有材料/视图说明、末尾有括号附注（如对照或违规原因），只提取明确字段取值。"""
    cleaned = re.sub(r"[（(][^）)]*[）)]\s*$", "", str(text or "").strip())
    match = re.search(r"(?:^|[\s，,；;])([^\s=:：，,；;]{1,30})\s*[=:：]\s*([^\s（(]+)", cleaned)
    if not match:
        return None
    return _normalize(match.group(1)), _normalize(match.group(2).rstrip("，,。；;"))


def _content_status(ev, visible_facts):
    """仅核对同页同字段取值和给出的区域；复杂关系留待视觉复核。"""
    claim = _field_value(ev.get("fact"))
    if not claim:
        return "unverified"
    field, value = claim
    candidates = []
    for fact in visible_facts:
        if fact.get("readable") is not True:
            continue
        parsed = _field_value(fact.get("text"))
        if parsed and parsed[0] == field:
            candidates.append((parsed[1], fact.get("bbox")))
    if not candidates:
        return "unverified"
    matched = [box for text, box in candidates if text == value]
    if not matched:
        return "unsupported"
    box = ev.get("bbox")
    if box is None:
        return "supported"
    if not bbox_ok(box):
        return "unverified"
    known = [candidate for candidate in matched if candidate is not None and bbox_ok(candidate)]
    if not known:
        return "unverified"
    return "supported" if any(_overlap(box, candidate) for candidate in known) else "unsupported"


def evaluate(inputs, outputs, references, context):
    tasks = {t["audit_unit_id"]: t for t in inputs}
    citations = _load_citations(context)
    texts = {v["text"] for v in citations.values()}

    completed = 0
    grounded = 0
    reference_valid = 0
    supported, unsupported, unverified = 0, 0, 0
    content_diagnostics = []
    reference_pages = {}
    for reference in references or []:
        uid = reference.get("audit_unit_id")
        for page in reference.get("evidence") or []:
            reference_pages.setdefault((uid, page.get("material_id"), page.get("page_index")), []).extend(
                page.get("visible_facts") or [])
    bad_refs, bad_bbox, duplicates, bad_quote, invented_quote = [], [], [], [], []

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
        local = set()
        ok = bool(row.get("evidence"))
        statuses = []
        for ev in row.get("evidence") or []:
            mid, page = ev.get("material_id"), ev.get("page_index")
            if (mid, page) not in pages:
                bad_refs.append({"unit": uid, "material_id": mid, "page": page})
                ok = False
            if ev.get("bbox") is not None and not bbox_ok(ev["bbox"]):
                bad_bbox.append({"unit": uid})
                ok = False
            if not str(ev.get("fact") or "").strip():
                bad_refs.append({"unit": uid, "material_id": mid, "page": page,
                                 "reason": "empty_fact"})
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
                    ok = False
                elif quote not in texts:
                    invented_quote.append({"unit": uid, "quote": quote[:40]})
                    ok = False
            status = _content_status(ev, reference_pages.get((uid, mid, page), []))
            statuses.append(status)
            if status != "supported":
                content_diagnostics.append({"unit": uid, "material_id": mid, "page": page,
                                            "content_status": status})
        reference_valid += int(ok)
        supported += statuses.count("supported")
        unsupported += statuses.count("unsupported")
        unverified += statuses.count("unverified")
        grounded += int(ok and bool(statuses) and all(s == "supported" for s in statuses))

    metrics = {
        "completed": completed,
        "grounded": grounded,
        "evidence_coverage": (grounded / completed) if completed else None,
        "reference_valid": reference_valid,
        "content_supported": supported,
        "content_unsupported": unsupported,
        "content_unverified": unverified,
        "bad_reference": len(bad_refs),
        "bad_bbox": len(bad_bbox),
        "duplicate_evidence": len(duplicates),
        "bad_quote": len(bad_quote),
        "unverifiable_quote": len(invented_quote),
    }
    diagnostics = [
        {"note": "grounded 仅计入引用有效、字段值与独立参考事实一致且证据框位置可核对的任务；关系或无参考事实记为未验证"},
        {"note": "rule_quote 必须能在公开条款索引中精确命中，防止模型编造原文"},
    ] + content_diagnostics
    return {
        "plugin_id": "evidence",
        "plugin_version": "1.1.0",
        "input_schema_version": "1.3.1",
        "metrics": metrics,
        "diagnostics": diagnostics,
        "errors": [],
    }
