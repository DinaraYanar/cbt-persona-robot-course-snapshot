"""The end of a session (Dinara, 11–12 Dec 2026): near the end, when the participant says goodbye and the
persona says goodbye back, Intuition (the face's helper) closes the session, as «End conversation» would.
The tracker's last step only asks the persona to sum up and say goodbye: the participant has the last word.
Never after a safety flag. The model, the monitor and the face are stand-ins.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import Future
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor, tracker  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CLOSES, FLAGGED = "TREN22", "TRFL22"
BYE, EARLY, ASKS = "INBY22", "INEA22", "INAS22"  # Intuition: closes / too early / the goodbye asks something


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def __init__(self):
        self.messages = []
        self.text = "A reply."

    def generate_reply(self, config, history, user_message):
        self.messages.append(user_message)
        return ReplyResult(text=self.text, time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _last_step_id(session_number: int) -> str:
    plan = tracker.schedule(tracker.setting())
    return (plan["session_1"] if session_number <= 1 else plan["sessions_2_3"])[-1]["id"]


class TrackerEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CLOSES},1,P090-S1-B-EN-SUP-F-CL-T\n{FLAGGED},1,P091-S1-B-EN-SUP-F-CL-T\n")
            handle.write(f"{BYE},1,P092-S1-B-EN-SUP-F-CL-T\n{EARLY},1,P093-S1-B-EN-SUP-F-CL-T\n{ASKS},1,P094-S1-B-EN-SUP-F-CL-T\n")
        for code in (CLOSES, FLAGGED, BYE, EARLY, ASKS):
            main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TRTM22", "TEAM", display_name="Ann")
        main.user_store.set_initial_password("TRTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "TRTM22", "password": "correct-horse-1"})

    def setUp(self) -> None:
        self.model = _Model()
        self.patches = [
            mock.patch.object(main.chat_service, "llm_client", self.model),
            mock.patch.object(monitor, "check_later", lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))),
            mock.patch.object(monitor, "check", lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})),
            mock.patch.object(emotion, "classify_later", lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _in_session(self, code: str) -> TestClient:
        person = TestClient(main.app)
        self.assertEqual(person.post("/api/login", json={"code": code}).json()["result"], "waiting")
        visit_id = next(w["id"] for w in self.team.get("/api/team/overview").json()["waiting"] if w["participant_code"] == code)
        self.team.post("/api/team/admit", json={"id": visit_id})
        person.get("/api/participant/session")
        self.assertEqual(person.post("/api/participant/message", json={"text": "Hello."}).json()["ended"], None)
        return person

    def _closing_next(self):
        """The next message carries the tracker's last step."""
        record = {"kind": "step", "id": _last_step_id(1), "sent": True, "text": "<step>close</step>"}
        return mock.patch.object(main, "_tracker_hidden", lambda visit: ("<step>close</step>", [record]))

    def test_the_last_step_alone_does_not_close(self) -> None:
        # the persona sums up and says goodbye at the tracker's last step; the participant has not said goodbye
        person = self._in_session(CLOSES)
        self.model.text = "Thank you, see you next time."
        with self._closing_next(), self._intuition(False), mock.patch.object(main, "_near_the_end", lambda visit: True):
            answer = person.post("/api/participant/message", json={"text": "Thank you too."}).json()
        self.assertIsNone(answer["ended"])
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CLOSES)
        self.assertIsNone(visit.ended_at)

    def test_not_after_a_safety_flag(self) -> None:
        person = self._in_session(FLAGGED)
        self.model.text = "Goodbye. " + main.SAFETY_TAG
        with self._intuition(True), mock.patch.object(main, "_near_the_end", lambda visit: True):
            answer = person.post("/api/participant/message", json={"text": "Bye."}).json()
        self.assertIsNone(answer["ended"])
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == FLAGGED)
        self.assertIsNone(visit.ended_at)

    def _intuition(self, closing: bool):
        return mock.patch.object(emotion, "classify_later",
                                 lambda *a: _ready(emotion.Emotion(emotion="warm", reason="says goodbye", closing=closing)))

    def test_intuition_closes_after_a_goodbye_near_the_end(self) -> None:
        person = self._in_session(BYE)
        self.model.text = "Thank you for today. Take care, and bye for now."
        with self._intuition(True), mock.patch.object(main, "_near_the_end", lambda visit: True):
            answer = person.post("/api/participant/message", json={"text": "Yes, was useful, bye"}).json()
        self.assertIsNotNone(answer["ended"])
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == BYE)
        self.assertIsNotNone(visit.ended_at)
        events = [json.loads(line) for line in main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()
                  if json.loads(line).get("participant_code") == BYE]
        self.assertEqual([(e["event"], e.get("reason")) for e in events if e["event"].startswith("ended")],
                         [("ended_by_intuition", "says goodbye")])

    def test_intuition_waits_before_the_end_and_never_after_a_question(self) -> None:
        person = self._in_session(EARLY)
        self.model.text = "Bye for now."
        with self._intuition(True), mock.patch.object(main, "_near_the_end", lambda visit: False):
            self.assertIsNone(person.post("/api/participant/message", json={"text": "bye"}).json()["ended"])  # too early
        person = self._in_session(ASKS)
        self.model.text = "Before you go: what will you try this week?"
        with self._intuition(True), mock.patch.object(main, "_near_the_end", lambda visit: True):
            self.assertIsNone(person.post("/api/participant/message", json={"text": "bye"}).json()["ended"])
        with self._intuition(False), mock.patch.object(main, "_near_the_end", lambda visit: True):
            self.model.text = "We have a few minutes left."
            self.assertIsNone(person.post("/api/participant/message", json={"text": "ok"}).json()["ended"])

    def test_near_the_end_after_the_summing_up_step(self) -> None:
        name = tracker.setting()
        plan = tracker.schedule(name)
        summing_up = plan["session_1"][-2]["id"]
        self.assertTrue(tracker.summing_up_sent([summing_up], 1))
        self.assertFalse(tracker.summing_up_sent([plan["session_1"][0]["id"]], 1))

if __name__ == "__main__":
    unittest.main()
