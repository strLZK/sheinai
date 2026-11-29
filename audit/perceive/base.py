"""感知层接口。

P1 的纯规则阶段只有一个 `NullPerceiver`：它不产生任何事实，
所有需要看图才能确定的项都返回“不可读”，判定树因此落到
applicable + ambiguous（诚实表达“已适用、但证据不足”）。

接 VLM 时新增 `VlmPerceiver`，实现同一个 `read()`，判定树不用改。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

# B001 需要从图中读取的字段名（完整字段行由感知层负责切分）
B001_TAG_FIELDS = ("型号", "材料编号")
B001_CERT_FIELDS = ("材料编号", "覆盖型号", "有效起始日", "有效截止日")


@dataclass(frozen=True)
class ExtractedField:
    material_id: str
    page_index: int
    key: str
    value: str | None
    readable: bool = True
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class Perception:
    fields: list[ExtractedField] = field(default_factory=list)
    # 视觉判断：True / False / None(判不了)
    visual: dict[str, bool | None] = field(default_factory=dict)
    # 明确“读不清”的项，用于与“缺失”区分
    unreadable: set[tuple[str, str]] = field(default_factory=set)
    # 区域完整可见、但确认该字段不存在（→ reject），与不可读严格区分
    absent: set[tuple[str, str]] = field(default_factory=set)
    # 本次感知的调用轨迹（raw / usage / cache_hit / attempts），供 trace 落盘
    meta: dict = field(default_factory=dict)

    def by_key(self, key: str) -> list[ExtractedField]:
        return [f for f in self.fields if f.key == key]

    def values(self, key: str) -> list[ExtractedField]:
        """返回该字段所有可读且非空的抽取结果。"""
        return [f for f in self.fields if f.key == key and f.readable and f.value]

    def get(self, key: str) -> ExtractedField | None:
        hits = self.by_key(key)
        return hits[0] if hits else None

    def done(self, key: str) -> bool:
        f = self.get(key)
        return bool(f and f.readable and f.value)


class Perceiver(Protocol):
    def read(self, task: dict, policy: dict) -> Perception: ...


class NullPerceiver:
    """纯规则阶段的占位：什么都不读，全部标记为不可读。"""

    def read(self, task: dict, policy: dict) -> Perception:
        return Perception(fields=[], visual={k: None for k in ()}, unreadable=set())
