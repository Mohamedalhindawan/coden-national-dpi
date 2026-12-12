"""Local aggregate alert evaluation over the existing queue health snapshot.

No daemon, delivery integration, task mutation, retry or execution permission.
An empty alert list does not prove worker availability. The operator must
review findings; the underlying snapshot is not an atomic admission gate.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import queue_health, reconcile

DEFAULT_BACKLOG_THRESHOLD = 20
CONSISTENT = frozenset({"consistent_queued", "consistent_review", "consistent_blocked",
                        })


def evaluate(queue_db, journal_dir, task_dir, *, now=None,
             backlog_threshold=DEFAULT_BACKLOG_THRESHOLD):
    """Return deterministic aggregate alert records without identifiers."""
    if (type(backlog_threshold) is not int or
            not 1 <= backlog_threshold <= reconcile.MAX_TASKS):
        raise ValueError("invalid backlog threshold")
    health = queue_health.snapshot(queue_db, journal_dir, task_dir, now=now)
    alerts = []

    def add(code, severity, count):
        if count > 0:
            alerts.append({"code": code, "severity": severity, "count": count})

    if (health["snapshot_counts_consistent"] is not True
            or health["snapshot_task_states_consistent"] is not True):
        # One inconsistent snapshot, not a claimed number of changed tasks.
        add("snapshot_inconsistent", "warning", 1)
    add("expired_leases", "warning", health["expired_leases"])
    add("reconciliation_required", "warning",
        sum(count for condition, count in health["conditions"].items()
            if condition not in CONSISTENT))
    add("blocked_tasks", "warning", health["blocked"])
    add("failed_tasks", "warning", health["failed"])
    if health["queue_depth"] >= backlog_threshold:
        add("queue_backlog", "warning", health["queue_depth"])
    return {
        "alerts": alerts,
        "needs_attention": bool(alerts or health["needs_attention"]),
        "worker_availability": "unverified",
        "delivery_performed": False,
        "read_only": True,
        "execution_authorized": False,
        "automatic_retry_allowed": False,
    }


def main(argv=None):
    """Emit aggregate JSON; exit 0 clear, 1 attention, 2 invalid/unreadable."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-db", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--task-dir", type=Path, required=True)
    parser.add_argument("--backlog-threshold", type=int, default=DEFAULT_BACKLOG_THRESHOLD)
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.queue_db, args.journal, args.task_dir,
                          backlog_threshold=args.backlog_threshold)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"Queue alert assessment blocked ({type(exc).__name__})", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 1 if result["needs_attention"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
