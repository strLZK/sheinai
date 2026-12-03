"""evaluate：在独立子进程中运行插件，超时即记录，输入只读校验。

一个插件失败不影响另一个；报告字段按协议：plugin_id / plugin_version /
input_schema_version / metrics / diagnostics / errors。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from audit.protocol import ContractError
from audit.version.artifacts import write_json


def _digest(path: Path) -> str:
    import hashlib

    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(plugin: str, inputs: Path, outputs: Path, references: Path, out: Path,
             timeout: float | None = None, root: Path | None = None,
             scope_inputs: bool = False, artifact_dir: Path | None = None) -> dict:
    root = root or Path(__file__).resolve().parents[2]
    timeout = timeout or float(os.environ.get("PLUGIN_TIMEOUT_SECONDS", "300"))
    before = {p: _digest(p) for p in (inputs, outputs, references)}

    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.json"
        cmd = [sys.executable, "-m", "audit.plugin_runner", plugin,
               str(inputs), str(outputs), str(references), str(report_path)]
        if scope_inputs:
            cmd.append("--scope-inputs")
        if artifact_dir is not None:
            cmd.extend(("--artifacts", str(artifact_dir)))
        try:
            proc = subprocess.run(cmd, cwd=str(root), timeout=timeout, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            report = {
                "plugin_id": plugin,
                "plugin_version": "unknown",
                "input_schema_version": "1.3.1",
                "metrics": {},
                "diagnostics": [],
                "errors": ["plugin_timeout"],
            }
            write_json(out, report)
            return report

        if proc.returncode != 0 or not report_path.exists():
            detail = (proc.stderr or proc.stdout or "").strip()[:400]
            report = {
                "plugin_id": plugin,
                "plugin_version": "unknown",
                "input_schema_version": "1.3.1",
                "metrics": {},
                "diagnostics": [],
                "errors": [f"plugin_failed: {detail}"],
            }
        else:
            report = json.loads(report_path.read_text(encoding="utf-8"))

    after = {p: _digest(p) for p in (inputs, outputs, references)}
    if before != after:
        report.setdefault("errors", []).append("input_mutated_by_plugin")
        report.setdefault("diagnostics", []).append({"note": "插件修改了输入或真值文件，已记录"})

    for key, default in (("metrics", {}), ("diagnostics", []), ("errors", [])):
        report.setdefault(key, default)
    for key in ("plugin_id", "plugin_version", "input_schema_version"):
        if not report.get(key):
            raise ContractError(f"plugin report missing {key}")
    write_json(out, report)
    return report
