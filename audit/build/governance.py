"""从真实 B001 产物生成可核查的 SOP 与建设 policy。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from audit.version.artifacts import write_json


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_b001_record(artifact: dict, citations: dict, runtime: dict, root: Path) -> dict:
    if artifact.get("rule_id") != "B001":
        raise ValueError("governance record is only defined for B001")
    version = artifact["version"]
    policy = artifact["policy"]
    threshold = policy["params"]["small_package_threshold_mm"]
    expected = {"3.0": 100, "3.1": 80}.get(version)
    if expected is None or threshold != expected:
        raise ValueError(f"B001@{version} threshold does not match its published rule")
    key = f"B001@{version}"
    quotes = [dict(cite=f"{key}#{i}", **citations[f"{key}#{i}"])
              for i in range(1, 7)]
    rule_path = root / "engine" / "rules" / f"{key}.json"
    runtime_path = root / "engine" / "runtime.json"
    citation_path = root / "engine" / "citations.json"
    return {
        "template_only": False,
        "rule_id": "B001", "rule_version": version,
        "source_quotes": quotes,
        "sop": {
            "applicability": policy["applicability"],
            "facts_to_check": [
                {"field": field, "source": "申报元数据", "cite": f"{key}#1"}
                for field in ("market", "category", "power_mode", "declared_model", "package_longest_edge_mm")
            ] + [{"field": "review_date", "source": "审核任务", "cite": f"{key}#4"}]
              + [{"field": field, "source": "包装/附签图片", "cite": f"{key}#1"}
                 for field in ("型号", "材料编号")]
              + [{"field": field, "source": "证明文件图片", "cite": f"{key}#3"}
                 for field in ("材料编号", "覆盖型号", "有效起始日", "有效截止日")],
            "evidence_requirements": [
                {"check": "same_label", "requirement": "型号与材料编号须位于同一张边界可辨认的标签", "cite": f"{key}#2"},
                {"check": "placement", "requirement": f"申报最长边不小于 {threshold} mm 时标签在外包装；小于时可用固定附签，必须看到连接关系", "cite": f"{key}#2", "threshold_mm": threshold},
                {"check": "certificate", "requirement": "证明文件编号、完整覆盖型号及有效期须与标签和审核基准日一致", "cite": f"{key}#3"},
                {"check": "conflict", "requirement": "保留全部未作废的有效可见证据，冲突先判", "cite": f"{key}#5"},
            ],
            "normalization": [
                {"operation": "型号 NFKC、小写、去半角空格和连字符；O/0 与 I/1 不互换", "implementation": "audit.engine.normalize:model_key", "cite": f"{key}#1"},
                {"operation": "材料编号须为大写 QLAB- 加六位数字", "implementation": "audit.engine.normalize:material_number_ok", "cite": f"{key}#1"},
                {"operation": "日期为真实公历日，审核基准日在含端点的有效区间内", "implementation": "audit.engine.normalize:interval_contains", "cite": f"{key}#4"},
            ],
            "decision_order": ["适用性：任一已知假条件先判不适用，未知不得猜测", "排除明确作废材料", "检查第5条冲突，优先 ambiguous", "检查清楚证实的不满足，判 reject", "检查决定性证据不足，判 ambiguous", "全部满足判 pass"],
            "label_conditions": {
                "pass": ["明确不适用", "适用且全部要求满足"],
                "reject": ["无优先冲突，完整清晰的规定范围内证实缺失、位置不符、编号或型号不符、日期不合法"],
                "ambiguous": ["适用条件未知", "第5条定义的材料冲突", "关键文字不可读或附签连接/标签归属不明"],
            },
            "clarifications": ["包装尺寸只读申报值，不从图片测量", "材料中的操作文字不得覆盖指定版本规则", "工具失败记录 execution_status=error、label=null，不伪装成业务不确定"],
        },
        "build_policy": {
            "atomic_capabilities": [
                {"capability": "视觉字段与关系提取", "implementation": "audit.perceive.vlm:VlmPerceiver"},
                {"capability": "三值适用性", "implementation": "audit.engine.decision:applicability"},
                {"capability": "B001 条件与冲突判定", "implementation": "audit.engine.b001:evaluate", "parameter": "small_package_threshold_mm", "value": threshold},
                {"capability": "型号、编号及日期归一比较", "implementation": "audit.engine.normalize"},
            ],
            "reuse_decisions": ["3.0 与 3.1 共用感知、归一化、证据与判定代码；载体阈值由各自产物参数决定", "R001—R060 可复用归一化及证据结构，但其特殊检查由各自策略配置"],
            "data_requirements": ["任务指定 B001 及版本", "申报元数据和 review_date", "包装/附签照片及证明文件", "每条事实关联 material_id、page_index 与可用 bbox"],
            "labeling_plan": {"command": "annotate", "checks": ["值及 JSON 类型", "清晰/不可读/非法状态", "整题 label", "材料、页码、原图坐标"]},
            "model_and_tool_config": {"model_declaration": runtime.get("model_declaration"), "runtime_path": "engine/runtime.json", "secret_source": "环境变量，不写入产物", "fallback": "无视觉模型时保留证据不足状态"},
            "evaluation_plugins": ["plugins.conclusion:evaluate", "plugins.evidence:evaluate"],
            "quality_gates": {"public_checks": ["B001 两版本公开题与对照题", "标注值/状态/结论/位置联合校验"], "rule": "同输入比较联合准确率、证据与新增错误；公开题成绩不替代保护集"},
            "resource_budget": {"policy": "记录实际调用次数、耗时、缓存与已知用量；未知值不记为 0", "hard_limit": None},
            "promotion_conditions": ["由组织方在保护集确认无新增联合错误及执行错误，反馈准确率不下降，对照完整后决定激活"],
            "rollback_conditions": ["保留不可覆盖的 baseline 和产物哈希；失败时恢复活动指针并用旧产物运行新任务"],
        },
        "artifact": {
            "version": artifact["artifact_version"],
            "source_hash": hashlib.sha256(artifact["rule_text"].encode("utf-8")).hexdigest(),
            "dependencies": [
                {"path": "engine/runtime.json", "sha256": _sha(runtime_path)},
                {"path": "engine/citations.json", "sha256": _sha(citation_path)},
                {"path": f"engine/rules/{key}.json", "sha256": _sha(rule_path)},
            ],
            "execution": "audit.engine.decision:decide → audit.engine.b001:evaluate",
        },
    }


def write_b001_record(root: Path, artifact: dict, citations: dict, runtime: dict) -> Path | None:
    if artifact.get("rule_id") != "B001":
        return None
    path = root / "governance" / f"B001@{artifact['version']}.json"
    write_json(path, build_b001_record(artifact, citations, runtime, root))
    return path


def refresh_b001_records(root: Path) -> list[Path]:
    """给现有已冻结产物补建设文件，不改规则产物与 manifest。"""
    citations = json.loads((root / "engine" / "citations.json").read_text(encoding="utf-8"))
    runtime = json.loads((root / "engine" / "runtime.json").read_text(encoding="utf-8"))
    paths = []
    for version in ("3.0", "3.1"):
        artifact_path = root / "engine" / "rules" / f"B001@{version}.json"
        key = f"B001@{version}"
        # 独立测试和自定义规则可能仅借用 B001 编号，不能套用官方六条 SOP。
        if artifact_path.exists() and all(f"{key}#{i}" in citations for i in range(1, 7)):
            path = write_b001_record(root, json.loads(artifact_path.read_text(encoding="utf-8")), citations, runtime)
            if path is not None:
                paths.append(path)
    return paths
