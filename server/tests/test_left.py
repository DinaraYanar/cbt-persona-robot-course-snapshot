"""A participant who closes the page without «End» (Dinara, 13 Dec 2026): after 15 minutes without a sign of the page
the session ends by itself as «left»; at the next login the same day the participant gets its questionnaire."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402

CODE = "TLFT22"


class LeftTests(unittest.TestCase):
    def test_left_then_questionnaire(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,P093-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent(CODE, True)
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        visit.admitted_at, visit.admitted_by_code, visit.admitted_by = visit.arrived_at, "X", "Team"
        visit.started_at = time.time() - 20 * 60
        config = main.parse_conversation_id(visit.assignment.internal_id, previous_session_summaries="(none)")
        visit.chat = SimpleNamespace(history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
                                     ended=True, config=config)
        visit.participant_seen = time.time() - main.LEFT_SECONDS - 5
        visit.arrived_at = time.time() - 30 * 60
        try:
            # the stand-in conversation is not a real one: the server's memory is not written to disk meanwhile
            with mock.patch.object(main, "_summarise_later", lambda v: None), \
                    mock.patch.object(main, "SERVER_STARTED_AT", 0.0), \
                    mock.patch.object(main, "_save_live_state", lambda: None):
                main._left_tick(time.time())
                self._check(visit)
        finally:
            for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
                del main.visits[key]

    def _check(self, visit) -> None:
        self.assertIsNotNone(visit.ended_at)
        self.assertTrue(visit.end_info.get("left"))
        events = main.EVENTS_FILE.read_text(encoding="utf-8")
        self.assertIn("left_without_ending", events)
        # the next login the same day: back into that session, with its questionnaire
        again = TestClient(main.app)  # noqa: F841
        self.assertEqual(again.post("/api/login", json={"code": CODE}).json()["result"], "waiting")
        info = again.get("/api/participant/session").json()
        self.assertTrue(info["ended"])
        self.assertIsNotNone(info["questionnaire"])

    def test_open_page_stays(self) -> None:
        visit = main.Visit(assignment=SimpleNamespace(internal_id="P092-S1-B-EN-SUP-F-CL-T", participant_code="TLF222",
                                                      session=1), arrived_at=time.time(), public_id="lf2")
        visit.participant_seen = time.time()
        main.visits["lf2"] = visit
        try:
            main._left_tick(time.time())
            self.assertIsNone(visit.ended_at)
        finally:
            del main.visits["lf2"]


class GoneWhileWaiting(unittest.TestCase):
    def test_a_closed_waiting_page_leaves_waiting_and_can_come_back(self) -> None:
        """14 Dec 2026: a participant who closed the page before being let in stayed «waiting» for 15 minutes."""
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + "TWGN22,1,P092-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent("TWGN22", True)
        person = TestClient(main.app)
        person.post("/api/login", json={"code": "TWGN22"})
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == "TWGN22")
        try:
            with mock.patch.object(main, "SERVER_STARTED_AT", 0.0), mock.patch.object(main, "_save_live_state", lambda: None):
                self.assertEqual(person.get("/api/participant/status").json()["state"], "waiting")
                main._left_tick(time.time() + 30)
                self.assertIsNone(visit.ended_at)                     # 30 seconds: still there
                main._left_tick(time.time() + main.WAITING_GONE_SECONDS + 5)
                self.assertIsNotNone(visit.ended_at)                  # a minute without the page: gone
                self.assertIn("left_before_start", main.EVENTS_FILE.read_text(encoding="utf-8"))
                self.assertEqual(person.get("/api/participant/status").json()["state"], "waiting")
                self.assertIsNone(visit.ended_at)                     # the page is back: waiting again
        finally:
            for key in [k for k, v in main.visits.items() if v.assignment.participant_code == "TWGN22"]:
                del main.visits[key]


class OldTeamRunsAfterARestart(unittest.TestCase):
    def test_an_old_sandbox_run_stays_hidden_after_a_restart(self) -> None:
        """14 Dec 2026: old sandbox runs and team tasks came back to «In a session now» for 15 minutes after every
        deploy (the quiet time was counted from the server's start)."""
        from cbt_chat.auth import User
        main.user_store.upsert_user(User(personal_code="OPERATOR", role="ADMIN", display_name="test"), "TLRS22", "ADMIN",
                                    display_name="Lead Restart")
        main.user_store.set_initial_password("TLRS22", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "TLRS22", "password": "correct-horse-1"})
        old = main.Visit(assignment=main.Assignment(participant_code="SBOLD2", session=1, internal_id="SB-OLD-TR"),
                         arrived_at=time.time() - 3 * 86400, public_id="old-run")
        old.sandbox, old.admitted_at, old.started_at = True, old.arrived_at, old.arrived_at
        old.participant_seen = time.time() - 2 * 86400
        main.visits["old-run-cookie"] = old
        try:
            with mock.patch.object(main, "SERVER_STARTED_AT", time.time() - 60):  # the server restarted a minute ago
                overview = lead.get("/api/team/overview").json()
            self.assertNotIn("old-run", [row["id"] for row in overview["active"] + overview["waiting"]])
            old.participant_seen = time.time()  # its page is open again
            overview = lead.get("/api/team/overview").json()
            self.assertIn("old-run", [row["id"] for row in overview["active"] + overview["waiting"]])
        finally:
            del main.visits["old-run-cookie"]


if __name__ == "__main__":
    unittest.main()
