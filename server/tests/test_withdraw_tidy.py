"""Withdraw does all of it (Dinara, 12 Dec 2026: İsmail was withdrawn, but his sessions stayed booked and his
row of the study plan stayed his, so the next participant could not take it): the bookings of the sessions not done are
cancelled and their supervisors told, the waiting requests close, and the row is free again if no session
was started (else it stays, incomplete). The code then opens nothing; a new code of that language and mode
takes the row at its first booking. The same is done at start for those withdrawn before."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

GONE, STARTED, NEWCOMER = "WDGN22", "WDST22", "WDNW22"


def _held(code: str, number: str) -> None:
    """A participant who took a row (RU, voice) with an invitation, as after a first booking."""
    new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
    with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("participant_code,session,internal_id\n" if new else "") + "".join(
            f"{code},{n},{number}-S{n}-B-RU-{c}-F-CL-V\n" for n, c in ((1, "SUP"), (2, "GUI"), (3, "EXP"))))
    main.invitation_store.add(code, "RU", "voice", "test")
    data = json.loads(main.invitation_store.path.read_text(encoding="utf-8"))
    data[code].update(number=number, claimed_at="2026-12-11T10:00:00+03:00")
    main.invitation_store.path.write_text(json.dumps(data), encoding="utf-8")


class WithdrawTidyTests(unittest.TestCase):
    def test_withdraw_frees_the_row(self) -> None:
        _held(GONE, "P095")
        _held(STARTED, "P096")
        later = schedule.now() + timedelta(days=1)
        main.schedule_store.book(GONE, 1, later, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Sudenaz Test")
        main.schedule_store.book(GONE, 2, later + timedelta(days=1), "OPERATOR", "Op", "", supervisor="SUP2", supervisor_name="Mert Test")
        main.time_request_store.add(GONE, 3, (later + timedelta(days=2)).isoformat(), "RU", "")
        main.progress.session_started(STARTED, 1)
        main.progress.session_ended(STARTED, 1, "done")
        main.schedule_store.book(STARTED, 2, later, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Sudenaz Test")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "WDAD22", "ADMIN", display_name="Wd Admin")
        main.user_store.set_initial_password("WDAD22", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "WDAD22", "password": "correct-horse-1"})

        preview = lead.get(f"/api/team/withdraw/preview?code={GONE}").json()
        self.assertEqual((preview["bookings"], preview["supervisors"], preview["requests"], preview["frees_row"], preview["number"]),
                         (2, ["Mert Test", "Sudenaz Test"], 1, True, "P095"))
        letters = []
        with mock.patch.object(main, "_send_schedule_letter", lambda member, kind, **words: letters.append((member, kind))):
            answer = lead.post("/api/team/withdraw", json={"participant_code": GONE}).json()
            kept = lead.post("/api/team/withdraw", json={"participant_code": STARTED}).json()
        self.assertEqual((answer["result"], answer["cancelled"], answer["requests"], answer["released"]), ("withdrawn", 2, 1, "P095"))
        self.assertEqual(sorted(letters), [("SUP1", "withdrawn"), ("SUP1", "withdrawn"), ("SUP2", "withdrawn")])
        self.assertFalse([s for s in main.schedule_store.slots() if s["participant_code"] in (GONE, STARTED)])
        self.assertFalse(main.time_request_store.waiting().get(GONE))
        self.assertTrue(all(item["code"] != GONE for item in main.time_request_store.waiting().values()))

        # the row is free again; the one who started keeps theirs (the plan says it is incomplete)
        self.assertIn("P095-S1-B-RU-SUP-F-CL-V", main.invitation_store.open_rows())
        self.assertEqual(kept["released"], "")
        self.assertFalse(main.rows_of(main._assignments(), GONE))
        self.assertTrue(main.rows_of(main._assignments(), STARTED))
        plan_row = next(r for r in lead.get("/api/team/plan").json()["rows"] if r["number"] == "P096")
        self.assertTrue(plan_row["withdrawn"])

        # the withdrawn code opens nothing and never takes a row again
        self.assertEqual(TestClient(main.app).post("/api/login", json={"code": GONE}).json()["result"], "on_hold")
        self.assertFalse(main.invitation_store.has_place(GONE))
        self.assertIsNone(main.invitation_store.claim(GONE))

        # a newcomer of that language and mode takes the freed row at the first booking
        main.invitation_store.add(NEWCOMER, "RU", "voice", "test")
        self.assertTrue(main.invitation_store.has_place(NEWCOMER))
        self.assertFalse(main._invitation_plan(NEWCOMER)["full"])
        number = main.invitation_store.claim(NEWCOMER)
        self.assertTrue(number)
        self.assertTrue(all("-RU-" in row.internal_id and row.internal_id.endswith("-V")
                            for row in main.rows_of(main._assignments(), NEWCOMER)))

        # at start, again: nothing more happens
        with mock.patch.object(main, "_send_schedule_letter", lambda *a, **k: letters.append(a)):
            main._tidy_withdrawn_at_start()
        self.assertEqual(len(letters), 3)


if __name__ == "__main__":
    unittest.main()
