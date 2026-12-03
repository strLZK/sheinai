"""基线 run vs 候选 run 的正确性比较（独立进程，真值只在这里出现）。

口径与官方 gate 一致：按单元比较“标签 + 适用性是否都对”。
  fixed      基线错、候选对
  new_error  基线对、候选错
  unchanged  两次都对
  both_wrong 两次都错

    python tools/compare_runs.py --inputs ... --references ... \
        --baseline base.jsonl --candidate cand.jsonl --out diff.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "vendor" / "protocol",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from quality import metric  # noqa: E402


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--references", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    tasks = rows(Path(args.inputs))
    refs = rows(Path(args.references))
    base = rows(Path(args.baseline))
    cand = rows(Path(args.candidate))

    def correct_ids(preds: list[dict]) -> set[str]:
        try:
            return set(metric(refs, preds, tasks)["correct_ids"])
        except Exception:  # noqa: BLE001 —— 真值/输入不匹配时如实报告
            return set()

    all_ids = {r["audit_unit_id"] for r in refs}
    base_ids = {r.get("audit_unit_id") for r in base} & all_ids
    cand_ids = {r.get("audit_unit_id") for r in cand} & all_ids
    shared = base_ids & cand_ids
    base_ok, cand_ok = correct_ids(base) & shared, correct_ids(cand) & shared
    fixed = cand_ok - base_ok
    new_error = base_ok - cand_ok
    both_wrong = shared - base_ok - cand_ok
    report = {
        "counts": {
            "total": len(all_ids),
            "compared": len(shared),
            "not_compared": len(all_ids - shared),
            "fixed": len(fixed),
            "new_error": len(new_error),
            "unchanged": len(base_ok & cand_ok),
            "both_wrong": len(both_wrong),
        },
        "detail": {
            "fixed": sorted(fixed)[:50],
            "new_error": sorted(new_error)[:50],
        },
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
