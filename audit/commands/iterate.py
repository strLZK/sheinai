"""iterate：把“教师建议”变成受控的候选版本。

原则：
  * 建议可能与原文冲突 → reject，并引用原文
  * 建议与原文一致、且当前配置不一致 → accept，只重建受影响规则
  * 其余 → no_change，说明按原文无需修改
  * 反馈里没有正确答案，判据只有条款索引
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from audit.protocol import ContractError
from audit.version.artifacts import content_version, read_jsonl, write_json
from artifact_hash import path_digest  # type: ignore

THRESHOLD_WORDS = ("阈值", "小于", "大于", "改为", "应为", "改成")

# 建议里的措辞 → 它想指的那类检查项
CHECK_HINTS = {
    "pages": ("页码", "页数", "缺页"),
    "size_rule": ("阈值", "毫米", "mm", "最长边", "小包装", "附签"),
    "model_match": ("型号", "主型号", "兼容型号"),
    "date_pair": ("日期", "有效期", "起始日", "截止日", "有序"),
    "withdrawal": ("撤回", "撤销"),
    "date_window": ("生产日期", "30 天", "30天"),
    "language": ("语言", "干燥", "英文", "中文", "Keep dry"),
    "weight_diff": ("重量", "净重", "总重"),
    "field_regex": ("编号", "格式", "批次", "位数"),
    "field_present": ("字段", "必填", "非空"),
    "occlusion": ("遮挡", "补图", "补证"),
    "same_material": ("同一标签", "同一张", "标签"),
    "visual_flag": ("图标", "空心圆", "三角", "边界", "颜色", "数量"),
    "declared_pairs": ("组件", "配对", "对应"),
    "model_coverage": ("覆盖型号",),
    "version_match": ("版本",),
    "three_way": ("三方", "跨源", "一致"),
    "set_equals": ("集合", "清单"),
    "unique_serials": ("序列号",),
    "percent_sum": ("百分比", "合计"),
    "numeric": ("容量", "高度", "区间"),
}


def _rule_for_unit(repair_input: Path, unit_id: str) -> tuple[str, str] | None:
    for row in read_jsonl(repair_input):
        if row.get("audit_unit_id") == unit_id:
            return row["rule_id"], row["rule_version"]
    return None


GROUPS = (
    ("阈值", "毫米", "mm", "不小于", "小于", "大于", "最长边"),
    ("页码", "证明文件", "证明", "有效"),
    ("型号", "材料编号", "标签", "字段"),
    ("日期", "起始日", "截止日", "有效期"),
    ("作废", "冲突", "重复"),
    ("连接", "附签", "边界", "遮挡"),
    ("序列号", "批次", "容量", "净重", "总重", "高度", "百分比"),
    ("语言", "干燥", "倒置", "三角", "空心圆", "规格", "版本"),
)


def _cite(citations: dict, rule_id: str, version: str, proposal: str = "") -> list[dict]:
    """按提案关键词挑最相关的 1-2 条条款，避免引到不相干的那一项。"""
    clauses = []
    for i in range(1, 8):
        key = f"{rule_id}@{version}#{i}"
        if key in citations:
            text = citations[key]["text"]
            score = sum(1 for group in GROUPS
                        if any(w in proposal for w in group) and any(w in text for w in group))
            score += sum(1 for n in re.findall(r"\d+", proposal) if n in text)
            clauses.append((score, i, key, citations[key]))
    clauses.sort(key=lambda x: (-x[0], x[1]))
    return [{"cite": key, "quote": item["text"], "sha256": item["sha256"]}
            for _, _, key, item in clauses[:2]]


def _judge(item: dict, artifact: dict, citations: dict) -> tuple[str, str, dict | None, str]:
    rule_text = artifact.get("rule_text", "")
    proposal = str(item.get("teacher_proposal", ""))
    policy = artifact.get("policy") or {}
    types = {c.get("type") for c in policy.get("checks", [])}
    nums = [int(n) for n in re.findall(r"\d+", proposal)]
    rule_nums = {int(n) for n in re.findall(r"\d+", rule_text)}
    stray = [n for n in nums if n not in rule_nums]

    if stray:
        return ("reject",
                f"提案中的数值 {stray} 未出现在本条规则原文中；阈值与边界以原文为准，不得自行新增。",
                None, "no_rule_basis")

    params = policy.get("params") or {}
    mm_keys = [k for k in params if k.endswith("_mm")]
    if mm_keys and any(w in proposal for w in THRESHOLD_WORDS) and nums:
        key = mm_keys[0]
        value = nums[0]
        if value == params[key]:
            return ("no_change",
                    f"当前参数 {key}={value} 已与原文一致，无需修改。",
                    None, "already_satisfied")
        return ("accept", f"按原文把 {key} 调整为 {value}。", {"param": key, "value": value}, "param_patch")

    # 建议指向的能力是否已经在 checks 里
    for check_type, words in CHECK_HINTS.items():
        if not any(w in proposal for w in words):
            continue
        if check_type in types:
            return ("no_change",
                    f"建议指向的能力（{check_type}）已在本条策略中实现，无需修改。",
                    None, "already_implemented")
        return ("no_change",
                f"建议涉及（{check_type}），但本条规则未包含该检查项，属流程提醒而非配置变更。",
                None, "advisory_only")

    return ("defer",
            "无法从本条原文定位到该建议对应的检查项，记录为待澄清，不擅自改动策略。",
            None, "unverifiable_proposal")


def iterate(base: Path, feedback_path: Path, repair_input: Path, out: Path) -> dict:
    if out.exists():
        raise ContractError(f"candidate dir must not exist: {out}")
    base = Path(base)
    base_hash = path_digest(base)
    packet = json.loads(Path(feedback_path).read_text(encoding="utf-8"))
    if packet.get("base_artifact_sha256") != base_hash:
        raise ContractError("feedback baseline hash mismatch")

    citations_path = base / "engine" / "citations.json"
    citations = json.loads(citations_path.read_text(encoding="utf-8")) if citations_path.exists() else {}
    manifest_path = base / "artifact_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    shutil.copytree(base, out)
    entries = {f"{e['rule_id']}@{e['rule_version']}": e for e in manifest["entries"]}
    decisions, changed = [], {}

    for item in packet.get("items", []):
        unit = item.get("audit_unit_id")
        located = _rule_for_unit(repair_input, unit)
        if not located:
            decisions.append({"packet_id": item.get("packet_id"), "decision": "defer",
                              "reason": "反馈单元不在本次修复输入中，无法定位规则。", "rule_citations": []})
            continue
        rule_id, version = located
        key = f"{rule_id}@{version}"
        entry = entries.get(key)
        if entry is None:
            decisions.append({"packet_id": item.get("packet_id"), "decision": "defer",
                              "reason": f"未找到 {key} 的产物。", "rule_citations": []})
            continue
        artifact_path = out / entry["path"]
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        decision, reason, patch, reason_code = _judge(item, artifact, citations)
        cites = _cite(citations, rule_id, version, str(item.get("teacher_proposal", "")))
        decisions.append({"packet_id": item.get("packet_id"), "decision": decision,
                          "reason_code": reason_code,
                          "reason": reason, "rule_citations": cites[:2]})
        if decision == "accept" and patch:
            changed.setdefault(key, {"entry": entry, "artifact": artifact, "patch": patch})

    for key, payload in changed.items():
        artifact = payload["artifact"]
        policy = dict(artifact.get("policy") or {})
        params = dict(policy.get("params") or {})
        params[payload["patch"]["param"]] = payload["patch"]["value"]
        policy["params"] = params
        artifact["policy"] = policy
        version = content_version({k: v for k, v in artifact.items()
                                   if k not in ("artifact_version", "runtime_sha256")})
        artifact["artifact_version"] = version
        write_json(out / payload["entry"]["path"], artifact)
        payload["entry"]["artifact_version"] = version
        payload["entry"]["sha256"] = path_digest(out / payload["entry"]["path"])

    write_json(out / "artifact_manifest.json", manifest)
    report = {
        "schema_version": "1.3.1",
        "action": "changed" if changed else "no_change",
        "base_artifact_sha256": base_hash,
        "decisions": decisions,
    }
    write_json(out / "iteration_report.json", report)
    return report
