"""Real SQLite/API transactions with controlled model execution."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import main
import test_reanalysis


class ReanalysisApi(unittest.TestCase):
    def setUp(self):
        fixture = test_reanalysis.ReanalysisContracts()
        fixture.setUp()
        self.state, self.proposal = fixture.state, fixture.payload
        self.temp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(main, 'DATA', Path(self.temp.name)),
                        patch.object(main, 'configuration', return_value=('https://example.invalid', 'test-model', 'test-only-key'))]
        for active in self.patches: active.start()
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.client.__enter__()
        with main.connection() as db:
            main.save(db, {'id': 'recheck', 'status': 'ready', 'documents': [], 'interpretation': copy.deepcopy(self.state)})
        self.base = '/api/tasks/recheck/interpretation'
        self.api = self.base + '/conclusions/c1/reanalyses'
        self.body = {'run_id': 'run1', 'revision': 2, 'question_id': 'q1', 'question_revision': 1, 'request_id': 'start-1'}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for active in reversed(self.patches): active.stop()
        self.temp.cleanup()

    def output(self, task, job, paths, progress):
        progress('已读取原页')
        return {'proposal': copy.deepcopy(self.proposal), 'added_sources': {}, 'pages': [], 'usage': []}

    def state_now(self): return self.client.get(self.base).json()

    def test_start_and_replay_only_invoke_model_once_and_adoption_survives_reload(self):
        with patch.object(main, 'run_reanalysis', side_effect=self.output) as worker:
            response = self.client.post(self.api, json=self.body)
            self.assertEqual(response.status_code, 202, response.text)
            job_id = response.json()['id']
            self.assertEqual(self.client.post(self.api, json=self.body).status_code, 202)
            self.assertEqual(worker.call_count, 1)
        current = self.state_now()
        self.assertEqual(current['conclusions'][0]['summary'], 'AI原始结论')
        self.assertEqual(current['reanalyses'][0]['status'], 'ready')
        decision = {'run_id': 'run1', 'revision': 2, 'request_id': 'adopt-1', 'action': 'adopt'}
        url = self.api + '/' + job_id + '/decision'
        response = self.client.post(url, json=decision)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.post(url, json=decision).status_code, 200)
        current = self.state_now()
        self.assertEqual(current['conclusions'][0]['reviewed_summary'], self.proposal['summary'])
        self.assertEqual(current['questions'][0]['status'], 'open')
        self.assertEqual(len(current['review_history']), 1)

    def test_failed_worker_preserves_review_and_can_retry_new_request(self):
        with patch.object(main, 'run_reanalysis', side_effect=ValueError('视觉识别连接中断')):
            self.assertEqual(self.client.post(self.api, json=self.body).status_code, 202)
        current = self.state_now()
        self.assertEqual(current['reanalyses'][0]['status'], 'failed')
        self.assertIn('视觉识别', current['reanalyses'][0]['error'])
        self.assertEqual(current['conclusions'][0]['revision'], 2)
        self.assertEqual(current['questions'][0]['status'], 'open')
        with patch.object(main, 'run_reanalysis', side_effect=self.output):
            self.assertEqual(self.client.post(self.api, json={**self.body, 'request_id': 'retry-2'}).status_code, 202)
        self.assertEqual([job['status'] for job in self.state_now()['reanalyses']], ['failed', 'ready'])

    def test_edit_during_model_request_makes_proposal_stale(self):
        def concurrent(task, job, paths, progress):
            with main.connection() as db:
                live = main.read(db, 'recheck')
                live['interpretation']['conclusions'][0].update(revision=3, reviewed_summary='工程师的新结论')
                main.save(db, live)
            return self.output(task, job, paths, progress)
        with patch.object(main, 'run_reanalysis', side_effect=concurrent):
            response = self.client.post(self.api, json=self.body)
        response = self.client.post(self.api + '/' + response.json()['id'] + '/decision', json={
            'run_id': 'run1', 'revision': 3, 'request_id': 'adopt-stale', 'action': 'adopt'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.state_now()['conclusions'][0]['reviewed_summary'], '工程师的新结论')

    def test_restart_marks_live_job_failed_without_changing_reviews(self):
        with patch.object(main, 'reanalysis_job'):
            self.client.post(self.api, json=self.body)
        self.client.__exit__(None, None, None)
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.client.__enter__()
        current = self.state_now()
        self.assertEqual(current['reanalyses'][0]['status'], 'failed')
        self.assertEqual(current['conclusions'][0]['revision'], 2)
        self.assertEqual(current['questions'][0]['status'], 'open')
