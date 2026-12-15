"""Tests: a restart of the server loses no live session and logs nobody out.

The model and the safety check are stand-ins: no network, no cost. A restart is played
by emptying the server's memory and reading it back from data/live_state.json.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "W7XK3M"
INTERNAL_ID = "P003-S1-A-EN-SUP-F-CL-T"


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


class _Model:
    """A stand-in model: answers with the number of messages it has seen."""

    def generate_reply(self, config, history, user_message):
        return ReplyResult(text=f"Reply after {len(history) // 2 + 1} messages.", time_sent="", time_received="",
                           latency_s=0.0, latency_ms=0.0, input_tokens=10, output_tokens=5, thinking_tokens=0,
                           total_tokens=15, finish_reason="end_turn", model_id="stand-in")


def _passes(*_args):
    return monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"})


def _restart() -> None:
    """What a restart does to the server's memory: all gone, then read back from the file."""
    main.visits.clear()
    main.team_logins.clear()
    main.task_runs.clear()
    main.problems.clear()
    main.live_state._last_written = ""
    main._restore_live_state()


class LiveStateTests(unittest.TestCase):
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
        main.user_store.upsert_user(operator, "LVST22", "ADMIN", display_name="Live Admin")
        main.user_store.set_initial_password("LVST22", "correct-horse-1", "correct-horse-1")

    @classmethod
    def tearDownClass(cls) -> None:
        # The other server tests start with an empty sessions page.
        main.visits.clear()
        main.team_logins.clear()

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client)
        monitor.check_later = lambda *args: _Done(_passes())
        monitor.check = _passes
        main.chat_service.llm_client = _Model()

    def tearDown(self) -> None:
        monitor.check_later, monitor.check, main.chat_service.llm_client = self.saved

    def test_a_live_session_goes_on_after_a_restart(self) -> None:
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "LVST22", "password": "correct-horse-1"})
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        waiting = [row for row in team.get("/api/team/overview").json()["waiting"]]
        public_id = waiting[-1]["id"]
        team.post("/api/team/admit", json={"id": public_id})
        first = person.post("/api/participant/message", json={"text": "Hello."})
        self.assertEqual(first.status_code, 200, first.text)

        # The file never holds a cookie itself.
        on_disk = (main.DATA_DIR / "data" / "live_state.json").read_text(encoding="utf-8")
        self.assertNotIn(person.cookies.get(main.COOKIE_NAME), on_disk)
        self.assertNotIn(team.cookies.get(main.TEAM_COOKIE_NAME), on_disk)

        _restart()

        # The participant is still in, and the conversation goes on where it was.
        self.assertEqual(person.get("/api/participant/status").status_code, 200)
        second = person.post("/api/participant/message", json={"text": "Still there?"})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertIn("after 2 messages", second.json()["reply"])
        # The team member is still logged in and sees the same session.
        self.assertEqual(team.get("/api/team/me").status_code, 200)
        lines = team.get(f"/api/team/session/{public_id}").json()
        self.assertIn("Hello.", str(lines))

    def test_a_logout_is_kept_after_a_restart(self) -> None:
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "LVST22", "password": "correct-horse-1"})
        team.post("/api/team/logout")
        _restart()
        self.assertNotEqual(team.get("/api/team/me").status_code, 200)

    def test_a_broken_file_starts_the_server_with_nothing(self) -> None:
        path: Path = main.live_state.path
        saved = path.read_text(encoding="utf-8") if path.exists() else None
        try:
            path.write_text("{not json", encoding="utf-8")
            _restart()
            self.assertEqual(main.visits, {})
        finally:
            if saved is not None:
                path.write_text(saved, encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
