"""Tests: «Report a problem» (decision of 3 Dec 2026). No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from server.deletion import delete_participant_data  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "RPRT22"
INTERNAL_ID = "P012-S1-A-EN-SUP-F-CL-T"


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CODE},1,{INTERNAL_ID}\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "RPTM22", "TEAM", display_name="Mert")
        main.user_store.set_initial_password("RPTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "RPTM22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        main._report_times.clear()

    def _problems(self):  # newest first, as the page shows them
        return [p for p in self.team.get("/api/team/overview").json()["problems"] if p["kind"] == "reported"]

    def test_1_a_participant_reports_and_the_team_sees_it_urgently(self) -> None:
        answer = self.person.post("/api/report", json={"text": "The sound stopped.", "page": "/session.html",
                                                       "browser": "test-browser", "window": "1366x768"})
        self.assertEqual(answer.json()["result"], "sent")
        latest = self._problems()[0]
        self.assertEqual((latest["participant_code"], latest["said"], latest["who"], latest["page"], latest["urgent"]),
                         (CODE, "The sound stopped.", "participant", "/session.html", True))
        line = json.loads(main.PROBLEMS_FILE.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["browser"], line["window"], line["internal_id"]), ("test-browser", "1366x768", INTERNAL_ID))

    def test_2_a_team_member_and_someone_not_logged_in(self) -> None:
        self.team.post("/api/report", json={"text": "The schedule tab is slow.", "page": "/schedule.html"})
        self.assertEqual((self._problems()[0]["who"], self._problems()[0]["urgent"]), ("Mert (TEAM)", False))
        TestClient(main.app).post("/api/report", json={"text": "My code does not work.", "page": "/login.html"})
        self.assertEqual(self._problems()[0]["who"], "someone not logged in")

    def test_3_empty_long_and_too_many_are_refused(self) -> None:
        self.assertEqual(self.person.post("/api/report", json={"text": "  "}).status_code, 400)
        self.assertEqual(self.person.post("/api/report", json={"text": "x" * 2001}).status_code, 400)
        main._report_times.clear()
        stranger = TestClient(main.app)
        answers = [stranger.post("/api/report", json={"text": f"spam {n}"}).status_code for n in range(7)]
        self.assertEqual(answers[:5], [200] * 5)
        self.assertEqual(answers[5:], [429, 429])
        main._report_times.clear()

    def test_4_a_participants_report_is_deleted_with_their_data(self) -> None:
        delete_participant_data(main.DATA_DIR, CODE, {INTERNAL_ID}, by="test")
        lines = [json.loads(l) for l in main.PROBLEMS_FILE.read_text(encoding="utf-8").splitlines()]
        self.assertFalse([l for l in lines if l.get("participant_code") == CODE])


if __name__ == "__main__":
    unittest.main()
