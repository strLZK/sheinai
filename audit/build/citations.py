"""条款索引：把总则/补充/单条规则切成可引用的条款，并冻结哈希。

引用只允许指向这里存在的条目；模型不参与生成引文。
"""
from __future__ import annotations

import hashlib
import re

NUMBERED = re.compile(r"(?m)^\s*(\d+)[.、]\s*")


def _hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def split_paragraphs(text: str) -> list[str]:
    chunks = [c.strip() for c in re.split(r"\n\s*\n", text or "")]
    return [c for c in chunks if c]


def split_numbered(text: str) -> list[str]:
    """按 `1.` `2.` 切分复合规则（B001 有 6 项）。"""
    matches = list(NUMBERED.finditer(text))
    if len(matches) < 2:
        return []
    out = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        out.append(text[m.end():end].strip())
    return [c for c in out if c]


def build_index(general: str, supplement: str, rules: list[dict]) -> dict:
    index: dict[str, dict] = {}

    def add(cite: str, source: str, version: str, text: str) -> None:
        text = text.strip()
        if text:
            index[cite] = {"source": source, "version": version, "text": text, "sha256": _hash(text)}

    for i, chunk in enumerate(split_paragraphs(general), 1):
        add(f"总则@3.0#{i}", "规则总则", "3.0", chunk)
    for i, chunk in enumerate(split_paragraphs(supplement), 1):
        add(f"补充@3.0#{i}", "规则口径补充", "3.0", chunk)
    for r in rules:
        items = split_numbered(r.get("rule_text", "")) or [r.get("rule_text", "")]
        for i, item in enumerate(items, 1):
            add(f"{r['rule_id']}@{r['version']}#{i}", r["rule_id"], r["version"], item)
    return index


def resolve(index: dict, cite: str | None) -> str:
    if cite and cite in index:
        return index[cite]["text"]
    return ""
