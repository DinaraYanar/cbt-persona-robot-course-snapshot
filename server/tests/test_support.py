"""«Technical help» (Dinara, 12 Dec 2026): a chat about the site from a floating button. One conversation per
browser; the lead answers on the Support tab; an e-mail left by the person gets the first answer once and is
then deleted. No real mail."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from server.deletion import delete_participant_data  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

LEAD, TEAM = "SPLD22", "SPTM22"
PERSON = "SPPA22"


class SupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        cls.team = {}
        for code, role, name in ((LEAD, "ADMIN", "Lea Lead"), (TEAM, "TEAM", "Tom Team")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            cls.team[code] = client
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{PERSON},1,P068-S1-B-TR-SUP-F-CL-T\n")
        main.progress.set_consent(PERSON, True)

    def setUp(self) -> None:
        self.letters = []
        users = [main.user_store.get_user(LEAD), main.user_store.get_user(TEAM)]
        contacts = {LEAD: {"name": "Lea Lead", "email": "lead@example.org"}, TEAM: {"name": "Tom Team", "email": "tom@example.org"}}
        self.patches = [
            mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
            mock.patch.object(main.mailer, "is_configured", lambda: True),
            mock.patch.object(main, "_mail_soon", lambda job: job()),
            mock.patch.object(main, "_supervisors", lambda: users),
            mock.patch.object(main, "_supervisor_contacts", lambda: dict(contacts)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def test_1_someone_not_logged_in_asks_and_gets_an_answer_by_e_mail(self) -> None:
        person = TestClient(main.app)
        self.assertEqual(person.get("/api/support").json()["messages"], [])
        answer = person.post("/api/support", json={"text": "The login page says my code is wrong", "email": "p@example.org",
                                                     "language": "tr"}).json()
        self.assertEqual((answer["result"], answer["known"], answer["status"]), ("ok", False, "open"))
        self.assertEqual([to for to, _, _ in self.letters], ["lead@example.org"])  # only the lead, for now
        self.assertIn("my code is wrong", self.letters[0][2])
        self.assertEqual(self.team[TEAM].get("/api/team/support").status_code, 403)
        threads = self.team[LEAD].get("/api/team/support").json()["threads"]
        thread = next(t for t in threads if t["messages"][0]["text"].startswith("The login page"))
        self.assertEqual((thread["code"], thread["language"], thread["status"], thread["email_left"]), ("", "TR", "open", True))
        self.letters.clear()
        done = self.team[LEAD].post("/api/team/support/answer", json={"id": thread["id"], "text": "Kodunuzu büyük harflerle yazın."})
        self.assertEqual(done.json(), {"result": "answered", "emailed": True})
        self.assertEqual([to for to, _, _ in self.letters], ["p@example.org"])
        self.assertIn("Teknik destek", self.letters[0][2])
        self.assertNotIn("p@example.org", main.support_store.path.read_text(encoding="utf-8"))  # deleted after the answer
        view = person.get("/api/support").json()
        self.assertEqual([m["who"] for m in view["messages"]], ["person", "team"])
        # a second answer: no e-mail any more
        self.letters.clear()
        self.team[LEAD].post("/api/team/support/answer", json={"id": thread["id"], "text": "Did it work?"})
        self.assertEqual(self.letters, [])
        self.team[LEAD].post("/api/team/support/close", json={"id": thread["id"]})
        self.assertEqual(person.get("/api/support").json()["messages"], [])  # closed: the next message starts anew

    def test_2_a_participant_on_their_page_is_known(self) -> None:
        with mock.patch.object(schedule, "LOCK_ON", True), mock.patch.object(main, "PARTICIPANT_PAGE", True):
            person = TestClient(main.app)
            self.assertEqual(person.post("/api/login", json={"code": PERSON}).json(), {"result": "sessions"})
            answer = person.post("/api/support", json={"text": "I cannot choose a time", "language": "tr"}).json()
        self.assertTrue(answer["known"])
        thread = next(t for t in self.team[LEAD].get("/api/team/support").json()["threads"] if t["code"] == PERSON)
        self.assertEqual(thread["number"], "P068")  # the lead sees conditions
        self.assertIn(PERSON, self.letters[-1][2])

    def test_3_deleting_a_participant_deletes_their_conversations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "data").mkdir()
            (data / "data" / "support.json").write_text(json.dumps({
                "a": {"code": PERSON, "messages": []}, "b": {"code": "", "messages": []}}), encoding="utf-8")
            delete_participant_data(data, PERSON, {"P068-S1-B-TR-SUP-F-CL-T"}, by="test")
            self.assertEqual(list(json.loads((data / "data" / "support.json").read_text(encoding="utf-8"))), ["b"])


if __name__ == "__main__":
    unittest.main()
