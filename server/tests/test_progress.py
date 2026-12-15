"""Tests: the «Progress» tab (decision of 5 Dec 2026). No network."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.assignments import AssignmentTask  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

EXAM = "REF-91-M"


def _login(code: str, role: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


def _rate(client: TestClient, code: str, scores: list[int]) -> None:
    row = next(t for t in client.get("/api/team/home").json()["tasks"] if t.get("transcript_code") == code)
    client.post("/api/team/rate/choose", json={"key": row["rate_key"]})
    client.post("/api/team/rate/start")
    for item, score in enumerate(scores, start=1):
        client.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": score})
        client.post("/api/team/rate/note", json={"transcript_code": code, "turn": 0, "start": 0, "end": 5,
                                                 "item": item, "text": "Because."})
    assert client.post("/api/team/rate/submit", json={"transcript_code": code}).json()["result"] == "submitted"


class ProgressTests(unittest.TestCase):
    def test_who_sees_what(self) -> None:
        coordinator = _login("PRGC22", "TEAM", "Coordinator")
        member = _login("PRGM22", "TEAM", "Member")
        expert = _login("PRGE22", "EXPERT", "Reference")
        rater = _login("PRGR22", "RATER", "Learner")
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text(json.dumps(["PRGC22"]), encoding="utf-8")
        code = main._transcript_code_of(AssignmentTask(personal_code="", task_type="RATE", conversation_id=EXAM))
        blind = main.chat_service.transcripts_dir / "blind"
        blind.mkdir(parents=True, exist_ok=True)
        (blind / f"{code}.txt").write_text(f"{'=' * 80}\nTRANSCRIPT_CODE: {code}\nLANGUAGE: NEUTRAL\n{'=' * 80}\n\n"
                                           "USER: Hello.\n\nAGENT: Hi.\n", encoding="utf-8")
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code=c, task_type="RATE", conversation_id=EXAM) for c in ("PRGE22", "PRGR22")] + [
            AssignmentTask(personal_code="PRGM22", task_type="GENERATE", conversation_id="C080-EN-SUP-F-CL-D", mode="V")])

        self.assertEqual(member.get("/api/team/progress").status_code, 403)
        self.assertEqual(rater.get("/api/team/progress").status_code, 403)
        self.assertTrue(expert.get("/api/team/me").json()["may_progress"])

        _rate(rater, code, [3] * 11)
        seen = expert.get("/api/team/progress").json()
        exam = next(e for e in seen["exams"] if e["transcript_code"] == code)
        self.assertEqual((exam["conversation_id"], exam["reference_done"], exam["raters_done"]), ("", False, 1))
        self.assertEqual((seen["lead"], seen["core"]), (False, []))          # the Core Team: not for him
        self.assertFalse([r for r in seen["results"] if r["name"] == "Learner"])  # no reference yet: no result
        self.assertNotIn("C080", json.dumps(seen))

        _rate(expert, code, [4] * 10 + [6])
        seen = coordinator.get("/api/team/progress").json()
        result = next(r for r in seen["results"] if r["name"] == "Learner")
        self.assertEqual((result["transcripts"], result["mean_difference"], result["within_one"]), (1, round(13 / 11, 2), 91))
        self.assertEqual(next(e for e in seen["exams"] if e["transcript_code"] == code)["conversation_id"], EXAM)
        player = next(p for p in seen["core"] if p["name"] == "Member")
        self.assertEqual(player["kinds"]["calibration"], {"done": 0, "total": 1, "voice_left": 1})
        learner = next(r for r in seen["raters"] if r["name"] == "Learner")
        self.assertEqual((learner["exam"]["done"], learner["exam"]["assigned"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
