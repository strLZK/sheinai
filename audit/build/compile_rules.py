"""规则编译：把公开规则包编译成可执行 policy。

输入（全部公开、只读）：
  rules.jsonl   62 条规则（B001 3.0/3.1 + R001–R060），含 rule_text /
                required_metadata / material_role_candidates / required_task_fields
  config.json   总则、口径补充、模型配置

输出：
  BUILD_DIR/engine/runtime.json         总则、口径补充、模型配置（共享）
  BUILD_DIR/engine/rules/<id>@<ver>.json 每规则一份编译产物
  BUILD_DIR/artifact_manifest.json      规则 -> 产物路径 + 字节摘要

本阶段（P0）的编译是“保真打包 + 索引”，不做语义改写；
结构化检查器在 P1 追加到 compile_rule()，不改动目录契约。
"""
from __future__ import annotations

from copy import deepcopy
import shutil
from pathlib import Path

from audit.protocol import ContractError
from audit.build.citations import build_index
from audit.build.governance import refresh_b001_records
from audit.build.policies import policy_for
from audit.version.artifacts import (
    content_version,
    manifest_entry,
    read_jsonl,
    write_json,
)

RULE_FIELDS = (
    "rule_id",
    "version",
    "title",
    "source_type",
    "general_policy_ref",
    "general_policy_version",
    "rule_text",
    "required_metadata",
    "material_role_candidates",
    "required_task_fields",
)


def compile_rule(row: dict) -> dict:
    """单条规则 -> 编译产物。P1 会在这里加 applicability / checks。"""
    missing = [k for k in ("rule_id", "version", "rule_text") if not row.get(k)]
    if missing:
        raise ContractError(f"rule missing {missing}: {row.get('rule_id')}")
    payload = {k: row[k] for k in RULE_FIELDS if k in row}
    payload["protocol_version"] = "1.3.1"
    policy = policy_for(row["rule_id"], row["version"])
    if policy is not None:
        if (policy.get("extract") or {}).get("prompt_scope") == "rule_only":
            policy = deepcopy(policy)
            policy["extract"]["source_rule_text"] = row["rule_text"]
        payload["policy"] = policy
    payload["artifact_version"] = content_version(payload)
    return payload


def prepare_out(out: Path, force: bool) -> None:
    if out.exists() and any(out.iterdir()):
        if not force:
            raise ContractError(f"build dir not empty: {out} (use --force to rebuild)")
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)


def build(rules_path: Path, config_path: Path, out: Path, force: bool = False,
          model_config: Path | None = None) -> dict:
    import json

    rules = read_jsonl(rules_path)
    if not rules:
        raise ContractError("empty rules file")
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))

    declaration = None
    model_path = Path(model_config) if model_config else (
        Path(__file__).resolve().parents[2] / "model.config.json")
    if model_path.exists():
        declaration = json.loads(model_path.read_text(encoding="utf-8"))

    prepare_out(out, force)

    runtime = {
        "protocol_version": "1.3.1",
        "general": config.get("general", ""),
        "supplement": config.get("supplement", ""),
        "model": config.get("model") or (declaration or {}).get("model"),
        "model_declaration": declaration,
        "source": {
            "rules_sha256": content_version([r.get("rule_text", "") for r in rules]),
            "rule_count": len(rules),
        },
    }
    citations = build_index(config.get("general", ""), config.get("supplement", ""), rules)
    write_json(out / "engine" / "citations.json", citations)
    runtime["citations_sha256"] = content_version(citations)
    runtime["citation_count"] = len(citations)

    write_json(out / "engine" / "runtime.json", runtime)
    runtime_sha = content_version(runtime)

    entries = []
    seen = set()
    for row in rules:
        compiled = compile_rule(row)
        key = f"{compiled['rule_id']}@{compiled['version']}"
        if key in seen:
            raise ContractError(f"duplicate rule in input: {key}")
        seen.add(key)
        compiled["runtime_sha256"] = runtime_sha
        rel = f"engine/rules/{key}.json"
        write_json(out / rel, compiled)
        entries.append(
            manifest_entry(
                compiled["rule_id"], compiled["version"], compiled["artifact_version"], rel, out
            )
        )

    manifest = {
        "schema_version": "1.3.1",
        "runtime_sha256": runtime_sha,
        "entries": entries,
    }
    write_json(out / "artifact_manifest.json", manifest)
    refresh_b001_records(out)
    return manifest
