"""Tests: a user changes their own password. No network, no keys."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cbt_chat.auth import AuthenticationError, AuthError, User, UserStore

ADMIN = User(personal_code="OPERATOR", role="ADMIN", display_name="test")


def _store_with_one_user(folder: Path) -> UserStore:
    store = UserStore(folder / "users.json")
    store.upsert_user(ADMIN, "ABCDEF", "TEAM", display_name="Test Person")
    store.set_initial_password("ABCDEF", "first-password", "first-password")
    return store


class ChangePasswordTests(unittest.TestCase):
    def test_the_new_password_works_and_the_old_one_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store_with_one_user(Path(tmp))
            store.change_password("ABCDEF", "first-password", "second-password", "second-password")
            self.assertEqual(store.login("ABCDEF", "second-password").personal_code, "ABCDEF")
            with self.assertRaises(AuthenticationError):
                store.login("ABCDEF", "first-password")

    def test_a_wrong_current_password_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store_with_one_user(Path(tmp))
            with self.assertRaises(AuthenticationError):
                store.change_password("ABCDEF", "not-the-password", "second-password", "second-password")
            store.login("ABCDEF", "first-password")  # still works

    def test_two_different_new_passwords_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store_with_one_user(Path(tmp))
            with self.assertRaises(AuthError):
                store.change_password("ABCDEF", "first-password", "second-password", "third-password")


if __name__ == "__main__":
    unittest.main()
