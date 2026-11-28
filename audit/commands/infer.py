"""infer：对给定审核单元产出协议 1.3.1 的输出。

两个稳定性要求：
  * 默认逐行 commit（结果 + trace 同时落盘），中途崩溃不会整批丢光
  * 错误码固定成可检索的枚举，异常原文只放 reason
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from audit.engine.decision import decide as decide_outcome
from audit.jobs import append_jsonl
from audit.perceive.base import NullPerceiver
from audit.protocol import PROTOCOL_VERSION, ContractError, input_errors, prediction_errors
from audit.version.artifacts import path_digest, read_jsonl, write_jsonl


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
        try:
            actual_sha256 = path_digest(target)
        except ValueError as exc:
            raise ContractError(f"manifest artifact invalid: {entry['path']}: {exc}") from exc
        if actual_sha256 != entry.get("sha256"):
            raise ContractError(f"manifest sha256 mismatch: {entry['path']}")
        index[key] = {**entry, "artifact": json.loads(target.read_text(encoding="utf-8"))}
    return index


def load_citations(build_dir: Path) -> dict:
    path = build_dir / "engine" / "citations.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def quote_for(citations: dict, policy: dict, reason_code: str) -> str:
    item = (policy.get("cite_map") or {}).get(reason_code, "#1")
    cite = f"{policy['rule_id']}@{policy['version']}{item}"
    entry = citations.get(cite)
    if entry:
        return entry["text"]
    fallback = f"{policy['rule_id']}@{policy['version']}#1"
    return citations.get(fallback, {}).get("text", "")


def error_code_for(exc: Exception) -> str:
    text = str(exc).lower()
    if "not_configured" in text:
        return "model_not_configured"
    if "timeout" in text or "timed out" in text:
        return "model_timeout"
    if "unparseable" in text:
        return "unparseable_output"
    if "material_missing" in text:
        return "material_missing"
    if "http_401" in text or "http_403" in text:
        return "model_auth_error"
    if "http_429" in text:
        return "model_rate_limited"
    if "http_" in text:
        return "model_http_error"
    return "execution_error"


def predict(task: dict, entry: dict, perceiver) -> tuple[dict, dict]:
    policy = entry["artifact"].get("policy")
    if policy is None:
        return ({
            "execution_status": "error",
            "label": None,
            "applicability": None,
            "reason_code": "policy_missing",
            "reason": f"{task['rule_id']}@{task['rule_version']} 尚未编译可执行策略。",
            "error_code": "policy_missing",
            "evidence": [],
        }, {})
    percept = perceiver.read(task, policy)
    outcome = decide_outcome(task, policy, percept)
    return ({
        "execution_status": "completed",
        "label": outcome.label,
        "applicability": outcome.applicability,
        "reason_code": outcome.reason_code,
        "reason": outcome.reason,
        "evidence": outcome.evidence,
    }, dict(percept.meta or {}))


def infer(input_path: Path, build_dir: Path, out_path: Path, perceiver=None,
          data_root: Path | None = None, job=None, stop=None) -> dict:
    index = load_manifest(build_dir)
    citations = load_citations(build_dir)
    data_root = Path(data_root) if data_root else Path(input_path).parent
    perceiver = perceiver or NullPerceiver()
    tasks = read_jsonl(input_path)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    trace_path = Path(str(out_path) + ".trace.jsonl")

    # 续跑：已完成的单元不重做
    done: set[str] = set()
    if job is not None:
        done |= job.done_ids()
        if out_path.exists():
            done |= {r["audit_unit_id"] for r in read_jsonl(out_path)}
    else:
        out_path.write_text("", encoding="utf-8")
        trace_path.write_text("", encoding="utf-8")

    processed = 0
    for task in tasks:
        if task["audit_unit_id"] in done:
            continue
        if stop is not None and stop.is_set():
            break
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
        trace: dict = {}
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
                predicted, trace = predict(task, entry, perceiver)
                if predicted.get("execution_status") == "completed" and predicted.get("evidence"):
                    quote = quote_for(citations, entry["artifact"].get("policy") or {}, predicted["reason_code"])
                    if quote:
                        for ev in predicted["evidence"]:
                            ev.setdefault("rule_quote", quote)
                row.update(predicted)
            except Exception as exc:  # noqa: BLE001 —— 单单元失败不得污染批次
                message = f"{type(exc).__name__}: {exc}"[:200]
                row.update(
                    execution_status="error",
                    label=None,
                    applicability=None,
                    reason_code="execution_error",
                    reason=message,
                    error_code=error_code_for(exc),
                    evidence=[],
                )
        row["latency_ms"] = round((time.monotonic() - started) * 1000, 3)

        problems = prediction_errors(row, task, row["artifact_version"])
        if problems:
            raise ContractError(f"self-produced invalid prediction {row['audit_unit_id']}: {problems}")

        append_jsonl(out_path, row)
        append_jsonl(trace_path, {
            "audit_unit_id": row["audit_unit_id"],
            "trace_id": row["trace_id"],
            "rule_id": row["rule_id"],
            "rule_version": row["rule_version"],
            "artifact_version": row["artifact_version"],
            "execution_status": row["execution_status"],
            "error_code": row.get("error_code"),
            "attempts": trace.get("attempts", 0),
            "cache_hit": trace.get("cache_hit", False),
            "usage": trace.get("usage"),
            "raw": (trace.get("raw") or "")[:4000],
            "latency_ms": row["latency_ms"],
        })
        if job is not None:
            job.mark(row["audit_unit_id"], "done")
        processed += 1

    total = len(tasks)
    written = total if job is not None else processed
    return {"units": total, "processed": processed, "written": written,
            "done_before": len(done), "protocol": PROTOCOL_VERSION}
