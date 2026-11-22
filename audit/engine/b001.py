"""B001 检查器：包装标签四要素 + 关联证明文件。

只读策略与感知事实，不读规则正文之外的任何信息，也不读参考答案。
所有结论都带证据（material_id / page_index / fact / bbox）。
"""
from __future__ import annotations

import re

from audit.engine.decision import Outcome
from audit.perceive.base import B001_CERT_FIELDS, B001_TAG_FIELDS, ExtractedField, Perception

MODEL_SPLIT = re.compile(r"[,，、;；/|\s]+")


def _ev(f: ExtractedField, fact: str) -> dict:
    item = {"material_id": f.material_id, "page_index": f.page_index, "fact": fact}
    if f.bbox:
        item["bbox"] = list(f.bbox)
    return item


def _by_material(fields: list[ExtractedField]) -> dict[str, dict[str, ExtractedField]]:
    out: dict[str, dict[str, ExtractedField]] = {}
    for f in fields:
        if f.readable and f.value:
            out.setdefault(f.material_id, {})[f.key] = f
    return out


def _visible(mid: str, percept: Perception) -> bool:
    return not percept.visual.get(f"void:{mid}")


def _fallback_evidence(task: dict, fact: str) -> list[dict]:
    """已完成且适用时，至少要有一条真实材料引用（协议硬要求）。"""
    materials = task.get("materials") or []
    if not materials:
        return []
    m = materials[0]
    return [{"material_id": m["material_id"], "page_index": m["page_index"], "fact": fact}]


CERT_ONLY_FIELDS = ("覆盖型号", "有效起始日", "有效截止日")


def _pick_tag_block(percept: Perception):
    """找同一张标签上同时出现“型号”和“材料编号”的材料。"""
    groups = _by_material([f for f in percept.fields if f.key in B001_TAG_FIELDS])
    complete: dict[str, dict[str, ExtractedField]] = {}
    partial: dict[str, dict[str, ExtractedField]] = {}
    for mid, g in groups.items():
        if not _visible(mid, percept):
            continue
        (complete if all(k in g for k in B001_TAG_FIELDS) else partial)[mid] = g
    return complete, partial


def _cert_blocks(percept: Perception):
    """证明文件 = 含“覆盖型号/有效期”任一字段的材料，避免把包装标签误当证明。"""
    groups = _by_material([f for f in percept.fields if f.key in B001_CERT_FIELDS])
    certs = {
        mid: g
        for mid, g in groups.items()
        if _visible(mid, percept) and any(k in g for k in CERT_ONLY_FIELDS)
    }
    return certs, groups


