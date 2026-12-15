"""The Team tab (Dinara, 14 Dec 2026): everyone in a table with what can be done for each person, and one message to
all. The lead sees all; those who assign tasks see the table without addresses; nobody else sees it."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402


def _member(code: str, role: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class PeopleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lead = _member("PPLD22", "ADMIN", "Pia Lead")
        cls.assigner = _member("PPAS22", "TEAM", "Asa Assigner")
        cls.team = _member("PPTM22", "TEAM", "Tim Team")
        cls.rater = _member("PPRT22", "RATER", "Rita Rater")
        cls.saved_assigners = main.TASK_ASSIGNERS_FILE.read_text(encoding="utf-8") if main.TASK_ASSIGNERS_FILE.exists() else None
        listed = json.loads(cls.saved_assigners) if cls.saved_assigners else []
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text(json.dumps(listed + ["PPAS22"]), encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.saved_assigners is None:
            main.TASK_ASSIGNERS_FILE.unlink(missing_ok=True)
        else:
            main.TASK_ASSIGNERS_FILE.write_text(cls.saved_assigners, encoding="utf-8")

    def _person(self, client, name):
        return next(p for p in client.get("/api/team/people").json()["people"] if p["name"] == name)

    def test_who_sees_the_tab(self) -> None:
        self.assertTrue(self.lead.get("/api/team/me").json()["may_people"])
        self.assertTrue(self.assigner.get("/api/team/me").json()["may_people"])
        self.assertFalse(self.team.get("/api/team/me").json()["may_people"])
        self.assertEqual(self.team.get("/api/team/people").status_code, 403)
        self.assertEqual(self.rater.get("/api/team/people").status_code, 403)
        main.team_email_store.set("PPRT22", "rita@example.com", "test")
        seen = self.lead.get("/api/team/people").text
        self.assertIn("rita@example.com", seen)
        self.assertNotIn("PPRT22", seen)                                   # never a personal code
        self.assertNotIn("rita@example.com", self.assigner.get("/api/team/people").text)  # no addresses
        tim = self._person(self.lead, "Tim Team")
        self.assertTrue(tim["supervisor_id"])
        self.assertEqual(self._person(self.lead, "Rita Rater")["supervisor_id"], "")
        main.team_email_store.remove("PPRT22", "test")

    def test_languages_for_everyone(self) -> None:
        rita = self._person(self.lead, "Rita Rater")
        self.assertEqual(rita["languages"], ["EN"])
        self.assertEqual(self.assigner.post("/api/team/people/languages", json={"person": rita["id"], "languages": ["TR"]}).status_code, 403)
        self.assertEqual(self.lead.post("/api/team/people/languages", json={"person": rita["id"], "languages": ["XX"]}).status_code, 400)
        self.assertEqual(self.lead.post("/api/team/people/languages", json={"person": rita["id"], "languages": ["TR", "RU"]}).json()["languages"],
                         ["EN", "RU", "TR"])
        self.assertEqual(self._person(self.lead, "Rita Rater")["languages"], ["EN", "RU", "TR"])
        tim = self._person(self.lead, "Tim Team")
        self.lead.post("/api/team/people/languages", json={"person": tim["id"], "languages": ["RU"]})
        self.assertEqual(main._team_languages()[main.user_store.get_user("PPTM22").personal_code], {"EN", "RU"})  # supervision too
        self.lead.post("/api/team/people/languages", json={"person": rita["id"], "languages": []})
        self.assertEqual(self._person(self.lead, "Rita Rater")["languages"], ["EN"])

    def test_reset_password(self) -> None:
        tim = self._person(self.lead, "Tim Team")
        me = self._person(self.lead, "Pia Lead")
        self.assertEqual(self.assigner.post("/api/team/people/reset-password", json={"person": tim["id"]}).status_code, 403)
        self.assertEqual(self.lead.post("/api/team/people/reset-password", json={"person": me["id"]}).json()["result"], "yourself")
        # an address on file: the link
        letters = []
        main.team_email_store.set("PPTM22", "tim@example.com", "test")
        with mock.patch.object(main.mailer, "is_configured", lambda: True), \
                mock.patch.object(main.mailer, "send", lambda to, subject, body: letters.append(to)):
            self.assertEqual(self.lead.post("/api/team/people/reset-password", json={"person": tim["id"]}).json()["result"], "link_sent")
        self.assertEqual(letters, ["tim@example.com"])
        self.assertFalse(main.user_store.get_user("PPTM22").must_set_password)  # the old password works until the link is used
        main.team_email_store.remove("PPTM22", "test")
        # no address: cleared, a new one at the next login
        self.assertEqual(self.lead.post("/api/team/people/reset-password", json={"person": tim["id"]}).json()["result"], "cleared")
        self.assertTrue(main.user_store.get_user("PPTM22").must_set_password)
        main.user_store.set_initial_password("PPTM22", "correct-horse-1", "correct-horse-1")

    def test_message_to_all(self) -> None:
        self.assertEqual(self.assigner.post("/api/team/announce", json={"text": "hi"}).status_code, 403)
        self.assertEqual(self.lead.post("/api/team/announce", json={"text": "  "}).status_code, 400)
        self.assertEqual(self.lead.post("/api/team/announce", json={"text": "Presentation on Wednesday at 10:00."}).json()["result"], "sent")
        mine = [i for i in self.rater.get("/api/team/messages").json()["items"] if i["kind"] == "announcement"]
        self.assertEqual([(i["text"], i["action"]) for i in mine], [("Pia Lead: Presentation on Wednesday at 10:00.", True)])
        own = [i for i in self.lead.get("/api/team/messages").json()["items"] if i["kind"] == "announcement"]
        self.assertFalse(own[0]["action"])                                   # the author has seen it
        self.assertEqual(self.rater.post("/api/team/announcements/seen", json={"id": mine[0]["id"]}).json()["result"], "seen")
        again = [i for i in self.rater.get("/api/team/messages").json()["items"] if i["kind"] == "announcement"]
        self.assertFalse(again[0]["action"])                                 # still there, no longer waiting
        self.assertEqual(self.lead.get("/api/team/people").json()["announcements"][0]["text"], "Presentation on Wednesday at 10:00.")


if __name__ == "__main__":
    unittest.main()
