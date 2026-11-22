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
from audit.perceive.base import Perception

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


def _ev(key: str, fact: str, percept: Perception) -> list[dict]:
    f = percept.get(key)
    if not f or not f.material_id:
        return []
    item = {"material_id": f.material_id, "page_index": f.page_index, "fact": fact}
    if f.bbox:
        item["bbox"] = list(f.bbox)
    return [item]


def _fallback(task: dict, fact: str) -> list[dict]:
    ms = task.get("materials") or []
    if not ms:
        return []
    return [{"material_id": ms[0]["material_id"], "page_index": ms[0]["page_index"], "fact": fact}]


def _value(ctx: Ctx, key: str):
    f = ctx.percept.get(key)
    if not f or not f.readable or not f.value:
        return None
    return f.value


# ---------------------------------------------------------------- 字段类

def t_field_present(ctx: Ctx, chk: dict):
    key = chk["field"]
    if _value(ctx, key) is not None:
        return PASS, "", "", _ev(key, f"{key}={_value(ctx, key)}", ctx.percept)
    if any(k == key for _, k in ctx.percept.absent):
        return "fail", chk.get("code", "field_missing"), f"区域完整可见，但缺少“{key}”字段。", []
    return "unknown", "field_unreadable", f"“{key}”不可读或未检出。", []


def t_field_regex(ctx: Ctx, chk: dict):
    key, pattern = chk["field"], chk["pattern"]
    value = _value(ctx, key)
    if value is None:
        return "unknown", "field_unreadable", f"“{key}”不可读或未检出。", []
    ok = re.match(pattern, nfkc(value))
    if not ok:
        return "fail", chk["code"], f"“{key}”={value!r} 不符合规定结构。", _ev(key, f"{key}={value}", ctx.percept)
    if chk.get("date_part") and parse_date(
        f"{ok.group(1)[:4]}-{ok.group(1)[4:6]}-{ok.group(1)[6:8]}"
    ) is None:
        return "fail", chk["code"], f"“{key}”={value!r} 含非法日期。", _ev(key, f"{key}={value}", ctx.percept)
    return PASS, "", "", _ev(key, f"{key}={value}", ctx.percept)


def t_model_match(ctx: Ctx, chk: dict):
    key = chk.get("field", "型号")
    declared = ctx.meta.get("declared_model")
    value = _value(ctx, key)
    alt = _value(ctx, chk.get("fallback_field", "兼容型号"))
    if value is None:
        absent = any(k == key for _, k in ctx.percept.absent)
        if absent:
            if alt is not None and declared and model_key(alt) == model_key(declared):
                return ("fail", chk.get("code", "only_compatible"),
                        f"申报型号 {declared} 只出现在“兼容型号”中，主型号未标注。",
                        _ev(chk.get("fallback_field", "兼容型号"), f"兼容型号={alt}", ctx.percept))
            return "fail", "model_missing", f"标签完整可见，但缺少“{key}”字段。", []
        return "unknown", "model_unreadable", "主型号不可读或未标注。", []
    if declared and model_key(value) != model_key(declared):
        return ("fail", chk.get("code", "model_mismatch"),
                f"主型号 {value} 与申报型号 {declared} 不一致。", _ev(key, f"{key}={value}", ctx.percept))
    return PASS, "", "", _ev(key, f"{key}={value}", ctx.percept)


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
    if chk.get("boundary_key") and ctx.percept.visual.get(chk["boundary_key"]) is not True:
        return "unknown", "boundary_unclear", "标签边界不可辨认，无法确认是否同一张可辨认边界的标签。", []
    first = next(iter(groups.values()))
    ev = []
    for k in first:
        ev += _ev(k, f"{k}={_value(ctx, k)}", ctx.percept)
    return PASS, "", "", ev


