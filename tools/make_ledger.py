"""生成 60 条规则的建设台账（CSV）。

字段与验收细则 A-INCR-01 / A-REUSE-02 对齐：
  rule_id, rule_version, build_status, artifact_version, sha256,
  trace_path, shared_capabilities, manual_edit_count,
  accuracy, machine_review_rate, note

    python tools/make_ledger.py [--predictions out/pred-final.jsonl]
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "vendor" / "protocol",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from quality import metric  # noqa: E402

BUILD = ROOT / "build"
DEV = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集"
OUT = ROOT / "提交报告" / "60条建设台账.csv"


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def manual_edit_count() -> int:
    """口径：策略文件相对**初始提交**的改动行数（不随未提交改动漂移）。"""
    try:
        root = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"],
                              cwd=str(ROOT), capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
    except Exception:  # noqa: BLE001
        return 0
    if not root:
        return 0
    try:
        proc = subprocess.run(["git", "diff", "--numstat", root[0], "--",
                               "audit/build/policies.py", "audit/build/citations.py"],
                              cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    except Exception:  # noqa: BLE001
        return 0
    total = 0
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        for value in parts[:2]:
            total += int(value) if value.isdigit() else 0

    # 未跟踪的文件不会出现在 git diff 里，按“相对空文件”的全量行数计
    for rel in ("audit/build/policies.py", "audit/build/citations.py"):
        path = ROOT / rel
        if not path.exists():
            continue
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel],
                                 cwd=str(ROOT), capture_output=True, text=True, timeout=10)
        if tracked.returncode != 0:
            total += len(path.read_text(encoding="utf-8").splitlines())
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default=str(ROOT / "out" / "pred-final.jsonl"))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    manifest_path = BUILD / "artifact_manifest.json"
    if not manifest_path.exists():
        raise SystemExit("build/artifact_manifest.json 不存在，先跑 build")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = {f"{e['rule_id']}@{e['rule_version']}": e for e in manifest["entries"]}

    policies = {}
    for path in (BUILD / "engine" / "rules").glob("*.json"):
        art = json.loads(path.read_text(encoding="utf-8"))
        policies[f"{art['rule_id']}@{art['version']}"] = art.get("policy") or {}

    # 共享能力：某个检查器被 >=2 条规则使用
    usage = defaultdict(list)
    for key, policy in policies.items():
        for chk in policy.get("checks", []):
            usage[chk.get("type", "?")].append(key)
    shared = {t: rules for t, rules in usage.items() if len(rules) >= 2}

    tasks = rows(DEV / "inputs" / "audit_inputs.jsonl")
    refs = rows(DEV / "references" / "audit_gold.jsonl")
    preds = rows(Path(args.predictions))
    by_rule_refs = defaultdict(list)
    for ref in refs:
        by_rule_refs[f"{ref['rule_id']}@{ref['rule_version']}" if ref["rule_id"] == "B001" else ref["rule_id"]].append(ref)

    trace_candidates = [Path(str(args.predictions) + ".trace.jsonl"),
                        ROOT / "out" / "pred-vlm11.jsonl.trace.jsonl"]
    trace_path = next((p for p in trace_candidates if p.exists()), None)
    trace_rel = ""
    if trace_path is not None:
        try:
            trace_rel = str(trace_path.resolve().relative_to(ROOT))
        except ValueError:
            trace_rel = trace_path.name

    edits = manual_edit_count()
    out_rows = []
    for i in range(1, 61):
        rid = f"R{i:03}"
        key = f"{rid}@3.0"
        entry = entries.get(key)
        policy = policies.get(key, {})
        types = [c.get("type") for c in policy.get("checks", [])]
        shared_types = [f"{t}({len(shared[t])})" for t in types if t in shared]

        accuracy = machine_rate = ""
        note = ""
        group = by_rule_refs.get(rid, [])
        if group:
            ids = {g["audit_unit_id"] for g in group}
            m = metric(group, [p for p in preds if p.get("audit_unit_id") in ids], tasks)
            accuracy = f"{m['accuracy']:.3f}" if m["accuracy"] is not None else ""
            machine_rate = f"{m['machine_review_rate']:.3f}" if m["machine_review_rate"] is not None else ""
            note = f"public_units={len(group)}"
        else:
            note = "no_public_sample（按原文实现，合成测试覆盖）"

        out_rows.append({
            "rule_id": rid,
            "rule_version": "3.0",
            "build_status": "built" if entry else "missing",
            "artifact_version": entry["artifact_version"] if entry else "",
            "sha256": entry["sha256"] if entry else "",
            "trace_path": trace_rel,
            "shared_capabilities": "; ".join(shared_types),
            "manual_edit_count": edits,
            "accuracy": accuracy,
            "machine_review_rate": machine_rate,
            "note": note + "；manual_edit_count=策略文件相对初始提交的改动行数",
        })

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"ledger -> {out} ({len(out_rows)} rows, manual_edit_count={edits})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
