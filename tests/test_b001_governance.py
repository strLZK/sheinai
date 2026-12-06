"""B001 建设记录必须指向实际冻结的规则和执行文件。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from audit.build.compile_rules import build
from audit.build.governance import build_b001_record


ROOT = Path(__file__).resolve().parents[1]
PACK = (Path(os.environ["O2_KIT_DIR"]) if os.environ.get("O2_KIT_DIR")
        else (ROOT / "O2_AI商品审核官_资料包"
              if (ROOT / "O2_AI商品审核官_资料包").exists()
              else ROOT.parent / "O2" / "O2_AI商品审核官_资料包"))


class B001GovernanceTests(unittest.TestCase):
    def test_delivered_records_match_existing_artifacts(self):
        root = ROOT / "build"
        citations = json.loads((root / "engine/citations.json").read_text(encoding="utf-8"))
        runtime = json.loads((root / "engine/runtime.json").read_text(encoding="utf-8"))
        template_path = PACK / "02_协议与评分/SOP与建设policy空模板.json"
        template = json.loads(template_path.read_text(encoding="utf-8")) if template_path.exists() else None
        for version, threshold in (("3.0", 100), ("3.1", 80)):
            with self.subTest(version=version):
                artifact = json.loads((root / f"engine/rules/B001@{version}.json").read_text(encoding="utf-8"))
                expected = build_b001_record(artifact, citations, runtime, root)
                delivered = json.loads((ROOT / f"docs/governance/B001@{version}.json").read_text(encoding="utf-8"))
                self.assertEqual(delivered, expected)
                self.assertFalse(delivered["template_only"])
                if template is not None:
                    self.assertEqual(set(delivered), set(template))
                    self.assertEqual(set(delivered["sop"]), set(template["sop"]))
                    self.assertEqual(set(delivered["build_policy"]), set(template["build_policy"]))
                self.assertEqual(delivered["artifact"]["version"], artifact["artifact_version"])
                self.assertEqual(delivered["sop"]["evidence_requirements"][1]["threshold_mm"], threshold)
                for dep in delivered["artifact"]["dependencies"]:
                    self.assertEqual(dep["sha256"], hashlib.sha256((root / dep["path"]).read_bytes()).hexdigest())
                for quote in delivered["source_quotes"]:
                    self.assertEqual(quote["text"], citations[quote["cite"]]["text"])

    def test_new_build_writes_both_records(self):
        sample = PACK / "04_最小对接样例"
        if not sample.exists():
            self.skipTest("资料包不存在")
        rules = next(sample.rglob("rules.jsonl"))
        config = next(sample.rglob("config.json"))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build"
            build(rules, config, out)
            for version in ("3.0", "3.1"):
                record = json.loads((out / f"governance/B001@{version}.json").read_text(encoding="utf-8"))
                artifact = json.loads((out / f"engine/rules/B001@{version}.json").read_text(encoding="utf-8"))
                self.assertEqual(record["artifact"]["version"], artifact["artifact_version"])


if __name__ == "__main__":
    unittest.main()