def t_weight_diff(ctx: Ctx, chk: dict):
    def grams(text: str | None) -> float | None:
        if not text:
            return None
        m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(kg|g|克|千克)\s*$", nfkc(text).lower())
        if not m:
            return None
        v = float(m.group(1))
        return v * 1000 if m.group(2) in ("kg", "千克") else v

    a = grams(_value(ctx, chk["fields"][0]))
    b = grams(_value(ctx, chk["fields"][1]))
    if not a or not b or a <= 0 or b <= 0:
        return "unknown", "weight_unreadable", "正/背面标称重量不可读或非正数。", []
    bigger = max(a, b)
    diff = abs(a - b)
    if diff > bigger * chk.get("tolerance", 0.01) + 1e-9:
        return ("fail", "weight_mismatch",
                f"正面 {a:g} g 与背面 {b:g} g 相差超过较大值的 1%。", [])
    return PASS, "", "", []


def t_language(ctx: Ctx, chk: dict):
    mode = ctx.meta.get("language_mode")
    zh_key = chk.get("zh_field", "中文语句")
    en_key = chk.get("en_field", "英文语句")
    zh, en = _value(ctx, zh_key), _value(ctx, en_key)
    absent = {k for _, k in ctx.percept.absent}
    if mode is None:
        return "unknown", "language_unknown", "任务未给出语言模式。", []
    need_zh = mode in ("中文", "双语")
    need_en = mode in ("英文", "双语")
    for key, need in ((zh_key, need_zh), (en_key, need_en)):
        if not need:
            continue
        if _value(ctx, key) is None:
            if key in absent:
                return "fail", "language_missing", f"文字区域清晰可见，但缺少“{key}”对应的关键句。", []
            return "unknown", "language_unreadable", f"“{key}”不可读。", []
    if need_zh and "保持干燥" not in nfkc(zh):
        return "fail", "language_missing", f"中文模式缺少“保持干燥”，实际读取到 {zh!r}。", []
    if need_en and nfkc(en) != "Keep dry":
        return "fail", "language_case", f"英文关键句须精确为 “Keep dry”，实际读取到 {en!r}。", []
    return PASS, "", "", []


def t_withdrawal(ctx: Ctx, chk: dict):
    w = ctx.meta.get("withdrawal_date")
    if not w:
        return PASS, "", "", []
    review, issued = parse_date(ctx.review), None
    wd = parse_date(w)
    for key in chk.get("issue_fields", ["签发日", "有效起始日"]):
        v = _value(ctx, key)
        if v and parse_date(v):
            issued = parse_date(v)
            break
    if wd is None:
        return "unknown", "withdrawal_unreadable", "撤回日期不可读。", []
    if issued and wd < issued:
        return "unknown", "withdrawal_before_issue", f"撤回日 {w} 早于签发日，无法按本条判断。", []
    if review and review >= wd:
        return "fail", "withdrawn", f"审核基准日 {ctx.review} 不早于撤回日 {w}。", []
    return PASS, "", "", []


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
    if v is False:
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
    raw = _value(ctx, chk.get("field", "组件表"))
    declared = ctx.meta.get("declared_components") or []
    if raw is None:
        return "unknown", "table_unreadable", "证明文件组件表不可读。", []
    try:
        got = json.loads(raw)
        if isinstance(got, dict):
            got = got.get("rows") or got.get("components") or []
        pairs = {str(x["component_id"]): str(x["model"]) for x in got}
    except Exception:  # noqa: BLE001
        return "unknown", "table_unreadable", "组件表无法结构化解析。", []
    want = {str(x["component_id"]): str(x["model"]) for x in declared}
    swapped = sorted(k for k in set(pairs) & set(want) if model_key(pairs[k]) != model_key(want[k]))
    if swapped:
        return ("fail", "component_mismatch",
                f"组件—型号错配：{swapped}（集合相同但对应关系不成立）。", [])
    if complete is False:
        return "unknown", "table_incomplete", "组件表存在不可读单元，无法逐项核对。", []
    if pairs != want:
        missing = sorted(set(want) - set(pairs))
        extra = sorted(set(pairs) - set(want))
        swapped = sorted(k for k in set(pairs) & set(want) if model_key(pairs[k]) != model_key(want[k]))
        return ("fail", "component_mismatch",
                f"组件—型号配对不一致：缺 {missing}，多 {extra}，错配 {swapped}。", [])
    return PASS, "", "", []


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


DISPATCH = {
    "field_present": t_field_present,
    "field_regex": t_field_regex,
    "model_match": t_model_match,
    "same_material": t_same_material,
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