def evaluate(task: dict, policy: dict, percept: Perception) -> Outcome:
    from audit.engine.normalize import (
        interval_contains,
        material_number_ok,
        materials_equal,
        model_key,
        nfkc,
        parse_date,
    )

    meta = task["metadata"]
    declared = meta.get("declared_model")
    review_date = task["review_date"]
    edge = meta.get("package_longest_edge_mm")
    threshold = policy["params"]["small_package_threshold_mm"]

    def _has_role(fragment: str) -> bool:
        return any(fragment in (m.get("role") or "").lower() for m in task["materials"])

    has_package = _has_role("package")
    has_certificate = _has_role("cert")

    complete, partial = _pick_tag_block(percept)
    certs, all_certs = _cert_blocks(percept)

    # ---- 1. 冲突优先（B001 第 5 项）----
    numbers = {nfkc(g["材料编号"].value) for g in complete.values()}
    if len(numbers) > 1:
        ev = [_ev(g["材料编号"], f"材料编号={g['材料编号'].value}") for g in complete.values()]
        return Outcome("ambiguous", "applicable", "material_conflict",
                       f"同一包装存在多种未作废的材料编号：{'、'.join(sorted(numbers))}。", ev)

    for mid, g in certs.items():
        key = nfkc(g["材料编号"].value) if "材料编号" in g else None
        if not key:
            continue
        same = [x for x in certs.values() if "材料编号" in x and nfkc(x["材料编号"].value) == key]
        periods = {(x.get("有效起始日").value if x.get("有效起始日") else None,
                    x.get("有效截止日").value if x.get("有效截止日") else None) for x in same}
        if len(periods) > 1:
            ev = [_ev(x["有效起始日"], "有效起始日=" + str(x["有效起始日"].value))
                  for x in same if x.get("有效起始日")]
            return Outcome("ambiguous", "applicable", "material_conflict",
                           f"同号证明文件存在不同的有效期：{sorted(map(str, periods))}。", ev)

    # ---- 2. 已证实不满足 ----
    fails: list[tuple[str, str, list[dict]]] = []
    unknowns: list[tuple[str, str]] = []

    if not complete:
        present_keys = {k for g in partial.values() for k in g}
        split_across = len(partial) >= 2 and present_keys >= set(B001_TAG_FIELDS)
        absent_keys = [(mid, k) for mid, k in percept.absent if k in B001_TAG_FIELDS]
        if split_across:
            ev = [_ev(f, f"{k}={f.value}") for g in partial.values() for k, f in g.items()]
            fails.append(("tag_fields_split", "“型号”与“材料编号”分别出现在不同材料上，未落在同一张标签。", ev))
        elif absent_keys:
            if percept.visual.get("label_obstructed") is True:
                unknowns.append(("tag_field_obstructed",
                                 "标签区域存在遮挡，字段“看不见”不能认定为字段缺失。"))
            else:
                fails.append(("tag_field_missing", "标签区域完整可见，但缺少“型号”或“材料编号”字段。",
                              _fallback_evidence(task, "标签检查范围内确认缺少必需字段。")))
        elif not has_package:
            fails.append(("package_photo_missing", "未提交包装实拍图。",
                          _fallback_evidence(task, "材料列表中无包装实拍图。")))
        elif partial:
            unknowns.append(("tag_field_unreadable", "标签上只能读出部分字段，其余不可读（不得判为缺失）。"))
        else:
            unknowns.append(("tag_unreadable", "包装实拍图已提交，但“型号/材料编号”不可读。"))

    tag = next(iter(complete.values()), None)
    tag_ev: list[dict] = []
    if tag:
        tag_ev = [_ev(tag[k], f"{k}={tag[k].value}") for k in B001_TAG_FIELDS]

        if declared and model_key(tag["型号"].value) != model_key(declared):
            fails.append(("model_mismatch",
                          f"标签型号 {tag['型号'].value} 与申报型号 {declared} 不一致。", tag_ev))

        if not material_number_ok(tag["材料编号"].value):
            fails.append(("number_format_invalid",
                          f"材料编号 {tag['材料编号'].value} 不符合 QLAB- 加 6 位数字。", tag_ev))

        # 载体与阈值
        if edge is None:
            unknowns.append(("package_size_unknown", "申报包装最长边缺失，无法判断载体要求。"))
        elif edge >= threshold:
            ok = percept.visual.get("tag_on_outer_package")
            if ok is False:
                fails.append(("placement_violation",
                              f"包装最长边 {edge} mm ≥ 阈值 {threshold} mm，标签应在外包装上本体，不能仅用附签。", tag_ev))
            elif ok is None:
                unknowns.append(("placement_unclear", "无法确认标签是否直接位于外包装上。"))
        else:
            ok = percept.visual.get("label_connected")
            if ok is False:
                fails.append(("placement_violation",
                              f"包装最长边 {edge} mm < 阈值 {threshold} mm，可用附签，但必须能看出与包装的连接关系。", tag_ev))
            elif ok is None:
                unknowns.append(("connection_unclear", "无法确认附签与包装的连接关系。"))

    # ---- 3. 证明文件 ----
    if not certs:
        if not has_certificate:
            fails.append(("certificate_missing", "未提交关联证明文件。",
                          _fallback_evidence(task, "材料列表中无关联证明文件。")))
        else:
            unknowns.append(("certificate_unreadable", "证明文件已提交，但字段不可读。"))
    else:
        cert_mid, cert = next(iter(certs.items()))
        cert_ev = [_ev(cert[k], f"{k}={cert[k].value}") for k in B001_CERT_FIELDS if k in cert]
        missing = [k for k in B001_CERT_FIELDS if k not in cert]
        if missing:
            if all((cert_mid, k) in percept.absent for k in missing):
                fails.append(("certificate_field_missing",
                              f"证明文件区域完整可见，但缺少字段：{'、'.join(missing)}。", cert_ev))
            else:
                unknowns.append(("certificate_fields_missing", f"证明文件缺字段：{'、'.join(missing)}。"))

        if tag and "材料编号" in cert:
            if not materials_equal(cert["材料编号"].value, tag["材料编号"].value):
                fails.append(("certificate_number_mismatch",
                              f"证明文件编号 {cert['材料编号'].value} 与包装编号 {tag['材料编号'].value} 不一致。", cert_ev))

        if declared and "覆盖型号" in cert:
            covered = [m for m in MODEL_SPLIT.split(nfkc(cert["覆盖型号"].value)) if m]
            if model_key(declared) not in {model_key(m) for m in covered}:
                fails.append(("certificate_model_not_covered",
                              f"覆盖型号 {cert['覆盖型号'].value} 未包含申报型号 {declared}。", cert_ev))

        if "有效起始日" in cert and "有效截止日" in cert:
            start_raw, end_raw = cert["有效起始日"].value, cert["有效截止日"].value
            start_d = parse_date(start_raw)
            end_d = parse_date(end_raw)
            if start_d is None or end_d is None:
                # 有值但非法（格式或日历）→ reject；字段缺失/读不清才走 unknown（见上）
                fails.append(("certificate_date_invalid",
                              f"日期值非法：起始={start_raw!r} 截止={end_raw!r}（须为真实公历 YYYY-MM-DD）。",
                              cert_ev))
            elif start_d > end_d:
                fails.append(("certificate_date_invalid", "有效起始日晚于有效截止日。", cert_ev))
            else:
                inside = interval_contains(cert["有效起始日"].value, cert["有效截止日"].value, review_date)
                if inside is False:
                    fails.append(("certificate_date_invalid",
                                  f"审核基准日 {review_date} 不在有效期 {cert['有效起始日'].value}~{cert['有效截止日'].value} 内。",
                                  cert_ev))

    # ---- 4. 汇总（冲突已在前，故这里直接按 fail -> unknown -> pass）----
    if fails:
        code, reason, ev = fails[0]
        if not ev:
            ev = _fallback_evidence(task, "已核对全部材料，未找到满足本条要求的证据。")
        return Outcome("reject", "applicable", code, reason, ev)
    if unknowns:
        code, reason = unknowns[0]
        ev = tag_ev or _fallback_evidence(task, "材料存在，但关键字段不可读，无法形成确定结论。")
        return Outcome("ambiguous", "applicable", code, reason, ev)
    ev = tag_ev or _fallback_evidence(task, "全部适用要求均满足。")
    return Outcome("pass", "applicable", "all_requirements_met",
                   "适用性明确，标签、编号、载体与证明文件全部满足。", ev)
