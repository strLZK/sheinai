"""打包可复现的源码、规则产物与公开集预测结果。

    python tools/package.py [--out sheinai-r021-r050-clean.zip]

排除密钥、缓存、trace、旧实验结果、旧版报告和官方资料包。
"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

INCLUDE_DIRS = ["audit", "plugins", "ui", "eval", "vendor", "tests", "tools", "perturb"]
INCLUDE_FILES = [
    "app.py", "README.md", "CHANGES_R021_R050.md", "requirements.txt",
    "model.config.json", ".env.example", ".gitignore",
]
INCLUDE_GLOBS = [
    ("build", "**/*.json"),
    ("out", "pred-public-64.jsonl"),
]
EXCLUDE_PARTS = {"__pycache__", ".idea", ".git", "versions", "runs", "jobs",
                 "cache", "data", "reports"}


def allowed(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in EXCLUDE_PARTS for part in rel.parts):
        return False
    if rel.name in {".env", "state.json", "report.json"} or rel.name.endswith(".trace.jsonl"):
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "sheinai-r021-r050-clean.zip"))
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
