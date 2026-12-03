"""UI selected-run evaluation must use only matching public references."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit.plugin_runner import main


class PluginRunScopeTests(unittest.TestCase):
    def test_scoped_references_match_selected_input_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = root / "inputs.jsonl"
            outputs = root / "outputs.jsonl"
            references = root / "references.jsonl"
            report = root / "report.json"
            inputs.write_text('{"audit_unit_id":"u1"}\n', encoding="utf-8")
            outputs.write_text("", encoding="utf-8")
            references.write_text(
                '{"audit_unit_id":"u1"}\n{"audit_unit_id":"u2"}\n', encoding="utf-8")
            with patch("plugins.conclusion.evaluate", return_value={"metrics": {}, "errors": []}) as plugin:
                status = main(["plugins.conclusion:evaluate", str(inputs), str(outputs),
                               str(references), str(report), "--scope-inputs"])
            self.assertEqual(status, 0)
            self.assertEqual([r["audit_unit_id"] for r in plugin.call_args.args[2]], ["u1"])
            self.assertEqual(plugin.call_args.args[3]["reference_scope"], "selected_inputs")

    def test_scoped_run_without_references_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = root / "inputs.jsonl"
            outputs = root / "outputs.jsonl"
            references = root / "references.jsonl"
            report = root / "report.json"
            inputs.write_text('{"audit_unit_id":"u1"}\n', encoding="utf-8")
            outputs.write_text("", encoding="utf-8")
            references.write_text('{"audit_unit_id":"u2"}\n', encoding="utf-8")
            status = main(["plugins.conclusion:evaluate", str(inputs), str(outputs),
                           str(references), str(report), "--scope-inputs"])
            self.assertEqual(status, 0)
            self.assertIn("no_reference_for_selected_run", json.loads(report.read_text(encoding="utf-8"))["errors"][0])

    def test_evidence_uses_selected_artifact_citations(self):
        from plugins.evidence import _load_citations
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "engine" / "citations.json"
            path.parent.mkdir()
            path.write_text('{"R001@3.0#1":{"text":"候选版本原文"}}', encoding="utf-8")
            self.assertEqual(_load_citations({"artifact_dir": str(root)})["R001@3.0#1"]["text"],
                             "候选版本原文")


if __name__ == "__main__":
    unittest.main()
