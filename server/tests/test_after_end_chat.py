"""«Talk to a human» after the session ended (Dinara, 13 Dec 2026: a participant pressed it after the end and nobody
saw it): the team is rung and sees it in Messages; both sides may write until a team member answers and after."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "TAFT22"


class AfterEndTests(unittest.TestCase):
    def test_after_end(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,P094-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TAFM22", "TEAM", display_name="Ana Team")
        main.user_store.set_initial_password("TAFM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "TAFM22", "password": "correct-horse-1"})
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        visit.admitted_at, visit.admitted_by_code, visit.admitted_by = visit.arrived_at, "TAFM22", "Ana Team"
        self.assertEqual(person.post("/api/participant/end", json={}).json()["result"], "ended")
        self.assertEqual(person.post("/api/participant/message", json={"text": "one more thing"}).status_code, 409)

        answer = person.post("/api/participant/human").json()
        self.assertEqual((answer["result"], answer["after_end"]), ("asked", True))
        self.assertTrue(any(":after:" in item["key"] for item in main._alerts_now("TAFM22")))
        self.assertIn("after_session", [i["kind"] for i in team.get("/api/team/messages").json()["items"]])
        self.assertEqual(person.post("/api/participant/message", json={"text": "When is the next one?"}).json()["result"], "sent_to_team")
        self.assertEqual(team.post("/api/team/message", json={"id": visit.public_id, "text": "Tomorrow at 14:00."}).json()["result"], "sent")
        self.assertFalse(any(":after:" in item["key"] for item in main._alerts_now("TAFM22")))  # answered: no more ringing
        updates = person.get("/api/participant/updates?after=0").json()
        self.assertEqual(([m["text"] for m in updates["messages"]], updates["after_end_chat"]), (["Tomorrow at 14:00."], True))
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
            del main.visits[key]


if __name__ == "__main__":
    unittest.main()
