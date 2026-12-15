"""Messages (Dinara, 13 Dec 2026): one inbox for everything that waits for a person, by role."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.assignments import AssignmentTask  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CID = "P096-S1-B-EN-SUP-F-CL-T"


def _member(code: str, role: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class MessagesTests(unittest.TestCase):
    def test_by_role(self) -> None:
        asker = _member("TMA122", "RATER", "Ari Rater")
        rater = _member("TMR122", "RATER", "Rui Rater")
        team = _member("TMT122", "TEAM", "Tia Team")
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="TMA122", task_type="RATE", conversation_id=CID, status="pending")])
        key = next(t["task_key"] for t in asker.get("/api/team/home").json()["tasks"] if t["type"] == "RATE" and t["purpose"] == "Study")
        self.assertEqual(asker.post("/api/team/task-transfer/ask", json={"key": key, "reason": "exams"}).json()["result"], "asked")
        main._note_problem("summary_failed", "XXXX22", detail="test")

        mine = rater.get("/api/team/messages").json()
        self.assertEqual([i["kind"] for i in mine["items"]], ["task"])
        self.assertEqual((mine["count"], mine["items"][0]["link"]), (1, "messages-tasks.html"))
        self.assertIn("exams", mine["items"][0]["text"])
        # the team member: the problem, never the raters' task
        kinds = {i["kind"] for i in team.get("/api/team/messages").json()["items"]}
        self.assertIn("problem", kinds)
        self.assertNotIn("task", kinds)
        self.assertNotIn("support", kinds)  # technical help: the lead only
        self.assertEqual(TestClient(main.app).get("/api/team/messages").status_code, 401)
        main.chat_service.assignment_store.change(lambda tasks: [t for t in tasks if t.conversation_id != CID])


if __name__ == "__main__":
    unittest.main()
