"""中断恢复：停止后已完成记录不丢，续跑不重复、不重做。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.commands.infer import infer  # noqa: E402
from audit.jobs import Job, read_jsonl  # noqa: E402
from audit.perceive.base import NullPerceiver  # noqa: E402

KIT = Path(os.environ["O2_KIT_DIR"]) if os.environ.get("O2_KIT_DIR") else (ROOT / "O2_AI商品审核官_资料包")
DEV = KIT / "03_公开开发集" / "inputs"
BUILD = ROOT / "build"


def _synthetic_tasks() -> list[dict]:
    return [
        {
            "audit_unit_id": f"u_synth_{i}",
            "sample_id": f"s_synth_{i}",
            "rule_id": "B001",
            "rule_version": "3.0",
            "review_date": "2029-07-12",
            "metadata": {"market": "Q", "category": "桌面灯", "power_mode": "可充电",
                         "declared_model": "EDU-100", "package_longest_edge_mm": 90},
            "materials": [{"material_id": f"m_{i}", "role": "package_photos",
                           "relative_path": f"m_{i}.png", "media_type": "image/png", "page_index": 1}],
        }
        for i in range(1, 4)
    ]


class StopAfterFirst(NullPerceiver):
    """第一个单元处理完后触发 stop，模拟“跑到一半被中断”。"""

    def __init__(self, stop: threading.Event):
        self.stop = stop
        self.calls = 0

    def read(self, task, policy):
        self.calls += 1
        result = super().read(task, policy)
        self.stop.set()
        return result


class JobResume(unittest.TestCase):
    def setUp(self):
        if not BUILD.exists():
            self.skipTest("build/ 不存在")
        inputs_file = DEV / "audit_inputs.jsonl"
        if inputs_file.exists():
            tasks = [json.loads(x) for x in inputs_file.read_text(encoding="utf-8").splitlines() if x.strip()]
            self.tasks = tasks[:3]
        else:
            self.tasks = _synthetic_tasks()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.input = self.root / "input.jsonl"
        self.input.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in self.tasks), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_stop_then_resume(self):
        job = Job(self.root / "job", "infer", [t["audit_unit_id"] for t in self.tasks])
        stop = threading.Event()
        infer(self.input, BUILD, job.out_path, perceiver=StopAfterFirst(stop), data_root=DEV,
              job=job, stop=stop)
        job.set_status("stopped")

        first = read_jsonl(job.out_path)
        counts = job.counts()
        self.assertEqual(len(first), 1, "中断后只应保留已完成的 1 条")
        self.assertEqual(counts["done"], 1)
        self.assertEqual(counts["pending"], 2)

        # 模拟进程重启：只用磁盘状态恢复
        resumed = Job.open(self.root / "job")
        stop2 = threading.Event()
        infer(self.input, BUILD, resumed.out_path, perceiver=NullPerceiver(), data_root=DEV,
              job=resumed, stop=stop2)
        resumed.set_status("done")

        rows = read_jsonl(resumed.out_path)
        ids = [r["audit_unit_id"] for r in rows]
        self.assertEqual(len(rows), 3, "续跑后应补齐全部单元")
        self.assertEqual(len(set(ids)), 3, "不得出现重复输出")
        self.assertEqual(resumed.counts()["done"], 3)

    def test_resume_is_idempotent(self):
        job = Job(self.root / "job2", "infer", [t["audit_unit_id"] for t in self.tasks])
        stop = threading.Event()
        infer(self.input, BUILD, job.out_path, perceiver=NullPerceiver(), data_root=DEV,
              job=job, stop=stop)
        before = read_jsonl(job.out_path)
        infer(self.input, BUILD, job.out_path, perceiver=NullPerceiver(), data_root=DEV,
              job=job, stop=threading.Event())
        after = read_jsonl(job.out_path)
        self.assertEqual(len(before), 3)
        self.assertEqual(len(after), 3, "全部完成后再次续跑不应追加")

    def test_bad_input_record_is_isolated(self):
        bad = {"audit_unit_id": "u_bad", "rule_id": "B001", "rule_version": "3.0"}  # 缺必填字段
        mixed = [self.tasks[0], bad, self.tasks[1]]
        mixed_in = self.root / "mixed.jsonl"
        mixed_in.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in mixed), encoding="utf-8")
        out_path = self.root / "mixed_out.jsonl"

        infer(mixed_in, BUILD, out_path, perceiver=NullPerceiver(), data_root=DEV)
        rows = read_jsonl(out_path)
        self.assertEqual(len(rows), 3, "坏记录不应阻断后续合法记录")
        self.assertEqual(rows[0]["execution_status"], "completed")
        self.assertEqual(rows[1]["audit_unit_id"], "u_bad")
        self.assertEqual(rows[1]["execution_status"], "error")
        self.assertEqual(rows[1]["error_code"], "invalid_input")
        self.assertIsNone(rows[1]["label"])
        self.assertEqual(rows[2]["execution_status"], "completed")

    def test_invalid_prediction_is_isolated(self):
        from unittest.mock import patch

        out_path = self.root / "bad_pred_out.jsonl"
        calls = {"n": 0}
        from audit.commands import infer as infer_mod
        real_predict = infer_mod.predict

        def flaky_predict(task, entry, perceiver):
            calls["n"] += 1
            if calls["n"] == 2:
                return ({
                    "execution_status": "completed",
                    "label": "not_a_valid_label",
                    "applicability": "applicable",
                    "reason_code": "bad",
                    "reason": "bad",
                    "evidence": [],
                }, {})
            return real_predict(task, entry, perceiver)

        with patch.object(infer_mod, "predict", side_effect=flaky_predict):
            infer(self.input, BUILD, out_path, perceiver=NullPerceiver(), data_root=DEV)
        rows = read_jsonl(out_path)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["execution_status"], "completed")
        self.assertEqual(rows[1]["execution_status"], "error")
        self.assertEqual(rows[1]["error_code"], "invalid_prediction")
        self.assertIsNone(rows[1]["label"])
        self.assertEqual(rows[2]["execution_status"], "completed")

    def test_cli_resume_retries_error_twice_then_finalizes(self):
        class FailUnit2(NullPerceiver):
            def __init__(self, target_uid: str):
                self.target_uid = target_uid
                self.calls: dict[str, int] = {}

            def read(self, task, policy):
                uid = task["audit_unit_id"]
                self.calls[uid] = self.calls.get(uid, 0) + 1
                if uid == self.target_uid:
                    raise RuntimeError("transient_boom")
                return super().read(task, policy)

        out_path = self.root / "cli_resume.jsonl"
        target_uid = self.tasks[1]["audit_unit_id"]
        perceiver = FailUnit2(target_uid)

        # 第 1 次运行：u2 失败（1 次），u1/u3 成功
        s1 = infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        self.assertEqual(s1["processed"], 3)
        self.assertEqual(perceiver.calls[target_uid], 1)

        # 续跑 1（第 1 次重试）：只重跑 u2，仍失败，且不产生重复行
        s2 = infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        self.assertEqual(s2["processed"], 1)
        self.assertEqual(perceiver.calls[target_uid], 2)
        rows2 = read_jsonl(out_path)
        self.assertEqual(len(rows2), 3)
        self.assertEqual(len({r["audit_unit_id"] for r in rows2}), 3)

        # 续跑 2（第 2 次重试）：只重跑 u2，仍失败（累计 3 次 = 初始 1 + 重试 2）
        s3 = infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        self.assertEqual(s3["processed"], 1)
        self.assertEqual(perceiver.calls[target_uid], 3)

        # 续跑 3：已耗尽 2 次重试，视作已完成，不再重试，保留 error 行
        s4 = infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        self.assertEqual(s4["processed"], 0)
        self.assertEqual(perceiver.calls[target_uid], 3)
        rows4 = read_jsonl(out_path)
        self.assertEqual(len(rows4), 3)
        by_id = {r["audit_unit_id"]: r for r in rows4}
        self.assertEqual(by_id[target_uid]["execution_status"], "error")
        self.assertEqual(perceiver.calls[self.tasks[0]["audit_unit_id"]], 1)
        self.assertEqual(perceiver.calls[self.tasks[2]["audit_unit_id"]], 1)

    def test_cli_resume_replaces_error_when_retry_succeeds(self):
        class FlakyUnit2(NullPerceiver):
            def __init__(self, target_uid: str):
                self.target_uid = target_uid
                self.attempts = 0

            def read(self, task, policy):
                if task["audit_unit_id"] == self.target_uid:
                    self.attempts += 1
                    if self.attempts == 1:
                        raise RuntimeError("temporary_failure")
                return super().read(task, policy)

        out_path = self.root / "cli_recover.jsonl"
        target_uid = self.tasks[1]["audit_unit_id"]
        perceiver = FlakyUnit2(target_uid)

        infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        infer(self.input, BUILD, out_path, perceiver=perceiver, data_root=DEV, resume=True)
        rows = read_jsonl(out_path)
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({r["audit_unit_id"] for r in rows}), 3)
        self.assertTrue(all(r["execution_status"] == "completed" for r in rows))


if __name__ == "__main__":
    unittest.main()
