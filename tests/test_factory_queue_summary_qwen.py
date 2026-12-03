"""Contract for a bounded real-model queue-summary experiment, not runtime admission."""
import json
from pathlib import Path
import unittest

from ai_factory import local_coder, project

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "ai_factory" / "examples" / "factory-queue-summary-qwen.json"
FLOW = ROOT / ".github" / "workflows" / "factory-queue-summary-qwen.yml"
LABELS = ("queued", "blocked", "needs_review")


class FactoryQueueSummaryQwenTests(unittest.TestCase):
    def test_task_has_synthetic_scope_and_distinct_cases(self):
        task = json.loads(TASK.read_text(encoding="utf-8"))
        self.assertTrue(project.valid(task))
        self.assertEqual(task["id"], "CODEN-QUEUE-SUMMARY-04")
        self.assertEqual(task["recipe"], "python-transform")
        self.assertEqual(task["data_classification"], "synthetic")
        self.assertEqual(task["requested_actions"], ["run_tests"])
        self.assertEqual(task["estimated_cost_usd"], 0)
        self.assertEqual(len(task["cases"]), 3)
        self.assertEqual(len(task["review_cases"]), 3)
        cases = task["cases"] + task["review_cases"]
        self.assertEqual(len({project.encoded(c["input"]) for c in cases}), 6)
        for case in cases:
            self.assertEqual(case["expected"],
                             {label: case["input"].count(label) for label in LABELS})

    def test_workflow_reuses_pinned_isolated_model_path(self):
        flow = FLOW.read_text(encoding="utf-8")
        for value in ("feat/factory-queue-summary-qwen-20261203",
                      "github.event.pull_request.head.repo.full_name == github.repository",
                      "github.run_attempt == 1", "contents: read", "persist-credentials: false",
                      "timeout-minutes: 12", "CODEN_REQUIRE_SANDBOX",
                      local_coder.CPU_SHA, local_coder.MODEL_SHA,
                      "ai_factory/examples/factory-queue-summary-qwen.json",
                      "python -m ai_factory.project", "python -m ai_factory.free_cpu_receipt",
                      "python -m ai_factory.factory_failure_diagnostic",
                      "project.execute(candidate, flags)", "release_authorized"):
            self.assertIn(value, flow)
        self.assertNotIn("pull_request_target:", flow)
        self.assertNotIn("continue-on-error: true", flow)
        self.assertNotIn("schedule:", flow)

    def test_control_is_separate_and_precedes_model(self):
        flow = FLOW.read_text(encoding="utf-8")
        self.assertIn("Operator-authored control only", flow)
        self.assertIn("--source \"$RUNNER_TEMP/coden-control.py\"", flow)
        self.assertIn("--output \"$RUNNER_TEMP/coden-control-run\"", flow)
        self.assertLess(flow.index("Operator-authored control only"),
                        flow.index("Invoke REAL Qwen model"))
        self.assertIn("--output \"$RUNNER_TEMP/coden-model-run\"", flow)
        self.assertIn("No control artifact is promoted", flow)


if __name__ == "__main__":
    unittest.main()
