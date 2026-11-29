"""通用检查原语：规则只声明 checks[]，不写代码。

每种 type 返回 (kind, code, reason, evidence)：
  kind = "pass" | "fail" | "unknown" | "conflict"

汇总顺序固定为 冲突 → 已证伪 → 未知 → 通过，对应总则的优先级。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from audit.engine.decision import Outcome
from audit.engine.normalize import (
    interval_contains,
    material_number_ok,
    materials_equal,
    model_key,
    nfkc,
    parse_date,
)
from audit.perceive.base import ExtractedField, Perception

PASS = "pass"


@dataclass
class Ctx:
    task: dict
    policy: dict
    percept: Perception

    @property
    def meta(self) -> dict:
        return self.task["metadata"]

    @property
    def review(self) -> str:
        return self.task["review_date"]


def _material_order(ctx: Ctx) -> dict[tuple[str, int], int]:
    return {
        (m["material_id"], m.get("page_index", 1)): idx
        for idx, m in enumerate(ctx.task.get("materials") or [])
    }


def _fields(ctx: Ctx, key: str) -> list[ExtractedField]:
    """返回该字段所有可读且非空的抽取结果，按任务材料顺序确定性排序（与模型返回顺序无关）。"""
    order = _material_order(ctx)
    return sorted(
        ctx.percept.values(key),
        key=lambda f: (order.get((f.material_id, f.page_index), len(order)),
                       f.material_id, f.page_index, nfkc(f.value or "")),
    )


def _ev_field(f: ExtractedField | None, fact: str) -> list[dict]:
    if not f or not f.material_id:
        return []
    item = {"material_id": f.material_id, "page_index": f.page_index, "fact": fact}
    if f.bbox:
        item["bbox"] = list(f.bbox)
    return [item]


def _dedup_ev(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        sig = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if sig not in seen:
            seen.add(sig)
            out.append(item)
    return out


def _ev_many(fields: list[ExtractedField], label: str | None = None,
             suffix: str = "") -> list[dict]:
    items: list[dict] = []
    for f in fields:
        name = label or f.key
        items.extend(_ev_field(f, f"{name}={f.value}{suffix}"))
    return _dedup_ev(items)


def _ev_absent(ctx: Ctx, key: str, fact_tpl: str = "区域完整可见，但缺少“{key}”") -> list[dict]:
    """若 absent 记录了具体材料，则指向该材料，而非回退到 materials[0]。"""
    pages = {m["material_id"]: m.get("page_index", 1) for m in ctx.task.get("materials") or []}
    order = {m["material_id"]: idx for idx, m in enumerate(ctx.task.get("materials") or [])}
    mids = sorted({mid for mid, k in ctx.percept.absent if k == key and mid in pages},
                  key=lambda mid: (order.get(mid, len(order)), mid))
    return [{"material_id": mid, "page_index": pages[mid], "fact": fact_tpl.format(key=key)}
            for mid in mids]


def _ev(key: str, fact: str, percept: Perception) -> list[dict]:
    f = percept.get(key)
    return _ev_field(f, fact)


def _fallback(task: dict, fact: str) -> list[dict]:
    ms = task.get("materials") or []
    if not ms:
        return []
    return [{"material_id": ms[0]["material_id"], "page_index": ms[0]["page_index"], "fact": fact}]


def _value(ctx: Ctx, key: str):
    hits = _fields(ctx, key)
    return hits[0].value if hits else None


# ---------------------------------------------------------------- 字段类

def t_field_present(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    if hits:
        return PASS, "", "", _ev_many(hits, label=key)
    if any(k == key for _, k in ctx.percept.absent):
        return "fail", chk.get("code", "field_missing"), f"区域完整可见，但缺少“{key}”字段。", _ev_absent(ctx, key)
    return "unknown", "field_unreadable", f"“{key}”不可读或未检出。", []


def t_field_regex(ctx: Ctx, chk: dict):
    key, pattern = chk["field"], chk["pattern"]
    hits = _fields(ctx, key)
    if not hits:
        if chk.get("missing_is_fail") and any(k == key for _, k in ctx.percept.absent):
            return "fail", chk["code"], f"区域完整可见，但缺少“{key}”。", _ev_absent(ctx, key)
        return "unknown", "field_unreadable", f"“{key}”不可读或未检出。", []
    bad: list[tuple[ExtractedField, str]] = []
    good: list[ExtractedField] = []
    for f in hits:
        ok = re.match(pattern, nfkc(f.value))
        if not ok:
            bad.append((f, "不符合规定结构"))
        elif chk.get("date_part") and parse_date(
            f"{ok.group(1)[:4]}-{ok.group(1)[4:6]}-{ok.group(1)[6:8]}"
        ) is None:
            bad.append((f, "含非法日期"))
        else:
            good.append(f)
    if bad:
        ev: list[dict] = []
        for f, why in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（{why}）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        first_f, first_why = bad[0]
        reason = f"“{key}”={first_f.value!r} {first_why}。"
        return "fail", chk["code"], reason, _dedup_ev(ev)
    return PASS, "", "", _ev_many(good, label=key)


def t_model_match(ctx: Ctx, chk: dict):
    key = chk.get("field", "型号")
    alt_key = chk.get("fallback_field", "兼容型号")
    declared = ctx.meta.get("declared_model")
    hits = _fields(ctx, key)
    alts = _fields(ctx, alt_key)
    if not hits:
        absent = any(k == key for _, k in ctx.percept.absent)
        if absent:
            if declared:
                matched_alts = [f for f in alts if model_key(f.value) == model_key(declared)]
                if matched_alts:
                    return ("fail", chk.get("code", "only_compatible"),
                            f"申报型号 {declared} 只出现在“{alt_key}”中，主型号未标注。",
                            _dedup_ev(_ev_many(matched_alts, label=alt_key) + _ev_absent(ctx, key)))
            return "fail", "model_missing", f"标签完整可见，但缺少“{key}”字段。", _ev_absent(ctx, key)
        return "unknown", "model_unreadable", "主型号不可读或未标注。", []
    if declared:
        bad = [f for f in hits if model_key(f.value) != model_key(declared)]
        good = [f for f in hits if model_key(f.value) == model_key(declared)]
        if bad:
            ev = _ev_many(bad, label=key, suffix=f"（与申报型号 {declared} 不一致）")
            ev.extend(_ev_many(good, label=key, suffix="（对照）"))
            return ("fail", chk.get("code", "model_mismatch"),
                    f"主型号 {bad[0].value} 与申报型号 {declared} 不一致。", _dedup_ev(ev))
    return PASS, "", "", _ev_many(hits, label=key)


def t_same_material(ctx: Ctx, chk: dict):
    keys = chk["fields"]
    same_label = ctx.percept.visual.get(chk["same_label_key"]) if chk.get("same_label_key") else None
    if same_label is False:
        return ("fail", "fields_split",
                f"{'、'.join(keys)} 不在同一张标签内（同框但分属两张标签）。", [])
    groups: dict[str, list[str]] = {}
    for k in keys:
        f = ctx.percept.get(k)
        if f and f.readable and f.value:
            groups.setdefault(f.material_id, []).append(k)
    if len(groups) >= 2:
        return ("fail", "fields_split",
                f"{'、'.join(keys)} 分别出现在不同材料上，未落在同一张标签。", [])
    missing = [k for k in keys if k not in (list(groups.values())[0] if groups else [])]
    if missing:
        if any(k in missing for _, k in ctx.percept.absent):
            return "fail", "field_missing", f"标签完整可见，但缺少：{'、'.join(missing)}。", []
        return "unknown", "field_unreadable", f"无法同时读出：{'、'.join(missing)}。", []
    if same_label is None and chk.get("same_label_key"):
        return "unknown", "label_relation_unclear", "无法确认两个字段是否位于同一张标签内。", []

    # 程序二次校验 ①：逐标签枚举。两个字段必须落在同一个 entry 内；
    # 并且枚举数与 label_count 必须自洽，否则视为“证据不足”。
    label_ok = False
    count = ctx.percept.visual.get("label_count")
    count_known = isinstance(count, int) and count >= 0
    labels = ctx.percept.visual.get("labels")
    if isinstance(labels, list) and labels:
        def _has(entry, key):
            return isinstance(entry, dict) and key in (entry.get("keys") or [])

        both = [e for e in labels if _has(e, "型号") and _has(e, "材料编号")]
        if both:
            if count_known and count != len(labels):
                return ("unknown", "label_signal_conflict",
                        f"标签枚举 {len(labels)} 张、计数为 {count} 张，模型信号自相矛盾。", [])
            label_ok = True
        else:
            has_model = any(_has(e, "型号") for e in labels)
            has_number = any(_has(e, "材料编号") for e in labels)
            if has_model and has_number:
                return "fail", "fields_split", "型号与材料编号分属不同标签，不满足“同一张标签”。", []
            return "unknown", "label_relation_unclear", "标签条目无法与字段对应，不能认定同一标签。", []

    # 程序二次校验 ②：没有枚举时，数量必须与“已读出字段”自洽
    if not label_ok and count_known:
        if count == 0:
            return ("unknown", "label_signal_conflict",
                    "计数为 0，但已读出型号/材料编号，信号自相矛盾。", [])
        if count > 1:
            return "unknown", "multiple_labels", f"图中存在 {count} 张标签，无法确认两字段在同一张。", []

    # 程序二次校验 ③：单框包含性（保留，作为辅助）
    label_box = ctx.percept.visual.get("label_bbox")
    if isinstance(label_box, list) and len(label_box) == 4:
        for k in keys:
            f = ctx.percept.get(k)
            if f is None or f.bbox is None:
                continue
            x1, y1, x2, y2 = f.bbox
            lx1, ly1, lx2, ly2 = label_box
            margin = 0.02
            if not (lx1 - margin <= x1 and x2 <= lx2 + margin
                    and ly1 - margin <= y1 and y2 <= ly2 + margin):
                return "unknown", "label_bbox_mismatch", "字段框不在模型给出的标签区域内，同一标签关系不可靠。", []
    if chk.get("boundary_key") and ctx.percept.visual.get(chk["boundary_key"]) is not True:
        return "unknown", "boundary_unclear", "标签边界不可辨认，无法确认是否同一张可辨认边界的标签。", []
    first = next(iter(groups.values()))
    ev = []
    for k in first:
        ev += _ev(k, f"{k}={_value(ctx, k)}", ctx.percept)
    return PASS, "", "", ev


def t_label_relation_evidence(ctx: Ctx, chk: dict):
    """Check R021 label relation against visible regions and field positions."""
    keys = chk["fields"]
    found = {key: [f for f in ctx.percept.by_key(key) if f.readable and f.value]
             for key in keys}
    missing = [key for key in keys if not found[key]]
    if missing:
        if any(key in missing for _, key in ctx.percept.absent):
            return "fail", "field_missing", f"标签完整可见，但缺少：{'、'.join(missing)}。", []
        return "unknown", "field_unreadable", f"无法同时读出：{'、'.join(missing)}。", []

    relation = ctx.percept.visual.get("label_relation")
    description = ctx.percept.visual.get("label_boundary_evidence")
    if relation not in ("confirmed_same", "confirmed_separate", "uncertain"):
        return "unknown", "label_relation_unclear", "未取得可核对的标签关系。", []
    if relation == "uncertain":
        field = found[keys[0]][0]
        return ("unknown", "boundary_unclear", "标签边界或字段归属无法确认。",
                [{"material_id": field.material_id, "page_index": field.page_index,
                  "fact": "两个字段可读，但无法确认它们属于同一张边界可辨认的标签。"}])
    if not isinstance(description, str) or not description.strip():
        return "unknown", "boundary_unverified", "模型未给出可见边界的依据。", []

    labels = ctx.percept.visual.get("labels")
    if not isinstance(labels, list) or not labels:
        return "unknown", "label_relation_unclear", "没有可核对的标签区域。", []
    count = ctx.percept.visual.get("label_count")
    if type(count) is int and count >= 0 and count != len(labels):
        return "unknown", "label_signal_conflict", "标签数量与区域列表不一致。", []

    def valid_box(box):
        return (isinstance(box, list) and len(box) == 4
                and all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
                and box[0] < box[2] and box[1] < box[3])

    regions = [r for r in labels if isinstance(r, dict) and valid_box(r.get("bbox"))
               and isinstance(r.get("keys"), list) and r.get("material_id")]
    if len(regions) != len(labels):
        return "unknown", "label_relation_unclear", "标签区域或边界框无法核对。", []
    same = [r for r in regions if all(key in r["keys"] for key in keys)]
    split = [r for r in regions if keys[0] in r["keys"] and keys[1] not in r["keys"]]
    split_with = [r for r in regions if keys[1] in r["keys"] and keys[0] not in r["keys"]]

    def contains(region, field):
        box = region["bbox"]
        return (field.material_id == region["material_id"] and field.bbox is not None
                and box[0] - 0.02 <= field.bbox[0] and field.bbox[2] <= box[2] + 0.02
                and box[1] - 0.02 <= field.bbox[1] and field.bbox[3] <= box[3] + 0.02)

    if relation == "confirmed_separate":
        if same or not split or not split_with:
            return "unknown", "label_signal_conflict", "边界结论与标签区域列表不一致。", []
        if not (any(contains(r, f) for r in split for f in found[keys[0]])
                and any(contains(r, f) for r in split_with for f in found[keys[1]])):
            return "unknown", "label_bbox_mismatch", "独立标签区域与两个字段的位置不对应。", []
        return "fail", "fields_split", "型号与材料编号分属两张边界可辨认的标签。", []

    for region in same:
        mid = region["material_id"]
        matched = {}
        for key in keys:
            matched[key] = next((f for f in found[key] if contains(region, f)), None)
        if all(matched.values()):
            evidence = []
            for key in keys:
                field = matched[key]
                evidence.append({"material_id": mid, "page_index": field.page_index,
                                 "fact": f"{key}={field.value}", "bbox": list(field.bbox)})
            return PASS, "", "", evidence
    return "unknown", "label_bbox_mismatch", "可见边界证据未能与两个字段的位置对应。", []


def t_weight_diff(ctx: Ctx, chk: dict):
    def grams(text: str | None) -> float | None:
        if not text:
            return None
        m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(kg|g|克|千克)\s*$", nfkc(text).lower())
        if not m:
            return None
        v = float(m.group(1))
        return v * 1000 if m.group(2) in ("kg", "千克") else v

    a_key, b_key = chk["fields"][0], chk["fields"][1]
    a_hits = [(f, grams(f.value)) for f in _fields(ctx, a_key)]
    b_hits = [(f, grams(f.value)) for f in _fields(ctx, b_key)]
    a_valid = [(f, v) for f, v in a_hits if v is not None and v > 0]
    b_valid = [(f, v) for f, v in b_hits if v is not None and v > 0]
    if not a_valid or not b_valid:
        ev = _dedup_ev(_ev_many([f for f, _ in a_hits], label=a_key)
                       + _ev_many([f for f, _ in b_hits], label=b_key))
        return "unknown", "weight_unreadable", "正/背面标称重量不可读或非正数。", ev
    tol = chk.get("tolerance", 0.01)
    for fa, a in a_valid:
        for fb, b in b_valid:
            bigger = max(a, b)
            if abs(a - b) > bigger * tol + 1e-9:
                ev = _dedup_ev(_ev_field(fa, f"{a_key}={fa.value}")
                               + _ev_field(fb, f"{b_key}={fb.value}"))
                return ("fail", "weight_mismatch",
                        f"正面 {a:g} g 与背面 {b:g} g 相差超过较大值的 1%。", ev)
    ev = _dedup_ev(_ev_many([f for f, _ in a_valid], label=a_key)
                   + _ev_many([f for f, _ in b_valid], label=b_key))
    return PASS, "", "", ev


def t_language(ctx: Ctx, chk: dict):
    mode = ctx.meta.get("language_mode")
    zh_key = chk.get("zh_field", "中文语句")
    en_key = chk.get("en_field", "英文语句")
    zh_hits, en_hits = _fields(ctx, zh_key), _fields(ctx, en_key)
    absent = {k for _, k in ctx.percept.absent}
    if mode is None:
        return "unknown", "language_unknown", "任务未给出语言模式。", []
    need_zh = mode in ("中文", "双语")
    need_en = mode in ("英文", "双语")

    # 已证实的不满足优先于影响结论的未知（总则 §2）
    if need_zh and zh_hits:
        bad_zh = [f for f in zh_hits if "保持干燥" not in nfkc(f.value)]
        good_zh = [f for f in zh_hits if "保持干燥" in nfkc(f.value)]
        if bad_zh:
            ev = _dedup_ev(_ev_many(bad_zh, label=zh_key, suffix="（缺少“保持干燥”）")
                           + _ev_many(good_zh, label=zh_key, suffix="（对照）"))
            return "fail", "language_missing", f"中文模式缺少“保持干燥”，实际读取到 {bad_zh[0].value!r}。", ev
    if need_en and en_hits:
        bad_en = [f for f in en_hits if nfkc(f.value) != "Keep dry"]
        good_en = [f for f in en_hits if nfkc(f.value) == "Keep dry"]
        if bad_en:
            ev = _dedup_ev(_ev_many(bad_en, label=en_key, suffix="（须精确为 Keep dry）")
                           + _ev_many(good_en, label=en_key, suffix="（对照）"))
            return "fail", "language_case", f"英文关键句须精确为 “Keep dry”，实际读取到 {bad_en[0].value!r}。", ev

    for key, need, hits in ((zh_key, need_zh, zh_hits), (en_key, need_en, en_hits)):
        if not need or hits:
            continue
        if key in absent:
            return "fail", "language_missing", f"文字区域清晰可见，但缺少“{key}”对应的关键句。", _ev_absent(ctx, key)
        return "unknown", "language_unreadable", f"“{key}”不可读。", []
    ev = _dedup_ev((_ev_many(zh_hits, label=zh_key) if need_zh else [])
                   + (_ev_many(en_hits, label=en_key) if need_en else []))
    return PASS, "", "", ev


def t_withdrawal(ctx: Ctx, chk: dict):
    w = ctx.meta.get("withdrawal_date")
    if not w:
        return PASS, "", "", []
    review = parse_date(ctx.review)
    wd = parse_date(w)
    issued, issued_f = None, None
    for key in chk.get("issue_fields", ["签发日", "有效起始日"]):
        for f in _fields(ctx, key):
            d = parse_date(f.value)
            if d:
                issued, issued_f = d, f
                break
        if issued:
            break
    ev = _ev_field(issued_f, f"{issued_f.key}={issued_f.value}") if issued_f else []
    if wd is None:
        return "unknown", "withdrawal_unreadable", "撤回日期不可读。", ev
    if issued and wd < issued:
        return "unknown", "withdrawal_before_issue", f"撤回日 {w} 早于签发日，无法按本条判断。", ev
    if review and review >= wd:
        return "fail", "withdrawn", f"审核基准日 {ctx.review} 不早于撤回日 {w}。", ev
    return PASS, "", "", ev


# ---------------------------------------------------------------- 结构类

def t_faces(ctx: Ctx, chk: dict):
    need = ctx.meta.get("required_faces")
    if not isinstance(need, list) or not need:
        return "unknown", "faces_unknown", "任务未申报需要覆盖的检查面。", []
    have = {c.get("face_id") for c in (ctx.meta.get("material_context") or {}).values() if isinstance(c, dict)}
    missing = [f for f in need if f not in have]
    if missing:
        return "fail", "face_missing", f"缺少检查面实拍图：{'、'.join(missing)}。", []
    return PASS, "", "", []


def t_pages(ctx: Ctx, chk: dict):
    n = ctx.meta.get("expected_page_count")
    if not isinstance(n, int) or n <= 0:
        return "unknown", "pages_unknown", "任务未给出证明文件总页数。", []
    pages = {m["page_index"] for m in ctx.task["materials"] if "cert" in (m.get("role") or "")}
    missing = [i for i in range(1, n + 1) if i not in pages]
    extra = [i for i in pages if i < 1 or i > n]
    if missing or extra:
        return ("fail", "page_incomplete",
                f"证明文件应为 1~{n} 页，缺页 {missing}，超范围 {extra}。", [])
    return PASS, "", "", []


def t_sources(ctx: Ctx, chk: dict):
    ctxs = [c for c in (ctx.meta.get("material_context") or {}).values() if isinstance(c, dict)]
    if not ctxs:
        return "unknown", "source_unknown", "任务未提供材料来源类型。", []
    kinds = {c.get("source_type") for c in ctxs}
    if kinds <= {"design", "render"}:
        return "fail", "not_photo", "可变信息只接受实拍图，当前材料均为设计稿/渲染图。", []
    if "unknown" in kinds:
        return "unknown", "source_unknown", "存在来源类型未知的材料。", []
    return PASS, "", "", []


def t_front_face(ctx: Ctx, chk: dict):
    ctxs = [c for c in (ctx.meta.get("material_context") or {}).values() if isinstance(c, dict)]
    faces = {c.get("face_id") for c in ctxs}
    if not faces or faces == {None}:
        return "unknown", "front_unknown", "未提供包装面信息，正面视图是否提交无法判断。", []
    if "front" in faces:
        return PASS, "", "", []
    return "fail", "front_missing", "主型号未出现在包装正面，仅在背面或侧面。", []


def t_size_rule(ctx: Ctx, chk: dict):
    edge = ctx.meta.get("package_longest_edge_mm")
    if edge is None:
        return "unknown", "size_unknown", "包装尺寸缺失，不从照片估计。", []
    threshold = chk.get("threshold", 80)
    if edge >= threshold:
        ok = ctx.percept.visual.get("tag_on_outer_package")
        if ok is False:
            return "fail", "not_on_package", f"最长边 {edge} mm ≥ {threshold} mm，须位于外包装本体。", []
        if ok is None:
            return "unknown", "placement_unclear", "无法确认是否位于外包装本体。", []
        return PASS, "", "", []
    ok = ctx.percept.visual.get("label_connected")
    if ok is False:
        return "fail", "not_connected", f"最长边 {edge} mm < {threshold} mm，附签须可见连接关系。", []
    if ok is None:
        return "unknown", "connection_unclear", "无法确认附签连接关系。", []
    return PASS, "", "", []


def t_visual_flag(ctx: Ctx, chk: dict):
    key = chk["key"]
    v = ctx.percept.visual.get(key)
    if v is None:
        return "unknown", chk.get("unknown_code", "visual_unclear"), chk.get("unknown_reason", f"无法判断 {key}。"), []
    if chk.get("unknown_when_true") is not None:
        if v is True:
            return "unknown", chk.get("unknown_code", "visual_unclear"), chk.get("unknown_reason", f"{key} 无法确认。"), []
        return PASS, "", "", []
    bad = (v is True) if chk.get("fail_when_true") else (v is False)
    if bad:
        return "fail", chk.get("code", "visual_violation"), chk.get("reason", f"{key} 不满足要求。"), []
    return PASS, "", "", []


def t_occlusion(ctx: Ctx, chk: dict):
    """R005：不看模型对“像不像”的主观判断，直接比对关联键（材料编号）。

    规则原文只要求“同一字段无遮挡的补充视图”，关联键一致才算同一件商品。
    """
    target = ctx.meta.get("target_field") or "型号"
    link = chk.get("link_field", "材料编号")
    groups: dict[str, dict] = {m["material_id"]: {} for m in ctx.task["materials"]}
    for f in ctx.percept.fields:
        if f.readable and f.value:
            groups.setdefault(f.material_id, {})[f.key] = f
    if not groups:
        return "unknown", "target_unreadable", "待核验字段与关联键都不可读。", []
    readable = {mid: g for mid, g in groups.items() if target in g}
    if not readable:
        return "unknown", "target_unreadable", f"“{target}”不可读，且未见可对应的补充视图。", []
    if len(readable) == len(groups):
        return PASS, "", "", _ev(target, f"{target}={readable[next(iter(readable))][target].value}", ctx.percept)

    for mid, g in groups.items():
        if mid in readable:
            continue
        main_link = g.get(link)
        if not main_link:
            return "unknown", "link_unreadable", f"主视图“{link}”不可读，无法确认补充视图对应关系。", []
        for smid, sg in readable.items():
            sup_link = sg.get(link)
            if not sup_link:
                return "unknown", "link_unreadable", f"补充视图“{link}”不可读，无法确认对应关系。", []
            ev = [{"material_id": main_link.material_id, "page_index": main_link.page_index,
                   "fact": f"{link}={main_link.value}"},
                  {"material_id": sup_link.material_id, "page_index": sup_link.page_index,
                   "fact": f"补充视图 {link}={sup_link.value}"}]
            if nfkc(main_link.value) != nfkc(sup_link.value):
                return "fail", "supplement_mismatch", "补充视图与主视图的关联键不一致，不是同一字段的补证。", ev
    return PASS, "", "", []


def t_declared_pairs(ctx: Ctx, chk: dict):
    complete = ctx.percept.visual.get("component_table_complete")
    key = chk.get("field", "组件表")
    hits = _fields(ctx, key)
    declared = ctx.meta.get("declared_components") or []
    if not hits:
        return "unknown", "table_unreadable", "证明文件组件表不可读。", []
    want = {str(x["component_id"]): str(x["model"]) for x in declared}
    parsed: list[tuple[ExtractedField, dict[str, str]]] = []
    for f in hits:
        try:
            got = json.loads(f.value)
            if isinstance(got, dict):
                got = got.get("rows") or got.get("components") or []
            pairs = {str(x["component_id"]): str(x["model"]) for x in got}
            parsed.append((f, pairs))
        except Exception:  # noqa: BLE001
            continue
    if not parsed:
        return "unknown", "table_unreadable", "组件表无法结构化解析。", _ev_many(hits, label=key)

    swapped_bad = []
    swapped_good = []
    for f, pairs in parsed:
        swapped = sorted(k for k in set(pairs) & set(want) if model_key(pairs[k]) != model_key(want[k]))
        if swapped:
            swapped_bad.append((f, swapped))
        else:
            swapped_good.append(f)
    if swapped_bad:
        ev: list[dict] = []
        for f, swapped in swapped_bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（错配：{swapped}）"))
        ev.extend(_ev_many(swapped_good, label=key, suffix="（对照）"))
        return ("fail", "component_mismatch",
                f"组件—型号错配：{swapped_bad[0][1]}（集合相同但对应关系不成立）。", _dedup_ev(ev))
    if complete is False:
        return "unknown", "table_incomplete", "组件表存在不可读单元，无法逐项核对。", _ev_many([f for f, _ in parsed], label=key)
    mismatch_bad = []
    mismatch_good = []
    for f, pairs in parsed:
        if pairs != want:
            mismatch_bad.append((f, sorted(set(want) - set(pairs)), sorted(set(pairs) - set(want))))
        else:
            mismatch_good.append(f)
    if mismatch_bad:
        ev = []
        for f, missing, extra in mismatch_bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（缺 {missing}，多 {extra}）"))
        ev.extend(_ev_many(mismatch_good, label=key, suffix="（对照）"))
        _, missing, extra = mismatch_bad[0]
        return ("fail", "component_mismatch",
                f"组件—型号配对不一致：缺 {missing}，多 {extra}。", _dedup_ev(ev))
    return PASS, "", "", _ev_many([f for f, _ in parsed], label=key)


def t_color_conflict(ctx: Ctx, chk: dict):
    color = ctx.meta.get("declared_color_name")
    has_circle = ctx.percept.visual.get("hollow_circle_visible")
    if has_circle is None:
        return "unknown", "circle_unclear", "空心圆是否出现无法判断。", []
    blue = color in ("蓝色", "蓝盒", "蓝色练习盒")
    if blue and has_circle:
        return "conflict", "same_level_conflict", "蓝色练习盒本不应出现空心圆，但同级要求要求出现，无法消解。", []
    if blue and not has_circle:
        return PASS, "", "", []
    if not blue and not has_circle:
        return "fail", "circle_missing", "非蓝色练习盒正面应展示空心圆。", []
    return PASS, "", "", []


def t_undefined_small(ctx: Ctx, chk: dict):
    on_package = ctx.percept.visual.get("model_on_package")
    on_tag = ctx.percept.visual.get("model_on_attached_tag")
    if on_package is True:
        return PASS, "", "", []
    if on_tag is True and on_package is not True:
        return "unknown", "underspecified", "型号仅在附签上，但“较小”的范围未定义，无法判断是否适用例外。", []
    if on_package is False and on_tag is False:
        return "fail", "model_missing", "外包装与附签上都没有型号。", []
    return "unknown", "placement_unclear", "型号所在载体无法确认。", []


# ---------------------------------------------------------------- 文本类

def t_text_contains(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    if not hits:
        if any(k == key for _, k in ctx.percept.absent):
            return "fail", chk.get("code", "text_missing"), f"区域完整可见，但缺少“{key}”。", _ev_absent(ctx, key)
        return "unknown", "text_unreadable", f"“{key}”不可读。", []
    forbid_list = chk.get("forbid", [])
    bad_forbid = []
    other_hits = []
    for f in hits:
        text = nfkc(f.value)
        found_bad = [fb for fb in forbid_list if nfkc(fb) in text]
        if found_bad:
            bad_forbid.append((f, found_bad))
        else:
            other_hits.append(f)
    if bad_forbid:
        ev: list[dict] = []
        for f, found_bad in bad_forbid:
            ev.extend(_ev_field(f, f"{key}={f.value}（含禁止表述：{found_bad}）"))
        ev.extend(_ev_many(other_hits, label=key, suffix="（对照）"))
        return ("fail", chk.get("code", "text_forbidden"),
                f"出现了不应同时存在的表述：{bad_forbid[0][1]}。", _dedup_ev(ev))
    combined = "\n".join(nfkc(f.value) for f in hits)
    missing = [m for m in chk.get("must", []) if nfkc(m) not in combined]
    if missing:
        return "fail", chk.get("code", "text_missing"), f"缺少必需表述：{missing}。", _ev_many(hits, label=key)
    return PASS, "", "", _ev_many(hits, label=key)


def t_text_order(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    if not hits:
        return "unknown", "text_unreadable", f"“{key}”不可读。", []
    bad: list[tuple[ExtractedField, str, str]] = []
    good: list[ExtractedField] = []
    for f in hits:
        text = nfkc(f.value)
        pos = -1
        err = None
        for item in chk["sequence"]:
            idx = text.find(nfkc(item))
            if idx < 0:
                err = (chk.get("code", "step_missing"), f"缺少步骤：{item}。")
                break
            if idx < pos:
                err = (chk.get("code", "step_order"), f"步骤次序与规定不符（{item} 出现在前一步之前）。")
                break
            pos = idx
        if err:
            bad.append((f, err[0], err[1]))
        else:
            good.append(f)
    if bad:
        ev: list[dict] = []
        for f, _, msg in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（{msg}）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        return "fail", bad[0][1], bad[0][2], _dedup_ev(ev)
    return PASS, "", "", _ev_many(good, label=key)


# ---------------------------------------------------------------- 日期类

def t_date_pair(ctx: Ctx, chk: dict):
    start_key, end_key = chk.get("start", "启用日"), chk.get("end", "截止日")
    s_hits, e_hits = _fields(ctx, start_key), _fields(ctx, end_key)
    if not s_hits or not e_hits:
        present = [(start_key, s_hits), (end_key, e_hits)]
        have = [(k, hs) for k, hs in present if hs]
        if have and chk.get("both_required", True):
            k, hs = have[0]
            return "fail", "date_incomplete", f"只给出了一端日期（{k}），另一端缺失。", _ev_many(hs, label=k)
        return "unknown", "date_unreadable", "日期不可读。", []
    review_d = parse_date(ctx.review) if chk.get("within_review") else None
    all_ev = _dedup_ev(_ev_many(s_hits, label=start_key) + _ev_many(e_hits, label=end_key))
    for fs in s_hits:
        for fe in e_hits:
            pair_ev = _dedup_ev(_ev_field(fs, f"{start_key}={fs.value}") + _ev_field(fe, f"{end_key}={fe.value}"))
            s, e = parse_date(fs.value), parse_date(fe.value)
            if s is None or e is None:
                return "fail", chk.get("code", "date_invalid"), f"日期非法：{fs.value!r} / {fe.value!r}。", pair_ev
            if s > e:
                return "fail", chk.get("code", "date_disorder"), f"启用日 {fs.value} 晚于截止日 {fe.value}。", pair_ev
            if chk.get("within_review") and review_d is not None and not (s <= review_d <= e):
                return ("fail", chk.get("code", "date_out_of_range"),
                        f"审核基准日 {ctx.review} 不在 {fs.value}~{fe.value} 内。", pair_ev)
    return PASS, "", "", all_ev


def t_date_window(ctx: Ctx, chk: dict):
    key = chk.get("field", "生产日期")
    meta_prod = ctx.meta.get("production_date")
    hits = _fields(ctx, key)
    r = parse_date(ctx.review)
    days = chk.get("days", 30)
    if meta_prod:
        p = parse_date(meta_prod)
        if p is None or r is None:
            return "unknown", "date_unreadable", "生产日期或审核日期不可读。", []
        if r < p:
            return "fail", "before_production", f"审核基准日 {ctx.review} 早于生产日 {meta_prod}。", []
        if (r - p).days > days:
            return "fail", "window_expired", f"审核基准日距生产日 {(r - p).days} 天，超过 {days} 天。", []
        return PASS, "", "", []
    if not hits:
        return "unknown", "production_unknown", "生产日期未知。", []
    if r is None:
        return "unknown", "date_unreadable", "生产日期或审核日期不可读。", _ev_many(hits, label=key)
    parsed = [(f, parse_date(f.value)) for f in hits]
    valid = [(f, p) for f, p in parsed if p is not None]
    if not valid:
        return "unknown", "date_unreadable", "生产日期或审核日期不可读。", _ev_many(hits, label=key)
    bad: list[tuple[ExtractedField, str, str]] = []
    good: list[ExtractedField] = []
    for f, p in valid:
        if r < p:
            bad.append((f, "before_production", f"审核基准日 {ctx.review} 早于生产日 {f.value}。"))
        elif (r - p).days > days:
            bad.append((f, "window_expired", f"审核基准日距生产日 {(r - p).days} 天，超过 {days} 天。"))
        else:
            good.append(f)
    if bad:
        ev: list[dict] = []
        for f, _, msg in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（{msg}）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        return "fail", bad[0][1], bad[0][2], _dedup_ev(ev)
    return PASS, "", "", _ev_many(good, label=key)


# ---------------------------------------------------------------- 数值类

def _measure(text, scales):
    if text is None:
        return None
    s = nfkc(text).lower().replace(" ", "")
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)([a-z\u4e00-\u9fff%]*)$", s)
    if not m:
        return None
    value, unit = float(m.group(1)), m.group(2)
    if unit == "":
        return value
    scale = scales.get(unit)
    return None if scale is None else value * scale


def t_numeric(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    parsed = [(f, _measure(f.value, chk["units"])) for f in hits]
    valid = [(f, v) for f, v in parsed if v is not None]
    if not valid:
        return "unknown", "number_unreadable", f"“{key}”不可读或单位不在允许范围。", _ev_many(hits, label=key)
    target = chk["target"]
    if target.get("kind") == "metadata":
        want = ctx.meta.get(target["key"])
        if isinstance(want, bool) or want is None:
            return "unknown", "target_unknown", f"任务未给出 {target['key']}。", _ev_many([f for f, _ in valid], label=key)
        want = float(want) * target.get("scale", 1)
    else:
        want = float(target["value"])
    op = chk.get("op", "eq")
    tol = chk.get("tolerance", 0)
    bad: list[ExtractedField] = []
    good: list[ExtractedField] = []
    for f, got in valid:
        ok = {
            "eq": abs(got - want) <= tol,
            "le": got <= want,
            "ge": got >= want,
            "lt": got < want,
            "gt": got > want,
        }[op]
        (good if ok else bad).append(f)
    if bad:
        ev = _dedup_ev(_ev_many(bad, label=key, suffix=f"（不满足 {op} {want:g}）")
                       + _ev_many(good, label=key, suffix="（对照）"))
        return "fail", chk.get("code", "number_mismatch"), f"“{key}”={bad[0].value!r} 不满足 {op} {want:g}。", ev
    return PASS, "", "", _ev_many(good, label=key)


def t_percent_sum(ctx: Ctx, chk: dict):
    fields = chk["fields"]
    picked: list[ExtractedField] = []
    values: list[float] = []
    for key in fields:
        hits = _fields(ctx, key)
        parsed = [(f, _measure(f.value, {"%": 1, "％": 1})) for f in hits]
        valid = [(f, v) for f, v in parsed if v is not None]
        if not valid:
            return "unknown", "percent_unreadable", f"“{key}”不可读，不能当作 0。", _ev_many(picked)
        bad = [f for f, v in valid if not (0 <= v <= 100)]
        if bad:
            good = [f for f, v in valid if 0 <= v <= 100]
            ev = _dedup_ev(_ev_many(bad, label=key, suffix="（不在 0~100）")
                           + _ev_many(good, label=key, suffix="（对照）"))
            return "fail", "percent_out_of_range", f"“{key}”={bad[0].value!r} 不在 0~100。", ev
        picked.append(valid[0][0])
        values.append(valid[0][1])
    ev = _ev_many(picked)
    if abs(sum(values) - 100) > 1e-9:
        return "fail", "percent_sum", f"三项合计 {sum(values):g}%，不等于 100%。", ev
    return PASS, "", "", ev


# ---------------------------------------------------------------- 集合/表格类

def _items(text):
    return [x for x in re.split(r"[,，、;；/|\s]+", nfkc(text)) if x]


def t_set_equals(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    if not hits:
        return "unknown", "list_unreadable", f"“{key}”不可读。", []
    if chk.get("complete_key") and ctx.percept.visual.get(chk["complete_key"]) is False:
        return "unknown", "list_incomplete", "列表不完整可见，无法确认集合。", _ev_many(hits, label=key)
    want = [str(x) for x in (ctx.meta.get(chk["target"]) or [])]
    if not want:
        return "unknown", "target_unknown", "任务未给出比对清单。", _ev_many(hits, label=key)
    want_keys = {model_key(x) for x in want}
    bad: list[tuple[ExtractedField, list[str], list[str]]] = []
    good: list[ExtractedField] = []
    for f in hits:
        got_keys = {model_key(x) for x in _items(f.value)}
        if got_keys != want_keys:
            bad.append((f, sorted(want_keys - got_keys), sorted(got_keys - want_keys)))
        else:
            good.append(f)
    if bad:
        ev: list[dict] = []
        for f, missing, extra in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（缺 {missing}，多 {extra}）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        _, missing, extra = bad[0]
        return ("fail", chk.get("code", "set_mismatch"),
                f"集合不一致：缺 {missing}，多 {extra}。", _dedup_ev(ev))
    return PASS, "", "", _ev_many(good, label=key)


def t_unique_serials(ctx: Ctx, chk: dict):
    key = chk.get("field", "序列号")
    serials = _fields(ctx, key)
    declared = ctx.meta.get("declared_quantity")
    unreadable = [f for f in ctx.percept.by_key(key) if not f.readable]
    if unreadable:
        return "unknown", "serial_unreadable", "存在无法辨认的序列号。", _ev_many(serials, label=key)
    if declared is None:
        return "unknown", "quantity_unknown", "未申报件数。", _ev_many(serials, label=key)
    if len(serials) < int(declared):
        return "fail", "serial_missing", f"申报 {declared} 件，仅读到 {len(serials)} 个序列号。", _ev_many(serials, label=key)
    counts: dict[str, int] = {}
    for f in serials:
        v = nfkc(f.value)
        counts[v] = counts.get(v, 0) + 1
    dups = [f for f in serials if counts[nfkc(f.value)] > 1]
    if dups:
        others = [f for f in serials if counts[nfkc(f.value)] == 1]
        ev = _dedup_ev(_ev_many(dups, label=key, suffix="（重复）")
                       + _ev_many(others, label=key, suffix="（对照）"))
        return "fail", "serial_duplicate", "存在重复序列号。", ev
    return PASS, "", "", _ev_many(serials, label=key)


def t_three_way(ctx: Ctx, chk: dict):
    keys = chk["fields"]
    declared = ctx.meta.get(chk.get("declared_key", "declared_material_number"))
    by_key: dict[str, list[ExtractedField]] = {}
    all_fields: list[ExtractedField] = []
    for key in keys:
        hits = _fields(ctx, key)
        if not hits:
            return "unknown", "number_unreadable", f"“{key}”不可读。", _ev_many(all_fields)
        by_key[key] = hits
        all_fields.extend(hits)
    if declared is None:
        return "unknown", "declared_unknown", "任务未申报材料编号。", _ev_many(all_fields)
    want = nfkc(declared)
    bad = [f for f in all_fields if nfkc(f.value) != want]
    good = [f for f in all_fields if nfkc(f.value) == want]
    if bad:
        vals = {k: by_key[k][0].value for k in keys}
        ev = _dedup_ev(_ev_many(bad, suffix=f"（与申报 {declared} 不一致）")
                       + _ev_many(good, suffix="（对照）"))
        return "fail", chk.get("code", "number_mismatch"), f"三方编号不一致：{vals}，申报={declared}。", ev
    return PASS, "", "", _ev_many(all_fields)


def t_version_match(ctx: Ctx, chk: dict):
    want = ctx.meta.get("required_document_version")
    key = chk.get("field", "版本")
    hits = _fields(ctx, key)
    if want is None:
        return "unknown", "version_unknown", "任务未指定文件版本。", _ev_many(hits, label=key)
    if not hits:
        return "unknown", "version_unreadable", "文件版本不可读。", []
    bad = [f for f in hits if nfkc(f.value) != nfkc(str(want))]
    good = [f for f in hits if nfkc(f.value) == nfkc(str(want))]
    if bad:
        ev = _dedup_ev(_ev_many(bad, label=key, suffix=f"（要求 {want}）")
                       + _ev_many(good, label=key, suffix="（对照）"))
        return "fail", chk.get("code", "version_mismatch"), f"版本 {bad[0].value!r} 与指定版本 {want!r} 不一致。", ev
    return PASS, "", "", _ev_many(good, label=key)


def t_cut_crossing(ctx: Ctx, chk: dict):
    lines = ctx.meta.get("opening_cut_lines") or []
    if not lines:
        return "unknown", "cut_unknown", "任务未给出开封切线。", []
    fields = [f for k in chk["fields"] for f in _fields(ctx, k)]
    if not fields:
        return "unknown", "field_unreadable", "型号/材料编号不可读，无法判断切线。", []
    if any(f.bbox is None for f in fields):
        return "unknown", "bbox_missing", "缺少字段区域坐标，无法判断切线是否穿过。", _ev_many(fields)

    def cross(seg, box):
        (x1, y1), (x2, y2) = seg
        bx1, by1, bx2, by2 = box
        for i in range(101):
            t = i / 100
            x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
            if bx1 <= x <= bx2 and by1 <= y <= by2:
                return True
        return False

    crossed: list[ExtractedField] = []
    for line in lines:
        pts = line.get("points") or []
        if len(pts) != 2:
            continue
        for f in fields:
            if f.material_id == line.get("material_id") and cross(pts, f.bbox):
                crossed.append(f)
    if crossed:
        others = [f for f in fields if f not in crossed]
        ev = _dedup_ev(_ev_many(crossed, suffix="（被开封切线穿过）")
                       + _ev_many(others, suffix="（对照）"))
        return "fail", "cut_through_label", f"开封切线穿过了“{crossed[0].key}”字段。", ev
    return PASS, "", "", _ev_many(fields)


def t_cert_conflict(ctx: Ctx, chk: dict):
    order = {m["material_id"]: idx for idx, m in enumerate(ctx.task.get("materials") or [])}
    mids = sorted({f.material_id for f in ctx.percept.fields},
                  key=lambda mid: (order.get(mid, len(order)), mid))
    groups: dict[str, list[dict[str, ExtractedField]]] = {}
    for mid in mids:
        fields = {f.key: f for f in ctx.percept.fields
                  if f.material_id == mid and f.readable and f.value}
        if "材料编号" in fields:
            groups.setdefault(nfkc(fields["材料编号"].value), []).append(fields)
    for number, rows in groups.items():
        names = {nfkc(r["联系方名称"].value) if "联系方名称" in r else "" for r in rows}
        if len(rows) > 1 and len(names) > 1:
            ev: list[dict] = []
            for r in rows:
                ev.extend(_ev_field(r.get("材料编号"), f"材料编号={r['材料编号'].value}"))
                if "联系方名称" in r:
                    ev.extend(_ev_field(r["联系方名称"], f"联系方名称={r['联系方名称'].value}"))
            return ("conflict", "same_number_conflict",
                    f"同一材料编号 {number} 下出现不同联系方名称：{sorted(names)}。", _dedup_ev(ev))
    ev = []
    for rows in groups.values():
        for r in rows:
            ev.extend(_ev_field(r.get("材料编号"), f"材料编号={r['材料编号'].value}"))
            if "联系方名称" in r:
                ev.extend(_ev_field(r["联系方名称"], f"联系方名称={r['联系方名称'].value}"))
    return PASS, "", "", _dedup_ev(ev)


def t_scheme(ctx: Ctx, chk: dict):
    key = chk.get("field", "材料编号")
    hits = _fields(ctx, key)
    if not hits:
        return "unknown", "number_unreadable", "材料编号不可读。", []
    on_pkg = ctx.percept.visual.get("tag_on_outer_package")
    connected = ctx.percept.visual.get("label_connected")
    ev = _ev_many(hits, label=key)
    if on_pkg is True:
        return PASS, "", "", ev
    if on_pkg is False and connected is True:
        return PASS, "", "", ev
    return "unknown", "scheme_unclear", "既不能确认位于包装上，也不能确认附签连接关系。", ev


def t_model_coverage(ctx: Ctx, chk: dict):
    key = chk.get("field", "覆盖型号")
    hits = _fields(ctx, key)
    declared = ctx.meta.get("declared_model")
    if not hits:
        return "unknown", "coverage_unreadable", "覆盖型号不可读。", []
    if not declared:
        return "unknown", "declared_unknown", "未申报型号。", _ev_many(hits, label=key)
    bad: list[tuple[ExtractedField, str, str]] = []
    good: list[ExtractedField] = []
    for f in hits:
        text = nfkc(f.value)
        if "*" in text or "全部型号" in text or "系列" in text:
            bad.append((f, "wildcard_coverage", f"覆盖型号使用通配或系列名：{f.value!r}。"))
        elif model_key(declared) not in {model_key(x) for x in _items(f.value)}:
            bad.append((f, "coverage_missing", f"覆盖型号 {f.value!r} 未包含申报型号 {declared}。"))
        else:
            good.append(f)
    if bad:
        ev: list[dict] = []
        for f, _, msg in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（{msg}）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        return "fail", bad[0][1], bad[0][2], _dedup_ev(ev)
    return PASS, "", "", _ev_many(good, label=key)


def t_spec_match(ctx: Ctx, chk: dict):
    t_key, p_key = chk.get("table", "规格表"), chk.get("field", "包装规格")
    t_hits, p_hits = _fields(ctx, t_key), _fields(ctx, p_key)
    declared = ctx.meta.get("declared_model")
    if not t_hits or not p_hits or not declared:
        return "unknown", "spec_unreadable", "规格表或包装规格不可读。", _dedup_ev(_ev_many(t_hits, label=t_key) + _ev_many(p_hits, label=p_key))
    matched_rows: list[tuple[ExtractedField, dict]] = []
    for ft in t_hits:
        try:
            rows = json.loads(ft.value)
            row = next(r for r in rows if model_key(str(r.get("model", ""))) == model_key(declared))
            matched_rows.append((ft, row))
        except Exception:  # noqa: BLE001
            continue
    if not matched_rows:
        return "unknown", "spec_table_unreadable", "规格表无法定位申报型号。", _ev_many(t_hits, label=t_key)
    for ft, row in matched_rows:
        want_spec = str(row.get("spec", ""))
        for fp in p_hits:
            if nfkc(want_spec) != nfkc(fp.value):
                ev = _dedup_ev(_ev_field(fp, f"{p_key}={fp.value}")
                               + _ev_field(ft, f"{t_key}({declared})={want_spec}"))
                return "fail", "spec_mismatch", f"申报型号对应规格 {row.get('spec')!r} 与包装规格 {fp.value!r} 不一致。", ev
    return PASS, "", "", _dedup_ev(_ev_many([ft for ft, _ in matched_rows], label=t_key)
                                   + _ev_many(p_hits, label=p_key))


def t_anchor_match(ctx: Ctx, chk: dict):
    pairs = chk["pairs"]
    all_ev: list[dict] = []
    for a, b in pairs:
        a_hits, b_hits = _fields(ctx, a), _fields(ctx, b)
        if not a_hits or not b_hits:
            return "unknown", "anchor_unreadable", f"“{a}/{b}”不可读，锚点无法核对。", _dedup_ev(all_ev)
        for fa in a_hits:
            for fb in b_hits:
                if nfkc(fa.value) != nfkc(fb.value):
                    ev = _dedup_ev(_ev_field(fa, f"{a}={fa.value}")
                                   + _ev_field(fb, f"{b}={fb.value}"))
                    return "fail", "anchor_mismatch", f"包装 {a}={fa.value!r} 与证明附图 {b}={fb.value!r} 不一致。", ev
        all_ev.extend(_ev_many(a_hits, label=a))
        all_ev.extend(_ev_many(b_hits, label=b))
    return PASS, "", "", _dedup_ev(all_ev)


def t_batch_range(ctx: Ctx, chk: dict):
    b_key = chk.get("field", "批次号")
    lo_key, hi_key = chk.get("low", "区间下限"), chk.get("high", "区间上限")
    b_hits = [(f, _measure(f.value, {"": 1})) for f in _fields(ctx, b_key)]
    lo_hits = [(f, _measure(f.value, {"": 1})) for f in _fields(ctx, lo_key)]
    hi_hits = [(f, _measure(f.value, {"": 1})) for f in _fields(ctx, hi_key)]
    b_valid = [(f, v) for f, v in b_hits if v is not None]
    lo_valid = [(f, v) for f, v in lo_hits if v is not None]
    hi_valid = [(f, v) for f, v in hi_hits if v is not None]
    if not b_valid or not lo_valid or not hi_valid:
        return "unknown", "range_unreadable", "批次号或区间不可读。", []
    flo, lo = lo_valid[0]
    fhi, hi = hi_valid[0]
    bad = [(f, v) for f, v in b_valid if not (lo <= v <= hi)]
    good = [f for f, v in b_valid if lo <= v <= hi]
    if bad:
        ev = _dedup_ev(
            _ev_many([f for f, _ in bad], label=b_key, suffix=f"（不在 [{lo:g}, {hi:g}]）")
            + _ev_field(flo, f"{lo_key}={flo.value}")
            + _ev_field(fhi, f"{hi_key}={fhi.value}")
            + _ev_many(good, label=b_key, suffix="（对照）")
        )
        return "fail", chk.get("code", "batch_out_of_range"), f"批次号 {bad[0][1]:g} 不在 [{lo:g}, {hi:g}] 内。", ev
    return PASS, "", "", _dedup_ev(_ev_many(good, label=b_key)
                                   + _ev_field(flo, f"{lo_key}={flo.value}")
                                   + _ev_field(fhi, f"{hi_key}={fhi.value}"))


def _valid_bbox(value):
    # 兼容模型把单个框写成 [[x1,y1,x2,y2]] 的情况
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
        value = value[0]
    if (isinstance(value, list) and len(value) == 4
            and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in value)
            and value[0] < value[2] and value[1] < value[3]):
        return tuple(float(v) for v in value)
    return None


def _center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def t_geometry_evidence(ctx: Ctx, chk: dict):
    """用坐标/计数替代模型布尔：谓词成立才 pass，信号缺失就 ambiguous。"""
    pred = chk["predicate"]
    visual = ctx.percept.visual

    def bbox(key):
        return _valid_bbox(visual.get(key))

    def unavailable(what):
        return ("unknown", "geometry_unavailable",
                f"缺少可核对的位置/数量信号：{what}。", [])

    if pred in ("left_of", "above"):
        a, b = bbox(chk["a"]), bbox(chk["b"])
        if not a or not b:
            return unavailable(f"{chk['a']} / {chk['b']}")
        ax, ay = _center(a)
        bx, by = _center(b)
        ok = ax < bx if pred == "left_of" else ay < by
    elif pred == "upper_half":
        a = bbox(chk["a"])
        if not a:
            return unavailable(chk["a"])
        ok = _center(a)[1] < 0.5
    elif pred == "min_ratio":
        a, b = bbox(chk["a"]), bbox(chk["b"])
        if not a or not b:
            return unavailable(f"{chk['a']} / {chk['b']}")
        axis = chk.get("axis", "height")
        size_a = (a[2] - a[0]) if axis == "width" else (a[3] - a[1])
        size_b = (b[2] - b[0]) if axis == "width" else (b[3] - b[1])
        if size_b <= 0:
            return unavailable(chk["b"])
        ok = size_a / size_b >= chk.get("factor", 1.5)
    elif pred == "count_equals":
        count = visual.get(chk["a"])
        boxes = visual.get(chk["b"])
        if not isinstance(count, int) or not isinstance(boxes, list):
            return unavailable(f"{chk['a']} / {chk['b']}")
        expected = chk.get("equals")
        ok = (count == len(boxes)) and (expected is None or count == expected)
    elif pred in ("inside", "inside_all"):
        if pred == "inside":
            a, b = bbox(chk["a"]), bbox(chk["b"])
            if not a or not b:
                return unavailable(f"{chk['a']} / {chk['b']}")
            ok = b[0] <= a[0] and a[2] <= b[2] and b[1] <= a[1] and a[3] <= b[3]
        else:
            boxes = visual.get(chk["a"])
            outer = bbox(chk["b"])
            if not isinstance(boxes, list) or not outer or not boxes:
                return unavailable(f"{chk['a']} / {chk['b']}")
            inner = [_valid_bbox(x) for x in boxes]
            if any(x is None for x in inner):
                return unavailable(chk["a"])
            ok = all(outer[0] <= x[0] and x[2] <= outer[2]
                     and outer[1] <= x[1] and x[3] <= outer[3] for x in inner)
    elif pred == "role_is":
        field = ctx.percept.get(chk["field"])
        if field is None:
            return "unknown", "field_unreadable", f"“{chk['field']}”不可读。", []
        roles = {m["material_id"]: (m.get("role") or "") for m in ctx.task["materials"]}
        ok = roles.get(field.material_id) == chk["role"]
    else:
        return "unknown", "unsupported_predicate", f"未知谓词 {pred}。", []

    if not ok:
        return "fail", chk.get("code", "geometry_violation"), chk.get("reason", f"{pred} 不成立。"), []
    return PASS, "", "", []


def t_visual_value(ctx: Ctx, chk: dict):
    key = chk["key"]
    v = ctx.percept.visual.get(key)
    if v is None:
        return "unknown", chk.get("unknown_code", "visual_unclear"), chk.get("unknown_reason", f"无法判断 {key}。"), []
    if v != chk["eq"]:
        return "fail", chk.get("code", "visual_mismatch"), chk.get("reason", f"{key}={v!r}，要求 {chk['eq']!r}。"), []
    return PASS, "", "", []


def t_numeric_pair(ctx: Ctx, chk: dict):
    a_key, b_key = chk["fields"]
    a_hits = [(f, _measure(f.value, chk["units"])) for f in _fields(ctx, a_key)]
    b_hits = [(f, _measure(f.value, chk["units"])) for f in _fields(ctx, b_key)]
    a_valid = [(f, v) for f, v in a_hits if v is not None]
    b_valid = [(f, v) for f, v in b_hits if v is not None]
    if not a_valid or not b_valid:
        return "unknown", "number_unreadable", f"“{a_key}/{b_key}”不可读。", []
    op = chk.get("op", "le")
    for fa, a in a_valid:
        for fb, b in b_valid:
            ev = _dedup_ev(_ev_field(fa, f"{a_key}={fa.value}")
                           + _ev_field(fb, f"{b_key}={fb.value}"))
            if a <= 0 or b <= 0:
                return "fail", chk.get("code", "non_positive"), "两个数值都必须大于零。", ev
            ok = a <= b if op == "le" else a >= b
            if not ok:
                return "fail", chk.get("code", "pair_order"), f"{a_key}={a:g} 不满足 {op} {b_key}={b:g}。", ev
    return PASS, "", "", _dedup_ev(_ev_many([f for f, _ in a_valid], label=a_key)
                                   + _ev_many([f for f, _ in b_valid], label=b_key))


def t_range_contains(ctx: Ctx, chk: dict):
    key = chk["field"]
    hits = _fields(ctx, key)
    want = ctx.meta.get(chk["target"])
    if not hits:
        return "unknown", "range_unreadable", f"“{key}”不可读。", []
    if want is None:
        return "unknown", "target_unknown", "任务未给出申报值。", _ev_many(hits, label=key)
    units = chk["units"]
    v = float(want) * chk.get("target_scale", 1)
    parsed: list[tuple[ExtractedField, float, float]] = []
    for f in hits:
        m = re.match(r"^\s*([0-9.]+)\s*([a-z\u4e00-\u9fff]*)\s*[~\-—至到]\s*([0-9.]+)\s*([a-z\u4e00-\u9fff]*)",
                     nfkc(f.value).lower().replace(" ", ""))
        if not m:
            continue
        lo = _measure(m.group(1) + (m.group(2) or m.group(4)), units)
        hi = _measure(m.group(3) + (m.group(4) or m.group(2)), units)
        if lo is not None and hi is not None:
            parsed.append((f, lo, hi))
    if not parsed:
        return "unknown", "range_unreadable", f"区间 {hits[0].value!r} 无法解析或单位不在允许范围。", _ev_many(hits, label=key)
    bad = [(f, lo, hi) for f, lo, hi in parsed if not (lo <= v <= hi)]
    good = [f for f, lo, hi in parsed if lo <= v <= hi]
    if bad:
        ev: list[dict] = []
        for f, lo, hi in bad:
            ev.extend(_ev_field(f, f"{key}={f.value}（申报值 {v:g} 不在 [{lo:g}, {hi:g}]）"))
        ev.extend(_ev_many(good, label=key, suffix="（对照）"))
        _, lo, hi = bad[0]
        return "fail", chk.get("code", "range_mismatch"), f"申报值 {v:g} 不在区间 [{lo:g}, {hi:g}] 内。", _dedup_ev(ev)
    return PASS, "", "", _ev_many(good, label=key)


def t_version_prefix(ctx: Ctx, chk: dict):
    key = chk.get("field", "型号")
    hits = _fields(ctx, key)
    if not hits:
        return "unknown", "model_unreadable", "型号不可读。", []
    prod = ctx.meta.get("production_date") or _value(ctx, chk.get("date_field", "生产日期"))
    if not prod:
        return "unknown", "production_unknown", "生产日期未知，无法确定型号前缀。", _ev_many(hits, label=key)
    d = parse_date(prod)
    if d is None:
        return "unknown", "date_unreadable", "生产日期不可读。", _ev_many(hits, label=key)
    cutoff = parse_date(chk.get("cutoff", "2026-01-01"))
    want = chk.get("before", "OLD-") if d < cutoff else chk.get("after", "NEW-")
    bad = [f for f in hits if not nfkc(f.value).startswith(want)]
    good = [f for f in hits if nfkc(f.value).startswith(want)]
    if bad:
        ev = _dedup_ev(_ev_many(bad, label=key, suffix=f"（要求 {want} 前缀）")
                       + _ev_many(good, label=key, suffix="（对照）"))
        return "fail", chk.get("code", "model_prefix"), f"生产日 {prod} 要求 {want} 前缀，实际 {bad[0].value!r}。", ev
    return PASS, "", "", _ev_many(good, label=key)


def t_dot_color(ctx: Ctx, chk: dict):
    if ctx.meta.get("image_color_mode") == "grayscale":
        return "unknown", "grayscale", "黑白照片无法判断颜色。", []
    declared = ctx.meta.get("declared_color_name")
    mapping = {"蓝版": "蓝色", "蓝": "蓝色", "黄版": "黄色", "黄": "黄色"}
    want = mapping.get(nfkc(declared)) if declared else None
    if want is None:
        return "unknown", "color_unknown", "任务未声明颜色版本。", []
    got = ctx.percept.visual.get(chk.get("key", "dot_color"))
    if got is None:
        return "unknown", "color_unclear", "无法判断标识圆点的颜色。", []
    if nfkc(str(got)) != want:
        return "fail", chk.get("code", "color_mismatch"), f"声明 {declared}，但标识圆点为 {got!r}。", []
    return PASS, "", "", []


DISPATCH = {
    "field_present": t_field_present,
    "field_regex": t_field_regex,
    "model_match": t_model_match,
    "same_material": t_same_material,
    "label_relation_evidence": t_label_relation_evidence,
    "weight_diff": t_weight_diff,
    "language": t_language,
    "withdrawal": t_withdrawal,
    "faces": t_faces,
    "pages": t_pages,
    "sources": t_sources,
    "front_face": t_front_face,
    "size_rule": t_size_rule,
    "visual_flag": t_visual_flag,
    "occlusion": t_occlusion,
    "declared_pairs": t_declared_pairs,
    "color_conflict": t_color_conflict,
    "undefined_small": t_undefined_small,
    "text_contains": t_text_contains,
    "text_order": t_text_order,
    "date_pair": t_date_pair,
    "date_window": t_date_window,
    "numeric": t_numeric,
    "percent_sum": t_percent_sum,
    "set_equals": t_set_equals,
    "unique_serials": t_unique_serials,
    "three_way": t_three_way,
    "version_match": t_version_match,
    "cut_crossing": t_cut_crossing,
    "cert_conflict": t_cert_conflict,
    "scheme": t_scheme,
    "model_coverage": t_model_coverage,
    "spec_match": t_spec_match,
    "anchor_match": t_anchor_match,
    "batch_range": t_batch_range,
    "visual_value": t_visual_value,
    "geometry_evidence": t_geometry_evidence,
    "numeric_pair": t_numeric_pair,
    "range_contains": t_range_contains,
    "version_prefix": t_version_prefix,
    "dot_color": t_dot_color,
}


def evaluate(task: dict, policy: dict, percept: Perception) -> Outcome:
    ctx = Ctx(task, policy, percept)
    conflicts, fails, unknowns, evidence = [], [], [], []
    for chk in policy.get("checks", []):
        kind, code, reason, ev = DISPATCH[chk["type"]](ctx, chk)
        if kind == PASS:
            evidence += ev
        elif kind == "conflict":
            conflicts.append((code, reason, ev))
        elif kind == "fail":
            fails.append((code, reason, ev))
        else:
            unknowns.append((code, reason, ev))

    if conflicts:
        code, reason, ev = conflicts[0]
        return Outcome("ambiguous", "applicable", code, reason,
                       ev or _fallback(task, reason))
    if fails:
        code, reason, ev = fails[0]
        return Outcome("reject", "applicable", code, reason,
                       ev or _fallback(task, "已核对全部材料，未找到满足要求的证据。"))
    if unknowns:
        code, reason, ev = unknowns[0]
        return Outcome("ambiguous", "applicable", code, reason,
                       ev or evidence or _fallback(task, "关键信息不可读，无法形成确定结论。"))
    return Outcome("pass", "applicable", "all_requirements_met",
                   "适用且全部要求满足。", evidence[:5] or _fallback(task, "全部适用要求均满足。"))
