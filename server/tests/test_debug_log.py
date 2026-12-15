"""Tests: the debug transcript (server/debug_log.py, decision of 3 Dec 2026). No network."""

from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime, timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import debug_log, deletion, emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "DBGP22"
INTERNAL_ID = "P014-S1-A-EN-GUI-M-CL-T"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="I hear you. [SAFETY_FLAG]", time_sent="", time_received="", latency_s=1.25,
                           latency_ms=1250.0, input_tokens=4000, output_tokens=40, thinking_tokens=0,
                           total_tokens=4040, finish_reason="end_turn", model_id="stand-in")


class DebugLogTests(unittest.TestCase):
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
        main.user_store.upsert_user(operator, "DBAD22", "ADMIN", display_name="Dinara")
        main.user_store.set_initial_password("DBAD22", "correct-horse-1", "correct-horse-1")
        main.user_store.upsert_user(operator, "DBTM22", "TEAM", display_name="Sudenaz")
        main.user_store.set_initial_password("DBTM22", "correct-horse-1", "correct-horse-1")
        cls.admin = TestClient(main.app)
        cls.admin.post("/api/team/login", json={"code": "DBAD22", "password": "correct-horse-1"})
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "DBTM22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        waiting = cls.admin.get("/api/team/overview").json()["waiting"]
        cls.visit_id = waiting[-1]["id"]
        cls.admin.post("/api/team/admit", json={"id": cls.visit_id})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        main.chat_service.llm_client = _Model()
        monitor.check_later = lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))
        monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "low"})
        emotion.classify_later = lambda *a: _ready(emotion.Emotion(emotion="concerned", reason="t"))

    def tearDown(self) -> None:
        (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later) = self.saved

    def test_the_whole_turn_is_in_the_debug_transcript_for_an_admin_only(self) -> None:
        self.assertEqual(self.person.post("/api/participant/message", json={"text": "Hello."}).status_code, 200)
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        visit.chat = replace(visit.chat, started_at=(datetime.now().astimezone() - timedelta(minutes=9)).isoformat())
        self.person.post("/api/participant/message", json={"text": "Work."})

        text = self.admin.get(f"/api/admin/debug/{self.visit_id}").text
        self.assertIn("--- SYSTEM PROMPT ---", text)
        self.assertIn(visit.chat.config.system_prompt[:200], text)
        self.assertIn("=== TURN 1", text)
        self.assertIn("Hello.", text)
        self.assertIn("<time>", text)                       # the hidden time tag, as sent
        self.assertIn('<step id="S1" kind="now">', text)    # the tracker's hint, as sent
        self.assertIn("I hear you. [SAFETY_FLAG]", text)    # the raw reply, with its tag
        self.assertIn("shown (with a safety flag)", text)
        self.assertIn("SAFETY CHECK of the persona's reply, before it was shown -> decision: pass", text)
        self.assertIn("  monitor: risk low", text)                # the monitor and Moderation apart
        self.assertIn("  OpenAI Moderation:", text)
        self.assertIn("tokens in 4000 / out 40", text)
        self.assertIn("=== TURN 2", text)

        self.assertTrue(self.admin.get(f"/api/team/session/{self.visit_id}").json()["can_debug"])
        self.assertFalse(self.team.get(f"/api/team/session/{self.visit_id}").json()["can_debug"])
        self.assertEqual(self.team.get(f"/api/admin/debug/{self.visit_id}").status_code, 403)
        self.assertEqual(self.person.get(f"/api/admin/debug/{self.visit_id}").status_code, 401)

    def test_deleted_with_the_participants_data(self) -> None:
        path = debug_log.path_of(main.DATA_DIR, "P099-S1-A-EN-GUI-M-CL-T")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"kind": "start"}\n', encoding="utf-8")
        deletion.delete_participant_data(main.DATA_DIR, "ZZZZ99", {"P099-S1-A-EN-GUI-M-CL-T"}, by="test")
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
