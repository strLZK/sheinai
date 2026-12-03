"""生成绑定当前基线的本地演示反馈；不是主办方意见。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit.version.artifacts import path_digest, read_jsonl, write_json, write_jsonl


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--inputs", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    task = next((row for row in read_jsonl(Path(args.inputs))
                 if row.get("rule_id") == "B001" and row.get("rule_version") == "3.0"), None)
    if task is None:
        raise SystemExit("输入中没有 B001@3.0 审核单元")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "demo-feedback.json", {
        "schema_version": "1.3.1", "feedback_id": "local-demo-not-organizer",
        "base_artifact_sha256": path_digest(Path(args.base)),
        "items": [{"packet_id": "local-demo", "audit_unit_id": task["audit_unit_id"],
                   "teacher_proposal": "演示建议：请核查型号归一化是否遵守指定规则。",
                   "teacher_source": "local_demo_not_organizer"}],
    })
    write_jsonl(out / "demo-repair-input.jsonl", [task])
    print(f"已生成本地演示反馈和对应题目：{out}")


if __name__ == "__main__":
    main()
