"""Tests: the Problems tab and «Done» (decision of 3 Dec 2026). No network."""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402


class ProblemsTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "PRBT22", "TEAM", display_name="Bella")
        main.user_store.set_initial_password("PRBT22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "PRBT22", "password": "correct-horse-1"})

    def test_an_open_problem_can_be_marked_done(self) -> None:
        main._report_times.clear()
        TestClient(main.app).post("/api/report", json={"text": "A test complaint.", "page": "/"})
        listed = self.team.get("/api/team/problems").json()
        mine = [p for p in listed["open"] if p.get("said") == "A test complaint."]
        self.assertEqual(len(mine), 1)
        problem_id = mine[0]["id"]
        self.assertNotIn("detail", mine[0])  # what the page shows, not the log's details

        self.assertEqual(self.team.post("/api/team/problems/done", json={"id": problem_id}).json()["result"], "done")
        listed = self.team.get("/api/team/problems").json()
        self.assertFalse(any(p["id"] == problem_id for p in listed["open"]))
        done = next(p for p in listed["done"] if p["id"] == problem_id)
        self.assertEqual(done["done_by"], "Bella")
        # no alert for it any more, and it stays done after a restart (the file)
        self.assertFalse(any(item["key"] == f"problem:{problem_id}" for item in main._alerts_now()))
        self.assertIn(problem_id, main._read_problems_done())

    def test_only_the_team_and_known_problems(self) -> None:
        self.assertEqual(TestClient(main.app).get("/api/team/problems").status_code, 401)
        self.assertEqual(self.team.post("/api/team/problems/done", json={"id": "nope"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
