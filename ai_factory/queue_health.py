"""Aggregate, read-only health snapshot of the existing synthetic queue.

No worker availability assertion, execution authority, recovery, alerts or
database writes. The operator owns the stores. SQLite and journal readings
are separate snapshots; this is diagnostic telemetry, not an admission gate.
"""
from collections import Counter
import math
import sqlite3

from . import durable_queue, reconcile

STATES = frozenset({"queued", "leased", "awaiting_human_review",
                    "needs_review", "blocked", "failed"})


def snapshot(queue_db, journal_dir, task_dir, *, now=None):
    stamp = durable_queue.DurableQueue._now(now)
    try:
        with durable_queue.inspect_queue(queue_db) as db:
            rows = db.execute(
                "SELECT task_id, status, lease_until, lease_token FROM tasks LIMIT ?",
                (reconcile.MAX_TASKS + 1,)).fetchall()
    except sqlite3.Error as exc:
        raise ValueError("unreadable queue health snapshot") from exc
    if len(rows) > reconcile.MAX_TASKS:
        raise ValueError("queue exceeds audit limit")
    counts = Counter()
    expired = 0
    task_states = Counter()
    for task_id, status, deadline, token in rows:
        reconcile.checkpoint._id(task_id)
        task_states[(task_id, status)] += 1
        if status not in STATES:
            raise ValueError("unknown queue status")
        counts[status] += 1
        if status == "leased":
            durable_queue.validate_lease_token(token)
            if type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline < 0:
                raise ValueError("invalid lease deadline")
            expired += int(deadline < stamp)
        elif deadline is not None or token is not None:
            raise ValueError("unexpected lease outside running state")
    report = reconcile.scan(queue_db, journal_dir, task_dir)
    # The two reads are not atomic. Detect status-count drift instead of
    # reporting a deceptively coherent snapshot when an intervening claim
    # or completion changes the queue. Equal counts cannot prove no changes.
    reconciled = Counter(row["queue_status"] for row in report["tasks"]
                         if row["queue_status"] is not None)
    counts_consistent = counts == reconciled
    reconciled_states = Counter((row["task_id"], row["queue_status"]) for row in report["tasks"]
                                if row["queue_status"] is not None)
    task_states_consistent = task_states == reconciled_states
    conditions = report["conditions"].copy()
    if report["unexpected_receipts"]:
        conditions["unexpected_receipt"] = report["unexpected_receipts"]
    return {
        "queue_depth": counts["queued"],
        "leased": counts["leased"],
        "expired_leases": expired,
        "awaiting_human_review": counts["awaiting_human_review"],
        "needs_review": counts["needs_review"],
        "blocked": counts["blocked"],
        "failed": counts["failed"],
        "conditions": conditions,
        "snapshot_counts_consistent": counts_consistent,
        "snapshot_task_states_consistent": task_states_consistent,
        "snapshot_atomic": False,
        "needs_attention": bool(not counts_consistent or not task_states_consistent or expired or report["needs_attention"] or
                                counts["needs_review"] or counts["blocked"] or counts["failed"]),
        "worker_availability": "unverified",
        "read_only": True,
        "execution_authorized": False,
        "automatic_retry_allowed": False,
    }
