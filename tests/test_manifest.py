"""A changed rule artifact must not run under its original manifest hash."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.compile_rules import build  # noqa: E402
from audit.commands.infer import infer, load_manifest  # noqa: E402
from audit.protocol import ContractError  # noqa: E402


class ManifestIntegrity(unittest.TestCase):
    def test_modified_rule_file_stops_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rules = root / "rules.jsonl"
            rules.write_text(json.dumps({"rule_id": "B001", "version": "3.0",
                                         "rule_text": "test rule"}) + "\n", encoding="utf-8")
            config = root / "config.json"
            config.write_text("{}", encoding="utf-8")
            artifacts = root / "build"
            manifest = build(rules, config, artifacts, model_config=root / "no-model.json")

            self.assertIn("B001@3.0", load_manifest(artifacts))
            target = artifacts / manifest["entries"][0]["path"]
            target.write_bytes(target.read_bytes() + b" ")  # Valid JSON, different bytes.

            with self.assertRaisesRegex(ContractError, "manifest sha256 mismatch.*B001@3.0"):
                load_manifest(artifacts)

            inputs = root / "inputs.jsonl"
            inputs.write_text("", encoding="utf-8")
            output = root / "predictions.jsonl"
            with self.assertRaisesRegex(ContractError, "manifest sha256 mismatch.*B001@3.0"):
                infer(inputs, artifacts, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
