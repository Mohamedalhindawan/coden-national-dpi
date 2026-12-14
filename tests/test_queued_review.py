"""Supervised handoff for one pinned synthetic assessment and supplied answer."""

import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ai_factory import checkpoint, phase_zero, queued_review, reconcile
from ai_factory.durable_queue import DurableQueue


class QueuedReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / "store"
        self.store.mkdir(mode=0o700)
        self.sql = self.root / "candidate.sql"
        self.sql.write_bytes(b"SELECT status, COUNT(*) FROM builds GROUP BY status ORDER BY status;\n")
        self.assessment = self.root / "assessment.json"
        profile = phase_zero.read_assessment(Path(phase_zero.__file__).with_name("factory_pr_checks.json"))
        self.pins = []
        reports = []
        for run, (workflow, jobs) in enumerate(profile["workflows"].items(), start=1):
            self.pins.append([str(run), "a" * 40, "1"])
            reports.append({
                "repository": profile["repository"], "event": "pull_request",
                "workflow_path": workflow, "scope": "PINNED_RUN_METADATA_ONLY",
                "run_id": run, "run_attempt": 1, "head_sha": "a" * 40,
                "results": dict.fromkeys(jobs, "success"), "unexpected_job_records": 0,
                "state": "EXPECTED_JOBS_SUCCEEDED", "runtime_authorized": False,
                "release_authorized": False,
            })
        self.assessment.write_text(json.dumps(reports))

    def prepare(self, name="review_1"):
        return queued_review.prepare(self.store, name, "review/fixture", self.assessment, self.pins)

    def scan(self):
        return reconcile.scan(self.store / "queue.sqlite3", self.store / "journal", self.store / "tasks")

    def read(self, name="review_1"):
        return DurableQueue(self.store / "queue.sqlite3").read(name)

    def test_cli_prepares_and_reviews_exactly_once(self):
        cmd = [sys.executable, "-m", "ai_factory.queued_review", "--store", str(self.store)]
        prepare = [*cmd, "prepare", "review_1", "--branch", "review/fixture",
                   "--job-assessment", str(self.assessment)]
        for pin in self.pins:
            prepare.extend(["--job-pin", *pin])
        submission = json.loads(subprocess.check_output(prepare, timeout=10))
        self.assertEqual(submission, self.read())
        self.assertEqual(submission["attempts"], 0)
        self.assertEqual(submission["status"], "queued")
        self.assertEqual(self.scan()["conditions"], {"consistent_queued": 1})
        review = [*cmd, "review", "review_1", "--task-sha256", submission["task_sha256"],
                  "--sql-file", str(self.sql)]
        result = json.loads(subprocess.check_output(review, timeout=10))
        self.assertEqual(result["status"], "awaiting_human_review")
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["release_authorized"])
        self.assertNotIn("lease_token", result)
        self.assertEqual(result["sql_sha256"], sha256(self.sql.read_bytes()).hexdigest())
        run = Path(result["directory"])
        self.assertEqual((run / "candidate-1.sql").read_bytes(), self.sql.read_bytes())
        self.assertEqual(json.loads((run / "summary.json").read_text()), {"success": 3})
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 1})
        self.assertNotEqual(subprocess.run(review, check=False, capture_output=True, timeout=10).returncode, 0)
        self.assertEqual(self.read()["attempts"], 1)

    def test_wrong_pin_does_not_create_a_submission(self):
        self.pins[1][2] = "2"
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(list(self.store.iterdir()), [])

    def test_missing_queue_refuses_review_without_creating_new_database(self):
        digest = self.prepare()["task_sha256"]
        queue = self.store / "queue.sqlite3"
        queue.rename(self.root / "preserved.sqlite3")
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertFalse(queue.exists())

    def test_missing_or_occupied_output_directory_never_claims_task(self):
        receipt = self.prepare()
        runs = self.store / "runs"
        runs.rmdir()
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", receipt["task_sha256"], self.sql)
        self.assertEqual(self.read(), receipt)
        runs.mkdir(mode=0o700)
        occupied = runs / "review_1"
        occupied.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", receipt["task_sha256"], self.sql)
        self.assertEqual(self.read(), receipt)
        self.assertEqual(list(occupied.iterdir()), [])

    def test_checkpoint_create_failure_does_not_leave_an_orphaned_task_file(self):
        with patch.object(checkpoint, "create", side_effect=OSError), self.assertRaises(OSError):
            self.prepare()
        self.assertFalse((self.store / "tasks" / "review_1.json").exists())
        receipt = self.prepare()
        self.assertEqual(self.read(), receipt)
        self.assertEqual(self.scan()["conditions"], {"consistent_queued": 1})

    def test_duplicate_submission_preserves_first_receipt(self):
        receipt = self.prepare()
        with self.assertRaises((FileExistsError, ValueError)):
            self.prepare()
        self.assertEqual(self.read(), receipt)
        self.assertEqual(self.scan()["conditions"], {"consistent_queued": 1})

    def test_retained_outputs_cannot_poison_the_fifo_head(self):
        runs = self.store / "runs"
        runs.mkdir()
        (runs / "retained").mkdir()
        (runs / "retained" / "receipt").write_text("keep")
        (runs / "dangling").symlink_to(self.root / "absent")
        for name in ("retained", "dangling"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.prepare(name)
        self.assertEqual((runs / "retained" / "receipt").read_text(), "keep")
        receipt = self.prepare("fresh")
        result = queued_review.review(self.store, "fresh", receipt["task_sha256"], self.sql)
        self.assertEqual(result["status"], "awaiting_human_review")
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 1})

    def test_unclaimed_task_file_does_not_gain_a_journal(self):
        tasks = self.store / "tasks"
        tasks.mkdir()
        pending = tasks / "review_1.json"
        pending.write_text("keep")
        with self.assertRaises((ValueError, FileExistsError)):
            self.prepare()
        self.assertEqual(pending.read_text(), "keep")
        self.assertFalse((self.store / "journal" / "review_1.jsonl").exists())

    def test_rejects_wrong_digest_oversized_file_and_changed_payload_before_claim(self):
        digest = self.prepare()["task_sha256"]
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", "f" * 64, self.sql)
        self.sql.write_bytes(b"x" * 4097)
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.sql.write_text("SELECT status FROM builds")
        task = self.store / "tasks" / "review_1.json"
        task.write_bytes(task.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(self.read()["attempts"], 0)
        self.assertEqual(self.read()["status"], "queued")

    def test_wrong_answer_is_failed_and_cannot_be_replayed(self):
        digest = self.prepare()["task_sha256"]
        self.sql.write_text("SELECT status FROM builds")
        result = queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["release_authorized"])
        self.assertEqual(self.scan()["conditions"], {"consistent_blocked": 1})
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)

    def test_named_claim_refuses_later_queued_task(self):
        first = self.prepare()
        second = self.prepare("review_2")
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_2", second["task_sha256"], self.sql)
        self.assertEqual(self.read(), first)
        self.assertEqual(self.read("review_2"), second)

    def test_concurrent_duplicate_cannot_consume_following_task(self):
        digest = self.prepare()["task_sha256"]
        next_receipt = self.prepare("review_2")

        def attempt():
            try:
                return queued_review.review(self.store, "review_1", digest, self.sql)["status"]
            except ValueError:
                return "refused"

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(attempt) for _ in range(2)]
            results = [future.result(timeout=10) for future in attempts]
        self.assertCountEqual(results, ["awaiting_human_review", "refused"])
        self.assertEqual(self.read("review_2"), next_receipt)
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 1, "consistent_queued": 1})

    def test_interrupted_finish_retains_evidence_for_explicit_reconciliation(self):
        digest = self.prepare()["task_sha256"]
        with patch.object(DurableQueue, "finish", side_effect=OSError), self.assertRaises(OSError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(self.scan()["conditions"], {"journal_ahead_of_queue": 1})
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(self.read()["attempts"], 1)
        self.assertEqual(checkpoint.read(self.store / "journal", "review_1")["status"], "awaiting_human_review")

    def test_failed_evidence_write_does_not_classify_valid_sql_as_wrong(self):
        digest = self.prepare()["task_sha256"]
        write_text = Path.write_text

        def interrupted(path, *args, **kwargs):
            if path.name == "summary.json":
                raise OSError("write interrupted")
            return write_text(path, *args, **kwargs)

        with patch.object(Path, "write_text", interrupted), self.assertRaises(OSError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(self.scan()["conditions"], {"active_unverified": 1})
        self.assertEqual(self.read()["status"], "leased")
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(self.read()["attempts"], 1)
