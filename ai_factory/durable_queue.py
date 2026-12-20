"""Local SQLite job tracking and leasing for offline *synthetic* factory tasks.

NOT an executor or approval authority. It stores no task descriptions, prompts,
secrets or full artifacts; an expired lease goes to NEEDS_REVIEW, never to an
automatically runnable state. Operator-controlled store and trusted caller only.
"""

from contextlib import closing, contextmanager
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import checkpoint

DIGEST = re.compile(r'[a-f0-9]{64}\Z')
OUTCOMES = frozenset({'awaiting_human_review', 'failed', 'blocked'})
QUEUED_HEAD = "SELECT * FROM tasks WHERE status='queued' ORDER BY created_at,task_id LIMIT 1"


def has_sidecars(path):
    return any(os.path.lexists(str(path) + suffix) for suffix in ('-wal', '-shm', '-journal'))


@contextmanager
def inspect_queue(db_path):
    """Read a stopped rollback-mode queue without creating SQLite sidecars."""
    path = Path(db_path).absolute()
    if (any(p.is_symlink() for p in (path, *path.parents))
            or not path.is_file() or has_sidecars(path)):
        raise ValueError('expected a stopped queue without sidecars')
    # SQLite format bytes 18 and 19 are the write/read versions. Even mode=ro
    # can create -wal and -shm files on a WAL database (version 2).
    with path.open('rb') as handle:
        if handle.read(20)[18:20] != b'\x01\x01':
            raise ValueError('expected a rollback-mode queue')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        yield db


def _has_receipts(db):
    # Queues created before supervised receipts have no receipt table.
    return db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='review_receipts'"
    ).fetchone() is not None


def _require_unreviewed(db, task_id):
    # Only retained rows are evidence of earlier work. Receipt creation and
    # schema validation at completion still belong to the finish transaction.
    if not _has_receipts(db) or not db.execute("SELECT 1 FROM review_receipts LIMIT 1").fetchone():
        return
    if db.execute("SELECT 1 FROM review_receipts WHERE task_id=?", (task_id,)).fetchone():
        raise ValueError("retained review requires reconciliation")


def unexpected_receipts(db_path, completed, limit):
    """Count retained rows without a distinct, consistent completed task."""
    with inspect_queue(db_path) as db:
        if not _has_receipts(db):
            return 0
        rows = db.execute("SELECT task_id FROM review_receipts LIMIT ?", (limit + 1,)).fetchall()
    if len(rows) > limit:
        raise ValueError("too many retained reviews")
    return len(rows) - len(completed.intersection(row[0] for row in rows))


