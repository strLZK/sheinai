"""中断恢复：停止后已完成记录不丢，续跑不重复、不重做。"""
from __future__ import annotations

import json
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

DEV = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集" / "inputs"
BUILD = ROOT / "build"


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
        tasks = [json.loads(x) for x in (DEV / "audit_inputs.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        self.tasks = tasks[:3]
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


if __name__ == "__main__":
    unittest.main()
