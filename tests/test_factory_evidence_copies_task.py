"""Check the independent acceptance contract for the evidence-copy task."""
import json
from pathlib import Path
import unittest


TASK = Path(__file__).resolve().parents[1] / "ai_factory/examples/factory-evidence-copies-qwen.json"


class EvidenceCopyTask(unittest.TestCase):
    def test_contract(self):
        task = json.loads(TASK.read_text(encoding="utf-8"))
        self.assertEqual(task["id"], "CODEN-EVIDENCE-COPIES-08")
        self.assertEqual(task["estimated_cost_usd"], 0)
        self.assertEqual(task["data_classification"], "synthetic")
        self.assertEqual(task["requested_actions"], ["run_tests"])
        visible = {tuple(row["input"]) for row in task["cases"]}
        hidden = {tuple(row["input"]) for row in task["review_cases"]}
        self.assertEqual(len(visible), 3)
        self.assertEqual(len(hidden), 3)
        self.assertTrue(visible.isdisjoint(hidden))
        for row in task["cases"] + task["review_cases"]:
            with self.subTest(counts=row["input"]):
                self.assertTrue(all(type(n) is int and n >= 0 for n in row["input"]))
                deficits = [max(2 - n, 0) for n in row["input"]]
                self.assertEqual(row["expected"], {
                    "artifacts_below_target": sum(n > 0 for n in deficits),
                    "copies_to_add": sum(deficits),
                })
        self.assertIn((), visible | hidden)
        self.assertTrue(any({0, 1, 2}.issubset(counts) for counts in visible | hidden))
