"""打包提交物：把《方案报告》PDF（含前 2 页作品说明单）、《60条建设台账.csv》和 README.md 直接放在压缩包根目录最前面。

    python tools/package.py [--final] [--out 提交包-Token在燃烧.zip]

刻意排除：
  * 提交报告/ 目录（报告与台账已提至根目录，不再重复打包该目录）
  * 单独的《作品说明单》Word 与官方空白模板（方案报告 PDF 前 2 页已包含作品说明单）
  * 《AI 协作记录》（官网单独上传框提交 Word，不混入压缩包）
  * .env、缓存、运行态目录、扰动图片与旧队名遗留文件
"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _pick(*candidates: Path) -> Path:
    for p in candidates:
        if p.is_file():
            return p
    return candidates[0]


MERGED_REPORT_PDF = _pick(
    ROOT / "提交报告" / "方案报告-Token在燃烧-O2.pdf",
    ROOT / "方案报告-Token在燃烧-O2.pdf",
)
LEDGER_CSV = _pick(
    ROOT / "提交报告" / "60条建设台账.csv",
    ROOT / "60条建设台账.csv",
)

INCLUDE_DIRS = ["audit", "plugins", "ui", "eval", "vendor", "tests", "tools", "docs"]
INCLUDE_FILES = [
    "app.py", "README.md", "requirements.txt", "model.config.json", ".env.example", ".gitignore",
]
# 产物与结果（不含缓存、模板、提交报告/ 目录与单独提交的 AI 协作记录）
INCLUDE_GLOBS = [
    ("build", "**/*.json"),
    ("out", "pred-final.jsonl"),
    ("out", "pred-final.jsonl.trace.jsonl"),
    ("out", "ann.jsonl"),
    ("out", "ann.jsonl.trace.jsonl"),
    ("out", "ann.jsonl.errors.json"),
    ("eval", "reports/*.json"),
    ("perturb", "report.json"),
]
EXCLUDE_PARTS = {
    "__pycache__", ".idea", ".git", "versions", "runs", "jobs", "cache", "data", "history", "_assets",
}
# 仅用于本地开发自检与文档编排的脚本（依赖本地资料包或提交报告模板，不打进提交包）
EXCLUDE_REL_PATHS = {
    "tools/check_model.py",
    "tools/inspect_docx.py",
    "tools/make_docs.py",
    "tools/make_figure.py",
    "tools/make_ledger.py",
    "tools/make_report.py",
}


def allowed(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in EXCLUDE_PARTS for part in rel.parts):
        return False
    if rel.as_posix() in EXCLUDE_REL_PATHS:
        return False
    name = rel.name
    if name in {".env", "state.json"}:
        return False
    if "模板" in name or "AI协作记录" in name or "能跑就行队" in name:
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "提交包-Token在燃烧.zip"))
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
    required += [
        MERGED_REPORT_PDF,
        LEDGER_CSV,
        ROOT / "build" / "artifact_manifest.json",
        ROOT / "docs" / "governance" / "B001@3.0.json",
        ROOT / "docs" / "governance" / "B001@3.1.json",
    ]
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

    # 顶层入口文件：方案报告 PDF（含前 2 页作品说明单）、60条建设台账.csv、README.md 直接放根目录最前面
    front_entries: list[tuple[Path, str]] = [
        (MERGED_REPORT_PDF, "方案报告-Token在燃烧-O2.pdf"),
        (LEDGER_CSV, "60条建设台账.csv"),
        (ROOT / "README.md", "README.md"),
    ]

    written_arcnames = {arc for _, arc in front_entries}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src, arcname in front_entries:
            zf.write(src, arcname)
        for p in sorted(set(files)):
            arcname = p.relative_to(ROOT).as_posix()
            if arcname in written_arcnames:
                continue
            written_arcnames.add(arcname)
            zf.write(p, arcname)

    size = out.stat().st_size / 1024 / 1024
    print(f"packed {len(written_arcnames)} files -> {out.name} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
