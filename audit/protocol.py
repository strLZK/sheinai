"""项目中所有对官方协议的引用都走这里。

vendor/protocol 是官方校验工具的逐字节拷贝，禁止修改；
所有命令的出入参校验、指标计算都以它为准。
"""
from __future__ import annotations

import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "protocol"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

from contracts import (  # noqa: E402,F401
    ContractError,
    annotation_errors,
    input_errors,
    prediction_errors,
    visual_evidence_required,
)
from quality import metric, score_annotations  # noqa: E402,F401

PROTOCOL_VERSION = "1.3.1"

__all__ = [
    "ContractError",
    "annotation_errors",
    "input_errors",
    "prediction_errors",
    "visual_evidence_required",
    "metric",
    "score_annotations",
    "PROTOCOL_VERSION",
]
