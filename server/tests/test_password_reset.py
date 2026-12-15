"""«Forgot your password?» (Dinara, 13 Dec 2026): an address of one's own, a one-time link by e-mail, 30 minutes."""
from __future__ import annotations

import os
import re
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


class PasswordResetTests(unittest.TestCase):
    def test_the_whole_way(self) -> None:
        rae = _member("TPR122", "RATER", "Rae Rater")
        tom = _member("TPT122", "TEAM", "Tom Team")
        lead = _member("TPL122", "ADMIN", "Lin Lead")
        self.assertEqual(rae.post("/api/team/my-email", json={"email": "rae@example.com"}).json()["result"], "saved")
        self.assertEqual(rae.get("/api/team/my-email").json()["email"], "rae@example.com")
        self.assertEqual(tom.post("/api/team/my-email", json={"email": "RAE@example.com"}).status_code, 409)  # taken
        # the lead sees everyone's; the others may not
        self.assertEqual(tom.get("/api/team/member-emails").status_code, 403)
        seen = {p["name"]: p["email"] for p in lead.get("/api/team/member-emails").json()["people"]}
        self.assertEqual((seen["Rae Rater"], seen["Tom Team"]), ("rae@example.com", ""))

        letters = []
        with mock.patch.object(main.mailer, "send", lambda to, subject, body: letters.append((to, body))):
            anyone = TestClient(main.app)
            # an unknown address: the same answer, no letter
            self.assertEqual(anyone.post("/api/team/password/forgot", json={"email": "nobody@example.com"}).json()["result"], "sent")
            self.assertEqual(letters, [])
            self.assertEqual(anyone.post("/api/team/password/forgot", json={"email": "Rae@Example.com"}).json()["result"], "sent")
        self.assertEqual(len(letters), 1)
        self.assertNotIn("TPR122", letters[0][1])  # never the personal code
        token = re.search(r"reset\.html\?token=(\S+)", letters[0][1]).group(1)
        self.assertEqual(anyone.get(f"/api/team/password/reset?token={token}").json()["result"], "ok")
        self.assertEqual(anyone.post("/api/team/password/reset", json={"token": token, "password": "short", "confirm": "short"}).status_code, 400)
        self.assertEqual(anyone.post("/api/team/password/reset", json={"token": token, "password": "new-horse-22",
                                                                        "confirm": "new-horse-22"}).json()["result"], "changed")
        # the link works once; the new password works, the old one not
        self.assertEqual(anyone.post("/api/team/password/reset", json={"token": token, "password": "new-horse-33",
                                                                        "confirm": "new-horse-33"}).status_code, 410)
        fresh = TestClient(main.app)
        self.assertEqual(fresh.post("/api/team/login", json={"code": "TPR122", "password": "new-horse-22"}).json()["result"], "ok")
        self.assertEqual(TestClient(main.app).post("/api/team/login", json={"code": "TPR122", "password": "correct-horse-1"}).status_code, 401)

    def test_at_most_three_letters_an_hour(self) -> None:
        tia = _member("TPX122", "TEAM", "Tia Team")
        tia.post("/api/team/my-email", json={"email": "tia@example.com"})
        letters = []
        with mock.patch.object(main.mailer, "send", lambda to, subject, body: letters.append(to)):
            for _ in range(5):
                TestClient(main.app).post("/api/team/password/forgot", json={"email": "tia@example.com"})
        self.assertEqual(len(letters), 3)


if __name__ == "__main__":
    unittest.main()
