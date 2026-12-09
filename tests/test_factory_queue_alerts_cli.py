"""CLI integration tests for aggregate read-only queue alerts."""
import json
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from ai_factory import checkpoint, durable_queue, project


class QueueAlertsCLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "queue.sqlite3"
        self.q = durable_queue.DurableQueue(self.db)
        self.tasks = self.root / "tasks"
        self.journal = self.root / "journal"
        self.tasks.mkdir()
        self.journal.mkdir()

    def add(self, task_id):
        task = json.loads(project.EXAMPLE.read_text(encoding="utf-8"))
        task["id"] = task_id
        path = self.tasks / (task_id + ".json")
        path.write_text(json.dumps(task), encoding="utf-8")
        checkpoint.create(self.journal, task_id, branch="feat/p1", commit="d"*40)
        self.q.enqueue(task_id, "feat/p1", "d"*40, sha256(path.read_bytes()).hexdigest())

    def snapshot(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def run_cli(self, *extra, db=None):
        return subprocess.run(
            [sys.executable, "-m", "ai_factory.queue_alerts",
             "--queue-db", str(self.db if db is None else db),
             "--journal", str(self.journal), "--task-dir", str(self.tasks), *extra],
            capture_output=True, text=True, timeout=10, check=False)

    def test_empty_reports_json_without_claiming_worker_liveness(self):
        before = self.snapshot()
        p = self.run_cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        report = json.loads(p.stdout)
        self.assertEqual(report["alerts"], [])
        self.assertEqual(report["worker_availability"], "unverified")
        self.assertFalse(report["execution_authorized"])
        self.assertEqual(before, self.snapshot())

    def test_backlog_reports_attention_without_mutation_or_identifiers(self):
        self.add("private_identifier")
        before = self.snapshot()
        p = self.run_cli("--backlog-threshold", "1")
        self.assertEqual(p.returncode, 1, p.stderr)
        report = json.loads(p.stdout)
        self.assertEqual(report["alerts"], [{"code":"queue_backlog","severity":"warning","count":1}])
        self.assertFalse(report["automatic_retry_allowed"])
        self.assertNotIn("private_identifier", p.stdout)
        self.assertEqual(before, self.snapshot())

    def test_missing_database_fails_closed_without_creating_it(self):
        missing = self.root / "private_missing.sqlite3"
        before = self.snapshot()
        p = self.run_cli(db=missing)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertNotIn(str(self.root), p.stderr)
        self.assertEqual(before, self.snapshot())

    def test_invalid_threshold_fails_closed(self):
        before = self.snapshot()
        p = self.run_cli("--backlog-threshold", "0")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertEqual(before, self.snapshot())
