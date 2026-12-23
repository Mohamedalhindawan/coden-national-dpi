# CODEN Factory — Durable Offline Task Queue (Draft)

The queue tracks synthetic tasks and leases in SQLite. An operator can submit a pinned factory PR assessment and check a supplied SQL answer with [queued review](AI_FACTORY_PHASE_ZERO.md#queued-review). The operator owns the store and the handoff. A lease grants exclusive tracking of one task. Runtime admission, deployment and release each require separate authorization.

## Purpose

The original factory pilot (#126) has offline, bounded Python project execution but no persistent queue. PR #132 adds a tamper-evident checkpoint *journal* and failure-policy planning. This file documents the additional, separate SQLite queue for atomically assigning **metadata-only** synthetic tasks to local workers when an operator eventually connects a safe execution service.

File: `ai_factory/durable_queue.py`, tests `tests/test_durable_queue.py`.

## Implemented state machine

```text
   enqueue                  claim (atomic)              finish (review gate)
     |                            |                            |
   queued ---------------------> leased ----------------> awaiting_human_review
                                    |         \----------> failed / blocked
                                    |
                     lease expires / worker disappears
                                    |
                                    v
                                needs_review
                           (never auto-requeued)
```

Features verified by tests:

- SQLite transaction with `BEGIN IMMEDIATE` makes claiming a queued task exclusive across connections.
- Durable local metadata: task ID, Git branch, full commit SHA, task specification SHA-256, current state, attempts and next-action identifier.
- No project prompt, description, identity, raw user data, API token, or source artifact stored in this queue.
- Random lease token for acknowledgements and bounded lease durations.
- Heartbeats only while the lease is valid.
- Expired lease **quarantined for human review**, not silently sent to another worker. This is essential because a crashed worker may have already created files or PRs.
- `finish()` accepts only `awaiting_human_review`, `failed`, or `blocked`; never `approved` or `deployed`.
- Returns `execution_authorized: false`; queue availability alone never grants execution rights.
- Tests include 2 competing workers, stale lease, persisted state, duplicate submission, invalid token, and broken symlink rejection.

## Try offline without running any coding task

```bash
python - <<'PY'
from ai_factory.durable_queue import DurableQueue
from hashlib import sha256
from pathlib import Path
import tempfile

with tempfile.TemporaryDirectory() as root:
    q = DurableQueue(Path(root) / "operator" / "tasks.sqlite3")
    fingerprint = sha256(b"synthetic-task-v1").hexdigest()
    q.enqueue("demo_job", "feat/synthetic", "a"*40, fingerprint)
    lease = q.claim("demo_worker", now=1000, lease_seconds=15)
    print(q.read("demo_job"))
    # Simulate a worker crash without completing any task.
    q.recover_expired(now=1016)
    print(q.read("demo_job"))  # needs_review, never automatically executed
PY
```

```bash
python -m unittest discover -s tests -p 'test_durable_queue.py' -v
python -m unittest discover -s tests -v
```

## Operational boundaries

- The SQLite DB must live in an operator-owned private directory. The check against symlinked paths is defensive, not a complete protection against hostile filesystem races; do not put the DB in an untrusted agent-writable directory.
- SQLite supports durable local transactions, not distributed high availability, offsite backup or production approval by itself. For many machines, evaluate PostgreSQL/Temporal/Hatchet only after baseline requirements and actual concurrency demand.
- Lease expiry does **not** prove that execution stopped. It only marks the task for inspection. Never use this queue to directly trigger irreversible actions.
- The task SHA-256 is a reference, not a content verification of a task payload (the queue never stores that payload). A future worker must verify the supplied artifact hash, scope, classification and approval **before** sandbox execution.
- Do not persist lease tokens in GitHub issues, CI logs or chat. Leases are for task ownership, not model permissions.
- SQLite and the journal have separate transactions. An interruption can leave an orphan or a journal ahead of the queue. Use the [reconciliation diagnostic](FACTORY_RECOVERY_RECONCILIATION.md) before any manual recovery.

## Next Codex work

1. Keep task files and receipts in a protected operator-controlled store.
2. Evaluate supervision, cancellation and heartbeat requirements before expanding beyond one supplied answer.
3. Preserve crash-window evidence across artifact writes, journal entries and queue transitions.
4. Add bounded retries **only for idempotent** tools. Never auto-replay PR creation, payment, deployment, credentials or data writes.
5. Integrate an authorized model transport and gateway with typed failures (see `FACTORY_OFFLINE_RECOVERY_POLICY.md`).
6. Conduct fault injection on a real worker with a sandbox, then report explicit results before production claims.

## Supervised project packaging

An operator may also use the FIFO for an approved, synthetic `python-transform` exercise. Use a private store outside the checkout, a reviewed task with zero estimated cost and independently verified branch and commit references. Review the description and visible cases for secrets or instructions before sharing them. Keep the task digest from the first command. Stop if any step fails.

```sh
python -m ai_factory.queued_review --store "$store" prepare-project \
  --task "$spec" --branch "$branch" --commit "$commit"
python -m ai_factory.queued_review --store "$store" handoff "$task_id" \
  --task-sha256 "$task_sha256"
```

The handoff provides `input` and `outputSchema` for a separately authorized Codex session. Review cases stay in the operator store. No model call or lease occurs here. The final UTF-8 file must contain only `task_sha256` and `source`, up to 32 KiB in total and 16 KiB of decoded Python. Inspect the complete file and source. Independently retain its SHA-256 at review time. A digest identifies bytes and confers no approval. If a turn ends without the complete answer, preserve the queue and reconcile. Do not submit a prefix or request a second turn automatically.

For an explicitly authorized one-off packaging check, supply the digest of that same reviewed JSON file, including any trailing newline.

```sh
python -m ai_factory.queued_review --store "$store" package "$task_id" \
  --task-sha256 "$task_sha256" --codex-result "$answer" --result-sha256 "$result_sha256"
```

The [project sandbox](FACTORY_PROJECT_RUNBOOK.md) checks the pinned bytes, builds one archive and tests it against the withheld cases. The command uses a 120-second lease without renewal. Inspect the returned digests, `review.json` and the journal before human review. An interrupted write or expired lease requires [read-only reconciliation](FACTORY_RECOVERY_RECONCILIATION.md). Preserve the store. No unattended retry, release or deployment follows.

### Recover a completed review without repeating work

For new SQL and project reviews the final SQLite transaction records the answer and receipt digests together with the transition to human review. The receipt binds the task, revision, final journal, output file list and individual file digests. The input digest covers the supplied JSON file, or the raw SQL bytes for `--sql-file`. Keep the task pin and, when available, the returned `receipt_sha256` separately.

After a lost response, first stop writers and reconcile the operator store. Only for a consistent completed review run the read-only check below.

```sh
python -m ai_factory.queued_review --store "$store" verify "$task_id" \
  --task-sha256 "$task_sha256" --receipt-sha256 "$receipt_sha256"
```

If the original response never arrived, omit only the optional receipt argument. That compares retained bytes against local SQLite records without an independent completion pin. This cannot establish authorship or protect against replacement of the entire store. A mismatch, an older review without pins or an interrupted commit requires manual inspection. Never generate a substitute receipt or resubmit a settled task. Back up the entire quiescent store, including its database, journals, tasks and outputs, to approved private storage. Restore into a separate location and verify before using it.

For a restored store, stop all writers and supply one independently retained pin per completed review. Repeat `--pin` for each additional review.

```sh
python -m ai_factory.queued_review --store "$store" audit \
  --pin "$task_id" "$task_sha256" "$receipt_sha256"
```

To reuse a V6 checkpoint, obtain the **exact file SHA-256** from an independently retained handoff. Choose any one task ID from the intended store's `review_groups` entry. Supply the store location separately and keep its writers stopped.

```sh
python -m ai_factory.queued_review --store "$store" audit \
  --checkpoint "$checkpoint_file" "$trusted_sha256" "$member_task_id"
```

The member selects the entire group. Audit uses every task and completion pin in that group, with the same verification as repeated `--pin` arguments. It never follows paths or runs instructions from the file. The input must be a regular factory checkpoint file of at most 32,768 bytes. Use a file with a single hard link and no symbolic links in its path. A digest mismatch, ambiguous membership or a group missing any completion pin returns 2. Keep older evidence for manual inspection. Never generate substitute receipts. A matching digest establishes file identity only.

If an older review lacks a completion pin, the group audit still refuses that group. To verify one fully pinned review independently, use the same trusted checkpoint file and digest.

```sh
python -m ai_factory.queued_review --store "$store" verify "$member_task_id" \
  --checkpoint "$checkpoint_file" "$trusted_sha256"
```

This checks the selected task and receipt against the stored evidence. It reports `verification_scope=single_review` and `group_verified=false`. Do not combine it with manual pins. Keep the group open for review until the missing evidence is resolved.

The audit reconciles task and journal state, then checks the retained bytes. It prints counts only. Exit 0 means the submitted pins match all consistent completions and no reconciliation problem or blocked task was found. Exit 1 flags untracked task files, unexpected outputs, missing, changed or uncovered reviews (including older completions without receipts), or a queue problem. Exit 2 means the audit could not run. Inspect individual pins with `verify` and preserve earlier independent evidence for older reviews. These separate reads cannot establish an atomic snapshot, worker availability or approval.

After a mixed restore, `unexpected_receipts` counts retained database receipts without a matching, consistently completed review. Reconciliation reads receipt and task IDs in one SQLite transaction. Filesystem checks remain separate. Queue health counts these conflicts as `unexpected_receipt` and the existing `reconciliation_required` alert includes them without exposing IDs or adding jobs to queue depth. Preserve all copies and reconcile the original task, journal and completion pins. A retained receipt prevents the same ID from being registered, handed off or leased again, even when the restored task still appears queued. The queue does not skip that head. Older databases without the receipt table remain readable.

Use the default SQLite rollback mode. Stop writers before inspection. Registration, handoff, verification, audit, FIFO inspection, reconciliation and queue health checks refuse a queue in WAL mode or with journal sidecars. Even a read-only SQLite connection can create files in WAL mode. Preserve the complete store for manual recovery if this happens. Never remove sidecars to force the check.

The handoff permits other journal readers. Before taking a lease, a submission locks the prepared journal exclusively and checks that two more records fit within its limits. It holds the lock through the FIFO claim and the start checkpoint, then releases it before QA. If the journal is busy or full, preserve it and check the operator and queue state. A failure after a claim can still leave a lease without a matching checkpoint. Reconcile before taking any further action.

When registering a new ID, retain the database and its original tasks, journal and runs directories together. Stop for manual reconciliation if an existing database lacks any directory or if a database is missing but any tasks, journals or nested run directories remain. Unrelated loose files under other IDs stay in place and are flagged by the audit. Registration checks all three locations before creating directories in a new store. Keep writers stopped during restore. The identity checks detect replacement at registration boundaries and cannot make separate SQLite and file writes atomic.

### Read a stopped supervised review store

Stop writers first. Use the private store from `prepare` or `prepare-project` and
the original task digest from its registration response.

```sh
python -m ai_factory.queued_review --store "$STORE" health
python -m ai_factory.queued_review --store "$STORE" status "$TASK" --task-sha256 "$PIN"
```

Both commands return JSON without taking a lease, issuing a prompt or rerunning work.
Exit 0 means no diagnostic alert in scope, 1 requires attention (including a recorded
lease or a completed task awaiting review for `status`), and 2 refuses the input.
A stopped store cannot prove worker liveness. Reads across SQLite and files are
not atomic. A task status never authorizes dispatch or retry.

After a restore, the task file, SQLite row and journal must agree on branch and
revision. The supervised `status`, `health` and `handoff` commands compare the
registered task with the queue, including each assessment run's commit or the
project commit. A clean group audit also requires pending revisions to match.
Keep independent task pins outside the store. A stale lease, previous attempt
or pending action blocks handoff and is checked again inside the claim transaction.
Stop for manual reconciliation instead of skipping the queue head.

For a leased task, `status` reports `lease_expired` only when inspecting the lease. The deadline itself is still valid. An expired lease requires manual inspection and never triggers a retry. Both inspection commands reject malformed lease tokens without printing them.

The supervised `health` command checks the queue, journal and top-level inventory.
A completed review requires a retained receipt row and a real output directory.
Missing either causes exit 2. Untracked payloads or output entries cause exit 1
and appear only as counts in `unexpected_tasks` and `unexpected_outputs`.
Preserve all copies for manual reconciliation. Health does not hash run contents
or authenticate receipt bytes. General queue telemetry still supports older
metadata-only queues.
`status` checks one task, including local receipt integrity for completed reviews.
Use `verify` with an independent receipt pin or `audit` for whole-group verification.
