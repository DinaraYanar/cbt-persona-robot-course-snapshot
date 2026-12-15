"""My page's cards count participants only (13 Dec 2026: «5 in a session? Сейчас только один»; three old holds of
calibration tasks were counted as participants waiting for a team decision)."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402


class HomeSummaryTests(unittest.TestCase):
    def test_team_runs_are_not_counted(self) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "THS122", "ADMIN", display_name="Hal Lead")
        main.user_store.set_initial_password("THS122", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "THS122", "password": "correct-horse-1"})
        before = lead.get("/api/team/home").json()
        main.progress.hold("ABCD1234", 1, "persona_safety_flag")  # a calibration task's run (5 Dec)
        real_get = main.sandbox_store.get
        with mock.patch.object(main.sandbox_store, "get", lambda code: {"task": True} if code == "ABCD1234" else real_get(code)):
            after = lead.get("/api/team/home").json()
        self.assertEqual(after["summary"]["on_hold"], before["summary"]["on_hold"])
        self.assertEqual(after["sessions"], before["sessions"])
        main.progress.release("ABCD1234", "test")


if __name__ == "__main__":
    unittest.main()
