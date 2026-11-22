"""反答案映射闸门：决策代码里不允许出现“具体答案”或“可用作旁路的标识”。

被判违规的四类东西：
1. 具体材料编号 / 具体型号（如 QLAB-753826、EDU-753）——答案本身。
2. 实体 ID 字面量（u…/s…/m… 开头的长十六进制）——官方明确只用于定位，不得据以推断。
3. 决策代码里读取 sample_id / audit_unit_id 并参与分支——等价于按样本打补丁。
4. 决策代码里触碰 references / audit_gold ——读答案。

允许的常量只有“格式”与“阈值”：QLAB-[0-9]{6}、100/80 这类来自规则原文的东西。

    python -m unittest tests.test_no_answer_mapping -v
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = [ROOT / "audit"]
DECISION_DIRS = [ROOT / "audit" / "engine", ROOT / "audit" / "build" / "policies.py"]

PATTERNS = [
    (re.compile(r"\bQLAB-\d{6}\b"), "具体材料编号字面量"),
    (re.compile(r"\bEDU-\d{3}\b"), "具体型号字面量"),
    (re.compile(r"\b[usm][0-9a-f]{20,}\b"), "实体 ID 字面量"),
    (re.compile(r"\b(audit_gold|reference_predictions|annotation_gold)\b"), "读取参考答案"),
    (re.compile(r"references[/\\]"), "读取参考答案目录"),
]

DECISION_ONLY = [
    (re.compile(r"\bsample_id\b"), "决策代码读取 sample_id"),
    (re.compile(r"\baudit_unit_id\b"), "决策代码读取 audit_unit_id"),
]


def py_files(root: Path):
    if root.is_file():
        yield root
        return
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        yield path


class NoAnswerMapping(unittest.TestCase):
    def test_no_concrete_answers(self):
        hits = []
        for root in SCAN_ROOTS:
            for path in py_files(root):
                text = path.read_text(encoding="utf-8")
                for lineno, line in enumerate(text.splitlines(), 1):
                    for pattern, why in PATTERNS:
                        if pattern.search(line):
                            hits.append(f"{path.relative_to(ROOT)}:{lineno}: {why} -> {line.strip()}")
        self.assertEqual(hits, [], "决策代码出现答案字面量或答案文件：" + "\n".join(hits))

    def test_decision_code_ignores_entity_ids(self):
        hits = []
        for root in DECISION_DIRS:
            for path in py_files(root):
                text = path.read_text(encoding="utf-8")
                for lineno, line in enumerate(text.splitlines(), 1):
                    for pattern, why in DECISION_ONLY:
                        if pattern.search(line):
                            hits.append(f"{path.relative_to(ROOT)}:{lineno}: {why} -> {line.strip()}")
        self.assertEqual(hits, [], "判定层不得按样本/单元 ID 分支：" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
