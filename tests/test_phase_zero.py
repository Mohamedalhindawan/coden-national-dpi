import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from ai_factory.phase_zero import CodingAgent, QAAgent, run, EXAMPLE
from ai_factory.codex_artifact import CodexArtifact


class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.task = json.loads(EXAMPLE.read_text())

    def execute(self, **kwargs):
        return run(self.task, self.root, **kwargs)

    def test_pipeline_keeps_artifact_and_role_evidence(self):
        directory, status = self.execute()
        self.assertEqual(status, 'awaiting_human_review')
        events = [json.loads(line) for line in (directory/'events.jsonl').read_text().splitlines()]
        self.assertEqual([e['role'] for e in events], ['orchestrator', 'coding', 'qa', 'orchestrator'])
        self.assertEqual(events[2]['passed'], 4)
        self.assertIn('COUNT', (directory/'candidate-1.sql').read_text())
        self.assertNotEqual(directory, self.execute()[0])

    def test_qa_rejects_wrong_results_and_forbidden_statements(self):
        for sql in ['SELECT status FROM builds', 'DELETE FROM builds',
                    "ATTACH DATABASE '/tmp/out' AS data", 'SELECT randomblob(1000000)']:
            with self.subTest(sql=sql), self.assertRaises((ValueError, sqlite3.Error)):
                QAAgent().check(sql)

    def test_build_summary_rejects_ordering_by_count(self):
        query = ('SELECT status, COUNT(*) AS total FROM builds '
                 'GROUP BY status ORDER BY total ASC, status ASC')
        with self.assertRaisesRegex(ValueError, 'wrong result'):
            QAAgent().check(query)

    def test_retries_retain_failed_candidate(self):
        coder = Mock(spec=CodingAgent)
        coder.mode = 'simulation'
        coder.write.side_effect = ['SELECT status FROM builds', CodingAgent().write()]
        directory, status = self.execute(coder=coder, attempts=2)
        self.assertEqual(status, 'awaiting_human_review')
        self.assertTrue((directory/'candidate-2.sql').exists())
        self.assertIn('wrong result', (directory/'events.jsonl').read_text())

    def test_supplied_sql_does_not_repeat_a_rejected_candidate(self):
        import subprocess
        import sys

        cmd = [sys.executable, '-m', 'ai_factory.phase_zero', '--sql-stdin',
               '--attempts', '2', '--output', str(self.root)]
        sql = b'SELECT status, COUNT(*) FROM builds GROUP BY status ORDER BY status DESC'
        result = subprocess.run(cmd, input=sql, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        response = json.loads(result.stdout)
        self.assertEqual(response['status'], 'failed')
        directory = Path(response['directory'])
        events = [json.loads(line) for line in (directory/'events.jsonl').read_text().splitlines()]
        self.assertEqual([e['reason'] for e in events if e['role'] == 'qa'], ['wrong result'])
        self.assertEqual((directory/'candidate-1.sql').read_bytes(), sql)
        self.assertFalse((directory/'candidate-2.sql').exists())

    def test_supplied_sql_does_not_retry_invalid_cached_input(self):
        from io import BytesIO
        from ai_factory.phase_zero import SuppliedSql

        for candidate in (b'', b'x' * 4097, b'\xff'):
            with self.subTest(size=len(candidate)):
                directory, status = self.execute(coder=SuppliedSql(BytesIO(candidate)), attempts=2)
                self.assertEqual(status, 'failed')
                events = [json.loads(line) for line in (directory/'events.jsonl').read_text().splitlines()]
                failures = [event for event in events if event['role'] == 'coding' and event['status'] == 'failed']
                self.assertEqual(len(failures), 1)
                self.assertFalse(list(directory.glob('*.sql')))

    def test_cached_query_rejections_do_not_emit_a_second_artifact(self):
        from io import BytesIO

        from ai_factory.phase_zero import SuppliedSql

        for sql in (b"SELECT status, FROM builds", b"SELECT total FROM builds",
                    b"SELECT status FROM builds; SELECT status FROM builds"):
            with self.subTest(candidate=sql):
                directory, status = self.execute(coder=SuppliedSql(BytesIO(sql)), attempts=2)
                self.assertEqual(status, "failed")
                self.assertEqual((directory / "candidate-1.sql").read_bytes(), sql)
                self.assertFalse((directory / "candidate-2.sql").exists())
                raw = (directory / "events.jsonl").read_text()
                events = [json.loads(s) for s in raw.splitlines() if s]
                self.assertEqual([e["attempt"] for e in events if e["role"] == "qa"], [1])
                self.assertNotIn(sql.decode(), raw)
                self.assertNotIn("syntax error", raw)

    def test_fixed_query_hitting_instruction_limit_is_not_retried(self):
        from io import BytesIO

        from ai_factory.phase_zero import SuppliedSql

        cases = [
            (None, ("SELECT status, COUNT(*) FROM builds GROUP BY status ORDER BY "
                   "(SELECT COUNT(*) FROM builds, builds, builds, builds, builds, builds), status")),
            (["success"] * 100, ("SELECT status, COUNT(*) FROM builds GROUP BY status ORDER BY "
                               "(SELECT COUNT(*) FROM builds, builds), status")),
        ]
        for sample, sql in cases:
            with self.subTest(on_sample=sample is not None):
                if sample is not None:
                    self.assertEqual(QAAgent().check(sql), 4)
                    self.task["sample_statuses"] = sample
                with self.assertRaisesRegex(ValueError, "SQL instruction limit reached"):
                    QAAgent().check(sql, sample=sample)
                directory, status = self.execute(coder=SuppliedSql(BytesIO(sql.encode())), attempts=2)
                self.assertEqual(status, "failed")
                self.assertEqual((directory / "candidate-1.sql").read_text(), sql)
                self.assertFalse((directory / "candidate-2.sql").exists())
                self.assertFalse((directory / "summary.json").exists())
                log = (directory / "events.jsonl").read_text()
                events = [json.loads(line) for line in log.splitlines()]
                self.assertEqual([e["attempt"] for e in events if e["role"] == "qa"], [1])
                self.assertNotIn(sql, log)

    def test_interruption_outside_the_instruction_limit_can_retry(self):
        from io import BytesIO
        from unittest.mock import patch

        from ai_factory.phase_zero import SuppliedSql

        sql = CodingAgent().write()
        interruptions = [True]

        class InterruptedConnection(sqlite3.Connection):
            def execute(self, statement, *args):
                if statement == sql and interruptions:
                    interruptions.pop()
                    problem = sqlite3.OperationalError("private interruption detail")
                    problem.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
                    raise problem
                return super().execute(statement, *args)

        with patch("ai_factory.phase_zero.sqlite3.connect", InterruptedConnection):
            directory, status = self.execute(coder=SuppliedSql(BytesIO(sql.encode())), attempts=2)
        self.assertEqual(status, "awaiting_human_review")
        self.assertTrue((directory / "candidate-2.sql").is_file())
        self.assertNotIn("private interruption detail", (directory / "events.jsonl").read_text())

    def test_setup_error_is_not_misclassified_as_invalid_sql(self):
        from io import BytesIO
        from unittest.mock import patch

        from ai_factory.phase_zero import SuppliedSql

        connect = sqlite3.connect
        problem = sqlite3.OperationalError("private setup detail")
        problem.sqlite_errorcode = sqlite3.SQLITE_ERROR
        failures = [problem]

        def connect_once(*args, **kwargs):
            if failures:
                raise failures.pop()
            return connect(*args, **kwargs)

        with patch("ai_factory.phase_zero.sqlite3.connect", side_effect=connect_once):
            sql = SuppliedSql(BytesIO(CodingAgent().write().encode()))
            directory, status = self.execute(coder=sql, attempts=2)
        self.assertEqual(status, "awaiting_human_review")
        self.assertTrue((directory / "candidate-2.sql").is_file())
        self.assertNotIn("private setup detail", (directory / "events.jsonl").read_text())

    def test_supplied_sql_retries_when_sqlite_is_temporarily_unavailable(self):
        from io import BytesIO
        from unittest.mock import patch
        from ai_factory.phase_zero import SuppliedSql

        connect = sqlite3.connect
        calls = 0

        def connect_after_first_attempt(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise sqlite3.OperationalError('temporary database failure')
            return connect(*args, **kwargs)

        coder = SuppliedSql(BytesIO(CodingAgent().write().encode()))
        with patch('ai_factory.phase_zero.sqlite3.connect', side_effect=connect_after_first_attempt):
            directory, status = self.execute(coder=coder, attempts=2)
        self.assertEqual(status, 'awaiting_human_review')
        self.assertTrue((directory/'candidate-2.sql').exists())

    def test_supplied_sql_reports_verified_synthetic_counts(self):
        from io import BytesIO
        from ai_factory.phase_zero import SuppliedSql

        self.task['sample_statuses'] = ['failure', 'success', 'success']
        directory, status = self.execute(coder=SuppliedSql(BytesIO(CodingAgent().write().encode())))
        self.assertEqual(status, 'awaiting_human_review')
        report = json.loads((directory / 'summary.json').read_text())
        self.assertEqual(report, {'failure': 1, 'success': 2})

    def test_invalid_sample_blocks_before_coding(self):
        for sample in (None, 'success', ['unknown'], ['success'] * 101, [{}]):
            with self.subTest(sample=type(sample)):
                self.task['sample_statuses'] = sample
                coder = Mock(mode='supplied-sql')
                directory, status = self.execute(coder=coder)
                self.assertEqual(status, 'blocked')
                coder.write.assert_not_called()
                self.assertFalse((directory / 'summary.json').exists())

    def test_job_assessment_cli(self):
        import subprocess
        import sys

        path = self.root / 'assessment.json'
        report = dict(scope='EXPECTED_JOB_METADATA_ONLY', results={'a': 'failed', 'b': 'success'},
                      unexpected_job_records=0, state='INCOMPLETE',
                      runtime_authorized=False, release_authorized=False)
        cmd = [sys.executable, '-m', 'ai_factory.phase_zero', '--sql-stdin',
               '--job-assessment', str(path), '--output', str(self.root)]
        for changes in ({}, {'results': {'a': 'missing'}}, {'results': {'a': 'ambiguous'}},
                        {'results': {'a': 'unknown'}}, {'unexpected_job_records': 1},
                        {'results': {}}, {'runtime_authorized': True}, {'release_authorized': True},
                        {'state': 'EXPECTED_JOBS_SUCCEEDED'}):
            with self.subTest(changes=changes):
                path.write_text(json.dumps(dict(report, **changes)), encoding='utf-8')
                result = subprocess.run(cmd, input=CodingAgent().write().encode(),
                                        capture_output=True, timeout=10)
                if changes:
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b'')
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    response = json.loads(result.stdout)
                    self.assertEqual(response['status'], 'awaiting_human_review')
                    summary = Path(response['directory']) / 'summary.json'
                    self.assertEqual(json.loads(summary.read_text()), {'failure': 1, 'success': 1})

    def test_pinned_assessment_requires_matching_run_commit_and_attempt(self):
        from ai_factory.phase_zero import assessment_statuses

        path = self.root / 'pinned.json'
        pin = ('10', 'a' * 40, '1')
        report = dict(scope='PINNED_RUN_METADATA_ONLY', run_id=10, head_sha=pin[1],
                      run_attempt=1, results={'contract-tests': 'success'},
                      unexpected_job_records=0, state='EXPECTED_JOBS_SUCCEEDED',
                      runtime_authorized=False, release_authorized=False)
        path.write_text(json.dumps(report))
        self.assertEqual(assessment_statuses(path, pin), ['success'])
        with self.assertRaises(ValueError):
            assessment_statuses(path)
        for changes in (dict(run_id=11), dict(head_sha='b' * 40), dict(run_attempt=2),
                        dict(run_attempt=True), dict(scope='EXPECTED_JOB_METADATA_ONLY'),
                        dict(state='INCOMPLETE'), dict(unexpected_job_records=1),
                        dict(results={'contract-tests': 'failed'})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                path.write_text(json.dumps(dict(report, **changes)))
                assessment_statuses(path, pin)

    def test_batch_pins_are_distinct_ordered_and_atomic(self):
        from ai_factory.phase_zero import import_assessments

        path = self.root / 'batch.json'
        pins = [('10', 'a' * 40, '1'), ('11', 'a' * 40, '2')]
        first = dict(scope='PINNED_RUN_METADATA_ONLY', run_id=10, head_sha=pins[0][1],
                     run_attempt=1, results={'build': 'success'}, unexpected_job_records=0,
                     state='EXPECTED_JOBS_SUCCEEDED', runtime_authorized=False, release_authorized=False)
        second = dict(first, run_id=11, run_attempt=2)
        path.write_text(json.dumps([first, second]))
        self.assertEqual(import_assessments(path, pins), ['success', 'success'])
        for reports, expected in [
                ([first], pins), ([second, first], pins), ([first, first], pins[:1] * 2),
                ([first, dict(second, run_attempt=1)], pins),
                ([first, dict(second, head_sha='b' * 40)], [pins[0], ('11', 'b' * 40, '2')]),
                ([first, dict(second, results={str(i): 'success' for i in range(100)})], pins)]:
            path.write_text(json.dumps(reports))
            with self.assertRaises(ValueError):
                import_assessments(path, expected)

    def test_factory_pr_checks_are_independent_of_supplied_runs(self):
        from ai_factory.phase_zero import import_assessments

        path = self.root / 'reports.json'
        pins = [(str(i), 'a' * 40, '1') for i in range(1, 4)]
        checks = [('prototype-checks', 'contract-tests'),
                  ('ai-factory-intake-dry-run', 'synthetic-intake'),
                  ('factory-dependency-review', 'dependency-review / review')]
        reports = [dict(scope='PINNED_RUN_METADATA_ONLY', run_id=i, run_attempt=1,
                        repository='Mohamedalhindawan/coden-national-dpi', event='pull_request',
                        workflow_path=f'.github/workflows/{name}.yml', head_sha='a' * 40,
                        results={job: 'success'}, unexpected_job_records=0,
                        state='EXPECTED_JOBS_SUCCEEDED', runtime_authorized=False,
                        release_authorized=False) for i, (name, job) in enumerate(checks, 1)]
        path.write_text(json.dumps(reports))
        self.assertEqual(import_assessments(path, pins, factory_pr=True), ['success'] * 3)
        for count in (1, 2):
            path.write_text(json.dumps(reports[:count]))
            with self.assertRaises(ValueError):
                import_assessments(path, pins[:count], factory_pr=True)
        for change in [dict(repository='other'), dict(event='push'), dict(results={'other': 'success'}),
                       dict(workflow_path=reports[0]['workflow_path'], results=reports[0]['results'])]:
            path.write_text(json.dumps(reports[:2] + [dict(reports[2], **change)]))
            with self.subTest(change=change), self.assertRaises(ValueError):
                import_assessments(path, pins, factory_pr=True)

    def test_duplicate_task_fields_rejected_before_sql(self):
        import subprocess
        import sys

        path = self.root / 'task.json'
        task = EXAMPLE.read_text(encoding='utf-8').lstrip()
        path.write_text('{"sample_statuses":["failure"],"sample_statuses":["success"],'
                        + task[1:], encoding='utf-8')
        result = subprocess.run([sys.executable, '-m', 'ai_factory.phase_zero', '--sql-stdin',
                                 '--task', str(path), '--output', str(self.root)],
                                input=CodingAgent().write().encode(), capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b'')
        self.assertEqual(list(self.root.glob('coden-run-*')), [])

    def test_duplicate_assessment_fields_rejected(self):
        from ai_factory.phase_zero import assessment_statuses

        path = self.root / 'duplicate.json'
        path.write_text('{"results":{"a":"failed","a":"success"}}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'duplicate JSON field'):
            assessment_statuses(path)

    def test_attempt_limit(self):
        coder = Mock(spec=CodingAgent)
        coder.mode = 'simulation'
        coder.write.return_value = 'SELECT status FROM builds'
        self.assertEqual(self.execute(coder=coder, attempts=2)[1], 'failed')
        self.assertEqual(coder.write.call_count, 2)
        with self.assertRaises(ValueError):
            self.execute(attempts=3)

    def test_intake_fails_closed(self):
        for changes in [{'estimated_cost_usd': 1}, {'requested_actions':['deploy']},
                        {'data_classification':'personal'}, {'recipe':'unknown'},
                        {'requested_actions':['draft_pull_request']}]:
            with self.subTest(changes=changes):
                task = dict(self.task, **changes)
                coder = Mock(spec=CodingAgent)
                coder.mode = 'simulation'
                directory, status = run(task, self.root, coder=coder)
                self.assertEqual(status, 'blocked')
                coder.write.assert_not_called()
                self.assertFalse(list(directory.glob('*.sql')))

    def test_artifact_requires_matching_turn_and_path_and_size(self):
        from types import SimpleNamespace
        api = Mock()
        store = api.beta.agents.sessions.artifacts
        artifact = SimpleNamespace(id='a', turn_id='t', path='/workspace/outputs/report.sql')
        store.list.return_value = [artifact]
        from contextlib import nullcontext
        response = Mock()
        response.iter_bytes.return_value = [b'SELECT ', b'1']
        store.with_streaming_response.content.return_value = nullcontext(response)
        coder = CodexArtifact(api, 's', 't')
        self.assertEqual(coder.write(), 'SELECT 1')
        store.with_streaming_response.content.assert_called_once_with('a', session_id='s')
        response.iter_bytes.return_value = [b'x' * 4097]
        with self.assertRaises(ValueError):
            coder.write()
        artifact.turn_id = 'different'
        with self.assertRaises(ValueError):
            coder.write()

    def test_cli_defaults_and_invalid_input(self):
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from ai_factory.phase_zero import main
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['--output', str(self.root)]), 0)
        self.assertEqual(json.loads(output.getvalue())['status'], 'awaiting_human_review')
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            main(['--task', str(self.root/'absent')])
        self.assertEqual(error.exception.code, 2)

    def test_sql_stdin_runs_supplied_bytes_through_factory(self):
        import subprocess
        import sys

        sql = b'SELECT status, COUNT(*) AS total FROM builds GROUP BY status ORDER BY status ASC;\n'
        cmd = [sys.executable, '-m', 'ai_factory.phase_zero', '--output', str(self.root), '--sql-stdin']
        for candidate, expected in [(sql, 'awaiting_human_review'), (b'SELECT status FROM builds', 'failed'),
                                    (b' ' * 4097, 'failed'), (b'\xff', 'failed')]:
            with self.subTest(status=expected, size=len(candidate)):
                result = subprocess.run(cmd, input=candidate, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, int(expected == 'failed'), result.stderr)
                response = json.loads(result.stdout)
                self.assertEqual(response['status'], expected)
                path = Path(response['directory'])
                events = [json.loads(line) for line in (path/'events.jsonl').read_text().splitlines()]
                self.assertEqual({event['mode'] for event in events}, {'supplied-sql'})
                if expected == 'awaiting_human_review':
                    self.assertEqual((path/'candidate-1.sql').read_bytes(), sql)
                    self.assertEqual(events[2]['passed'], 4)
                elif len(candidate) > 4096 or candidate == b'\xff':
                    self.assertFalse((path/'candidate-1.sql').exists())

    def test_sql_stdin_and_remote_artifact_are_mutually_exclusive(self):
        import subprocess
        import sys

        result = subprocess.run([sys.executable, '-m', 'ai_factory.phase_zero', '--sql-stdin',
                                 '--codex-artifact', 's', 't'], input=b'', capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'not allowed with argument', result.stderr)

    def test_sdk_artifact_flow_without_network(self):
        try:
            from openai import OpenAI
            import httpx2 as httpx
        except ImportError:
            self.skipTest('optional OpenAI SDK unavailable')
        routes = []

        def respond(request):
            routes.append((request.method, request.url.path))
            self.assertEqual(request.headers['OpenAI-Beta'], 'agents=v1')
            if request.url.path.endswith('/content'):
                return httpx.Response(200, content=CodingAgent().write().encode())
            return httpx.Response(200, json={'data': [{
                'id': 'demo', 'turn_id': 't', 'session_id': 's', 'created_at': 0,
                'environment_id': 'e', 'object': 'agent.session.artifact',
                'size_bytes': 68, 'path': '/workspace/outputs/report.sql'
            }], 'has_more': False})

        http = httpx.Client(transport=httpx.MockTransport(respond))
        with OpenAI(api_key='synthetic', base_url='https://example.invalid/v1',
                    http_client=http, max_retries=0) as client:
            self.assertEqual(self.execute(coder=CodexArtifact(client, 's', 't'))[1],
                             'awaiting_human_review')
        self.assertEqual(routes, [
            ('GET', '/v1/agents/sessions/s/artifacts'),
            ('GET', '/v1/agents/sessions/s/artifacts/demo/content')
        ])
