"""infer：对给定审核单元产出协议 1.3.1 的输出。

P1 阶段接入判定树 + `NullPerceiver`（不读图）。因此需要看图才能定的项
一律落到 applicable + ambiguous，这是诚实的“证据不足”，不是失败。
接 VLM 时只替换 perceiver，本文件与判定树不动。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from audit.engine.decision import decide as decide_outcome
from audit.perceive.base import NullPerceiver
from audit.protocol import PROTOCOL_VERSION, ContractError, input_errors, prediction_errors
from audit.version.artifacts import read_jsonl, write_jsonl


def load_manifest(build_dir: Path) -> dict:
    path = build_dir / "artifact_manifest.json"
    if not path.exists():
        raise ContractError(f"missing artifact_manifest.json in {build_dir}")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    index = {}
    for entry in manifest.get("entries", []):
        key = f"{entry['rule_id']}@{entry['rule_version']}"
        if key in index:
            raise ContractError(f"duplicate manifest entry: {key}")
        target = build_dir / entry["path"]
        if not target.exists():
            raise ContractError(f"manifest path missing: {entry['path']}")
        index[key] = {**entry, "artifact": json.loads(target.read_text(encoding="utf-8"))}
    return index


def predict(task: dict, entry: dict, perceiver) -> dict:
    policy = entry["artifact"].get("policy")
    if policy is None:
        return {
            "execution_status": "error",
            "label": None,
            "applicability": None,
            "reason_code": "policy_missing",
            "reason": f"{task['rule_id']}@{task['rule_version']} 尚未编译可执行策略。",
            "error_code": "policy_missing",
            "evidence": [],
        }
    outcome = decide_outcome(task, policy, perceiver.read(task, policy))
    return {
        "execution_status": "completed",
        "label": outcome.label,
        "applicability": outcome.applicability,
        "reason_code": outcome.reason_code,
        "reason": outcome.reason,
        "evidence": outcome.evidence,
    }


def infer(input_path: Path, build_dir: Path, out_path: Path, perceiver=None,
          data_root: Path | None = None) -> dict:
    index = load_manifest(build_dir)
    data_root = Path(data_root) if data_root else Path(input_path).parent
    if perceiver is None:
        perceiver = NullPerceiver()
    tasks = read_jsonl(input_path)
    outputs = []
    for task in tasks:
        started = time.monotonic()
        key = f"{task['rule_id']}@{task['rule_version']}"
        entry = index.get(key)
        row = {
            "audit_unit_id": task["audit_unit_id"],
            "rule_id": task["rule_id"],
            "rule_version": task["rule_version"],
            "artifact_version": entry["artifact_version"] if entry else "unbuilt",
            "trace_id": uuid.uuid4().hex,
            "cost_units": None,
        }
        errors = input_errors(task)
        if errors:
            raise ContractError(f"invalid organizer input {task.get('audit_unit_id')}: {errors}")
        if entry is None:
            row.update(
                execution_status="error",
                label=None,
                applicability=None,
                reason_code="rule_artifact_not_built",
                reason=f"no artifact for {key}",
                error_code="artifact_missing",
                evidence=[],
            )
        else:
            try:
                row.update(predict(task, entry, perceiver))
            except Exception as exc:  # noqa: BLE001 —— 单单元失败不得污染批次
                message = f"{type(exc).__name__}: {exc}"[:200]
                row.update(
                    execution_status="error",
                    label=None,
                    applicability=None,
                    reason_code="execution_error",
                    reason=message,
                    error_code=message[:200],
                    evidence=[],
                )
        row["latency_ms"] = round((time.monotonic() - started) * 1000, 3)

        problems = prediction_errors(row, task, row["artifact_version"])
        if problems:
            raise ContractError(f"self-produced invalid prediction {row['audit_unit_id']}: {problems}")
        outputs.append(row)

    write_jsonl(out_path, outputs)
    return {"units": len(outputs), "protocol": PROTOCOL_VERSION}
