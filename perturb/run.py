"""跑扰动集并出对照表：原始 vs 三种扰动。

    python perturb/run.py            # 全部变体
    python perturb/run.py rotate     # 只跑一个

缓存与正式推理一致（按图片字节），所以同一变体重跑不花钱。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "vendor" / "protocol"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from audit.commands.infer import infer  # noqa: E402
from audit.config import load_env  # noqa: E402
from audit.perceive.vlm import from_env  # noqa: E402
from quality import metric  # noqa: E402

DEV = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集"
DATA = ROOT / "perturb" / "data"


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def score(inputs: Path, refs: Path, preds: Path) -> dict:
    tasks = rows(inputs)
    gold = rows(refs)
    ids = {g["audit_unit_id"] for g in gold}
    pred_rows = [p for p in rows(preds) if p.get("audit_unit_id") in ids]
    m = metric(gold, pred_rows, tasks)
    by_version = {}
    for v in ("3.0", "3.1"):
        sub = [g for g in gold if g["rule_version"] == v]
        if sub:
            by_version[v] = metric(sub, pred_rows, tasks)

    by_id = {p["audit_unit_id"]: p for p in pred_rows}
    counts = {"pass": 0, "reject": 0, "ambiguous": 0}
    confident_wrong = 0
    for g in gold:
        p = by_id.get(g["audit_unit_id"])
        if not p:
            continue
        label = p.get("label")
        if label in counts:
            counts[label] += 1
        if label in ("pass", "reject") and (label != g["label"] or p.get("applicability") != g["applicability"]):
            confident_wrong += 1
    return {"all": m, "by_version": by_version, "label_counts": counts,
            "confident_wrong": confident_wrong}


def line(name: str, s: dict) -> str:
    m = s["all"]
    q = " - " if m["quality"] is None else f"{m['quality']:.3f}"
    v30 = s["by_version"].get("3.0", {}).get("quality")
    v31 = s["by_version"].get("3.1", {}).get("quality")
    fmt = lambda x: " - " if x is None else f"{x:.3f}"  # noqa: E731
    c = s.get("label_counts", {})
    flag = f"  <<< {m['error']} 次执行失败，本行不可用于结论" if m["error"] else ""
    return (f"{name:<8} Q={q} A={fmt(m['accuracy'])} 3.0={fmt(v30)} 3.1={fmt(v31)}  "
            f"pass={c.get('pass', 0):<2} reject={c.get('reject', 0):<2} ambiguous={c.get('ambiguous', 0):<2} "
            f"confident_wrong={s.get('confident_wrong', 0)} invalid={m['invalid']}{flag}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("variants", nargs="*", default=None)
    args = ap.parse_args()

    load_env(ROOT / ".env")
    build = ROOT / "build"
    results = {}

    for p in (ROOT / "out" / "pred-vlm4.jsonl", ROOT / "out" / "pred-vlm3.jsonl"):
        if p.exists():
            baseline_pred = p
            break
    else:
        baseline_pred = ROOT / "out" / "pred-vlm4.jsonl"
    if baseline_pred.exists():
        base_refs = [g for g in rows(DEV / "references" / "audit_gold.jsonl") if g["rule_id"] == "B001"]
        base_ids = {g["audit_unit_id"] for g in base_refs}
        base_tasks = [t for t in rows(DEV / "inputs" / "audit_inputs.jsonl")
                      if t["audit_unit_id"] in base_ids]
        tmp = ROOT / "perturb" / "out" / "_baseline_inputs.jsonl"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in base_tasks),
                       encoding="utf-8")
        tmp_refs = ROOT / "perturb" / "out" / "_baseline_refs.jsonl"
        tmp_refs.write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in base_refs),
                            encoding="utf-8")
        results["original"] = score(tmp, tmp_refs, baseline_pred)

    names = args.variants or sorted(p.name for p in DATA.iterdir() if p.is_dir())
    for name in names:
        base = DATA / name
        preds = ROOT / "perturb" / "out" / f"pred-{name}.jsonl"
        preds.parent.mkdir(parents=True, exist_ok=True)
        perceiver = from_env(base / "inputs", cache_dir=ROOT / "out" / "cache")
        infer(base / "inputs" / "audit_inputs.jsonl", build, preds,
              perceiver=perceiver, data_root=base / "inputs")
        results[name] = score(base / "inputs" / "audit_inputs.jsonl",
                              base / "references" / "audit_gold.jsonl", preds)

    print("\n" + "=" * 96)
    print("robustness check  (same rules, same metadata, same labels; only pixels changed)")
    print("=" * 96)
    for name, s in results.items():
        print(line(name, s))
    print("-" * 96)
    base_q = results.get("original", {}).get("all", {}).get("quality")
    for name, s in results.items():
        if name == "original" or base_q in (None, 0):
            continue
        if s["all"]["error"] or s["all"]["missing"]:
            print(f"  {name:<8} skip: run had execution failures, data not trustworthy")
            continue
        q = s["all"]["quality"]
        drop = (base_q - q) / base_q * 100 if q is not None else float("nan")
        print(f"  {name:<8} Q drop = {drop:+.1f}%  (confident_wrong={s.get('confident_wrong', 0)})")

    out = ROOT / "perturb" / "report.json"
    merged = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    merged.update(results)
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
