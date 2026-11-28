"""An opaque strip must not be accepted as a visible R021 label boundary."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build.policies import POLICIES  # noqa: E402
from audit.engine.decision import decide  # noqa: E402
from audit.perceive.image_check import broad_band_over_field  # noqa: E402
from audit.perceive.vlm import VlmPerceiver  # noqa: E402


class LabelImageCheck(unittest.TestCase):
    def test_broad_obstruction_crossing_text_is_distinct_from_thin_border(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, thickness in (("obstructed", 18), ("border", 2)):
                image = Image.new("RGB", (400, 300), "white")
                draw = ImageDraw.Draw(image)
                draw.rectangle((20, 76 - thickness, 350, 76), fill=(180, 184, 181))
                image.save(root / f"{name}.png")
            box = (0.1, 0.25, 0.5, 0.32)
            self.assertTrue(broad_band_over_field(root / "obstructed.png", box))
            self.assertFalse(broad_band_over_field(root / "border.png", box))

    def test_model_same_label_claim_is_overruled_only_by_obstruction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = Image.new("RGB", (400, 300), "white")
            ImageDraw.Draw(image).rectangle((20, 58, 350, 76), fill=(180, 184, 181))
            image.save(root / "material.png")
            task = {"rule_id": "R021", "rule_version": "3.0", "review_date": "2026-06-15",
                    "metadata": {}, "materials": [{"material_id": "m1", "page_index": 1,
                    "relative_path": "material.png", "media_type": "image/png",
                    "role": "package_photos"}]}
            data = {"fields": [{"material_id": "m1", "key": "型号", "value": "EDU-9",
                                "readable": True, "bbox": [0.1, 0.25, 0.5, 0.32]},
                               {"material_id": "m1", "key": "材料编号", "value": "QLAB-1",
                                "readable": True, "bbox": [0.1, 0.34, 0.5, 0.4]}],
                    "visual": {"label_boundary_evidence": "两行字周围有一个矩形",
                               "label_relation": "confirmed_same", "label_count": 1,
                               "labels": [{"material_id": "m1", "bbox": [0.05, 0.15, 0.9, 0.5],
                                           "keys": ["型号", "材料编号"]}]}}
            perceiver = VlmPerceiver("https://example.invalid", "unused", "test-model", root)
            response = {"choices": [{"message": {"content": json.dumps(data)}}]}
            with patch.object(perceiver, "_post", return_value=response):
                percept = perceiver.read(task, POLICIES["R021@3.0"])
            self.assertEqual(percept.visual["label_relation"], "uncertain")
            self.assertEqual(decide(task, POLICIES["R021@3.0"], percept).label, "ambiguous")


if __name__ == "__main__":
    unittest.main()
