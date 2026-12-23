"""Supervised handoff for one pinned synthetic assessment and supplied answer."""

import fcntl
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ai_factory import (
    checkpoint,
    phase_zero,
    queue_alerts,
    queue_health,
    queued_review,
    reconcile,
)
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

    def test_status_is_pinned_private_and_read_only_even_after_claim(self):
        pin = self.prepare()["task_sha256"]
        args = ["--store", str(self.store), "status", "review_1", "--task-sha256", pin]

        def snapshot():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in self.store.rglob("*") if p.is_file()}

        before = snapshot()
        for _ in range(2):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(queued_review.main(args), 0)
            result = json.loads(out.getvalue())
            self.assertEqual((result["status"], result["attempts"]), ("queued", 0))
            self.assertFalse(result["execution_authorized"] or result["automatic_retry_allowed"])
            self.assertFalse(result["receipt_verified"])
            self.assertNotIn(pin, out.getvalue())
        self.assertEqual(snapshot(), before)
        lease = DurableQueue(self.store / "queue.sqlite3").claim("worker_1", now=1)
        before = snapshot()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(queued_review.main(args), 1)
        result = json.loads(out.getvalue())
        self.assertEqual((result["status"], result["attempts"]), ("leased", 1))
        self.assertTrue(result["needs_attention"])
        self.assertNotIn(lease["lease_token"], out.getvalue())
        self.assertNotIn("worker_1", out.getvalue())
        self.assertEqual(snapshot(), before)

    def test_status_distinguishes_expired_leases_without_recovery(self):
        pin = self.prepare()["task_sha256"]
        path = self.store / "queue.sqlite3"
        lease = DurableQueue(path).claim("worker", now=100, lease_seconds=10)
        before = path.read_bytes()
        for now, expired in ((110, False), (111, True)):
            with patch("ai_factory.durable_queue.time.time", return_value=now):
                report = queued_review.task_status(self.store, "review_1", pin)
            self.assertIs(report["lease_expired"], expired)
            self.assertFalse(report["automatic_retry_allowed"])
            self.assertNotIn(lease["lease_token"], json.dumps(report))
        self.assertEqual(path.read_bytes(), before)

    def test_inspection_rejects_malformed_lease_tokens(self):
        pin = self.prepare()["task_sha256"]
        path = self.store / "queue.sqlite3"
        DurableQueue(path).claim("worker", now=100)
        with closing(sqlite3.connect(path)) as db:
            for token in ("x"*32, "a"*31, b"a"*32, None):
                with self.subTest(token=token), db:
                    db.execute("UPDATE tasks SET lease_token=?", (token,))
                with self.assertRaises(ValueError):
                    queued_review.task_status(self.store, "review_1", pin)
                with self.assertRaises(ValueError):
                    queue_health.snapshot(path, self.store / "journal", self.store / "tasks")

    def test_restored_metadata_cannot_rebind_pinned_assessment(self):
        digest = self.prepare()["task_sha256"]
        db_path = self.store / "queue.sqlite3"
        journal = self.store / "journal"
        for branch, commit in (("review/other", "a"*40), ("review/fixture", "b"*40)):
            (journal / "review_1.jsonl").unlink()
            checkpoint.create(journal, "review_1", branch=branch, commit=commit)
            with closing(sqlite3.connect(db_path)) as db, db:
                db.execute("UPDATE tasks SET branch=?,commit_sha=?", (branch, commit))
            with self.subTest(branch=branch):
                with self.assertRaises(ValueError):
                    queued_review.task_status(self.store, "review_1", digest)
                self.inspect_health(2)
                with self.assertRaises(ValueError):
                    queued_review.handoff(self.store, "review_1", digest)
                self.assertEqual(self.read()["attempts"], 0)

    def test_restored_metadata_refuses_handoff_with_stale_lease_or_action(self):
        digest = self.prepare()["task_sha256"]
        for field, value in (("lease_token", "a"*32), ("lease_until", 100), ("next_action", "inspect_last_run")):
            with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
                db.execute("UPDATE tasks SET lease_token=NULL, lease_until=NULL, next_action=NULL")
                db.execute(f"UPDATE tasks SET {field}=?", (value,))
            with self.subTest(field=field), self.assertRaises(ValueError):
                queued_review.handoff(self.store, "review_1", digest)
        self.assertEqual(self.read()["attempts"], 0)

    def test_restored_metadata_changed_after_handoff_blocks_claim(self):
        digest = self.prepare()["task_sha256"]
        claim = DurableQueue.claim

        def restore_before_claim(queue, *args, **kwargs):
            with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
                db.execute("UPDATE tasks SET next_action='inspect_last_run'")
            return claim(queue, *args, **kwargs)

        with patch.object(DurableQueue, "claim", restore_before_claim), patch.object(phase_zero, "run") as worker:
            with self.assertRaises(ValueError):
                queued_review.review(self.store, "review_1", digest, self.sql)
            worker.assert_not_called()
        self.assertEqual(self.read()["attempts"], 0)
        self.assertEqual(checkpoint.read(self.store / "journal", "review_1")["status"], "prepared")
        self.assertFalse((self.store / "runs/review_1").exists())

    def test_status_refuses_bad_pin_missing_task_and_changed_payload(self):
        pin = self.prepare()["task_sha256"]
        for name, digest in (("review_1", "f"*64), ("unknown", pin)):
            with self.assertRaises(ValueError):
                queued_review.task_status(self.store, name, digest)
        (self.store / "tasks/review_1.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            queued_review.task_status(self.store, "review_1", pin)

    def test_health_does_not_create_stores_or_claim_liveness(self):
        args = ["--store", str(self.store), "health"]
        with redirect_stderr(io.StringIO()):
            self.assertEqual(queued_review.main(args), 2)
        self.assertEqual(list(self.store.iterdir()), [])
        self.prepare()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(queued_review.main(args), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["queue_depth"], 1)
        self.assertEqual(report["worker_availability"], "unverified")
        self.assertFalse(report["execution_authorized"])

    def test_status_and_health_refuse_inconsistent_queued_metadata(self):
        pin = self.prepare()["task_sha256"]
        args = ["--store", str(self.store)]
        for field, value, original in (("attempts", 4, 0), ("lease_until", 4, None),
                                       ("lease_token", "stale", None), ("next_action", "halt", None)):
            with self.subTest(field=field), closing(sqlite3.connect(self.store / "queue.sqlite3")) as db:
                with db:
                    db.execute(f"UPDATE tasks SET {field}=?", (value,))
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(queued_review.main([*args, "health"]), 2)
                    with self.assertRaises(ValueError):
                        queued_review.task_status(self.store, "review_1", pin)
                with db:
                    db.execute(f"UPDATE tasks SET {field}=?", (original,))
        (self.store / "runs/review_1").mkdir()
        with redirect_stderr(io.StringIO()):
            self.assertEqual(queued_review.main([*args, "health"]), 2)
        with self.assertRaises(ValueError):
            queued_review.task_status(self.store, "review_1", pin)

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

    def test_recovered_sql_receipt_binds_every_retained_file(self):
        pin = self.prepare()["task_sha256"]
        result = queued_review.review(self.store, "review_1", pin, self.sql)
        with patch.object(phase_zero, "run") as worker:
            verified = queued_review.verify(self.store, "review_1", pin, result["receipt_sha256"])
            status = queued_review.task_status(self.store, "review_1", pin)
            self.assertTrue(status["receipt_verified"] and status["needs_attention"])
            self.assertNotIn(pin, json.dumps(status))
            self.assertEqual(verified["files_verified"], 3)
            self.assertEqual(verified["artifact_sha256"], sha256(self.sql.read_bytes()).hexdigest())
            self.assertEqual(verified["answer_sha256"], verified["artifact_sha256"])
            directory = Path(result["directory"])
            (directory / "summary.json").write_text('{"success": 4}')
            self.assertEqual(self.scan()["conditions"], {"consistent_review": 1})
            with self.assertRaises(ValueError):
                queued_review.verify(self.store, "review_1", pin)
            with self.assertRaises(ValueError):
                queued_review.task_status(self.store, "review_1", pin)
            worker.assert_not_called()
        self.assertEqual(self.read()["attempts"], 1)

    def test_codex_handoff_is_read_only_and_exposes_only_a_fixed_sql_prompt(self):
        receipt = self.prepare()
        digest = receipt["task_sha256"]
        paths = [p for p in self.store.rglob("*") if p.is_file()]
        snapshot = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}
        args = [sys.executable, "-B", "-m", "ai_factory.queued_review", "--store", str(self.store)]
        request = json.loads(subprocess.check_output(
            [*args, "handoff", "review_1", "--task-sha256", digest], timeout=10,
        ))
        self.assertEqual(request["status"], "queued")
        self.assertFalse(request["execution_authorized"])
        self.assertFalse(request["release_authorized"])
        self.assertEqual(len(request["input"]), 1)
        prompt = request["input"][0]
        self.assertEqual(prompt["type"], "text")
        self.assertIn("builds(status TEXT)", prompt["text"])
        self.assertEqual(request["outputSchema"]["properties"]["task_sha256"]["enum"], [digest])
        self.assertFalse(request["outputSchema"]["additionalProperties"])
        for private in ("review/fixture", "review_1", str(self.store), "sample_statuses", "lease_token"):
            self.assertNotIn(private, json.dumps(request))
        self.assertEqual(snapshot, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                    for p in self.store.rglob("*") if p.is_file()})

        answer = self.root / "final.json"
        answer.write_text(json.dumps({"task_sha256": digest, "sql": self.sql.read_text()}))
        result = json.loads(subprocess.check_output(
            [*args, "review", "review_1", "--task-sha256", digest, "--codex-result", str(answer)], timeout=10,
        ))
        self.assertEqual(result["status"], "awaiting_human_review")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["sql_sha256"], sha256(self.sql.read_bytes()).hexdigest())
        self.assertEqual(result["result_sha256"], sha256(answer.read_bytes()).hexdigest())
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 1})
        with self.assertRaises(ValueError):
            queued_review.handoff(self.store, "review_1", digest)

    def test_codex_handoff_refuses_non_head_stale_or_wrong_receipts(self):
        first = self.prepare()
        second = self.prepare("review_2")
        with self.assertRaises(ValueError):
            queued_review.handoff(self.store, "review_2", second["task_sha256"])
        with self.assertRaises(ValueError):
            queued_review.handoff(self.store, "review_1", second["task_sha256"])
        self.assertEqual(self.read(), first)
        self.assertEqual(self.read("review_2"), second)
        checkpoint.record(self.store / "journal", "review_1", event="blocked")
        with self.assertRaises(ValueError):
            queued_review.handoff(self.store, "review_1", first["task_sha256"])
        self.assertEqual(self.read(), first)

    def test_malformed_or_cross_task_codex_result_never_leases_a_task(self):
        receipt = self.prepare()
        digest = receipt["task_sha256"]
        other = self.prepare("review_2")
        answer = self.root / "final.json"
        valid = {"task_sha256": digest, "sql": self.sql.read_text()}
        for raw in (
            b'{"sql":', b'[]', b'{}', b'\xff', b' ' * 32769,
            json.dumps(dict(valid, task_sha256=other["task_sha256"])).encode(),
            json.dumps(dict(valid, execution_authorized=True)).encode(),
            json.dumps(dict(valid, sql=True)).encode(),
            json.dumps(dict(valid, sql="   ")).encode(),
            json.dumps(dict(valid, sql="س" * 2049)).encode(),
            ('{"sql":"discarded",' + json.dumps(valid)[1:]).encode(),
        ):
            answer.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                queued_review.review(self.store, "review_1", digest, codex_result=answer)
        self.assertEqual(self.read(), receipt)
        self.assertEqual(self.read("review_2"), other)
        self.assertEqual(self.scan()["conditions"], {"consistent_queued": 2})

    def test_blank_answers_do_not_consume_the_only_review_attempt(self):
        for name, raw, text in (("sql", True, " \r\n\t"), ("unicode", True, "\u2003\u00a0"),
                                ("structured", False, "\u2003\u00a0")):
            with self.subTest(source=name):
                self.store = self.root / name
                self.store.mkdir(mode=0o700)
                receipt = self.prepare()
                digest = receipt["task_sha256"]
                answer = self.root / "answer"
                if raw:
                    answer.write_text(text)
                else:
                    answer.write_text(json.dumps({"task_sha256": digest, "sql": text}))
                args = {"sql_file": answer} if raw else {"codex_result": answer}
                with self.assertRaises(ValueError):
                    queued_review.review(self.store, "review_1", digest, **args)
                self.assertEqual(self.read(), receipt)
                self.assertEqual(self.scan()["conditions"], {"consistent_queued": 1})
                self.assertEqual(list((self.store / "runs").iterdir()), [])

    def test_structured_wrong_sql_still_fails_the_existing_local_qa(self):
        digest = self.prepare()["task_sha256"]
        answer = self.root / "final.json"
        answer.write_text(json.dumps({"task_sha256": digest, "sql": "SELECT status FROM builds"}))
        with self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", digest, self.sql, codex_result=answer)
        result = queued_review.review(self.store, "review_1", digest, codex_result=answer)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["attempts"], 1)
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(self.scan()["conditions"], {"consistent_blocked": 1})

    def test_restored_head_with_same_id_and_different_receipt_is_not_claimed(self):
        original = self.prepare()
        replacement = self.root / "replacement"
        replacement.mkdir(mode=0o700)
        restored = queued_review.prepare(
            replacement, "review_1", "review/restored", self.assessment, self.pins,
        )
        self.assertNotEqual(original["task_sha256"], restored["task_sha256"])
        claim = DurableQueue.claim

        def replace_before_claim(queue, *args, **kwargs):
            self.store.rename(self.root / "old")
            replacement.rename(self.store)
            return claim(queue, *args, **kwargs)

        with patch.object(DurableQueue, "claim", replace_before_claim), self.assertRaises(ValueError):
            queued_review.review(self.store, "review_1", original["task_sha256"], self.sql)
        self.assertEqual(self.read(), restored)
        self.assertFalse((self.store / "runs" / "review_1").exists())

    def test_active_journal_reader_allows_handoff_but_not_a_sql_lease(self):
        receipt = self.prepare()
        digest = receipt["task_sha256"]
        path = self.store / "journal" / "review_1.jsonl"
        before = path.read_bytes()
        with path.open("rb") as reader:
            fcntl.flock(reader, fcntl.LOCK_SH)
            self.assertEqual(queued_review.handoff(self.store, "review_1", digest)["status"], "queued")
            with self.assertRaises(checkpoint.JournalBusy):
                queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read(), receipt)
        self.assertEqual(list((self.store / "runs").iterdir()), [])
        reviewed = queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(reviewed["status"], "awaiting_human_review")
        self.assertEqual(reviewed["attempts"], 1)

    def test_journal_must_fit_both_review_events_before_the_fifo_claim(self):
        for available in (0, 512, 1024):
            with self.subTest(available=available):
                self.store = self.root / f"space_{available}"
                self.store.mkdir(mode=0o700)
                row = self.prepare()
                path = self.store / "journal" / "review_1.jsonl"
                before = path.read_bytes().rjust(checkpoint.MAX_BYTES - available)
                path.write_bytes(before)
                self.assertEqual(checkpoint.read(path.parent, "review_1")["status"], "prepared")
                if available == 1024:
                    result = queued_review.review(self.store, "review_1", row["task_sha256"], self.sql)
                    self.assertEqual(result["status"], "awaiting_human_review")
                    self.assertEqual(checkpoint.read(path.parent, "review_1")["event_count"], 3)
                    continue
                with self.assertRaises(ValueError):
                    queued_review.review(self.store, "review_1", row["task_sha256"], self.sql)
                self.assertEqual(self.read(), row)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(list((self.store / "runs").iterdir()), [])

    def test_journal_stays_locked_through_the_fifo_claim(self):
        digest = self.prepare()["task_sha256"]
        claim = DurableQueue.claim

        def inspect_during_claim(queue, *args, **kwargs):
            with self.assertRaises(checkpoint.JournalBusy):
                checkpoint.read(self.store / "journal", "review_1")
            return claim(queue, *args, **kwargs)

        with patch.object(DurableQueue, "claim", inspect_during_claim):
            result = queued_review.review(self.store, "review_1", digest, self.sql)
        self.assertEqual(result["status"], "awaiting_human_review")
        self.assertEqual(checkpoint.read(self.store / "journal", "review_1")["event_count"], 3)

    def test_answer_read_interrupted_by_loss_of_journal_never_takes_a_lease(self):
        receipt = self.prepare()
        read = queued_review.project.read_text

        def interrupted(path, limit):
            if path == self.sql:
                (self.store / "journal" / "review_1.jsonl").rename(self.root / "offline")
            return read(path, limit)

        with patch.object(queued_review.project, "read_text", interrupted), self.assertRaises(OSError):
            queued_review.review(self.store, "review_1", receipt["task_sha256"], self.sql)
        self.assertEqual(self.read(), receipt)
        self.assertFalse((self.store / "runs" / "review_1").exists())

    def test_lost_database_is_not_recreated_by_claim(self):
        receipt = self.prepare()
        database = self.store / "queue.sqlite3"
        claim = DurableQueue.claim

        def interrupt(queue, *args, **kwargs):
            database.rename(self.root / "offline.sqlite3")
            return claim(queue, *args, **kwargs)

        with patch.object(DurableQueue, "claim", interrupt), self.assertRaises(sqlite3.OperationalError):
            queued_review.review(self.store, "review_1", receipt["task_sha256"], self.sql)
        self.assertFalse(database.exists())
        self.assertFalse((self.store / "runs" / "review_1").exists())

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

    def test_database_only_restore_cannot_reconstruct_missing_evidence_by_resubmitting(self):
        receipt = self.prepare("settled")
        queued_review.review(self.store, "settled", receipt["task_sha256"], self.sql)
        self.prepare("pending")
        original = self.store
        self.store = self.root / "restored"
        self.store.mkdir(mode=0o700)
        database = self.store / "queue.sqlite3"
        snapshot = (original / database.name).read_bytes()
        database.write_bytes(snapshot)
        for name in ("pending", "settled"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.prepare(name)
                self.assertEqual(database.read_bytes(), snapshot)
                self.assertEqual(list(self.store.iterdir()), [database])
        scan = reconcile.scan(database, self.store / "journal")
        self.assertEqual(scan["conditions"], {"missing_journal": 2})
        self.assertTrue(scan["needs_attention"])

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

    def test_receipt_rejects_untracked_siblings_and_empty_subdirectories(self):
        pin = self.prepare()["task_sha256"]
        result = queued_review.review(self.store, "review_1", pin, self.sql)
        run = Path(result["directory"])
        sibling = run.parent / "unexpected.txt"
        sibling.write_text("partial output")
        with self.subTest("sibling"), self.assertRaises(ValueError):
            queued_review.verify(self.store, "review_1", pin)
        sibling.rename(self.root / "moved.txt")
        (run / "extra").mkdir()
        with self.subTest("empty subdirectory"), self.assertRaises(ValueError):
            queued_review.verify(self.store, "review_1", pin)

    def completed_pin(self, task_id):
        pin = self.prepare(task_id)["task_sha256"]
        result = queued_review.review(self.store, task_id, pin, self.sql)
        return [task_id, pin, result["receipt_sha256"]]

    def restore_receipt_rows(self, *names):
        # Model a mixed backup by restoring receipt rows ahead of task state.
        with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
            db.executemany(
                "INSERT INTO review_receipts (task_id, answer_sha256, receipt_sha256) "
                "SELECT ?, answer_sha256, receipt_sha256 FROM review_receipts WHERE task_id='done'",
                [(name,) for name in names],
            )

    def inspect_health(self, expected):
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(queued_review.main(["--store", str(self.store), "health"]), expected)
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})
        self.assertNotIn("private_", out.getvalue() + err.getvalue())
        if expected == 2:
            self.assertEqual(out.getvalue(), "")
            return
        report = json.loads(out.getvalue())
        self.assertFalse(report["execution_authorized"] or report["automatic_retry_allowed"])
        self.assertIs(report["needs_attention"], bool(expected))
        return report

    def test_supervised_health_refuses_missing_receipt_after_mixed_restore(self):
        self.completed_pin("private_done")
        self.completed_pin("other")
        self.inspect_health(0)
        with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
            db.execute("DELETE FROM review_receipts WHERE task_id='private_done'")
        self.inspect_health(2)
        with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
            db.execute("DROP TABLE review_receipts")
        self.inspect_health(2)

    def test_supervised_health_detects_untracked_files_without_exposing_names(self):
        self.prepare("private_pending")
        (self.store / "tasks/private_lost.json").write_text("{}")
        (self.store / "runs/private_old").mkdir()
        report = self.inspect_health(1)
        self.assertEqual(report["unexpected_tasks"], 1)
        self.assertEqual(report["unexpected_outputs"], 1)
        self.assertEqual(report["queue_depth"], 1)

    def test_supervised_health_refuses_missing_or_linked_completed_output(self):
        self.completed_pin("private_done")
        path = self.store / "runs/private_done"
        saved = self.root / "saved"
        path.rename(saved)
        self.inspect_health(2)
        path.symlink_to(saved)
        self.inspect_health(2)

    def test_audit_reports_detached_receipts_even_with_every_visible_pin(self):
        pin = self.completed_pin("done")
        self.prepare("waiting")
        self.restore_receipt_rows("waiting", "detached")
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = queued_review.main(["--store", str(self.store), "audit", "--pin", *pin])
        self.assertEqual(status, 1)
        report = json.loads(output.getvalue())
        self.assertTrue(report["needs_attention"])
        self.assertEqual(report["verified_reviews"], 1)
        self.assertEqual(report["unexpected_receipts"], 2)
        self.assertNotIn("detached", output.getvalue() + errors.getvalue())
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_detached_receipts_surface_in_read_only_diagnostics(self):
        self.completed_pin("done")
        self.prepare("waiting")
        args = self.store / "queue.sqlite3", self.store / "journal", self.store / "tasks"
        self.assertFalse(queue_health.snapshot(*args)["needs_attention"])
        self.restore_receipt_rows("waiting", "private_detached")
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        report = self.scan()
        self.assertTrue(report["needs_attention"])
        self.assertEqual(report["unexpected_receipts"], 2)
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["conditions"], {"consistent_review": 1, "consistent_queued": 1})
        health = queue_health.snapshot(*args)
        self.assertTrue(health["needs_attention"])
        self.assertEqual(health["conditions"]["unexpected_receipt"], 2)
        self.assertEqual(health["queue_depth"], 1)
        alerts = queue_alerts.evaluate(*args)
        self.assertEqual(alerts["alerts"], [
            {"code": "reconciliation_required", "severity": "warning", "count": 2},
        ])
        self.assertFalse(alerts["delivery_performed"])
        self.assertNotIn("private_detached", json.dumps([report, health, alerts]))
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_stale_receipt_blocks_new_registration_and_direct_enqueue(self):
        self.completed_pin("done")
        self.restore_receipt_rows("old")
        queue = DurableQueue(self.store / "queue.sqlite3", create=False)
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with self.assertRaises(ValueError):
            self.prepare("old")
        with self.assertRaises(ValueError):
            queue.enqueue("old", "review/fixture", "a" * 40, "1" * 64)
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_retained_receipt_prevents_handoff_and_transactional_claim(self):
        self.completed_pin("done")
        pin = self.prepare("waiting")["task_sha256"]
        self.prepare("later")
        queue = DurableQueue(self.store / "queue.sqlite3", create=False)
        self.restore_receipt_rows("waiting")
        with self.assertRaises(ValueError):
            queued_review.task_status(self.store, "waiting", pin)
        with self.assertRaises(ValueError):
            queued_review.handoff(self.store, "waiting", pin)
        with self.assertRaises(ValueError):
            queue.claim("worker")
        for task_id in ("waiting", "later"):
            self.assertEqual(queue.read(task_id)["attempts"], 0)
            self.assertEqual(checkpoint.read(self.store / "journal", task_id)["status"], "prepared")

    def test_receipt_restored_after_handoff_cannot_start_review(self):
        self.completed_pin("done")
        pin = self.prepare("pending")["task_sha256"]
        queued_review.handoff(self.store, "pending", pin)
        claim = DurableQueue.claim

        def restore_before_claim(queue, *args, **kwargs):
            self.restore_receipt_rows("pending")
            return claim(queue, *args, **kwargs)

        with patch.object(DurableQueue, "claim", restore_before_claim), patch.object(phase_zero, "run") as worker:
            with self.assertRaises(ValueError):
                queued_review.review(self.store, "pending", pin, self.sql)
            worker.assert_not_called()
        self.assertEqual(self.read("pending")["attempts"], 0)
        self.assertEqual(checkpoint.read(self.store / "journal", "pending")["event_count"], 1)
        self.assertFalse((self.store / "runs" / "pending").exists())

    def test_audit_bounds_retained_receipt_rows(self):
        pin = self.completed_pin("done")
        with patch.object(reconcile, "MAX_TASKS", 1):
            self.assertFalse(queued_review.audit(self.store, [pin])["needs_attention"])
            self.restore_receipt_rows("extra")
            with self.assertRaises(ValueError):
                queued_review.audit(self.store, [pin])

    def test_audit_detects_changed_summary_despite_consistent_reconciliation(self):
        one, two = self.completed_pin("review_one"), self.completed_pin("review_two")
        cmd = [sys.executable, "-m", "ai_factory.queued_review", "--store", str(self.store),
               "audit", "--pin", *two, "--pin", *one]
        good = json.loads(subprocess.check_output(cmd, timeout=10))
        self.assertEqual(good["verified_reviews"], 2)
        self.assertFalse(good["needs_attention"])
        summary = next((self.store / "runs" / one[0]).glob("*/summary.json"))
        summary.write_text('{"private":123}')
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 2})
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        attempt = subprocess.run(cmd, check=False, capture_output=True, timeout=10)
        self.assertEqual(attempt.returncode, 1)
        report = json.loads(attempt.stdout)
        self.assertTrue(report["needs_attention"])
        self.assertEqual(report["verified_reviews"], 1)
        self.assertEqual(report["unverified_pins"], 1)
        self.assertEqual(report["unpinned_reviews"], 0)
        self.assertTrue(report["read_only"])
        for key in ("execution_authorized", "release_authorized", "automatic_retry_allowed", "snapshot_atomic"):
            self.assertFalse(report[key])
        for private in [*one, *two, "private", str(self.store)]:
            self.assertNotIn(private.encode(), attempt.stdout + attempt.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_audit_requires_complete_distinct_pins_and_detects_missing_tasks(self):
        one, two = self.completed_pin("review_one"), self.completed_pin("review_two")
        omitted = queued_review.audit(self.store, [one])
        self.assertTrue(omitted["needs_attention"])
        self.assertEqual(omitted["unpinned_reviews"], 1)
        for pins in ([], [one, one], [one, [two[0], two[1], None]]):
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                queued_review.audit(self.store, pins)
        for missing in (["removed", *two[1:]], [two[0], "0" * 64, two[2]], [*two[:2], "0" * 64]):
            result = queued_review.audit(self.store, [one, missing])
            self.assertTrue(result["needs_attention"])
            self.assertEqual(result["unverified_pins"], 1)

    def test_audit_retains_orphan_alerts_and_never_claims_work(self):
        pin = self.completed_pin("review_one")
        pending = self.prepare("waiting")
        checkpoint.create(self.store / "journal", "orphan", branch="review/test", commit="c" * 40)
        with patch.object(DurableQueue, "claim", side_effect=AssertionError("unexpected claim")):
            report = queued_review.audit(self.store, [pin])
        self.assertTrue(report["needs_attention"])
        self.assertEqual(report["verified_reviews"], 1)
        self.assertEqual(report["conditions"]["orphan_journal"], 1)
        self.assertEqual(self.read("waiting"), pending)

    @staticmethod
    def handoff_index(*pins):
        return {
            "schema": "coden.v6.factory-checkpoint.1",
            "scope": "FACTORY_ONLY", "external_products": "DISABLED",
            "review_groups": [{"tasks": [pin[0] for pin in pins]}],
            "verified_receipts": {
                name: {"status": "awaiting_human_review", "attempts": 1,
                       "task_sha256": task, "receipt_sha256": receipt}
                for name, task, receipt in pins
            },
        }

    def audit_index(self, raw, member, *, digest=None, extra=()):
        path = self.root / "private_index"
        path.write_bytes(raw)
        args = ["--store", str(self.store), "audit", "--checkpoint", str(path),
                digest or sha256(raw).hexdigest(), member, *extra]
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = queued_review.main(args)
            except SystemExit as exc:
                result = exc.code
        for secret in (member, str(path), "private_index"):
            self.assertNotIn(secret, output.getvalue() + errors.getvalue())
        if result == 2:
            self.assertEqual(output.getvalue(), "")
        return result, json.loads(output.getvalue()) if output.getvalue() else None

    def verify_index(self, member, path, digest, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = queued_review.main([
                    "--store", str(self.store), "verify", member, "--checkpoint", str(path), digest, *extra,
                ])
            except SystemExit as exc:
                code = exc.code
        if code:
            self.assertEqual(out.getvalue(), "")
            for field in (str(path), digest, member):
                self.assertNotIn(field, err.getvalue())
        return code, json.loads(out.getvalue()) if out.getvalue() else None

    def test_verify_one_checkpoint_member_never_clears_incomplete_group(self):
        task, legacy = self.completed_pin("current_task"), self.completed_pin("older_task")
        spec = self.handoff_index(legacy, task)
        del spec["verified_receipts"][legacy[0]]["receipt_sha256"]
        raw = json.dumps(spec).encode()
        path = self.root / "handoff.json"
        path.write_bytes(raw)
        digest = sha256(raw).hexdigest()
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with patch.object(DurableQueue, "claim", side_effect=AssertionError("unexpected lease")):
            self.assertEqual(self.audit_index(raw, task[0]), (2, None))
            code, checked = self.verify_index(task[0], path, digest)
            self.assertEqual(code, 0)
            self.assertEqual(checked["verification_scope"], "single_review")
            self.assertFalse(checked["group_verified"])
            self.assertTrue(checked["read_only"])
            self.assertEqual(checked["receipt_sha256"], task[2])
            self.assertFalse(checked["execution_authorized"])
            self.assertFalse(checked["release_authorized"])
            self.assertFalse(checked["automatic_retry_allowed"])
            self.assertNotIn(legacy[0], json.dumps(checked))
            self.assertEqual(self.verify_index(legacy[0], path, digest), (2, None))
            self.assertEqual(self.audit_index(raw, legacy[0]), (2, None))
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_verify_checkpoint_rejects_pin_overrides_and_stale_evidence(self):
        task = self.completed_pin("current_task")
        spec = self.handoff_index(task)
        path = self.root / "handoff.json"
        raw = json.dumps(spec).encode()
        path.write_bytes(raw)
        digest = sha256(raw).hexdigest()
        with patch.object(queued_review, "verify", side_effect=AssertionError("must refuse before store access")):
            for extra in [("--task-sha256", task[1]), ("--receipt-sha256", task[2]),
                          ("--checkpoint", str(path), digest)]:
                self.assertEqual(self.verify_index(task[0], path, digest, *extra), (2, None))
            self.assertEqual(self.verify_index("absent_task", path, digest), (2, None))
            self.assertEqual(self.verify_index(task[0], path, "0" * 64), (2, None))
        for key in ("task_sha256", "receipt_sha256"):
            changed = json.loads(raw)
            changed["verified_receipts"][task[0]][key] = "0" * 64
            path.write_bytes(json.dumps(changed).encode())
            self.assertEqual(self.verify_index(task[0], path, sha256(path.read_bytes()).hexdigest()), (2, None))
        path.write_bytes(raw)
        next((self.store / "runs" / task[0]).glob("*/summary.json")).write_text("{}")
        self.assertEqual(self.verify_index(task[0], path, digest), (2, None))

    def test_checkpoint_audit_uses_every_pin_in_one_group_without_replay(self):
        one, two = self.completed_pin("first_task"), self.completed_pin("second_task")
        self.prepare("legitimate_next")
        spec = self.handoff_index(one, two)
        spec["review_groups"].append({"tasks": ["legacy"]})
        spec["verified_receipts"]["legacy"] = {"status": "awaiting_human_review", "attempts": 1}
        raw = json.dumps(spec).encode()
        expected = queued_review.audit(self.store, [one, two])
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with patch.object(DurableQueue, "claim", side_effect=AssertionError("must be read only")):
            self.assertEqual(self.audit_index(raw, two[0]), (0, expected))
            self.assertEqual(self.audit_index(raw, "legacy"), (2, None))
            spec["verified_receipts"][one[0]]["receipt_sha256"] = "0" * 64
            code, report = self.audit_index(json.dumps(spec).encode(), two[0])
        self.assertEqual(code, 1)
        self.assertEqual(report["unverified_pins"], 1)
        self.assertEqual(report["verified_reviews"], 1)
        self.assertFalse(report["execution_authorized"])
        self.assertFalse(report["release_authorized"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_checkpoint_rejects_ambiguous_or_untrusted_input_before_inspection(self):
        name = "private_task"
        pin = [name, "1" * 64, "2" * 64]
        base = self.handoff_index(pin)
        raw = json.dumps(base).encode()
        bad = [
            dict(base, schema="other"), dict(base, scope="other"), dict(base, external_products="ENABLED"),
            dict(base, review_groups=base["review_groups"] * 2),
            dict(base, review_groups=[{"tasks": [name, name]}]),
            dict(base, review_groups=[{"tasks": [name, "unknown"]}]),
            dict(base, verified_receipts={name: None}), dict(base, review_groups=[None]),
            dict(base, verified_receipts={**base["verified_receipts"], "undeclared": {}}),
        ]
        item = base["verified_receipts"][name]
        for change in ({"attempts": True}, {"attempts": 2}, {"status": "queued"}, {"receipt_sha256": None}):
            bad.append(dict(base, verified_receipts={name: dict(item, **change)}))
        with patch.object(queued_review, "audit", side_effect=AssertionError("store access")):
            for case in bad:
                self.assertEqual(self.audit_index(json.dumps(case).encode(), name), (2, None))
            for invalid in (raw + b" " * 32768, b'{"scope":"other",' + raw[1:], b"null"):
                self.assertEqual(self.audit_index(invalid, name), (2, None))
            self.assertEqual(self.audit_index(raw, "absent_task"), (2, None))
            self.assertEqual(self.audit_index(raw + b" ", name, digest=sha256(raw).hexdigest()), (2, None))
            self.assertEqual(self.audit_index(raw, name, extra=["--pin", *pin]), (2, None))
            self.assertEqual(self.audit_index(raw, name, extra=["--checkpoint", *pin]), (2, None))

    def test_checkpoint_pins_reject_links_and_nonfinite_json(self):
        name = "reference_member"
        raw = json.dumps(self.handoff_index([name, "a" * 64, "b" * 64])).encode()
        digest = sha256(raw).hexdigest()
        target = self.root / "index"
        target.write_bytes(raw)
        link = self.root / "alias"
        link.symlink_to(target)
        parent = self.root / "folder"
        parent.symlink_to(self.root, target_is_directory=True)
        with patch.object(queued_review, "audit", side_effect=AssertionError("store access")):
            for path in (link, parent / target.name):
                with self.assertRaises((ValueError, OSError)):
                    queued_review._checkpoint_pins(path, digest, name)
            alias = self.root / "other_index"
            alias.hardlink_to(target)
            with self.assertRaises(ValueError):
                queued_review._checkpoint_pins(alias, digest, name)
            for number in (b"NaN", b"Infinity", b"1e9999"):
                invalid = b'{"metric":' + number + b',' + raw[1:]
                self.assertEqual(self.audit_index(invalid, name), (2, None))

    def test_audit_rejects_unlabeled_pins_without_printing_values(self):
        one, two = self.completed_pin("review_one"), self.completed_pin("review_two")
        cmd = [sys.executable, "-m", "ai_factory.queued_review", "--store", str(self.store),
               "audit", "--pin", *one, *two]
        result = subprocess.run(cmd, check=False, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr)
        for private in [*one, *two, str(self.store)]:
            self.assertNotIn(private.encode(), result.stdout + result.stderr)

    def test_audit_detects_partial_restore_even_when_completion_pin_was_lost(self):
        done = self.completed_pin("done")
        waiting = self.prepare("waiting")
        db = self.store / "queue.sqlite3"
        journal = self.store / "journal" / "waiting.jsonl"
        queue_before, journal_before = db.read_bytes(), journal.read_bytes()
        queued_review.review(self.store, "waiting", waiting["task_sha256"], self.sql)
        db.write_bytes(queue_before)
        journal.write_bytes(journal_before)
        self.assertFalse(self.scan()["needs_attention"])
        result = queued_review.audit(self.store, [done])
        self.assertTrue(result["needs_attention"])
        self.assertEqual(result["unexpected_outputs"], 1)
        (self.store / "runs" / "waiting").rename(self.store / "runs" / "orphan")
        self.assertTrue(queued_review.audit(self.store, [done])["needs_attention"])
        self.assertEqual(self.read("waiting"), waiting)

    def test_read_only_commands_never_create_wal_sidecars(self):
        pin = self.completed_pin("review")
        pending = self.prepare("waiting")
        db = sqlite3.connect(self.store / "queue.sqlite3")
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        finally:
            db.close()
        existing = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        self.assertFalse(any(p.name.endswith(("-wal", "-shm")) for p in existing))
        calls = [(queued_review.audit, [[pin]]), (queued_review.verify, pin),
                 (queued_review.handoff, ["waiting", pending["task_sha256"]])]
        for check, args in calls:
            with self.subTest(command=check.__name__):
                with self.assertRaises(ValueError):
                    check(self.store, *args)
                self.assertEqual(existing, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_fresh_id_cannot_initialize_over_an_incomplete_restore(self):
        self.prepare("previous")
        original = self.store
        for missing in ("queue.sqlite3", "journal", "tasks", "runs"):
            with self.subTest(missing=missing):
                self.store = self.root / ("missing_" + missing)
                shutil.copytree(original, self.store, ignore=shutil.ignore_patterns(missing))
                before = {p: p.read_bytes() if p.is_file() else None for p in self.store.rglob("*")}
                with self.assertRaises(ValueError):
                    self.prepare("fresh")
                self.assertEqual(before, {p: p.read_bytes() if p.is_file() else None
                                          for p in self.store.rglob("*")})
        self.store = original
        self.assertEqual(self.prepare("fresh")["status"], "queued")
        self.assertEqual(self.scan()["conditions"], {"consistent_queued": 2})

    def test_registration_does_not_initialize_over_retained_runs_alone(self):
        self.completed_pin("previous")
        prior = self.store
        self.store = self.root / "partial"
        self.store.mkdir(mode=0o700)
        shutil.copytree(prior / "runs", self.store / "runs")
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with self.assertRaises(ValueError):
            self.prepare("fresh")
        self.assertEqual(list(self.store.iterdir()), [self.store / "runs"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})

    def test_initialization_validates_all_roots_before_creating_any(self):
        for name in ("tasks", "journal", "runs"):
            with self.subTest(name=name):
                self.store = self.root / ("invalid_" + name)
                self.store.mkdir(mode=0o700)
                retained = self.store / name
                retained.write_bytes(b"preserve")
                with self.assertRaises(ValueError):
                    self.prepare("fresh")
                self.assertEqual(list(self.store.iterdir()), [retained])
                self.assertEqual(retained.read_bytes(), b"preserve")
        self.store = self.root / "empty"
        self.store.mkdir(mode=0o700)
        for name in ("tasks", "journal", "runs"):
            (self.store / name).mkdir(mode=0o700)
        self.assertEqual(self.prepare("fresh")["attempts"], 0)

    def test_database_lost_between_registration_checks_is_not_recreated(self):
        self.prepare("first")
        database = self.store / "queue.sqlite3"
        peek = DurableQueue.peek

        def lose_after_read(*args, **kwargs):
            row = peek(*args, **kwargs)
            database.rename(self.root / "prior.sqlite3")
            return row

        with patch.object(DurableQueue, "peek", side_effect=lose_after_read), self.assertRaises(ValueError):
            self.prepare("second")
        self.assertFalse(database.exists())
        self.assertFalse((self.store / "tasks" / "second.json").exists())
        self.assertFalse((self.store / "journal" / "second.jsonl").exists())

    def test_registration_does_not_discard_orphan_sqlite_sidecars(self):
        for suffix in ("-wal", "-journal", "-shm"):
            with self.subTest(suffix=suffix):
                self.store = self.root / ("store" + suffix)
                self.store.mkdir(mode=0o700)
                path = self.store / ("queue.sqlite3" + suffix)
                path.write_bytes(b"keep")
                with self.assertRaises(ValueError):
                    self.prepare("fresh")
                self.assertEqual(list(self.store.iterdir()), [path])
                self.assertEqual(path.read_bytes(), b"keep")

    def test_registration_refuses_replaced_directories_after_duplicate_check(self):
        self.prepare("first")
        peek = DurableQueue.peek
        original = self.store
        for missing in ("journal", "runs", "tasks", "queue.sqlite3"):
            with self.subTest(missing=missing):
                self.store = self.root / ("replace_" + missing)
                shutil.copytree(original, self.store)
                path = self.store / missing

                def replace_after_read(*args, path=path, missing=missing, **kwargs):
                    row = peek(*args, **kwargs)
                    path.rename(self.store / "retained")
                    if missing == "queue.sqlite3":
                        shutil.copyfile(original / missing, path)
                    else:
                        path.mkdir()
                    return row

                with (patch.object(DurableQueue, "peek", side_effect=replace_after_read),
                      self.assertRaises(ValueError)):
                    self.prepare("second")
                self.assertFalse((self.store / "tasks" / "second.json").exists())
                self.assertFalse((self.store / "journal" / "second.jsonl").exists())
                self.assertIsNone(peek(self.store / "queue.sqlite3", task_id="second"))

    def test_journal_loss_at_create_does_not_initialize_a_blank_history(self):
        self.prepare("first")
        create = checkpoint.create

        def move_journal(*args, **kwargs):
            (self.store / "journal").rename(self.root / "moved")
            return create(*args, **kwargs)

        with (patch.object(checkpoint, "create", side_effect=move_journal),
              self.assertRaises((ValueError, OSError))):
            self.prepare("second")
        self.assertFalse((self.store / "journal").exists())
        self.assertFalse((self.store / "tasks" / "second.json").exists())

    def test_audit_refuses_clean_result_for_rebound_pending_revision(self):
        pin = self.completed_pin("done")
        self.prepare("private_waiting")
        journal = self.store / "journal"
        (journal / "private_waiting.jsonl").unlink()
        checkpoint.create(journal, "private_waiting", branch="review/other", commit="a"*40)
        with closing(sqlite3.connect(self.store / "queue.sqlite3")) as db, db:
            db.execute("UPDATE tasks SET branch='review/other' WHERE task_id='private_waiting'")
        result = queued_review.audit(self.store, [pin])
        self.assertTrue(result["needs_attention"])
        self.assertEqual(result["verified_reviews"], 1)
        self.assertNotIn("private_waiting", json.dumps(result))

    def test_audit_flags_untracked_payloads_but_preserves_a_valid_pending_task(self):
        pin = self.completed_pin("done")
        pending = self.prepare("waiting")
        self.assertFalse(queued_review.audit(self.store, [pin])["needs_attention"])
        tasks = self.store / "tasks"
        (tasks / "detached.json").write_bytes(b"private evidence")
        (tasks / "previous").symlink_to(self.root / "absent")
        self.assertEqual(self.scan()["conditions"], {"consistent_review": 1, "consistent_queued": 1})
        checked = queued_review.audit(self.store, [pin])
        self.assertTrue(checked["needs_attention"])
        self.assertEqual(checked["unexpected_tasks"], 2)
        self.assertEqual(checked["unexpected_outputs"], 0)
        self.assertEqual(checked["verified_reviews"], 1)
        self.assertNotIn("detached", json.dumps(checked))
        self.assertEqual((tasks / "detached.json").read_bytes(), b"private evidence")
        self.assertEqual(self.read("waiting"), pending)

    def test_audit_refuses_a_pipe_in_place_of_a_journal_without_waiting_for_a_writer(self):
        pin = self.completed_pin("done")
        path = self.store / "journal" / "done.jsonl"
        path.rename(self.root / "retained")
        os.mkfifo(path, mode=0o600)
        cmd = [sys.executable, "-m", "ai_factory.queued_review", "--store", str(self.store),
               "audit", "--pin", *pin]
        result = subprocess.run(cmd, check=False, timeout=3, capture_output=True)
        self.assertEqual(result.returncode, 1)
        checked = json.loads(result.stdout)
        self.assertEqual(checked["conditions"], {"invalid_journal": 1})
        self.assertEqual(checked["unverified_pins"], 1)
        self.assertTrue(checked["needs_attention"])
        self.assertTrue(path.is_fifo())
        self.assertEqual(self.read("done")["attempts"], 1)
