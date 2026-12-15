"""Tests: the notification list is off by default and saves nothing; on, it keeps only what it says.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import csv
import os
import tempfile
import unittest
from unittest import mock

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402


class SignupTests(unittest.TestCase):
    def setUp(self) -> None:
        main.signup_tries.clear()
        if main.signup_list.path.exists():
            main.signup_list.path.unlink()
        self.client = TestClient(main.app)

    def _send(self, email="Someone@Example.org", agree=True, language="tr"):
        return self.client.post("/api/signup", json={"email": email, "language": language, "agree": agree})

    def test_off_by_default_and_saves_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_SIGNUP_OPEN": "0"}):
            self.assertEqual(self.client.get("/api/signup/status").json(), {"open": False, "apply": False})
            answer = self._send()
            self.assertEqual((answer.status_code, answer.json()["result"]), (403, "closed"))
        self.assertFalse(main.signup_list.path.exists())

    def test_on_keeps_only_email_language_time_and_text_version(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_SIGNUP_OPEN": "1"}):
            self.assertEqual(self._send(agree=False).json()["result"], "need_agree")
            self.assertEqual(self._send(email="not an email").json()["result"], "bad_email")
            self.assertEqual(self._send().json()["result"], "ok")
            # the same email again: the same answer (the page never says who is on the list)
            self.assertEqual(self._send(email="someone@example.org").json()["result"], "ok")
        with main.signup_list.path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"time", "email", "language", "information_text"})
        self.assertEqual((rows[0]["email"], rows[0]["language"]), ("someone@example.org", "tr"))
        self.assertTrue(main.signup_list.delete("SOMEONE@example.org"))
        self.assertEqual(main.signup_list.count(), 0)

    def test_too_many_tries_from_one_address(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_SIGNUP_OPEN": "1"}):
            answers = [self._send(email=f"p{n}@example.org").status_code for n in range(main.SIGNUP_TRIES + 1)]
        self.assertEqual(answers[-1], 429)


if __name__ == "__main__":
    unittest.main()
