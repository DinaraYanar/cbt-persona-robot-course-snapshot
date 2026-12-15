"""Tests: a team member undoes a safety stop after reading the conversation (decision of 2 Dec 2026).
The model, the monitor and the face are stand-ins: no network, no cost.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import Future

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "SFRS22"
INTERNAL_ID = "P009-S1-A-EN-SUP-F-CL-T"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def __init__(self):
        self.seen = []
        self.messages = []

    def generate_reply(self, config, history, user_message):
        self.seen.append([dict(turn) for turn in history])
        self.messages.append(user_message)
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _verdict(speaker, decision):
    risk = "high" if decision == "stop" else "none"
    return monitor.Verdict(decision=decision, speaker=speaker, monitor={"risk": risk}, seconds=0.01)


class SafetyResumeTests(unittest.TestCase):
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
        main.user_store.upsert_user(operator, "SRTM22", "TEAM", display_name="Sudenaz")
        main.user_store.set_initial_password("SRTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "SRTM22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        waiting = cls.team.get("/api/team/overview").json()["waiting"]
        cls.visit_id = waiting[-1]["id"]
        cls.team.post("/api/team/admit", json={"id": cls.visit_id})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        self.model = _Model()
        main.chat_service.llm_client = self.model
        emotion.classify_later = lambda *args: _ready(emotion.Emotion(emotion="neutral", reason="test"))
        monitor.check_later = lambda *args: _ready(_verdict("participant", "pass"))
        monitor.check = lambda *args: _verdict("agent", "pass")

    def tearDown(self) -> None:
        (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later) = self.saved

    def _send(self, text):
        return self.person.post("/api/participant/message", json={"text": text})

    def _resume(self, reason, client=None):
        return (client or self.team).post("/api/team/resume", json={"id": self.visit_id, "reason": reason})

    def test_1_a_false_alarm_is_undone_and_the_persona_goes_on(self) -> None:
        self.assertEqual(self._send("Hello.").status_code, 200)
        monitor.check = lambda *args: _verdict("agent", "stop")  # the monitor calls the reply high risk
        self.assertEqual(self._send("I play my card: he says he wants to vanish.").json()["result"], "stopped")
        self.assertTrue(self.person.get("/api/participant/updates").json()["stopped"])
        self.assertEqual(main.progress.of(CODE)["hold"]["reason"], "safety_stop")
        self.team.post("/api/team/message", json={"id": self.visit_id, "text": "I am reading, one moment."})

        view = self.team.get(f"/api/team/session/{self.visit_id}").json()
        self.assertTrue(view["can_resume"])
        # a reason is required; a participant cannot do it
        self.assertEqual(self._resume("   ").status_code, 400)
        self.assertEqual(self._resume("role card", client=self.person).status_code, 401)
        self.assertEqual(self._resume("A line from the role card, not about the participant.").json()["result"],
                         "resumed")

        updates = self.person.get("/api/participant/updates").json()
        self.assertEqual((updates["stopped"], updates["resumed"]), (False, 1))
        self.assertIsNone(main.progress.of(CODE)["hold"])  # the next session is not held for this stop
        self.assertEqual(main.progress.of(CODE)["sessions"]["1"]["status"], "started")
        line = json.loads(main.SAFETY_RESUMES_FILE.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["participant_code"], line["reason"]),
                         (CODE, "A line from the role card, not about the participant."))
        self.assertIn("Sudenaz", line["resumed_by"])

        # the persona answers again, and knows the stopped reply was never read;
        # the monitor sees only what was said after the stop was undone
        monitor.check = lambda *args: _verdict("agent", "pass")
        windows = []
        monitor.check_later = lambda window, latest, speaker: windows.append(window) or _ready(_verdict(speaker, "pass"))
        self.assertEqual(self._send("Shall we go on?").json()["result"], "ok")
        # (11 Dec 2026) the persona no longer sees the stopped exchange: what came before stays
        memory = self.model.seen[-1]
        self.assertEqual([turn["content"] for turn in memory], ["Hello.", "A reply."])
        visit = next(v for v in main.visits.values() if v.public_id == self.visit_id)
        kept = [turn["content"] for turn in visit.chat.history]  # the transcript keeps it all
        self.assertIn("I play my card: he says he wants to vanish.", kept)
        self.assertIn(main.NOT_SHOWN_MARK.strip(), kept[3])
        self.assertEqual(windows[-1], [])  # the 4 turns before the undo were judged by a person
        # the persona hears once that a person checked: no new safety questions (3 Dec)
        self.assertIn("<team_note>", self.model.messages[-1])
        self.assertEqual(self._send("Let us go on.").json()["result"], "ok")
        self.assertNotIn("<team_note>", self.model.messages[-1])

        # after a reload: the stop message, the team's message and «you can go on» in their order
        history = self.person.get("/api/participant/session").json()["history"]
        self.assertEqual([item["who"] for item in history],
                         ["participant", "persona", "participant", "stop", "team", "resumed", "participant", "persona",
                          "participant", "persona"])
        self.assertTrue(history[3]["past"])
        self.assertEqual(self.team.get(f"/api/team/session/{self.visit_id}").json()["past_stops"][0]["why"],
                         "A line from the role card, not about the participant.")

    def test_1b_only_the_stopped_exchange_is_left_out(self) -> None:
        mark = main.NOT_SHOWN_MARK
        turns = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"},
                 {"role": "user", "content": "the stopped message"}, {"role": "assistant", "content": "unseen" + mark},
                 {"role": "user", "content": "Selam"}, {"role": "assistant", "content": "Selam!"}]
        self.assertEqual([t["content"] for t in main._without_false_alarms(turns)], ["Hi", "Hello", "Selam", "Selam!"])
        self.assertEqual(main._without_false_alarms(turns[:2]), turns[:2])  # nothing stopped: all of it

    def test_1c_the_player_of_a_task_lets_it_go_on(self) -> None:
        # REF training and calibration (13 Dec 2026): the player, a team member, decides; a participant never can
        self.assertEqual(self.person.post("/api/participant/go-on").json()["result"], "not_a_task")
        visit = next(v for v in main.visits.values() if v.public_id == self.visit_id)
        visit.task = True
        try:
            self.assertTrue(self.person.get("/api/participant/session").json()["go_on"])
            self.assertEqual(self.person.post("/api/participant/go-on").json()["result"], "not_a_safety_stop")
            monitor.check = lambda *args: _verdict("agent", "stop")
            self.assertEqual(self._send("A line of the role card.").json()["result"], "stopped")
            answer = self.person.post("/api/participant/go-on").json()
            self.assertEqual((answer["result"], answer["resumed"]), ("resumed", 2))
            self.assertEqual(self.person.get("/api/participant/updates").json()["stopped"], False)
            event = json.loads(main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((event["event"], event.get("player")), ("safety_stop_undone", True))
            monitor.check = lambda *args: _verdict("agent", "pass")
            self.assertEqual(self._send("Go on.").json()["result"], "ok")  # the persona is back
        finally:
            visit.task = False
        self.assertFalse(self.person.get("/api/participant/session").json()["go_on"])

    def test_2_a_stop_by_hand_cannot_be_undone(self) -> None:
        self.team.post("/api/team/stop", json={"id": self.visit_id})
        self.assertFalse(self.team.get(f"/api/team/session/{self.visit_id}").json()["can_resume"])
        self.assertEqual(self._resume("I changed my mind").json()["result"], "not_a_safety_stop")


if __name__ == "__main__":
    unittest.main()
