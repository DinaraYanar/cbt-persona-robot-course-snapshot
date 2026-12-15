"""Tests: the listening-test question before the first session (decision of 4 Dec 2026). No network."""

from __future__ import annotations

import csv
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "LSTN22"


class ListeningQuestionTests(unittest.TestCase):
    def test_i_agree_needs_the_answer_and_the_answer_is_kept(self) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CODE},1,P018-S1-B-TR-SUP-F-CL-V\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "LSTM22", "TEAM", display_name="Sudenaz")
        main.user_store.set_initial_password("LSTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "LSTM22", "password": "correct-horse-1"})
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        team.post("/api/team/admit", json={"id": team.get("/api/team/overview").json()["waiting"][-1]["id"]})

        refused = person.post("/api/participant/consent", json={"agree": True})
        self.assertEqual(refused.json()["result"], "answer_the_question")
        self.assertEqual(person.post("/api/participant/consent", json={"agree": True, "heard_voices": "yes"}).json()["result"], "agreed")
        with main.LISTENING_FILE.open(encoding="utf-8", newline="") as handle:
            rows = [r for r in csv.DictReader(handle) if r["participant_code"] == CODE]
        self.assertEqual((rows[-1]["internal_id"], rows[-1]["heard_voices_before"]), ("P018-S1-B-TR-SUP-F-CL-V", "yes"))
        self.assertFalse(person.get("/api/participant/session").json()["needs_consent"])  # a «yes» excludes nobody


if __name__ == "__main__":
    unittest.main()
