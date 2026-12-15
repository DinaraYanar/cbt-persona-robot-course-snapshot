"""Tests: «I want to take part» (decisions of 3 Dec 2026). No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import applications, main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

GOOD = {
    "study": "main", "email": "Ayse@Example.com", "name": "Ayşe", "language": "tr", "country": "Türkiye",
    "age": "23", "gender": "woman", "gender_text": "", "occupation": "student", "field": "engineering_technology",
    "ai_use": "weekly", "cbt_knowledge": "a_little", "pilot_before": "no",
    "read_information": True, "consent": True,
}


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, role, name in (("APAD22", "ADMIN", "Dinara"), ("APTM22", "TEAM", "Sudenaz")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
        cls.admin = TestClient(main.app)
        cls.admin.post("/api/team/login", json={"code": "APAD22", "password": "correct-horse-1"})
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "APTM22", "password": "correct-horse-1"})

    def setUp(self) -> None:
        main.signup_tries.clear()

    def _apply(self, **changes):
        main.signup_tries.clear()  # the limit per address is tested with the email list (test_signup.py)
        return TestClient(main.app).post("/api/apply", json={**GOOD, **changes})

    def test_1_off_until_the_lead_turns_it_on(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_APPLY_OPEN": "0"}):
            self.assertEqual(TestClient(main.app).get("/api/signup/status").json()["apply"], False)
            self.assertEqual(self._apply().status_code, 403)

    def test_2_an_application_is_kept_and_only_an_admin_sees_it(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_APPLY_OPEN": "1"}):
            self.assertEqual(self._apply().json()["result"], "ok")
            self.assertEqual(self._apply(country="Kazakhstan").json()["result"], "ok")  # the same email: replaced
        seen = self.admin.get("/api/admin/applications").json()["applications"]
        mine = [a for a in seen if a["email"] == "ayse@example.com"]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["country"], mine[0]["field"], mine[0]["consent"], mine[0]["information_text"]),
                         ("Kazakhstan", "engineering_technology", "yes", applications.INFORMATION_TEXT_VERSION))
        self.assertEqual(self.team.get("/api/admin/applications").status_code, 403)
        self.assertEqual(TestClient(main.app).get("/api/admin/applications").status_code, 401)

    def test_3_what_is_refused_and_never_kept(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_APPLY_OPEN": "1"}):
            self.assertEqual(self._apply(email="young@example.com", age="16").json()["result"], "under_18")
            self.assertEqual(self._apply(consent=False).json()["result"], "need_ticks")
            self.assertEqual(self._apply(read_information=False).json()["result"], "need_ticks")
            self.assertEqual(self._apply(email="not-an-email").json()["result"], "bad_email")
            self.assertEqual(self._apply(gender="").json()["result"], "missing:gender")
            self.assertEqual(self._apply(field="").json()["result"], "missing:field")  # a student names a field
            main.signup_tries.clear()
            self.assertEqual(self._apply(email="w@example.com", occupation="employed", field="psychology").json()["result"], "ok")
        emails = [a["email"] for a in self.admin.get("/api/admin/applications").json()["applications"]]
        self.assertNotIn("young@example.com", emails)
        worker = next(a for a in self.admin.get("/api/admin/applications").json()["applications"] if a["email"] == "w@example.com")
        self.assertEqual(worker["field"], "")  # a field only for students

    def test_4_written_to_and_deleted(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_APPLY_OPEN": "1"}):
            self._apply(email="d@example.com")
        app = next(a for a in self.admin.get("/api/admin/applications").json()["applications"] if a["email"] == "d@example.com")
        self.admin.post("/api/admin/applications/contacted", json={"id": app["id"], "done": True})
        app = next(a for a in self.admin.get("/api/admin/applications").json()["applications"] if a["id"] == app["id"])
        self.assertEqual(app["contacted_by"], "Dinara")
        self.assertEqual(self.admin.post("/api/admin/applications/delete", json={"id": app["id"]}).json()["result"], "deleted")
        self.assertNotIn(app["id"], [a["id"] for a in self.admin.get("/api/admin/applications").json()["applications"]])


if __name__ == "__main__":
    unittest.main()
