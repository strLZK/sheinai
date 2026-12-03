"""插件子进程入口：隔离运行、不做任何业务修改。

    python -m audit.plugin_runner plugins.conclusion:evaluate inputs.jsonl outputs.jsonl refs.jsonl report.json
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rows(path: str) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str]) -> int:
    if len(argv) < 5:
        print("usage: plugin_runner module:function inputs outputs references out [--scope-inputs] [--artifacts DIR]", file=sys.stderr)
        return 2
    target, inputs_p, outputs_p, refs_p, out_p = argv[:5]
    options = argv[5:]
    scope_inputs = "--scope-inputs" in options
    artifact_dir = None
    if "--artifacts" in options:
        index = options.index("--artifacts")
        if index + 1 >= len(options):
            return 2
        artifact_dir = options[index + 1]
    if sorted(options) != sorted((["--scope-inputs"] if scope_inputs else []) +
                                 (["--artifacts", artifact_dir] if artifact_dir is not None else [])):
        return 2
    module_name, _, func_name = target.partition(":")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    try:
        module = importlib.import_module(module_name)
        func = getattr(module, func_name or "evaluate")
        context = {"schema_version": "1.3.1", "purpose": "public_development"}
        if artifact_dir is not None:
            context["artifact_dir"] = artifact_dir
        inputs = rows(inputs_p)
        references = rows(refs_p)
        if scope_inputs:
            wanted = {item.get("audit_unit_id") for item in inputs}
            references = [item for item in references if item.get("audit_unit_id") in wanted]
            if inputs and not references:
                raise ValueError("no_reference_for_selected_run")
            context["reference_scope"] = "selected_inputs"
        report = func(inputs, rows(outputs_p), references, context)
        if not isinstance(report, dict):
            raise TypeError("plugin must return a dict")
        for key in ("plugin_id", "plugin_version", "input_schema_version", "metrics", "diagnostics", "errors"):
            report.setdefault(key, [] if key in ("diagnostics", "errors") else None)
    except Exception as exc:  # noqa: BLE001
        report = {
            "plugin_id": module_name,
            "plugin_version": "unknown",
            "input_schema_version": "1.3.1",
            "metrics": {},
            "diagnostics": [],
            "errors": [f"{type(exc).__name__}: {exc}"],
        }
    Path(out_p).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
