"""«Give it up» for tasks (Dinara, 13 Dec 2026): to anyone who may take it or to one person, always with a reason;
a declined task stays with the asker, who may ask again; the lead sees every request with its reasons."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.assignments import AssignmentTask  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CID = "P099-S1-B-EN-SUP-F-CL-T"


def _member(code: str, role: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class TaskTransferTests(unittest.TestCase):
    def test_ask_decline_ask_again_accept(self) -> None:
        anna = _member("TRA122", "RATER", "Anna Rater")
        bora = _member("TRB122", "RATER", "Bora Rater")
        team = _member("TRT122", "TEAM", "Tess Team")
        lead = _member("TRL122", "ADMIN", "Lia Lead")
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="TRA122", task_type="RATE", conversation_id=CID, status="pending")])

        mine = next(t for t in anna.get("/api/team/home").json()["tasks"] if t["type"] == "RATE" and t["purpose"] == "Study")
        self.assertTrue(mine["may_give_up"])
        self.assertNotIn(CID, anna.get("/api/team/home").text)  # never the conversation ID on the page
        people = [p["name"] for p in anna.get(f"/api/team/task-transfer/people?key={mine['task_key']}").json()["people"]]
        self.assertIn("Bora Rater", people)
        self.assertNotIn("Tess Team", people)   # the core team does not rate study transcripts
        self.assertNotIn("Anna Rater", people)
        bora_key = next(p["id"] for p in anna.get(f"/api/team/task-transfer/people?key={mine['task_key']}").json()["people"]
                        if p["name"] == "Bora Rater")

        # no reason: refused; to a person who may not take it: refused
        self.assertEqual(anna.post("/api/team/task-transfer/ask", json={"key": mine["task_key"], "to": bora_key, "reason": " "}).status_code, 400)
        self.assertEqual(anna.post("/api/team/task-transfer/ask", json={"key": mine["task_key"], "to": "nobody", "reason": "x"}).status_code, 400)
        asked = anna.post("/api/team/task-transfer/ask", json={"key": mine["task_key"], "to": bora_key, "reason": "away until Friday"}).json()
        self.assertEqual(asked["result"], "asked")
        self.assertEqual(anna.post("/api/team/task-transfer/ask", json={"key": mine["task_key"], "reason": "again"}).status_code, 400)

        # Bora declines (a reason is needed); the task stays with Anna
        offer = bora.get("/api/team/home").json()["task_offers"][0]
        self.assertEqual((offer["from_name"], offer["reason"]), ("Anna Rater", "away until Friday"))
        self.assertEqual(bora.post("/api/team/task-transfer/answer", json={"id": offer["id"], "accept": False}).status_code, 400)
        self.assertEqual(team.post("/api/team/task-transfer/answer", json={"id": offer["id"], "accept": True}).status_code, 403)
        self.assertEqual(bora.post("/api/team/task-transfer/answer", json={"id": offer["id"], "accept": False,
                                                                           "reason": "no time either"}).json()["result"], "declined")
        home = anna.get("/api/team/home").json()
        self.assertTrue(any(t["task_key"] == mine["task_key"] for t in home["tasks"]))
        self.assertEqual(home["my_transfers"][0]["answer_reason"], "no time either")

        # Anna asks anyone; the team member is not offered it; Bora accepts and gets the task
        self.assertEqual(anna.post("/api/team/task-transfer/ask", json={"key": mine["task_key"], "reason": "still away"}).json()["result"], "asked")
        self.assertEqual(team.get("/api/team/home").json()["task_offers"], [])
        offer = bora.get("/api/team/home").json()["task_offers"][0]
        self.assertTrue(offer["to_anyone"])
        self.assertEqual(bora.post("/api/team/task-transfer/answer", json={"id": offer["id"], "accept": True}).json()["result"], "accepted")
        owners = [t.personal_code for t in main.chat_service.assignment_store.load_assignments() if t.conversation_id == CID]
        self.assertEqual(owners, ["TRB122"])

        # the lead sees both requests with their reasons; the others may not
        seen = lead.get("/api/team/task-transfers").json()["transfers"]
        mine_seen = [t for t in seen if t["from_name"] == "Anna Rater"]
        self.assertEqual(sorted(t["status"] for t in mine_seen), ["accepted", "declined"])
        self.assertEqual(team.get("/api/team/task-transfers").status_code, 403)
        main.chat_service.assignment_store.change(lambda tasks: [t for t in tasks if t.conversation_id != CID])


class TransferExpiryTests(unittest.TestCase):
    def test_expired_request_ends_and_the_task_stays(self) -> None:
        import tempfile as tf
        from pathlib import Path
        from server import task_transfers
        store = task_transfers.TransferStore(Path(tf.mkdtemp()) / "t.json")
        item = store.ask("A", "Ann", "RATE", "X", "", "", "away", "2000-01-01T10:00+03:00")
        self.assertEqual(store.get(item["id"])["status"], "expired")
        self.assertIsNone(store.open_for_task("A", "X"))
        later = store.ask("A", "Ann", "RATE", "X", "", "", "away again", "2999-01-01T10:00+03:00")
        self.assertEqual(store.get(later["id"])["status"], "open")
        with self.assertRaises(ValueError):
            main._transfer_expiry("2000-01-01T10:00", AssignmentTask(personal_code="A", task_type="RATE", conversation_id=CID))
        default = main._transfer_expiry("", AssignmentTask(personal_code="A", task_type="RATE", conversation_id=CID,
                                                           closes_at="2999-01-01T10:00+03:00"))
        self.assertTrue(default)


if __name__ == "__main__":
    unittest.main()
