"""Tests: every reply's waiting time is written, with its parts, and the report counts it. No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, latency_report, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "T1MNG2"
INTERNAL_ID = "P007-S1-A-TR-EXP-F-CL-T"


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self, timeout=None):
        return self.value


class _SlowModel:
    """A stand-in model that takes 0.2 s and says it took 0.2 s."""

    def generate_reply(self, config, history, user_message):
        time.sleep(0.2)
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.2, latency_ms=200.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _verdict(speaker, seconds):
    return monitor.Verdict(decision="pass", speaker=speaker, monitor={"risk": "none"}, seconds=seconds)


class ReplyTimeTests(unittest.TestCase):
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
        main.user_store.upsert_user(operator, "TMAD22", "ADMIN", display_name="Timing Admin")
        main.user_store.set_initial_password("TMAD22", "correct-horse-1", "correct-horse-1")

    @classmethod
    def tearDownClass(cls) -> None:
        main.visits.clear()
        main.team_logins.clear()

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        # the face's classifier is a stand-in too (no call to the model, no cost)
        emotion.classify_later = lambda *args: _Done(emotion.Emotion(emotion="neutral", reason="test"))
        monitor.check_later = lambda *args: _Done(_verdict("participant", 0.1))

        def reply_check(*args):
            time.sleep(0.1)
            return _verdict("agent", 0.1)

        monitor.check = reply_check
        main.chat_service.llm_client = _SlowModel()

    def tearDown(self) -> None:
        monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later = self.saved

    def test_the_wait_is_written_with_its_parts(self) -> None:
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "TMAD22", "password": "correct-horse-1"})
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        waiting = team.get("/api/team/overview").json()["waiting"]
        team.post("/api/team/admit", json={"id": waiting[-1]["id"]})
        for text in ("One.", "Two."):
            self.assertEqual(person.post("/api/participant/message", json={"text": text}).status_code, 200)

        lines = [json.loads(line) for line in main.REPLY_TIMES_FILE.read_text(encoding="utf-8").splitlines()]
        mine = [line for line in lines if line["participant_code"] == CODE]
        self.assertEqual([line["turn"] for line in mine], [1, 2])
        first = mine[0]
        self.assertEqual((first["outcome"], first["model_code"], first["model_s"], first["reply_check_s"]),
                         ("shown", "CL", 0.2, 0.1))
        # The wait holds the model and the check of the reply, one after the other
        self.assertGreaterEqual(first["wait_s"], 0.3)
        self.assertLess(first["wait_s"], 0.3 + 1.0)

        text = latency_report.report(mine)
        self.assertIn("model CL, TR", text)
        self.assertIn("Replies shown: 2", text)


if __name__ == "__main__":
    unittest.main()
