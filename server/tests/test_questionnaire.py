"""Tests: the Plan B questionnaire after every session (CARE, TIPI, gender, RoSAS; decisions of 3 Dec 2026)."""

from __future__ import annotations

import csv
import os
import tempfile
import unittest
from concurrent.futures import Future

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "QSTN22"
INTERNAL_ID = "P015-S1-B-EN-SUP-X-CL-T"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _answers(**changes) -> dict:
    body = {"care": [5, 4, 0, 3, 2, 1, 5, 4, 3, 0], "tipi": [1, 2, 3, 4, 5, 6, 7, 1, 2, 3],
            "femininity": 4, "masculinity": 3, "rosas": [1, 9, 5, 2, 3, 4], "liked_text": "Yes."}
    body.update(changes)
    return body


class QuestionnaireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CODE},1,{INTERNAL_ID}\n{CODE},2,{INTERNAL_ID.replace('S1', 'S2')}\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "QSTM22", "TEAM", display_name="Bella")
        main.user_store.set_initial_password("QSTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "QSTM22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        visit_id = cls.team.get("/api/team/overview").json()["waiting"][-1]["id"]
        cls.team.post("/api/team/admit", json={"id": visit_id})
        saved = (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later)
        try:
            main.chat_service.llm_client = _Model()
            monitor.check_later = lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))
            monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})
            emotion.classify_later = lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))
            cls.person.post("/api/participant/message", json={"text": "Hello."})
        finally:
            (monitor.check_later, monitor.check, main.chat_service.llm_client, emotion.classify_later) = saved
        cls.ended = cls.person.post("/api/participant/end").json()

    def test_every_session_gets_the_plan_b_set(self) -> None:
        self.assertEqual(self.ended["questionnaire"],
                         {"care": 10, "tipi": 10, "rosas": 6, "end_of_study": False})

    def test_incomplete_or_out_of_scale_is_refused_then_saved_once(self) -> None:
        self.assertEqual(self.person.post("/api/participant/questionnaire",
                                          json=_answers(rosas=[1, 2, 3])).status_code, 400)
        self.assertEqual(self.person.post("/api/participant/questionnaire",
                                          json=_answers(care=[6] * 10)).status_code, 400)
        self.assertEqual(self.person.post("/api/participant/questionnaire",
                                          json=_answers(tipi=[8] * 10)).status_code, 400)
        self.assertEqual(self.person.post("/api/participant/questionnaire",
                                          json=_answers(rosas=[10] * 6)).status_code, 400)
        saved = self.person.post("/api/participant/questionnaire", json=_answers())
        self.assertEqual(saved.json()["result"], "saved")
        with main.ANSWERS_FILE.open(encoding="utf-8", newline="") as handle:
            row = next(r for r in csv.DictReader(handle) if r["internal_id"] == INTERNAL_ID)
        self.assertEqual((row["care_1"], row["care_3"], row["care_10"]), ("5", "na", "na"))
        self.assertEqual((row["femininity"], row["masculinity"], row["rosas_2"]), ("4", "3", "9"))
        self.assertEqual(row["liked_text"], "")  # not the last session: the open question is not asked
        self.assertEqual(self.person.post("/api/participant/questionnaire", json=_answers()).status_code, 409)


if __name__ == "__main__":
    unittest.main()
