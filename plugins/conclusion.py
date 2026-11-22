"""结论质量插件：只算指标，不碰真值以外的东西。

签名与官方要求一致：evaluate(inputs, outputs, references, context) -> dict
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "vendor" / "protocol", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from quality import metric  # noqa: E402

METRIC_KEYS = (
    "accuracy", "quality", "machine_review_rate", "machine_accuracy",
    "correct_decisive_coverage", "invalid", "missing", "error", "extraneous",
)


def evaluate(inputs, outputs, references, context):
    report = {
        "plugin_id": "conclusion",
        "plugin_version": "1.0.0",
        "input_schema_version": "1.3.1",
        "metrics": {},
        "diagnostics": [],
        "errors": [],
    }
    try:
        m = metric(references, outputs, inputs)
    except Exception as exc:  # noqa: BLE001 —— 插件失败要如实报告
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        return report
    report["metrics"] = {k: m.get(k) for k in METRIC_KEYS}
    report["diagnostics"].append({
        "note": "accuracy 是 label+applicability 联合正确的比例；label_only_accuracy 不计分",
        "units": m["all"],
    })
    return report
