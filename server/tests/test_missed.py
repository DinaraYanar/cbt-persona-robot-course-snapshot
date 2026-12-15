"""A booking nobody came to frees itself (Dinara, 12 Dec 2026: İsmail missed session 1 and could neither move
it, as it was in the past, nor book a new time). The participant then books on «My sessions»; the morning
letter names who did not come. A started session keeps its booking."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

GONE, CAME = "MSGN22", "MSCM22"


def _rows(code: str, number: str) -> None:
    new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
    with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("participant_code,session,internal_id\n" if new else "") + "".join(
            f"{code},{n},{number}-S{n}-B-TR-{c}-F-CL-T\n" for n, c in ((1, "SUP"), (2, "GUI"), (3, "EXP"))))


class MissedTests(unittest.TestCase):
    def test_a_missed_booking_frees_itself(self) -> None:
        _rows(GONE, "P073")
        _rows(CAME, "P074")
        long_ago = schedule.now() - timedelta(hours=2)  # the window closed 30 minutes after the start
        main.schedule_store.book(GONE, 1, long_ago, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Sudenaz Test")
        main.schedule_store.book(GONE, 2, schedule.now() + timedelta(days=1), "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Sudenaz Test")
        main.schedule_store.book(CAME, 1, long_ago, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Sudenaz Test")
        main.progress.session_started(CAME, 1)
        self.assertFalse(main._plan_of(GONE)["sessions"][0].get("may_move"))  # stuck before: in the past, not movable

        main._missed_tick()
        left = {(s["participant_code"], s["session"]) for s in main.schedule_store.slots()}
        self.assertNotIn((GONE, 1), left)
        self.assertIn((GONE, 2), left)  # a later booking stays
        self.assertIn((CAME, 1), left)  # a started session keeps its booking
        self.assertEqual(main._plan_of(GONE)["sessions"][0]["status"], "open")  # they book a new time themselves
        events = [json.loads(line) for line in main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()]
        missed = [e for e in events if e["event"] == "missed_session" and e["participant_code"] == GONE]
        self.assertEqual([(e["session"], e["internal_id"], e["supervisor"]) for e in missed],
                         [(1, "P073-S1-B-TR-SUP-F-CL-T", "Sudenaz Test")])
        main._missed_tick()  # again: nothing more
        events = [json.loads(line) for line in main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len([e for e in events if e["event"] == "missed_session" and e["participant_code"] == GONE]), 1)

        # the next morning's letter names them
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "MSAD22", "ADMIN", display_name="Ms Admin")
        lead = main.TeamLogin(personal_code="MSAD22", role="ADMIN", display_name="Ms Admin")
        tomorrow = schedule.now() + timedelta(days=1)
        sections = dict(main._digest_sections(lead, tomorrow))
        line = next(l for l in sections["Yesterday"] if l.startswith("did not come"))
        if schedule.now().date() == (tomorrow - timedelta(days=1)).date() and missed[0]["time"][:10] == schedule.now().date().isoformat():
            self.assertIn(f"{GONE} session 1", line)


if __name__ == "__main__":
    unittest.main()
