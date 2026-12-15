"""Tests: a refusal of the model, a model failure and a failed safety check become problems
the team sees and hears. The model and the safety check are stand-ins: no network, no cost.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))
DATA = Path(os.environ["CBT_DATA_DIR"])
(DATA / "participants.csv").write_text(
    "participant_code,session,internal_id\nK4MN7Q,1,P002-S1-A-EN-SUP-F-CL-T\n", encoding="utf-8"
)
(DATA / "data").mkdir(parents=True, exist_ok=True)
(DATA / "data" / "participant_progress.json").write_text(
    json.dumps({"K4MN7Q": {"sessions": {}, "consent": "agreed", "hold": None, "withdrawn": None, "history": []}}),
    encoding="utf-8",
)

from fastapi.testclient import TestClient  # noqa: E402

from server import main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import LLMCallError, ModelRefusalError, ReplyResult  # noqa: E402


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


def _verdict(decision="pass", monitor_error=""):
    return monitor.Verdict(decision=decision, speaker="participant", monitor={"risk": "none"} if not monitor_error else None,
                           monitor_error=monitor_error)


class _Model:
    """A stand-in model: raises what it is told to raise."""

    def __init__(self, error, times=99):
        self.error = error
        self.times = times  # how many calls fail; then a reply
        self.calls = 0

    def generate_reply(self, config, history, user_message):
        self.calls += 1
        if self.calls <= self.times:
            raise self.error
        return ReplyResult(text="Thank you. How did that feel?", time_sent="", time_received="", latency_s=0.1,
                           latency_ms=100.0, input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


class ProblemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ADMN22", "ADMIN", display_name="Test Admin")
        main.user_store.set_initial_password("ADMN22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "ADMN22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": "K4MN7Q"})
        waiting = cls.team.get("/api/team/overview").json()["waiting"]
        cls.team.post("/api/team/admit", json={"id": waiting[0]["id"]})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client)

    def tearDown(self) -> None:
        monitor.check_later, monitor.check, main.chat_service.llm_client = self.saved

    def _send(self, text):
        return self.person.post("/api/participant/message", json={"text": text})

    def test_1_a_refusal_tells_the_participant_and_the_team(self) -> None:
        monitor.check_later = lambda window, latest, speaker: _Done(_verdict())
        main.chat_service.llm_client = _Model(ModelRefusalError("Anthropic", "test_category", "test explanation"))
        answer = self._send("A message the model declines.")
        self.assertEqual((answer.status_code, answer.json()["result"]), (409, "refused"))

        overview = self.team.get("/api/team/overview").json()
        self.assertTrue(overview["active"][0]["refused"])
        self.assertEqual(overview["problems"][0]["kind"], "model_refused")
        self.assertTrue(overview["problems"][0]["urgent"])
        self.assertNotIn("Anthropic", json.dumps(overview))  # the page does not name the provider
        # its reason, for the team (12 Dec 2026), after one more try that was refused too
        self.assertEqual(overview["active"][0]["refusal_reason"], "the provider's own filter: test_category, also on a second try")
        self.assertEqual(overview["problems"][0]["reason"], "the provider's own filter: test_category, also on a second try")
        self.assertEqual(main.chat_service.llm_client.calls, 2)

        line = json.loads((DATA / "logs" / "problems.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(line["category"], "test_category")
        self.assertEqual(line["message"], "A message the model declines.")
        self.assertTrue(any(item["key"].startswith("problem:") for item in main._alerts_now()))

    def test_1b_one_refusal_is_asked_again_unseen(self) -> None:
        """Anthropic's filter refused a harmless «99» (12 Dec 2026): the site asks once more, and the reply comes."""
        monitor.check_later = lambda window, latest, speaker: _Done(_verdict())
        monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})
        main.chat_service.llm_client = _Model(ModelRefusalError("Anthropic", "reasoning_extraction", "x"), times=1)
        answer = self._send("99")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(main.chat_service.llm_client.calls, 2)
        events = (DATA / "logs" / "session_events.jsonl").read_text(encoding="utf-8")
        self.assertIn("model_refused_retried", events)

    def test_2_a_model_failure_is_a_problem_too(self) -> None:
        monitor.check_later = lambda window, latest, speaker: _Done(_verdict())
        main.chat_service.llm_client = _Model(LLMCallError("Anthropic API call failed: timeout"))
        answer = self._send("Another message.")
        self.assertEqual((answer.status_code, answer.json()["result"]), (502, "error"))
        kinds = [p["kind"] for p in self.team.get("/api/team/overview").json()["problems"]]
        self.assertEqual(kinds[0], "model_failed")

    def test_3_a_check_that_did_not_run_is_a_problem(self) -> None:
        monitor.check_later = lambda window, latest, speaker: _Done(_verdict("alert", monitor_error="timeout"))
        main.chat_service.llm_client = _Model(LLMCallError("down"))
        self._send("A third message.")
        kinds = [p["kind"] for p in self.team.get("/api/team/overview").json()["problems"]]
        self.assertIn("check_failed", kinds)


if __name__ == "__main__":
    unittest.main()
