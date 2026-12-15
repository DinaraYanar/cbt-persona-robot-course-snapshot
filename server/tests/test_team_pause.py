"""The team pauses the persona and writes at any time (Dinara, 12 Dec 2026): «Pause session», «Resume with the
persona», and a message while the persona talks pauses it first. The participant or the team goes on."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "TPAU22"


class TeamPauseTests(unittest.TestCase):
    def test_pause_write_resume(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,P081-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TPTM22", "TEAM", display_name="Pia Team")
        main.user_store.set_initial_password("TPTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "TPTM22", "password": "correct-horse-1"})
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        visit_id = next(w["id"] for w in team.get("/api/team/overview").json()["waiting"] if w["participant_code"] == CODE)
        team.post("/api/team/admit", json={"id": visit_id})

        # 1. «Pause session», then «Resume with the persona»
        paused = team.post("/api/team/pause", json={"id": visit_id})
        self.assertEqual(paused.json().get("result"), "paused", paused.text)
        updates = person.get("/api/participant/updates?after=0").json()
        self.assertEqual((updates["paused"], updates["paused_by"]), (True, "Pia Team"))
        row = next(r for r in team.get("/api/team/overview").json()["active"] if r["participant_code"] == CODE)
        self.assertEqual((row["paused"], row["paused_by"], row["human_requested"]), (True, "Pia Team", False))
        self.assertEqual(team.post("/api/team/unpause", json={"id": visit_id}).json()["result"], "resumed")
        self.assertFalse(person.get("/api/participant/updates?after=0").json()["paused"])

        # 2. a message while the persona talks: it pauses first, and the message arrives
        self.assertEqual(team.post("/api/team/message", json={"id": visit_id, "text": "Please send it again."}).json()["result"], "sent")
        updates = person.get("/api/participant/updates?after=0").json()
        self.assertTrue(updates["paused"])
        self.assertEqual([m["text"] for m in updates["messages"]], ["Please send it again."])

        # 3. the participant goes on with «Continue»
        self.assertEqual(person.post("/api/participant/resume").json()["result"], "resumed")
        updates = person.get("/api/participant/updates?after=1").json()
        self.assertEqual((updates["paused"], updates["paused_by"]), (False, ""))
        events = (main.EVENTS_FILE).read_text(encoding="utf-8")
        for event in ("paused_by_team", "resumed_by_team", "resumed_by_participant"):
            self.assertIn(event, events)
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
            del main.visits[key]


if __name__ == "__main__":
    unittest.main()
