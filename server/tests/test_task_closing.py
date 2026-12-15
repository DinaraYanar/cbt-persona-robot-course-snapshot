"""Tests: a closing time for tasks (closes_at; decision of 4 Dec 2026). No network."""

from __future__ import annotations

import csv
import os
import tempfile
import unittest
from datetime import datetime, timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.assignments import ASSIGNMENT_COLUMNS, AssignmentTask  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

RATER = "CLSR22"
MISSED, NEXT = "TRAINING-91-M", "TRAINING-92-L"


def _blind_copy(conversation_id: str) -> None:
    task = AssignmentTask(personal_code=RATER, task_type="RATE", conversation_id=conversation_id)
    code = main._transcript_code_of(task)
    folder = main.chat_service.transcripts_dir / "blind"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{code}.txt").write_text(
        f"{'=' * 80}\nTRANSCRIPT_CODE: {code}\nLANGUAGE: NEUTRAL\n{'=' * 80}\n\nUSER: Hello.\n\nAGENT: Hi.\n",
        encoding="utf-8")


def _explain_every_item(client, code: str) -> None:
    """A note (a highlighted passage with an explanation) for every CTRS item: needed to submit (5 Dec)."""
    for item in range(1, 12):
        client.post("/api/team/rate/note", json={"transcript_code": code, "turn": 0, "start": 0, "end": 5,
                                                 "item": item, "text": f"Why item {item}."})


class TaskClosingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, RATER, "RATER", display_name="Ferdane")
        main.user_store.set_initial_password(RATER, "correct-horse-1", "correct-horse-1")
        cls.rater = TestClient(main.app)
        cls.rater.post("/api/team/login", json={"code": RATER, "password": "correct-horse-1"})
        for conversation_id in (MISSED, NEXT):
            _blind_copy(conversation_id)
        now = datetime.now().astimezone()
        path = main.chat_service.assignment_store.assignments_file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=ASSIGNMENT_COLUMNS)
            writer.writeheader()
            row = {"personal_code": RATER, "task_type": "RATE", "client_card": "", "status": "pending",
                   "opens_at": (now - timedelta(hours=3)).isoformat(timespec="minutes"),
                   "time_limit_minutes": "", "probe": ""}
            writer.writerow({**row, "conversation_id": MISSED,
                             "closes_at": (now - timedelta(hours=1)).isoformat(timespec="minutes")})
            writer.writerow({**row, "conversation_id": NEXT,
                             "closes_at": (now + timedelta(minutes=30)).isoformat(timespec="minutes")})

    def test_a_closed_task_is_submitted_and_does_not_block_the_next(self) -> None:
        tasks = [t for t in self.rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"]
        self.assertEqual([t["status"] for t in tasks], ["done", "open"])  # the missed one went in, empty
        with main.RATINGS_FILE.open(encoding="utf-8", newline="") as handle:
            rows = [r for r in csv.DictReader(handle) if r["rater_code"] == RATER]
        self.assertEqual(rows[-1]["timed_out"], "yes")
        # the open one: at most the time until it closes, though it has no time limit
        opened = self.rater.post("/api/team/rate/start").json()
        self.assertLessEqual(opened["seconds_left"], 30 * 60)

    def test_a_closing_time_that_cannot_be_read_keeps_the_task_closed(self) -> None:
        task = AssignmentTask(personal_code=RATER, task_type="RATE", conversation_id=NEXT, closes_at="soon")
        self.assertIn("cannot be read", main._not_open_yet(task))



class ExpertRoleTests(unittest.TestCase):
    """EXPERT (4 Dec 2026): the reference rater rates like a RATER; the rows say whose scores they are."""

    def test_an_expert_rates_and_the_row_is_marked(self) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "EXPT22", "EXPERT", display_name="Reference")
        main.user_store.set_initial_password("EXPT22", "correct-horse-1", "correct-horse-1")
        expert = TestClient(main.app)
        self.assertEqual(expert.post("/api/team/login", json={"code": "EXPT22", "password": "correct-horse-1"}).json()["result"], "ok")
        _blind_copy("REF-93-H")
        path = main.chat_service.assignment_store.assignments_file
        with path.open("a", newline="", encoding="utf-8") as handle:
            csv.DictWriter(handle, fieldnames=ASSIGNMENT_COLUMNS).writerow(
                {key: "" for key in ASSIGNMENT_COLUMNS} | {"personal_code": "EXPT22", "task_type": "RATE",
                                                           "conversation_id": "REF-93-H", "status": "pending"})
        opened = expert.post("/api/team/rate/start")
        self.assertEqual(opened.status_code, 200)
        code = opened.json()["transcript_code"]
        for item in range(1, main.CTRS_ITEMS + 1):
            expert.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": 4})
        _explain_every_item(expert, code)
        self.assertEqual(expert.post("/api/team/rate/submit", json={"transcript_code": code}).json()["result"], "submitted")
        with main.RATINGS_FILE.open(encoding="utf-8", newline="") as handle:
            mine = [row for row in csv.DictReader(handle) if row["rater_code"] == "EXPT22"]
        self.assertEqual((mine[-1]["rater_role"], mine[-1]["total"]), ("EXPERT", "44"))
        self.assertEqual(expert.get("/api/team/overview").status_code, 403)  # not a supervisor


if __name__ == "__main__":
    unittest.main()