class DurableQueue:
    def __init__(self, db_path, *, create=True):
        self.path = Path(db_path)
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError('symlink queue database forbidden')
        if not create:
            if not self.path.is_file():
                raise ValueError('existing queue required')
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect(initialize=True)) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY, branch TEXT NOT NULL, commit_sha TEXT NOT NULL,
                task_sha256 TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                lease_token TEXT, lease_until REAL, next_action TEXT,
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            )''')
        os.chmod(self.path, 0o600)

    def _connect(self, *, initialize=False):
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError('symlink queue database forbidden')
        # Only constructor initialization may create a new file. Disappearance
        # during a claim or acknowledgement is an outage, not a fresh queue.
        mode = 'rwc' if initialize else 'rw'
        uri = self.path.absolute().as_uri() + '?mode=' + mode
        db = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=5000')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA trusted_schema=OFF')
        return db

    @staticmethod
    def _now(value):
        now = time.time() if value is None else value
        if type(now) not in (int, float):
            raise ValueError('invalid timestamp')
        try:
            valid = math.isfinite(now) and now >= 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError('invalid timestamp')
        return float(now)

    @staticmethod
    def _duration(value):
        if type(value) is not int or not 1 <= value <= 3600:
            raise ValueError('invalid lease duration')
        return value

    @staticmethod
    def _summary(row):
        if row is None:
            raise ValueError('unknown task')
        return dict(task_id=row['task_id'], branch=row['branch'], commit=row['commit_sha'],
                    task_sha256=row['task_sha256'], status=row['status'],
                    attempts=row['attempts'], next_action=row['next_action'],
                    execution_authorized=False)

    def enqueue(self, task_id, branch, commit, task_sha256):
        checkpoint._id(task_id)
        checkpoint._branch(branch)
        checkpoint._commit(commit)
        if not branch or not commit or not isinstance(task_sha256, str) or not DIGEST.fullmatch(task_sha256):
            raise ValueError('branch, commit and SHA-256 required')
        now = self._now(None)
        with closing(self._connect()) as db:
            try:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    _require_unreviewed(db, task_id)
                    db.execute('INSERT INTO tasks(task_id,branch,commit_sha,task_sha256,status,created_at,updated_at) '
                               'VALUES(?,?,?,?,?,?,?)',
                               (task_id, branch, commit, task_sha256, 'queued', now, now))
            except sqlite3.IntegrityError as exc:
                raise ValueError('task already exists') from exc
        return self.read(task_id)

    def read(self, task_id):
        checkpoint._id(task_id)
        with closing(self._connect()) as db:
            return self._summary(db.execute('SELECT * FROM tasks WHERE task_id=?', (task_id,)).fetchone())

    @classmethod
    def peek(cls, db_path, *, task_id=None, with_receipt=False):
        """Read a known ID or the FIFO head without initializing a restored store."""
        if task_id is not None:
            checkpoint._id(task_id)
        with inspect_queue(db_path) as db:
            db.row_factory = sqlite3.Row
            if with_receipt:
                # Legacy stores remain readable. Never create a receipt on inspection.
                if task_id is None or not _has_receipts(db):
                    raise ValueError("no retained review receipt")
                row = db.execute(
                    "SELECT t.*,r.answer_sha256,r.receipt_sha256 FROM tasks t "
                    "JOIN review_receipts r USING(task_id) WHERE t.task_id=?", (task_id,)
                ).fetchone()
                if (row is None or row["status"] != "awaiting_human_review"
                        or row["attempts"] != 1 or row["lease_token"] is not None
                        or row["lease_until"] is not None or row["next_action"] != "human_review"):
                    raise ValueError("expected one completed review")
                return dict(cls._summary(row), answer_sha256=row["answer_sha256"],
                            receipt_sha256=row["receipt_sha256"])
            if task_id is None:
                row = db.execute(QUEUED_HEAD).fetchone()
            else:
                row = db.execute('SELECT * FROM tasks WHERE task_id=?', (task_id,)).fetchone()
            if row is None and task_id is not None:
                _require_unreviewed(db, task_id)
            elif task_id is None and row is not None:
                _require_unreviewed(db, row['task_id'])
        return None if row is None else cls._summary(row)

    def claim(self, worker_id, *, now=None, lease_seconds=60, expected_task_id=None,
              expected_task_sha256=None, expected_revision=None):
        """Optionally require a specific FIFO head under the same transaction."""
        checkpoint._id(worker_id)
        if expected_task_id is not None:
            checkpoint._id(expected_task_id)
        if expected_task_sha256 is not None and (
                expected_task_id is None or not isinstance(expected_task_sha256, str)
                or not DIGEST.fullmatch(expected_task_sha256)):
            raise ValueError('expected task identity required')
        if expected_revision is not None and (
                expected_task_sha256 is None or not isinstance(expected_revision, tuple)
                or len(expected_revision) != 2 or not checkpoint._branch(expected_revision[0])
                or not checkpoint._commit(expected_revision[1])):
            raise ValueError('expected branch and commit required')
        self._duration(lease_seconds)
        with closing(self._connect()) as db:
            with db:
                db.execute('BEGIN IMMEDIATE')
                stamp = self._now(now)
                row = db.execute(QUEUED_HEAD).fetchone()
                if row is None or (expected_task_id is not None and row["task_id"] != expected_task_id):
                    return None
                if expected_task_sha256 is not None and row["task_sha256"] != expected_task_sha256:
                    return None
                if expected_revision is not None and (
                        (row["branch"], row["commit_sha"]) != expected_revision
                        or row["attempts"] != 0 or row["lease_token"] is not None
                        or row["lease_until"] is not None):
                    return None
                # Recheck under the write lock even when a handoff already read the head.
                _require_unreviewed(db, row['task_id'])
                token = uuid4().hex
                db.execute("UPDATE tasks SET status='leased', attempts=attempts+1, "
                           'lease_token=?,lease_until=?,updated_at=? WHERE task_id=?',
                           (token, stamp + lease_seconds, stamp, row['task_id']))
                info = self._summary(db.execute('SELECT * FROM tasks WHERE task_id=?',
                                                (row['task_id'],)).fetchone())
                return dict(info, worker_id=worker_id, lease_token=token,
                            lease_until=stamp + lease_seconds)

    def heartbeat(self, task_id, lease_token, *, now=None, extend_seconds=60):
        checkpoint._id(task_id)
        self._duration(extend_seconds)
        if not isinstance(lease_token, str) or not re.fullmatch(r'[a-f0-9]{32}', lease_token):
            raise ValueError('invalid lease token')
        with closing(self._connect()) as db:
            with db:
                db.execute('BEGIN IMMEDIATE')
                stamp = self._now(now)
                cur = db.execute("UPDATE tasks SET lease_until=MAX(lease_until,?),updated_at=? "
                                 "WHERE task_id=? AND status='leased' AND lease_token=? AND lease_until>=?",
                                 (stamp + extend_seconds, stamp, task_id, lease_token, stamp))
                if cur.rowcount != 1:
                    raise ValueError('invalid, stale or expired lease')
                return self._summary(db.execute('SELECT * FROM tasks WHERE task_id=?',
                                                (task_id,)).fetchone())

    def finish(self, task_id, lease_token, outcome, *, now=None, review_receipt=None):
        checkpoint._id(task_id)
        if outcome not in OUTCOMES:
            raise ValueError('not a permitted queue outcome')
        if not isinstance(lease_token, str) or not re.fullmatch(r'[a-f0-9]{32}', lease_token):
            raise ValueError('invalid lease token')
        with closing(self._connect()) as db:
            with db:
                db.execute('BEGIN IMMEDIATE')
                stamp = self._now(now)
                cur = db.execute('UPDATE tasks SET status=?,lease_token=NULL,lease_until=NULL, '
                                 'next_action=?,updated_at=? WHERE task_id=? AND status=? '
                                 'AND lease_token=? AND lease_until>=?',
                                 (outcome, 'human_review' if outcome == 'awaiting_human_review'
                                  else 'inspect_last_run', stamp, task_id, 'leased', lease_token, stamp))
                if cur.rowcount != 1:
                    raise ValueError('invalid or expired lease')
                result = self._summary(db.execute("SELECT * FROM tasks WHERE task_id=?",
                                                  (task_id,)).fetchone())
                if review_receipt is not None:
                    if (outcome != "awaiting_human_review" or result["attempts"] != 1
                            or not isinstance(review_receipt, dict)
                            or any(review_receipt.get(k) != result[k] for k in
                                   ("task_id", "task_sha256", "commit", "branch"))
                            or any(not isinstance(review_receipt.get(k), str)
                                   or not DIGEST.fullmatch(review_receipt[k])
                                   for k in ("answer_sha256", "receipt_sha256"))):
                        raise ValueError("review receipt identity mismatch")
                    # Commit the two pins and the transition together or neither.
                    db.execute("CREATE TABLE IF NOT EXISTS review_receipts ("
                               "task_id TEXT PRIMARY KEY,answer_sha256 TEXT NOT NULL,"
                               "receipt_sha256 TEXT NOT NULL)")
                    db.execute("INSERT INTO review_receipts(task_id,answer_sha256,receipt_sha256) "
                               "VALUES (?,?,?)", (task_id, review_receipt["answer_sha256"],
                                                 review_receipt["receipt_sha256"]))
                    result["receipt_sha256"] = review_receipt["receipt_sha256"]
                return result

    def recover_expired(self, *, now=None):
        """Quarantine expired leases for human inspection; NEVER re-enqueue."""
        with closing(self._connect()) as db:
            with db:
                db.execute('BEGIN IMMEDIATE')
                stamp = self._now(now)
                count = db.execute("UPDATE tasks SET status='needs_review',lease_token=NULL,"
                                   "lease_until=NULL,next_action='inspect_last_run',updated_at=? "
                                   "WHERE status='leased' AND lease_until<?", (stamp, stamp)).rowcount
                return count
