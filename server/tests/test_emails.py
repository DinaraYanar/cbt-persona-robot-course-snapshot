"""Participants' e-mail addresses (Dinara, 12 Dec 2026): kept apart, only for letters, never shown on a page
(only whether there is one), and deleted after the last session, at a withdrawal or with the data."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

ADDRESS = "someone.test@example.org"


def _row(code: str, number: str) -> None:
    new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
    with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("participant_code,session,internal_id\n" if new else "") + "".join(
            f"{code},{n},{number}-S{n}-B-EN-{c}-F-CL-T\n" for n, c in ((1, "SUP"), (2, "GUI"), (3, "EXP"))))


def _password(code: str) -> None:
    if main.user_store.get_user(code).needs_password_setup():
        main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")


class EmailTests(unittest.TestCase):
    def setUp(self) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "EMAD22", "ADMIN", display_name="Em Admin")
        _password("EMAD22")
        main.user_store.upsert_user(operator, "EMTM22", "TEAM", display_name="Em Team")
        _password("EMTM22")
        self.lead = TestClient(main.app)
        self.lead.post("/api/team/login", json={"code": "EMAD22", "password": "correct-horse-1"})
        self.team = TestClient(main.app)
        self.team.post("/api/team/login", json={"code": "EMTM22", "password": "correct-horse-1"})

    def test_kept_apart_and_never_shown(self) -> None:
        _row("EMPA22", "P097")
        self.assertEqual(self.team.post("/api/team/participant-email", json={"participant_code": "EMPA22", "email": ADDRESS}).status_code, 403)
        self.assertEqual(self.lead.post("/api/team/participant-email", json={"participant_code": "EMPA22", "email": "no"}).json()["result"], "bad_address")
        self.assertEqual(self.lead.post("/api/team/participant-email", json={"participant_code": "EMPA22", "email": ADDRESS}).json()["result"], "saved")
        self.assertEqual(main.email_store.get("EMPA22"), ADDRESS)
        for client in (self.lead, self.team):
            page = client.get("/api/team/participant-sessions?code=EMPA22")
            self.assertNotIn("example.org", page.text)  # only whether there is one
            self.assertIsNotNone(page.json()["email"])
        self.assertTrue(self.lead.get("/api/team/participant-sessions?code=EMPA22").json()["may_edit_email"])
        self.assertFalse(self.team.get("/api/team/participant-sessions?code=EMPA22").json()["may_edit_email"])
        for address in ("/api/team/overview", "/api/team/schedule", "/api/team/plan", "/api/team/progress"):
            self.assertNotIn("example.org", self.lead.get(address).text, address)

        # removed by the team: the log keeps the code and the reason, never the address
        self.assertEqual(self.lead.post("/api/team/participant-email", json={"participant_code": "EMPA22", "email": ""}).json()["result"], "removed")
        self.assertIsNone(main.email_store.get("EMPA22"))
        self.assertNotIn("example.org", main.email_store.removals_log.read_text(encoding="utf-8"))

    def test_deleted_when_no_longer_needed(self) -> None:
        _row("EMPB22", "P098")
        _row("EMPC22", "P099")
        main.email_store.set("EMPB22", ADDRESS, "test")
        main.email_store.set("EMPC22", ADDRESS, "test")
        for session in (1, 2, 3):  # all sessions done
            main.progress.session_started("EMPB22", session)
            main.progress.session_ended("EMPB22", session, "done")
        main.progress.session_started("EMPC22", 1)
        main.progress.session_ended("EMPC22", 1, "done")
        main._emails_tick()
        self.assertIsNone(main.email_store.get("EMPB22"))
        self.assertEqual(main.email_store.get("EMPC22"), ADDRESS)  # two sessions to go
        self.assertEqual(self.lead.post("/api/team/participant-email", json={"participant_code": "EMPB22", "email": ADDRESS}).json()["result"], "not_needed")
        self.assertEqual(self.lead.post("/api/team/withdraw", json={"participant_code": "EMPC22"}).json()["result"], "withdrawn")
        self.assertIsNone(main.email_store.get("EMPC22"))
        log = main.email_store.removals_log.read_text(encoding="utf-8")
        self.assertIn("last session done", log)
        self.assertIn("withdrawn", log)

    def test_with_a_new_invitation(self) -> None:
        made = self.lead.post("/api/team/plan/invitations", json={"language": "EN", "mode": "text", "email": ADDRESS}).json()
        self.assertEqual(made["result"], "made")
        self.assertEqual(main.email_store.get(made["code"]), ADDRESS)
        item = next(i for i in self.lead.get("/api/team/plan").json()["invitations"] if i["code"] == made["code"])
        self.assertTrue(item["email_on_file"])
        main._emails_tick()  # an invitation not used yet still needs its letters
        self.assertEqual(main.email_store.get(made["code"]), ADDRESS)
        bad = self.lead.post("/api/team/plan/invitations", json={"language": "EN", "mode": "text", "email": "not an address"})
        self.assertEqual(bad.json()["result"], "bad_address")


if __name__ == "__main__":
    unittest.main()
