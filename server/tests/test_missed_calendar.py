"""The calendar shows the sessions nobody came to (Dinara, 14 Dec 2026: «нам нужно отслеживать кто пропустил»)."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402


class MissedInTheCalendar(unittest.TestCase):
    def test_a_missed_session_stays_in_the_calendar(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + "TMSC22,1,P071-S1-B-EN-SUP-F-CL-T\n")
        start = schedule.now() - timedelta(hours=2)
        main.schedule_store.book("TMSC22", 1, start, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Mert Test")
        main._missed_tick()  # the window closed and nobody came: the booking is freed
        self.assertIsNone(main.schedule_store.slot_for("TMSC22", 1))
        main.user_store.upsert_user(User(personal_code="OPERATOR", role="ADMIN", display_name="test"), "TMSL22", "ADMIN",
                                    display_name="Mert Test")
        main.user_store.set_initial_password("TMSL22", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "TMSL22", "password": "correct-horse-1"})
        missed = [m for m in lead.get("/api/team/schedule").json()["missed"] if m["participant_code"] == "TMSC22"]
        self.assertEqual(len(missed), 1)
        self.assertEqual((missed[0]["session"], missed[0]["missed"], missed[0]["past"], missed[0]["supervisor_name"],
                          missed[0]["mine"]), (1, True, True, "Mert Test", True))
        self.assertNotIn("SUP", missed[0]["internal_id"] if "internal_id" in missed[0] else "")  # never the condition


if __name__ == "__main__":
    unittest.main()
