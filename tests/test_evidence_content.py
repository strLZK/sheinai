import unittest

from plugins.evidence import evaluate


class EvidenceContentTests(unittest.TestCase):
    def test_reference_is_not_content_proof(self):
        inputs = [{"audit_unit_id": "u1", "materials": [{"material_id": "m1", "page_index": 1}]}]
        references = [{"audit_unit_id": "u1", "evidence": [{"material_id": "m1", "page_index": 1,
                       "visible_facts": [{"text": "材料编号：QLAB-753826", "readable": True,
                                          "bbox": [0.1, 0.1, 0.4, 0.2]}]}]}]
        def run(fact, bbox=None):
            outputs = [{"audit_unit_id": "u1", "execution_status": "completed",
                        "evidence": [{"material_id": "m1", "page_index": 1, "fact": fact,
                                      **({"bbox": bbox} if bbox is not None else {})}]}]
            return evaluate(inputs, outputs, references, {})["metrics"]
        good = run("材料编号=QLAB-753826")
        bad = run("材料编号=QLAB-75382")
        unknown = run("图片写着完全不存在的内容")
        wrong_region = run("材料编号=QLAB-753826", [0.6, 0.6, 0.8, 0.8])
        right_region = run("材料编号=QLAB-753826", [0.15, 0.12, 0.3, 0.18])
        prefixed = run("包装主视图 材料编号=QLAB-753826")
        self.assertEqual((good["reference_valid"], good["grounded"], good["content_supported"]), (1, 1, 1))
        self.assertEqual((bad["reference_valid"], bad["grounded"], bad["content_unsupported"]), (1, 0, 1))
        self.assertEqual((unknown["reference_valid"], unknown["grounded"], unknown["content_unverified"]), (1, 0, 1))
        self.assertEqual((wrong_region["reference_valid"], wrong_region["grounded"],
                          wrong_region["content_unsupported"]), (1, 0, 1))
        self.assertEqual(right_region["grounded"], 1)
        self.assertEqual(prefixed["grounded"], 1)
        self.assertEqual(run("")["reference_valid"], 0)


if __name__ == "__main__":
    unittest.main()
