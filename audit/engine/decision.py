"""判定树：适用性 → 冲突/例外 → 已证伪 → 影响结论的未知 → 全部满足。

三态口径（出题人 briefing 明确）：
  明确不适用          -> pass + not_applicable
  适用条件无法判断    -> ambiguous + unknown
  已适用但证据不足    -> ambiguous + applicable
  调用失败/超时       -> error（label=null），不是第四种结论
"""
from __future__ import annotations

from dataclasses import dataclass, field

from audit.perceive.base import Perception


@dataclass
class Outcome:
    label: str
    applicability: str
    reason_code: str
    reason: str
    evidence: list[dict] = field(default_factory=list)


TRUE, FALSE, UNKNOWN = "true", "false", "unknown"


def _cmp(op: str, left, right) -> str:
    from audit.engine.normalize import nfkc

    if op == "eq":
        return TRUE if nfkc(left) == nfkc(right) else FALSE
    try:
        a, b = float(left), float(right)
    except (TypeError, ValueError):
        return UNKNOWN
    if op == "gt":
        return TRUE if a > b else FALSE
    if op == "lt":
        return TRUE if a < b else FALSE
    if op == "ge":
        return TRUE if a >= b else FALSE
    raise ValueError(f"unsupported applicability op: {op}")


def applicability(task: dict, policy: dict) -> str:
    """三值求值。已知任一条件为假即可短路为“不适用”（总则 §1）。"""
    meta = task["metadata"]
    results = []
    for cond in policy.get("applicability", {}).get("all", []):
        raw = meta.get(cond["field"])
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            results.append(UNKNOWN)
        else:
            results.append(_cmp(cond["op"], raw, cond["value"]))

    if FALSE in results:
        return FALSE
    if all(r == TRUE for r in results):
        return TRUE
    return UNKNOWN


def decide(task: dict, policy: dict, percept: Perception) -> Outcome:
    state = applicability(task, policy)
    if state == FALSE:
        return Outcome("pass", "not_applicable", "rule_not_applicable", "适用条件明确不满足，本条规则不施加约束。")
    if state == UNKNOWN:
        missing = [c["field"] for c in policy["applicability"]["all"] if not task["metadata"].get(c["field"])]
        return Outcome(
            "ambiguous", "unknown", "applicability_unknown",
            f"适用条件无法判断，缺失：{'、'.join(missing)}。",
        )
    if policy.get("checks"):
        from audit.engine.generic import evaluate as evaluate_generic

        return evaluate_generic(task, policy, percept)
    if policy["rule_id"] == "B001":
        from audit.engine import b001

        return b001.evaluate(task, policy, percept)
    raise NotImplementedError(f"no evaluator for rule {policy['rule_id']}")
