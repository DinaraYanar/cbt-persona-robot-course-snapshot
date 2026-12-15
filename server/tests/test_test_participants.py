"""Tests: test participants P900-P999 (decisions of 3 Dec 2026): no slot needed, sessions on the same
day, "Start again" from session 1; never for a real participant."""

from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import Future
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

TEST_CODE, REAL_CODE = "TSTP22", "REAL22"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


class TestParticipantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{TEST_CODE},1,P901-S1-B-TR-SUP-F-CL-T\n{TEST_CODE},2,P901-S2-B-EN-EXP-M-CL-T\n"
                         f"{REAL_CODE},1,P020-S1-B-TR-SUP-F-CL-T\n")
        for code in (TEST_CODE, REAL_CODE):
            main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TSTM22", "TEAM", display_name="Mert")
        main.user_store.set_initial_password("TSTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "TSTM22", "password": "correct-horse-1"})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        main.chat_service.llm_client = _Model()
        monitor.check_later = lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))
        monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})
        emotion.classify_later = lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))
        self.lock = mock.patch.object(schedule, "LOCK_ON", True)
        self.lock.start()

    def tearDown(self) -> None:
        self.lock.stop()
        (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later) = self.saved

    def _session(self, code: str) -> tuple[TestClient, int]:
        """Log in, be let in, talk once, end. Returns the client and the session number."""
        person = TestClient(main.app)
        self.assertEqual(person.post("/api/login", json={"code": code}).json()["result"], "waiting")
        visit_id = self.team.get("/api/team/overview").json()["waiting"][-1]["id"]
        self.team.post("/api/team/admit", json={"id": visit_id})
        number = person.get("/api/participant/session").json()["session_number"]
        person.post("/api/participant/message", json={"text": "Hello."})
        person.post("/api/participant/end")
        return person, number

    def test_no_slot_same_day_and_start_again(self) -> None:
        self.assertEqual(self._session(TEST_CODE)[1], 1)          # no slot, the lock is on
        self.assertEqual(self._session(TEST_CODE)[1], 2)          # the same day
        people = self.team.get("/api/team/schedule").json()["participants"]
        mine = next(p for p in people if p["participant_code"] == TEST_CODE)
        self.assertTrue(mine["test"])
        reset = self.team.post("/api/team/test-reset", json={"participant_code": TEST_CODE})
        self.assertEqual(reset.json()["result"], "reset")
        self.assertEqual(main.progress.of(TEST_CODE)["consent"], "")  # everything about them is gone
        main.progress.set_consent(TEST_CODE, True)
        self.assertEqual(self._session(TEST_CODE)[1], 1)          # from session 1 again

    def test_a_real_participant_is_never_reset_and_still_needs_a_slot(self) -> None:
        refused = self.team.post("/api/team/test-reset", json={"participant_code": REAL_CODE})
        self.assertEqual(refused.status_code, 403)
        answer = TestClient(main.app).post("/api/login", json={"code": REAL_CODE}).json()
        self.assertNotEqual(answer["result"], "waiting")  # the lock: no booked slot

    def test_paused_by_the_safety_check_ends_only_when_asked(self) -> None:
        main.progress.set_consent(TEST_CODE, True)
        person = TestClient(main.app)
        self.assertEqual(person.post("/api/login", json={"code": TEST_CODE}).json()["result"], "waiting")
        visit_id = self.team.get("/api/team/overview").json()["waiting"][-1]["id"]
        self.team.post("/api/team/admit", json={"id": visit_id})
        person.get("/api/participant/session")
        person.post("/api/participant/message", json={"text": "Hello."})
        # talking with the persona: «Start again» refuses
        reset = self.team.post("/api/team/test-reset", json={"participant_code": TEST_CODE})
        self.assertEqual((reset.status_code, reset.json()["result"]), (409, "session_running"))
        # the safety check stops it: paused, a supervisor could let it go on -> asked first (11 Dec 2026)
        monitor.check = lambda *a: monitor.Verdict(decision="stop", speaker="agent", monitor={"risk": "high"})
        self.assertEqual(person.post("/api/participant/message", json={"text": "Go on."}).json()["result"], "stopped")
        reset = self.team.post("/api/team/test-reset", json={"participant_code": TEST_CODE})
        self.assertEqual((reset.status_code, reset.json()["result"]), (409, "paused"))
        reset = self.team.post("/api/team/test-reset", json={"participant_code": TEST_CODE, "end_paused": True})
        self.assertEqual(reset.json()["result"], "reset")
        self.assertFalse([v for v in main.visits.values() if v.assignment.participant_code == TEST_CODE])


if __name__ == "__main__":
    unittest.main()
