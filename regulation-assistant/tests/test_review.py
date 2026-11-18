"""Review persistence, retries, questions and compatibility with existing records."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import main


class ReviewWorkflow(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.data_patch = patch.object(main, "DATA", Path(self.folder.name))
        self.data_patch.start()
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.client.__enter__()
        self.base = "/api/tasks/review-test/interpretation"
        self.state = {"status": "ready", "run_id": "run1", "summary": "原概览", "conclusions": [
            {"id": "c1", "title": "壁障质量", "summary": "质量1400变为1650", "classification": "substantive",
             "status": "pending", "revision": 0, "review_note": "", "unresolved": ["技术附件尚待核对"]}],
            "metrics": {"events": [], "review_actions": 0, "interaction_actions": 0, "changed_characters": 0}}
        with main.connection() as db:
            main.save(db, {"id": "review-test", "interpretation": copy.deepcopy(self.state)})

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.data_patch.stop()
        self.folder.cleanup()

    def read(self):
        return self.client.get(self.base).json()

    def approve(self, **kw):
        return self.client.patch(self.base + "/conclusions/c1", json={
            "run_id": "run1", "revision": 0, "status": "approved", "request_id": "approve-1", **kw})

    def question(self, **kw):
        return self.client.post(self.base + "/conclusions/c1/question", json={
            "run_id": "run1", "revision": 0, "request_id": "question-1", "action": "upsert",
            "reason": "numeric", "note": "请核对质量范围", **kw})

    def test_retry_after_lost_response_is_idempotent_and_survives_reload(self):
        self.assertEqual(self.approve().status_code, 200)
        self.assertEqual(self.approve().status_code, 200)
        result = self.read()
        self.assertEqual(result["metrics"]["review_actions"], 1)
        self.assertEqual(result["conclusions"][0]["revision"], 1)
        self.assertTrue(result["conclusions"][0]["reviewed_at"])
        self.assertEqual(len(result["review_history"]), 1)
        self.assertEqual(result["conclusions"][0]["unresolved"], ["技术附件尚待核对"])
        with main.connection() as db:
            self.assertEqual(main.read(db, "review-test")["interpretation"]["conclusions"][0]["status"], "approved")

    def test_duplicate_confirmation_with_fresh_revision_is_a_noop(self):
        self.approve()
        self.assertEqual(self.approve(revision=1, request_id="approve-2").status_code, 200)
        self.assertEqual(self.read()["metrics"]["review_actions"], 1)
        self.assertEqual(self.approve(request_id="stale").status_code, 409)
        self.assertEqual(self.approve(status="pending").status_code, 409)
        self.assertEqual(self.approve(run_id="old-run").status_code, 409)

    def test_undo_and_edit_have_separate_history_and_original_ai_is_kept(self):
        self.approve()
        response = self.approve(revision=1, request_id="undo", status="pending")
        self.assertEqual(response.status_code, 200)
        response = self.approve(revision=2, request_id="edit", summary="质量经核对为1650kg")
        self.assertEqual(response.status_code, 200)
        result = self.read()
        self.assertEqual(result["conclusions"][0]["summary"], self.state["conclusions"][0]["summary"])
        self.assertEqual(result["conclusions"][0]["reviewed_summary"], "质量经核对为1650kg")
        self.assertTrue(result["summary_needs_refresh"])
        self.assertEqual([x["action"] for x in result["review_history"]], ["approved", "reopened", "edited_and_approved"])

    def test_question_create_edit_close_and_confirm_close(self):
        self.assertEqual(self.question().status_code, 200)
        self.assertEqual(self.question().status_code, 200)
        result = self.read()
        q = result["questions"][0]
        self.assertEqual(result["conclusions"][0]["status"], "needs_edit")
        self.assertEqual(result["metrics"]["review_actions"], 1)
        self.assertEqual(self.approve(revision=1, request_id="cannot-hide-question").status_code, 409)
        response = self.question(revision=1, request_id="question-edit", question_id=q["id"],
                                 question_revision=q["revision"], note="还需核对配重")
        self.assertEqual(response.status_code, 200)
        q = self.read()["questions"][0]
        self.assertEqual(q["note"], "还需核对配重")
        self.assertEqual(self.question(revision=2, request_id="close", action="close", question_id=q["id"],
                                       question_revision=q["revision"]).status_code, 200)
        result = self.read()
        self.assertEqual(result["questions"][0]["status"], "closed")
        self.assertEqual(result["conclusions"][0]["status"], "pending")
        self.assertEqual(self.question(revision=3, request_id="new-question").status_code, 200)
        self.assertEqual(self.approve(revision=4, request_id="resolve-and-confirm", resolve_question=True).status_code, 200)
        result = self.read()
        self.assertFalse(any(q["status"] == "open" for q in result["questions"]))
        self.assertEqual(result["conclusions"][0]["status"], "approved")

    def test_question_reopens_confirmed_item_and_validation_preserves_state(self):
        self.approve()
        self.assertEqual(self.question(revision=1).status_code, 200)
        self.assertEqual(self.read()["conclusions"][0]["status"], "needs_edit")
        self.assertEqual(self.question(revision=2, request_id="bad-reason", reason="unknown").status_code, 422)
        self.assertEqual(self.question(revision=2, request_id="bad-other", reason="other", note="").status_code, 422)
        self.assertEqual(self.question(revision=1, request_id="stale-question").status_code, 409)
        self.assertEqual(self.read()["metrics"]["review_actions"], 2)

    def test_legacy_questions_keep_real_history_without_inventing_content(self):
        state = copy.deepcopy(self.state)
        item = state["conclusions"][0]
        item.update(status="needs_edit", revision=7)
        state["metrics"]["events"] = [{"at": "2026-11-12T01:00:00+00:00", "conclusion": "c1", "status": "needs_edit", "changed_characters": 0}]
        with main.connection() as db:
            main.save(db, {"id": "review-test", "interpretation": state})
        first, second = self.read(), self.read()
        self.assertEqual(first["questions"][0]["id"], second["questions"][0]["id"])
        self.assertTrue(first["questions"][0]["legacy"])
        self.assertEqual(first["questions"][0]["note"], "")
        self.assertEqual(first["questions"][0]["created_at"], "2026-11-12T01:00:00+00:00")
        self.assertEqual(first["conclusions"][0]["revision"], 7)

    def test_database_failure_rolls_back_and_retry_can_succeed(self):
        with patch.object(main, "save", side_effect=RuntimeError("simulated storage failure")):
            self.assertEqual(self.approve().status_code, 500)
        self.assertEqual(self.read()["conclusions"][0]["status"], "pending")
        self.assertEqual(self.approve().status_code, 200)
        self.assertEqual(self.read()["metrics"]["review_actions"], 1)


if __name__ == "__main__":
    unittest.main()
