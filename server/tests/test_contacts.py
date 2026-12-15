"""Names and addresses for the lead only (Dinara, 13 Dec 2026): «Имена и имейлы будут только у меня, остальным
только будет виден код участника»."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "TCON22"


def _member(code: str, role: str, name: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=name)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class ContactsTests(unittest.TestCase):
    def test_lead_only(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,P097-S1-B-EN-SUP-F-CL-T\n")
        lead = _member("TCLD22", "ADMIN", "Lea Lead")
        team = _member("TCTM22", "TEAM", "Tom Team")
        main.email_store.set(CODE, "someone@example.com", "test")
        self.assertEqual(lead.post("/api/team/participant-name", json={"participant_code": CODE, "name": "  Ayşe   Yılmaz "}).json()["result"], "saved")
        seen = lead.get("/api/team/contacts").json()["contacts"][CODE]
        self.assertEqual(seen, {"name": "Ayşe Yılmaz", "email": "someone@example.com"})
        # everyone else: refused, and never the name or the address
        self.assertEqual(team.get("/api/team/contacts").status_code, 403)
        self.assertEqual(team.post("/api/team/participant-name", json={"participant_code": CODE, "name": "X"}).status_code, 403)
        self.assertNotIn("Ayşe", team.get(f"/api/team/participant-sessions?code={CODE}").text)
        self.assertNotIn("someone@example.com", team.get(f"/api/team/participant-sessions?code={CODE}").text)
        # removed with an empty name; then the name of the site's sign-up form, by the same address
        self.assertEqual(lead.post("/api/team/participant-name", json={"participant_code": CODE, "name": ""}).json()["result"], "removed")
        self.assertEqual(main.name_store.get(CODE), "")
        from types import SimpleNamespace
        from unittest import mock
        form = SimpleNamespace(all=lambda: [{"email": "Someone@Example.com", "name": "Form Name"}])
        with mock.patch.object(main, "application_list", form):
            self.assertEqual(lead.get("/api/team/contacts").json()["contacts"][CODE]["name"], "Form Name")
        self.assertEqual(lead.post("/api/team/participant-name", json={"participant_code": "NOPE99", "name": "x"}).status_code, 404)
        main.email_store.remove(CODE, "test")

    def test_the_name_goes_after_the_last_session(self) -> None:
        """14 Dec 2026: with the address, after the last session, nothing on the site says who is behind a code."""
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + "TCNE22,1,P096-S1-B-EN-SUP-F-CL-T\n")
        main.name_store.set("TCNE22", "Ali Veli", "test")
        main.email_store.set("TCNE22", "ali@example.com", "test")
        main._emails_tick()
        self.assertEqual((main.name_store.get("TCNE22"), main.email_store.get("TCNE22")), ("Ali Veli", "ali@example.com"))
        main.progress.session_started("TCNE22", 1)
        main.progress.session_ended("TCNE22", 1, "done")
        from unittest import mock
        with mock.patch.object(main.progress, "is_complete", lambda code, session, today: True):
            main._emails_tick()
        self.assertEqual((main.name_store.get("TCNE22"), main.email_store.get("TCNE22")), ("", None))


if __name__ == "__main__":
    unittest.main()
