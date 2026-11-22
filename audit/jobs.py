"""可续跑的批量任务状态机。

每条任务的状态独立落盘（state.json），结果按行追加（predictions.jsonl）：
  * 停止：主循环在单元之间检查 stop 事件，已完成的记录不丢
  * 续跑：按 done 集合跳过，剩余的继续
  * 进程被杀：下次用同一 job 目录打开即可续跑（不依赖内存）

    job = Job.open(root)          # 新建或恢复
    job.mark(uid, "done")
    job.counts()                  # {"total":n,"done":x,"pending":y,"error":z}
"""
from __future__ import annotations

import json
import time
from pathlib import Path


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class Job:
    def __init__(self, root: Path, kind: str, items: list[str] | None = None):
        self.root = Path(root)
        self.state_path = self.root / "state.json"
        self.out_path = self.root / "results.jsonl"
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        else:
            if not items:
                raise ValueError("new job needs items")
            self.root.mkdir(parents=True, exist_ok=True)
            self.state = {
                "job_id": self.root.name,
                "kind": kind,
                "created": time.time(),
                "status": "pending",
                "items": [{"id": i, "status": "pending"} for i in items],
            }
            self._save()

    # ---- 持久化 ----

    def _save(self) -> None:
        self.state["updated"] = time.time()
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    def mark(self, item_id: str, status: str, note: str = "") -> None:
        for item in self.state["items"]:
            if item["id"] == item_id:
                item["status"] = status
                item["note"] = note
                item["at"] = time.time()
                break
        self._save()

    def set_status(self, status: str) -> None:
        self.state["status"] = status
        self._save()

    # ---- 查询 ----

    def done_ids(self) -> set[str]:
        return {i["id"] for i in self.state["items"] if i["status"] == "done"}

    def pending_ids(self) -> list[str]:
        return [i["id"] for i in self.state["items"] if i["status"] in ("pending", "running")]

    def counts(self) -> dict:
        c = {"total": len(self.state["items"]), "done": 0, "pending": 0, "error": 0}
        for item in self.state["items"]:
            if item["status"] == "done":
                c["done"] += 1
            elif item["status"] == "error":
                c["error"] += 1
            else:
                c["pending"] += 1
        c["status"] = self.state.get("status", "pending")
        c["kind"] = self.state.get("kind")
        c["job_id"] = self.state.get("job_id")
        return c

    # ---- 恢复 ----

    @classmethod
    def open(cls, root: Path) -> "Job":
        root = Path(root)
        if not (root / "state.json").exists():
            raise FileNotFoundError(f"no job at {root}")
        return cls(root, kind="")
