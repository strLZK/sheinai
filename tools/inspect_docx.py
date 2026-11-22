"""打印两份官方模板的结构（段落 + 表格行），用于确定填写位置。"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document

BASE = Path(__file__).resolve().parents[1] / "提交报告"


def dump(path: Path) -> None:
    doc = Document(str(path))
    print("=" * 30, path.name)
    print("-- paragraphs --")
    for i, p in enumerate(doc.paragraphs):
        text = p.text.strip()
        if text:
            print(f"P{i:02d} [{p.style.name}] {text[:80]}")
    print("-- tables --")
    for ti, table in enumerate(doc.tables):
        print(f"T{ti}: rows={len(table.rows)} cols={len(table.columns)}")
        for ri, row in enumerate(table.rows):
            cells = [c.text.strip().replace("\n", " / ")[:40] for c in row.cells]
            print(f"  R{ri}: {cells}")


if __name__ == "__main__":
    files = sys.argv[1:] or [str(p) for p in BASE.glob("*.docx")]
    for f in files:
        dump(Path(f))
