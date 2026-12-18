"""Phase 0 factory. Run python -m ai_factory.phase_zero --help."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

from .codex_artifact import CodexArtifact, MAX_BYTES
from .review_queue import prepare_review_queue, unique_fields

EXAMPLE = Path(__file__).with_name('examples') / 'build-summary.json'


class CodingAgent:
    mode = 'simulation'

    def write(self):
        return 'SELECT status, COUNT(*) FROM builds GROUP BY status ORDER BY status;\n'


class SuppliedSql:
    mode = 'supplied-sql'

    def __init__(self, stream):
        self.stream = stream
        self.raw = None

    def write(self):
        if self.raw is None:
            self.raw = self.stream.read(MAX_BYTES + 1)
        if not 0 < len(self.raw) <= MAX_BYTES:
            raise ValueError('invalid candidate size')
        return self.raw.decode('utf-8')


class QAAgent:
    # Restrict grammar before SQLite sees model output. Only this report recipe is supported.
    vocabulary = set('select status count from builds as total group by order asc desc distinct'.split())
    cases = (
        ([], []),
        (['queued'], [('queued', 1)]),
        (['queued', 'failed', 'queued', 'done'], [('done', 1), ('failed', 1), ('queued', 2)]),
        (['done', 'queued', 'failed', 'done', 'queued', 'done'],
         [('done', 3), ('failed', 1), ('queued', 2)]),
    )

    def check(self, query, *, sample=None):
        if not query or len(query.encode()) > MAX_BYTES:
            raise ValueError('invalid candidate size')
        tokens = re.findall(r'[a-zA-Z]+|[^\s]', query)
        if any(t.lower() not in self.vocabulary and t not in '(),*;' for t in tokens):
            raise ValueError('unsupported SQL token')
        cases = list(self.cases)
        if sample is not None:
            cases.append((sample, sorted(Counter(sample).items())))
        for statuses, expected in cases:
            with closing(sqlite3.connect(':memory:')) as db:
                db.execute('CREATE TABLE builds(status TEXT)')
                db.executemany('INSERT INTO builds VALUES (?)', [(s,) for s in statuses])
                db.execute('PRAGMA query_only=ON')
                limit_reached = False

                def stop_at_limit():
                    nonlocal limit_reached
                    limit_reached = True
                    return 1

                db.set_progress_handler(stop_at_limit, 10000)
                try:
                    rows = db.execute(query).fetchmany(len(expected) + 1)
                except sqlite3.Error as exc:
                    # An external interruption can report the same SQLite code.
                    # Only our own progress callback proves a deterministic cutoff.
                    if limit_reached:
                        raise ValueError('SQL instruction limit reached') from None
                    # This fixed schema rejects invalid queries and multiple statements
                    # deterministically. Keep setup and transient errors retryable.
                    if (isinstance(exc, sqlite3.ProgrammingError)
                            or getattr(exc, 'sqlite_errorcode', None) == sqlite3.SQLITE_ERROR):
                        raise ValueError('invalid candidate SQL') from None
                    raise
                if rows != expected:
                    raise ValueError('wrong result')
        if sample is not None:
            return len(cases), dict(rows)
        return len(cases)


def run(task, root, *, attempts=1, coder=None, qa=None, raise_io_errors=False):
    """Coordinate one synthetic recipe and return its private evidence directory and status."""
    if type(attempts) is not int or attempts not in (1, 2):
        raise ValueError('attempts must be 1 or 2')
    coder = CodingAgent() if coder is None else coder
    qa = QAAgent() if qa is None else qa
    directory = Path(tempfile.mkdtemp(prefix='coden-run-', dir=root))

    def record(role, status, **fields):
        event = dict(time=datetime.now(timezone.utc).isoformat(), mode=coder.mode,
                     role=role, status=status, **fields)
        with (directory / 'events.jsonl').open('a', encoding='utf-8') as log:
            log.write(json.dumps(event) + '\n')

    review = prepare_review_queue([task], budget_usd=0)
    if not review['valid']:
        record('orchestrator', 'blocked', errors=review['errors'])
        return directory, 'blocked'
    if task.get('recipe') != 'build-summary' or task['requested_actions'] != ['run_tests']:
        record('orchestrator', 'blocked', reason='unsupported recipe or actions')
        return directory, 'blocked'

    sample = task.get('sample_statuses')
    if 'sample_statuses' in task:
        allowed = ('success', 'failure', 'skipped', 'cancelled', 'pending')
        if (not isinstance(sample, list) or len(sample) > 100
                or any(item not in allowed for item in sample)
                or type(qa) is not QAAgent or type(coder) is not SuppliedSql):
            record('orchestrator', 'blocked', reason='invalid sample or unsupported source')
            return directory, 'blocked'

    record('orchestrator', 'planned', task_id=task['id'], recipe='build-summary', steps=['coding', 'qa', 'human_review'],
           budget_usd=0, attempts=attempts, execution_authorized=False)
    fixed_sql_review = type(coder) is SuppliedSql and type(qa) is QAAgent
    for attempt in range(1, attempts + 1):
        role = 'coding'
        try:
            query = coder.write()
            if len(query.encode()) > MAX_BYTES:
                raise ValueError('oversized artifact')
            filename = f'candidate-{attempt}.sql'
            (directory / filename).write_text(query, encoding='utf-8')
            record(role, 'candidate', attempt=attempt, artifact=filename)
            role = 'qa'
            if sample is None:
                passed = qa.check(query)
            else:
                passed, counts = qa.check(query, sample=sample)
                (directory / 'summary.json').write_text(json.dumps(counts) + '\n', encoding='utf-8')
            record(role, 'passed', attempt=attempt, passed=passed)
        except Exception as exc:
            # SDK errors may include request details. Only emit fixed diagnostics.
            reason = 'wrong result' if type(exc) is ValueError and exc.args == ('wrong result',) else type(exc).__name__
            record(role, 'failed', attempt=attempt, reason=reason)
            if raise_io_errors and isinstance(exc, OSError):
                # The queue must retain an interrupted lease for reconciliation.
                raise
            if (type(coder) is SuppliedSql and role == 'coding'
                    and coder.raw is not None and isinstance(exc, ValueError)):
                # Cached empty, oversized or invalid UTF-8 input cannot change on retry.
                break
            if fixed_sql_review and role == 'qa' and isinstance(exc, ValueError):
                # The same bytes would fail the same built-in acceptance check again.
                break
            continue
        record('orchestrator', 'awaiting_human_review')
        return directory, 'awaiting_human_review'
    record('orchestrator', 'failed')
    return directory, 'failed'


def assessment_statuses(path, pin=None):
    return report_statuses(read_assessment(path), pin)


def read_assessment(path):
    with path.open('rb') as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError('oversized assessment')
    return json.loads(raw, object_pairs_hook=unique_fields)


def report_statuses(report, pin):
    if not isinstance(report, dict):
        raise ValueError('invalid report')
    scope = 'EXPECTED_JOB_METADATA_ONLY'
    if pin is not None:
        scope = 'PINNED_RUN_METADATA_ONLY'
        run, sha, attempt = pin
        if (not re.fullmatch(r'[a-f0-9]{40}', sha) or report.get('head_sha') != sha
                or report.get('state') != 'EXPECTED_JOBS_SUCCEEDED'):
            raise ValueError('invalid pinned run')
        for field, expected in (('run_id', run), ('run_attempt', attempt)):
            if (not re.fullmatch(r'[1-9][0-9]*', expected)
                    or type(report.get(field)) is not int or str(report[field]) != expected):
                raise ValueError('invalid run identity')
    if (report.get('scope') != scope
            or report.get('runtime_authorized') is not False
            or report.get('release_authorized') is not False
            or type(report.get('unexpected_job_records')) is not int
            or report['unexpected_job_records'] != 0):
        raise ValueError('invalid assessment')
    results = report.get('results')
    if not isinstance(results, dict) or not 1 <= len(results) <= 100:
        raise ValueError('invalid job count')
    labels = {'failed': 'failure', 'success': 'success', 'pending': 'pending', 'skipped': 'skipped'}
    statuses = []
    for name, result in results.items():
        if not name.strip() or not isinstance(result, str) or result not in labels:
            raise ValueError('unresolved job record')
        statuses.append(labels[result])
    state = 'EXPECTED_JOBS_SUCCEEDED' if all(s == 'success' for s in statuses) else 'INCOMPLETE'
    if report.get('state') != state:
        raise ValueError('inconsistent assessment')
    return statuses


def import_assessments(path, pins, *, factory_pr=False):
    required = {}
    if factory_pr:
        profile = read_assessment(Path(__file__).with_name('factory_pr_checks.json'))
        required = profile['workflows'].copy()
        if not pins or len(pins) != len(required) or len(pins) < 2:
            raise ValueError('incomplete factory PR pins')
    if not pins or len(pins) == 1:
        return assessment_statuses(path, pins[0] if pins else None)
    if (len(pins) > 100 or len({pin[0] for pin in pins}) != len(pins)
            or len({pin[1] for pin in pins}) != 1):
        raise ValueError('expected distinct runs on one commit')
    reports = read_assessment(path)
    if not isinstance(reports, list) or len(reports) != len(pins):
        raise ValueError('incomplete run batch')
    statuses = []
    for report, pin in zip(reports, pins):
        statuses.extend(report_statuses(report, pin))
        if factory_pr:
            workflow = report.get('workflow_path')
            if (report.get('repository') != profile['repository']
                    or report.get('event') != profile['event']
                    or not isinstance(workflow, str) or workflow not in required
                    or set(report['results']) != set(required.pop(workflow))):
                raise ValueError('unexpected factory PR workflow or jobs')
        if len(statuses) > 100:
            raise ValueError('too many jobs')
    return statuses


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', type=Path, default=EXAMPLE)
    parser.add_argument('--output', type=Path, help='Existing parent directory (default: system temp)')
    parser.add_argument('--attempts', type=int, choices=(1, 2), default=1)
    parser.add_argument('--job-assessment', type=Path, help='CODEN Cloud MCP expected-job JSON for SQL QA')
    parser.add_argument('--factory-pr', action='store_true',
                        help='Require all workflows in the CODEN three-check PR profile')
    parser.add_argument('--job-pin', action='append', nargs=3, metavar=('RUN_ID', 'HEAD_SHA', 'ATTEMPT'),
                        help='Repeat in report order for distinct successful runs on one commit')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--sql-stdin', action='store_true',
                        help='Review a UTF-8 SQL candidate from standard input (4096 bytes maximum)')
    source.add_argument('--codex-artifact', nargs=2, metavar=('SESSION', 'TURN'),
                        help='Read an existing Codex artifact via the Agents API')
    args = parser.parse_args(argv)
    try:
        task = json.loads(args.task.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
        if (args.factory_pr or args.job_pin) and args.job_assessment is None:
            parser.error('--factory-pr and --job-pin require --job-assessment')
        if args.job_assessment is not None:
            if not args.sql_stdin or not isinstance(task, dict) or 'sample_statuses' in task:
                parser.error('--job-assessment requires --sql-stdin and no inline sample')
            task['sample_statuses'] = import_assessments(args.job_assessment, args.job_pin, factory_pr=args.factory_pr)
        if args.codex_artifact:
            from openai import OpenAI
            with OpenAI(max_retries=0, timeout=15.0) as client:
                result = run(task, args.output, attempts=args.attempts,
                             coder=CodexArtifact(client, *args.codex_artifact))
        elif args.sql_stdin:
            result = run(task, args.output, attempts=args.attempts, coder=SuppliedSql(sys.stdin.buffer))
        else:
            result = run(task, args.output, attempts=args.attempts)
    except Exception as exc:
        parser.exit(2, f'Factory input or setup error ({type(exc).__name__})\n')
    directory, status = result
    print(json.dumps({'status': status, 'directory': str(directory)}))
    return int(status != 'awaiting_human_review')


if __name__ == '__main__':
    raise SystemExit(main())
