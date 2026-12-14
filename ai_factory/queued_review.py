"""Review one supplied SQL answer against an operator-pinned factory PR batch.

The operator verifies GitHub provenance and owns a private local store. Only
public job outcomes enter the synthetic recipe. No network, model invocation,
automatic retry, or release decision is part of this handoff.
"""

import argparse
import io
import json
import os
import sqlite3
import sys
from hashlib import sha256
from pathlib import Path

from . import checkpoint, phase_zero, project
from .durable_queue import DurableQueue
from .review_queue import prepare_review_queue, unique_fields


def _store_paths(store):
    root = store.absolute()
    if any(path.is_symlink() for path in (root, *root.parents)):
        raise ValueError("symlink store")
    info = root.stat()
    if not root.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("private operator directory required")
    paths = (root / "tasks", root / "journal", root / "runs")
    if any(path.is_symlink() for path in paths):
        raise ValueError("symlink store entry")
    return paths


def prepare(store, task_id, branch, reports, pins):
    """Validate the full workflow profile before creating any tracking state."""
    checkpoint._id(task_id)
    checkpoint._branch(branch)
    if not branch or reports.is_symlink() or not reports.is_file():
        raise ValueError("branch and regular assessment file required")
    statuses = phase_zero.import_assessments(reports, pins, factory_pr=True)
    task = project.read_task(phase_zero.EXAMPLE)
    task.update(id=task_id, sample_statuses=statuses, job_pins=pins, branch=branch)
    if not prepare_review_queue([task], budget_usd=0)["valid"]:
        raise ValueError("invalid review task")
    data = project.encoded(task).encode()
    if len(data) > 32768:
        raise ValueError("task too large")
    tasks, journal, runs = _store_paths(store)
    task_file = tasks / f"{task_id}.json"
    if any(path.exists() or path.is_symlink() for path in (task_file, runs / task_id)):
        raise ValueError("task or output already exists")
    for folder in (tasks, journal, runs):
        folder.mkdir(mode=0o700, exist_ok=True)
    queue = DurableQueue(store / "queue.sqlite3")
    commit = pins[0][1]
    # Start with an exclusive journal. An interrupted submission is then
    # discoverable as an orphan by the existing reconciliation command.
    checkpoint.create(journal, task_id, branch=branch, commit=commit)
    with task_file.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return queue.enqueue(task_id, branch, commit, sha256(data).hexdigest())


def review(store, task_id, task_sha256, sql_file):
    """Consume exactly the named head using its submission receipt."""
    checkpoint._id(task_id)
    tasks, journal, runs = _store_paths(store)
    database = store / "queue.sqlite3"
    output = runs / task_id
    if not database.is_file() or not runs.is_dir() or output.exists() or output.is_symlink():
        raise ValueError("missing store or previous review directory")
    raw = project.read_text(tasks / f"{task_id}.json", 32768)
    if sha256(raw.encode()).hexdigest() != task_sha256:
        raise ValueError("task receipt mismatch")
    task = json.loads(raw, object_pairs_hook=unique_fields)
    state = checkpoint.read(journal, task_id)
    queue = DurableQueue(database)
    queued = queue.read(task_id)
    if (queued["status"] != "queued" or state["status"] != "prepared"
            or queued["task_sha256"] != task_sha256 or task["id"] != task_id
            or queued["branch"] != state["last_branch"] or task["branch"] != queued["branch"]
            or queued["commit"] != state["last_commit"]
            or any(pin[1] != queued["commit"] for pin in task["job_pins"])):
        raise ValueError("review identity or state mismatch")
    sql = project.read_text(sql_file, phase_zero.MAX_BYTES).encode()
    if not sql:
        raise ValueError("empty SQL")
    lease = queue.claim("supplied_sql_review", expected_task_id=task_id)
    if lease is None:
        raise ValueError("task is not at queue head")

    # Interruption from this point leaves an inspectable lease. Do not replay
    # work or overwrite a completed journal if the final SQLite write fails.
    output.mkdir(mode=0o700)
    checkpoint.record(journal, task_id, event="checkpoint", next_action="inspect_sql_review")
    directory, status = phase_zero.run(
        task, output, coder=phase_zero.SuppliedSql(io.BytesIO(sql)), raise_io_errors=True,
    )
    if status == "awaiting_human_review":
        if (directory / "candidate-1.sql").read_bytes() != sql:
            raise ValueError("review artifact mismatch")
        checkpoint.record(journal, task_id, event="review_requested", next_action="human_review")
    elif status in {"failed", "blocked"}:
        checkpoint.record(journal, task_id, event="blocked", next_action="inspect_last_run")
    else:
        raise ValueError("unrecognized review outcome")
    result = queue.finish(task_id, lease["lease_token"], status)
    return dict(result, directory=str(directory), sql_sha256=sha256(sql).hexdigest(),
                release_authorized=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path, help="Private operator directory")
    modes = parser.add_subparsers(dest="command", required=True)
    submit = modes.add_parser("prepare", help="Register one pinned three-workflow review")
    submit.add_argument("task_id")
    submit.add_argument("--branch", required=True, help="PR head branch verified by the operator")
    submit.add_argument("--job-assessment", type=Path, required=True)
    submit.add_argument("--job-pin", action="append", nargs=3, required=True,
                        metavar=("RUN_ID", "HEAD_SHA", "ATTEMPT"))
    once = modes.add_parser("review", help="Check a supplied SQL file against the queued report")
    once.add_argument("task_id")
    once.add_argument("--task-sha256", required=True)
    once.add_argument("--sql-file", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = prepare(args.store, args.task_id, args.branch, args.job_assessment, args.job_pin)
        else:
            result = review(args.store, args.task_id, args.task_sha256, args.sql_file)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError, sqlite3.Error) as exc:
        print(f"Queued review refused ({type(exc).__name__})", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] not in {"queued", "awaiting_human_review"})


if __name__ == "__main__":
    raise SystemExit(main())
