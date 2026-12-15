"""Tests: the tracker's hidden <step> hints and the <character> reminder (decisions of 1–3 Dec 2026). No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime, timedelta
from unittest import mock

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor, tracker  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "TRKR22"
INTERNAL_ID = "P013-S1-A-EN-SUP-F-CL-T"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def __init__(self):
        self.messages = []

    def generate_reply(self, config, history, user_message):
        self.messages.append(user_message)
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


class TrackerScheduleTests(unittest.TestCase):
    """The schedule is prompts/tracker/v0.2 (the team's "Step hints v0.2"): session 1 S1 at 0, S2 at 1,
    S3 at 5, S4 at 7, S5 at 8, S6 at 9 ...; sessions 2-3 R1 at 0, R2 at 3, R3 at 4 ..."""

    def test_the_opening_hint_goes_with_the_first_message(self) -> None:
        text, records = tracker.hidden_for(1, 0, 1, "char", [])
        self.assertTrue(text.startswith('<step id="S1" kind="now">Greet the user'))
        self.assertEqual([(r["id"], r["sent"]) for r in records], [("S1", True)])

    def test_one_hint_once_the_latest_due(self) -> None:
        # minute 9 with only S1 sent: S6 is sent; S2-S5 are written down as passed, not sent
        text, records = tracker.hidden_for(1, 9.2, 5, "char", ["S1"])
        self.assertEqual(text.count("<step"), 1)
        self.assertIn('<step id="S6" kind="now">Ask what went through', text)
        self.assertEqual([(r["id"], r["sent"]) for r in records],
                         [("S2", False), ("S3", False), ("S4", False), ("S5", False), ("S6", True)])
        self.assertEqual(tracker.hidden_for(1, 9.9, 6, "char", ["S1", "S2", "S3", "S4", "S5", "S6"]), ("", []))

    def test_half_minutes(self) -> None:
        self.assertEqual(tracker.hidden_for(1, 19.4, 20, "", [f"S{n}" for n in range(1, 14)]), ("", []))
        text, _ = tracker.hidden_for(1, 19.5, 20, "", [f"S{n}" for n in range(1, 14)])
        self.assertIn('id="S14"', text)

    def test_a_new_step_waits_two_messages_after_the_last(self) -> None:
        # S1 went with message 1; message 2 at minute 1 is too soon: S2 waits
        self.assertEqual(tracker.hidden_for(1, 1.2, 2, "", ["S1"], last_step_turn=1), ("", []))
        # message 3 at minute 5.3: S2 and S3 are due; only S3 goes
        text, records = tracker.hidden_for(1, 5.3, 3, "", ["S1"], last_step_turn=1)
        self.assertIn('id="S3"', text)
        self.assertEqual([(r["id"], r["sent"]) for r in records], [("S2", False), ("S3", True)])

    def test_sessions_2_and_3_have_their_own_schedule(self) -> None:
        text, _ = tracker.hidden_for(2, 4, 3, "char", ["R1"])
        self.assertIn('<step id="R3" kind="now">', text)
        text, _ = tracker.hidden_for(3, 0, 1, "char", [])
        self.assertIn('id="R1"', text)

    def test_the_character_again_with_the_8th_and_16th_message(self) -> None:
        for turn in (8, 16):
            text, records = tracker.hidden_for(1, 0, turn, "You are warm and kind.", ["S1"])
            self.assertEqual(text, "<character>\nYou are warm and kind.\n</character>")
        self.assertEqual(tracker.hidden_for(1, 0, 9, "You are warm.", ["S1"]), ("", []))

    def test_off(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_TRACKER": "off"}):
            self.assertEqual(tracker.hidden_for(1, 30, 8, "char", []), ("", []))


class TrackerRouteTests(unittest.TestCase):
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
        main.user_store.upsert_user(operator, "TKTM22", "TEAM", display_name="Aigerim")
        main.user_store.set_initial_password("TKTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "TKTM22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        waiting = cls.team.get("/api/team/overview").json()["waiting"]
        cls.visit_id = waiting[-1]["id"]
        cls.team.post("/api/team/admit", json={"id": cls.visit_id})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        self.model = _Model()
        main.chat_service.llm_client = self.model
        monitor.check_later = lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))
        monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})
        emotion.classify_later = lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))

    def tearDown(self) -> None:
        (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later) = self.saved

    def _visit(self):
        return next(v for v in main.visits.values() if v.assignment.participant_code == CODE)

    def test_a_hint_goes_to_the_model_only_and_the_team_sees_it(self) -> None:
        self.assertEqual(self.person.post("/api/participant/message", json={"text": "Hello."}).status_code, 200)
        self.assertIn('<step id="S1" kind="now">', self.model.messages[-1])  # minute 0: the opening
        visit = self._visit()
        nine_minutes_ago = (datetime.now().astimezone() - timedelta(minutes=9, seconds=10)).isoformat()
        visit.chat = replace(visit.chat, started_at=nine_minutes_ago)
        # message 2: steps are due, but it is too soon after the last hint (2 messages apart)
        self.person.post("/api/participant/message", json={"text": "Work."})
        self.assertNotIn("<step", self.model.messages[-1])
        self.person.post("/api/participant/message", json={"text": "I keep putting it off."})
        sent = self.model.messages[-1]
        self.assertTrue(sent.startswith('I keep putting it off.\n\n<step id="S6" kind="now">'))
        self.assertEqual(sent.count("<step"), 1)
        # not in the stored history (nor in the transcript made from it)
        self.assertFalse(any("<step" in turn["content"] for turn in visit.chat.history))
        # the participant's page never shows it; the team's view does, before the message it went with
        history = self.person.get("/api/participant/session").json()["history"]
        self.assertFalse(any(line["who"] == "tracker" for line in history))
        lines = self.team.get(f"/api/team/session/{self.visit_id}").json()["lines"]
        self.assertEqual([line["who"] for line in lines],
                         ["tracker", "participant", "persona", "participant", "persona",
                          "tracker", "participant", "persona"])
        logged = [json.loads(l) for l in main.TRACKER_FILE.read_text(encoding="utf-8").splitlines()]
        mine = [l for l in logged if l["participant_code"] == CODE]
        self.assertEqual([(l["id"], l["sent"]) for l in mine],
                         [("S1", True), ("S2", False), ("S3", False), ("S4", False), ("S5", False), ("S6", True)])
        self.assertEqual(mine[-1]["tracker"], "v0.2 (draft, 24 Nov 2026)")
        # once sent, not sent again
        self.person.post("/api/participant/message", json={"text": "Yes."})
        self.assertNotIn("<step", self.model.messages[-1])


if __name__ == "__main__":
    unittest.main()
