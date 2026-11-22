"""文本 / 数值 / 日期的统一归一与比较。

依据：规则总则 §3（NFKC、型号忽略大小写与半角空格/连字符、O≠0、I≠1）
以及 B001 对编号格式的约定。
"""
from __future__ import annotations

import datetime as _dt
import re
import unicodedata

MATERIAL_NUMBER_RE = re.compile(r"^QLAB-[0-9]{6}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).strip()


def model_key(text: str) -> str:
    """型号比较键：NFKC → 小写 → 去掉半角空格与半角连字符。

    刻意不做 O/0、I/1 的等价替换。
    """
    s = nfkc(text).lower()
    return s.replace(" ", "").replace("-", "")


def materials_equal(a: str, b: str) -> bool:
    return nfkc(a) == nfkc(b)


def material_number_ok(text: str) -> bool:
    return bool(MATERIAL_NUMBER_RE.match(nfkc(text)))


def parse_date(text: str) -> _dt.date | None:
    s = nfkc(text)
    if not DATE_RE.match(s):
        return None
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        return None


def interval_contains(start: str, end: str, day: str) -> bool | None:
    """闭区间判断。任一端非法 → None（不可判定）。"""
    s, e, d = parse_date(start), parse_date(end), parse_date(day)
    if s is None or e is None or d is None:
        return None
    if s > e:
        return False
    return s <= d <= e
