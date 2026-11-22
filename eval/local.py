"""Local diagnostic evaluator for the O2 audit task.

Uses the organizer's own contracts.py / quality.py (copied unmodified into
vendor/protocol) so local numbers match the official scorer's arithmetic.

    python eval/local.py \
        --inputs   data/.../inputs/audit_inputs.jsonl \
        --references data/.../references/audit_gold.jsonl \
        --predictions out/predictions.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor" / "protocol"))

from quality import metric  # noqa: E402


def rows(path: str | Path) -> list[dict]:
    out = []
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{i}: invalid JSON ({exc})") from exc
    return out


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def fmt_block(name: str, m: dict) -> str:
    return (
        f"{name:<14} all={m['all']:<4} correct={m['correct']:<4} "
        f"A={pct(m['accuracy'])} U={pct(m['correct_decisive_coverage'])} "
        f"Q={pct(m['quality'])} invalid={m['invalid']} missing={m['missing']} "
        f"error={m['error']} extra={m['extraneous']}"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--references", required=True)
    ap.add_argument("--predictions", required=True)
    ap.add_argument("--out", default=None, help="write full JSON report here")
    ap.add_argument("--top", type=int, default=8, help="how many failing units to list")
    args = ap.parse_args()

    tasks = rows(args.inputs)
    refs = rows(args.references)
    preds = rows(args.predictions)

    overall = metric(refs, preds, tasks)

    by_rule: dict[str, list[dict]] = {}
    for ref in refs:
        key = f"{ref['rule_id']}@{ref['rule_version']}" if ref["rule_id"] == "B001" else ref["rule_id"]
        by_rule.setdefault(key, []).append(ref)

    per_rule = {}
    for name, group in sorted(by_rule.items()):
        ids = {ref["audit_unit_id"] for ref in group}
        subset = [p for p in preds if p.get("audit_unit_id") in ids]
        per_rule[name] = metric(group, subset, tasks)

    print("=" * 78)
    print("O2 local diagnostic  (protocol 1.3.1, organizer arithmetic)")
    print("=" * 78)
    print(fmt_block("OVERALL", overall))
    print("-" * 78)
    for name, m in per_rule.items():
        print(fmt_block(name, m))
    print("-" * 78)
    base_versions = [m["quality"] for k, m in per_rule.items() if k.startswith("B001@")]
    if base_versions:
        base_16 = 16 * sum(base_versions) / len(base_versions)
        print(f"official-style  B001 quality block = {base_16:.2f} / 16  "
              f"(16 x mean Q, contrasts not included)")
    adv = [m["quality"] for k, m in per_rule.items() if k.startswith("R") and m["all"]]
    if adv:
        print(f"official-style  advanced block      = {16 * sum(adv) / len(adv):.2f} / 16 "
              f"(only over {len(adv)} rules present here; official set has 60)")
    print("-" * 78)

    failed = [(uid, overall["outcomes"][uid], overall["issues"].get(uid))
              for uid, ref in ((r["audit_unit_id"], r) for r in refs)
              if overall["outcomes"].get(uid) != ref["label"]]
    print(f"units not matching gold label: {len(failed)}")
    for uid, outcome, issues in failed[: args.top]:
        print(f"  {uid}  got={outcome}  issues={issues}")

    if overall["issues"]:
        print(f"contract issues: {len(overall['issues'])} unit(s)")

    report = {"overall": overall, "per_rule": per_rule}
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"report written: {args.out}")

    return 0 if overall["invalid"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
