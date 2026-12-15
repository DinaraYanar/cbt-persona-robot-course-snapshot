"""Tests: someone from the team follows every pilot and main-study session (9 Dec 2026).

Prof. Batmaz's condition for live monitoring through the site: a designated team member follows the
session in real time, and there is a fallback if that fails. When nobody has followed the session for
WATCH_GRACE_SECONDS, the persona takes no new message, and the page asks the participant to wait.
The conversation itself must not break: nothing is saved for the refused message, and it goes on
as soon as someone follows again. The model, the monitor and the face are stand-ins.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from concurrent.futures import Future

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "WTCH22"
INTERNAL_ID = "P008-S1-B-TR-GUI-F-CL-T"
WATCHER = "WTTM22"   # lets the participant in: follows the session
OTHER = "WTOT22"     # another team member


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


def _team_client(code: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, "TEAM", display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class TeamWatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CODE},1,{INTERNAL_ID}\n")
        main.progress.set_consent(CODE, True)
        cls.team = _team_client(WATCHER, "Mert")
        cls.other = _team_client(OTHER, "Sudenaz")
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        waiting = cls.team.get("/api/team/overview").json()["waiting"]
        cls.visit_id = waiting[-1]["id"]
        cls.team.post("/api/team/admit", json={"id": cls.visit_id})
        cls.visit = main._visit_by_public_id(cls.visit_id)

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later,
                      main.SERVER_STARTED_AT)
        self.model = _Model()
        main.chat_service.llm_client = self.model
        emotion.classify_later = lambda *args: _ready(emotion.Emotion(emotion="neutral", reason="test"))
        monitor.check_later = lambda *args: _ready(monitor.Verdict(decision="pass", speaker="participant",
                                                                    monitor={"risk": "none"}, seconds=0.01))
        monitor.check = lambda *args: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"},
                                                      seconds=0.01)
        main.SERVER_STARTED_AT = 0.0  # no grace after a «restart» in these tests

    def tearDown(self) -> None:
        (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later,
         main.SERVER_STARTED_AT) = self.saved

    # helpers
    def _send(self, text):
        return self.person.post("/api/participant/message", json={"text": text})

    def _nobody_follows(self) -> None:
        """As if the Sessions pages had not asked for longer than the grace."""
        long_ago = time.time() - main.WATCH_GRACE_SECONDS - 60
        main.watch_seen[WATCHER] = long_ago
        main.watch_seen.pop(OTHER, None)
        main.view_seen.pop(self.visit_id, None)

    def _events(self) -> list[str]:
        lines = main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["event"] for line in lines if json.loads(line)["participant_code"] == CODE]

    def test_1_the_admitting_member_follows_the_session(self) -> None:
        self.assertEqual(self.visit.admitted_by_code, WATCHER)
        self.assertTrue(main._needs_watcher(self.visit))
        self.assertEqual(self._send("Hello.").json()["result"], "ok")
        self.assertFalse(self.person.get("/api/participant/updates").json()["team_away"])

    def test_2_nobody_follows_the_persona_waits_and_nothing_breaks(self) -> None:
        self._send("Hello.")
        turns = len(self.visit.chat.history)
        asked = len(self.model.messages)
        self._nobody_follows()

        answer = self._send("My second message.")
        self.assertEqual((answer.status_code, answer.json()["result"]), (409, "team_away"))
        self.assertEqual(len(self.model.messages), asked)            # the model never got it
        self.assertEqual(len(self.visit.chat.history), turns)        # nothing saved for it
        self.assertFalse(self.visit.busy)                            # the lock is free
        self.assertTrue(self.person.get("/api/participant/updates").json()["team_away"])
        self.assertTrue(main._row(self.visit, time.time())["team_away"])
        alerts = [a for a in main._alerts_now() if a["key"].startswith(f"{self.visit_id}:away:")]
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0]["urgent"])
        self.assertIn("team_away", self._events())

        # The Participants page asks too, but nobody follows a conversation from there
        self.team.get("/api/team/overview")
        self.assertTrue(self.person.get("/api/participant/updates").json()["team_away"])

        # The Sessions page asks again: the same message goes through, the conversation goes on
        self.team.get("/api/team/overview?following=1")
        self.assertFalse(self.person.get("/api/participant/updates").json()["team_away"])
        self.assertEqual(self._send("My second message.").json()["result"], "ok")
        self.assertEqual(len(self.visit.chat.history), turns + 2)
        self.assertTrue(self.model.messages[-1].startswith("My second message."))  # + the hidden <time> tag
        self.assertIn("team_back", self._events())

    def test_3_another_member_who_opens_the_session_follows_it(self) -> None:
        self._nobody_follows()
        self.assertEqual(self._send("Are you there?").json()["result"], "team_away")
        self.other.get(f"/api/team/session/{self.visit_id}")
        self.assertEqual(self._send("Are you there?").json()["result"], "ok")

    def test_4_writing_to_the_team_still_works_when_nobody_follows(self) -> None:
        self._nobody_follows()
        self.assertEqual(self.person.post("/api/participant/human", json={}).status_code, 200)
        self.assertEqual(self._send("I need a person.").json()["result"], "sent_to_team")
        self.team.get("/api/team/overview?following=1")
        self.person.post("/api/participant/resume", json={})

    def test_5_only_pilot_and_main_study_sessions_that_a_member_let_in(self) -> None:
        cases = {
            ("P001-S1-B-TR-EXP-M-CL-T", False, False, "X"): True,
            ("M004-S2-A-EN-SUP-F-CL-V", False, False, "X"): True,
            ("C003-TR-GUI-X-GP-D", False, False, "X"): False,           # calibration
            ("P001-S1-B-TR-EXP-M-CL-T", True, False, "X"): False,       # the sandbox
            ("P001-S1-B-TR-EXP-M-CL-T", False, True, "X"): False,       # a «Play the client» task
            ("P001-S1-B-TR-EXP-M-CL-T", False, False, ""): False,       # let in automatically (site tried alone)
        }
        for (internal_id, in_sandbox, is_task, admitted_by), expected in cases.items():
            visit = main.Visit(assignment=main.Assignment(participant_code="ZZZZ22", session=1,
                                                          internal_id=internal_id),
                               arrived_at=0.0, public_id="test", sandbox=in_sandbox, task=is_task,
                               admitted_by_code=admitted_by)
            self.assertEqual(main._needs_watcher(visit), expected, internal_id)

    def test_6_no_rule_when_the_grace_is_switched_off(self) -> None:
        saved = main.WATCH_GRACE_SECONDS
        main.WATCH_GRACE_SECONDS = None
        try:
            main.watch_seen[WATCHER] = 0.0
            main.view_seen.pop(self.visit_id, None)
            self.assertEqual(self._send("Hello again.").json()["result"], "ok")
        finally:
            main.WATCH_GRACE_SECONDS = saved
            self.team.get("/api/team/overview?following=1")


if __name__ == "__main__":
    unittest.main()
