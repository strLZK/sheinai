"""打包提交物：源码 + 可执行产物 + 结果 + 报告 + 台账。

    python tools/package.py [--out 提交包-能跑就行队.zip]

刻意排除：.env、缓存、运行态目录、扰动图片（体积大且可重建）。
"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

INCLUDE_DIRS = ["audit", "plugins", "ui", "eval", "vendor", "tests", "tools", "docs"]
INCLUDE_FILES = [
    "app.py", "README.md", "requirements.txt", "model.config.json", ".env.example", ".gitignore",
]
# 产物与结果（不含缓存与运行态）
INCLUDE_GLOBS = [
    ("build", "**/*.json"),
    ("out", "pred-final.jsonl"),
    ("out", "pred-final.jsonl.trace.jsonl"),
    ("out", "ann.jsonl"),
    ("out", "ann.jsonl.trace.jsonl"),
    ("out", "ann.jsonl.errors.json"),
    ("eval", "reports/*.json"),
    ("perturb", "report.json"),
    ("提交报告", "*.pdf"),
    ("提交报告", "*.docx"),
    ("提交报告", "*.csv"),
]
EXCLUDE_PARTS = {"__pycache__", ".idea", ".git", "versions", "runs", "jobs", "cache", "data", "history"}


def allowed(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in EXCLUDE_PARTS for part in rel.parts):
        return False
    if rel.name in {".env", "state.json"}:
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "提交包-能跑就行队.zip"))
    ap.add_argument("--final", action="store_true", help="正式提交前检查预测、标注、轨迹与评估报告")
    args = ap.parse_args()

    files: list[Path] = []
    for name in INCLUDE_DIRS:
        base = ROOT / name
        if not base.exists():
            continue
        files.extend(p for p in base.rglob("*") if p.is_file() and allowed(p))
    for name in INCLUDE_FILES:
        p = ROOT / name
        if p.exists():
            files.append(p)
    for folder, pattern in INCLUDE_GLOBS:
        base = ROOT / folder
        if base.exists():
            files.extend(p for p in base.glob(pattern) if p.is_file() and allowed(p))

    required = [ROOT / name for name in INCLUDE_FILES]
    required += [ROOT / "build" / "artifact_manifest.json",
                 ROOT / "提交报告" / "60条建设台账.csv",
                 ROOT / "docs" / "governance" / "B001@3.0.json",
                 ROOT / "docs" / "governance" / "B001@3.1.json"]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    if args.final:
        final_files = ["out/pred-final.jsonl", "out/pred-final.jsonl.trace.jsonl",
                       "out/ann.jsonl", "out/ann.jsonl.trace.jsonl"]
        missing.extend(name for name in final_files if not (ROOT / name).is_file())
        reports = ROOT / "eval" / "reports"
        if not reports.exists() or not any(reports.glob("*.json")):
            missing.append("eval/reports/*.json")
    if missing:
        raise SystemExit("打包失败，缺少必需文件：" + "、".join(missing))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(set(files)):
            zf.write(p, p.relative_to(ROOT).as_posix())

    size = out.stat().st_size / 1024 / 1024
    print(f"packed {len(set(files))} files -> {out.name} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
