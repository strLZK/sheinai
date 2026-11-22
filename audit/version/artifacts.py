"""产物哈希与版本标识。

约定：
- `artifact_version` = 规则载荷（不含自身版本字段）的规范化 JSON 的 sha256 前 16 位，
  由内容决定，天然满足“同一规则同一版本同一产物”。
- `artifact_manifest.json` 里每项 `sha256` 是该 path 的实际字节摘要（文件或目录），
  供组织方核对“声明的版本 == 实际执行的产物”。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from audit import protocol  # noqa: F401  (确保 vendor 在 sys.path 上)
from artifact_hash import path_digest  # noqa: E402


def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_version(payload) -> str:
    return hashlib.sha256(canonical_bytes(payload)).hexdigest()[:16]


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )


def read_jsonl(path: Path) -> list[dict]:
    out = []
    for lineno, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
    return out


def manifest_entry(rule_id: str, rule_version: str, artifact_version: str, path: str, root: Path):
    return {
        "rule_id": rule_id,
        "rule_version": rule_version,
        "artifact_version": artifact_version,
        "path": path,
        "sha256": path_digest(root / path),
    }
