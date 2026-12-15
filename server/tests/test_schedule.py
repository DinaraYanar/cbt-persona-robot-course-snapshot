"""Tests: the schedule and its lock (decisions of 3 Dec 2026). No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import timedelta

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from server.deletion import delete_participant_data  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

FIRST, SECOND = "SCHA22", "SCHB22"


def _move(slot_id: str, minutes: int) -> None:
    """A new time for a slot, as the participant's own «Move» does (the team has no «Move» since 12 Dec 2026)."""
    main.schedule_store.move(slot_id, schedule.now() + timedelta(minutes=minutes), "TEST", "Test")


def _at(minutes: int) -> dict:
    """{"day", "time"} for now + minutes, in Istanbul time."""
    when = schedule.now() + timedelta(minutes=minutes)
    return {"day": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M")}


class ScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lock_before = schedule.LOCK_ON
        schedule.LOCK_ON = True
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{FIRST},1,P010-S1-A-TR-EXP-F-CL-T\n{FIRST},2,P010-S2-A-TR-SUP-M-CL-T\n")
            handle.write(f"{SECOND},1,P011-S1-A-EN-GUI-X-CL-T\n")
        for code in (FIRST, SECOND):
            main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "SCTM22", "TEAM", display_name="Aigerim")
        main.user_store.set_initial_password("SCTM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "SCTM22", "password": "correct-horse-1"})
        # She supervises a Turkish participant: she must speak Turkish (the team's languages, 11 Dec 2026)
        cls.languages = mock.patch.object(main, "_team_languages", lambda: {"SCTM22": {"EN", "TR"}})
        cls.languages.start()

    @classmethod
    def tearDownClass(cls) -> None:
        schedule.LOCK_ON = cls.lock_before
        cls.languages.stop()

    def _door(self, code):
        return TestClient(main.app).post("/api/login", json={"code": code}).json()

    def _slot_of(self, code):
        return next(s for s in self.team.get("/api/team/schedule").json()["slots"] if s["participant_code"] == code)

    def test_1_no_slot_no_session(self) -> None:
        self.assertEqual(self._door(FIRST)["result"], "not_scheduled")
        row = next(p for p in self.team.get("/api/team/schedule").json()["participants"] if p["participant_code"] == FIRST)
        self.assertEqual((row["next_session"], row["state"], row["booked"]), (1, "open", False))

    def test_2_booked_later_the_door_says_when(self) -> None:
        answer = self.team.post("/api/team/schedule/book", json={"participant_code": FIRST, **_at(180), "note": "pilot"})
        self.assertEqual(answer.json()["result"], "booked")
        slot = answer.json()["slot"]
        self.assertEqual((slot["session"], slot["booked_by_name"], slot["mine"]), (1, "Aigerim", True))
        # the code, not the number of the plan's row (11 Dec 2026: only those who see conditions see it)
        self.assertEqual((slot["code"], slot["number"], slot["language"], slot["mode"]), (FIRST, "P010", "TR", "text"))  # the core team sees the number (12 Dec 2026)
        person = next(p for p in self.team.get("/api/team/schedule").json()["participants"] if p["participant_code"] == FIRST)
        self.assertEqual(person["slot"], {"kind": slot["kind"], "start": slot["start"]})
        door = self._door(FIRST)
        self.assertEqual(door["result"], "not_yet")
        self.assertEqual(door["start"], slot["start"])
        # the same session cannot be booked twice
        again = self.team.post("/api/team/schedule/book", json={"participant_code": FIRST, **_at(240)})
        self.assertEqual(again.json()["result"], "already_booked")

    def test_3_inside_the_window_the_participant_waits_to_be_let_in(self) -> None:
        slot = self._slot_of(FIRST)
        _move(slot["id"], 5)  # opens 10 min before
        self.assertEqual(self._door(FIRST)["result"], "waiting")
        # the visit has begun: moving the slot away does not lock the participant out
        _move(slot["id"], 600)
        self.assertEqual(self._door(FIRST)["result"], "waiting")

    def test_4_two_slots_of_one_person_close_together_are_a_warning(self) -> None:
        slot = self._slot_of(FIRST)
        _move(slot["id"], 300)
        self.team.post("/api/team/schedule/book", json={"participant_code": SECOND, **_at(320)})
        view = self.team.get("/api/team/schedule").json()["slots"]
        self.assertTrue(all(s["clash"] for s in view if s["participant_code"] in (FIRST, SECOND)))

    def test_5_wrong_times_and_codes_are_refused(self) -> None:
        self.assertEqual(self.team.post("/api/team/schedule/book", json={
            "participant_code": "NOBODY", **_at(60)}).json()["result"], "unknown_code")
        late = {"participant_code": SECOND, **_at(-120)}
        self.assertIn(self.team.post("/api/team/schedule/book", json=late).json()["result"], ("past", "already_booked"))
        self.assertEqual(self.team.post("/api/team/schedule/book", json={
            "participant_code": SECOND, "day": "7 Dec", "time": "14:00"}).json()["result"], "bad_time")
        # the team has no «Move» or «Cancel» (12 Dec 2026)
        self.assertNotEqual(self.team.post("/api/team/schedule/move", json={"id": "x"}).status_code, 200)
        self.assertNotEqual(self.team.post("/api/team/schedule/cancel", json={"id": "x"}).status_code, 200)
        stranger = TestClient(main.app)
        self.assertEqual(stranger.get("/api/team/schedule").status_code, 401)

    def test_6_cancel_and_history(self) -> None:
        slot = self._slot_of(SECOND)
        main.schedule_store.cancel(slot["id"], "Aigerim")
        history = self.team.get("/api/team/schedule").json()["history"]
        mine = [(h["what"], h["by"]) for h in history if h["participant_code"] == SECOND]
        self.assertEqual(mine[0], ("cancelled", "Aigerim"))  # newest first
        self.assertIn(("booked", "Aigerim"), mine)
        page = json.dumps(self.team.get("/api/team/schedule").json())
        self.assertNotIn("P011-S1", page)  # no internal ID on the tab
        self.assertNotIn("GUI", page)      # no condition (the persona, its gender)
        # the number, the language and text or voice are shown (decision of 3 Dec 2026)
        person = next(p for p in json.loads(page)["participants"] if p["participant_code"] == SECOND)
        self.assertEqual((person["code"], person["number"], person["language"], person["mode"]), (SECOND, "P011", "EN", "text"))

    def test_6b_a_day_slot_and_an_open_slot(self) -> None:
        tomorrow = (schedule.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        booked = self.team.post("/api/team/schedule/book", json={"participant_code": SECOND, "kind": "day", "day": tomorrow})
        self.assertEqual(booked.json()["slot"]["kind"], "day")
        door = self._door(SECOND)
        self.assertEqual((door["result"], door["date"]), ("not_today", tomorrow))  # «your next session is on <day>»
        # today, any time: the door opens
        slot = self._slot_of(SECOND)
        today = schedule.now().strftime("%Y-%m-%d")
        main.schedule_store.move(slot["id"], schedule.start_for("day", today, ""), "TEST", "Test", "day")
        self.assertEqual(self._door(SECOND)["result"], "waiting")
        # any time, until cancelled (the test participant): no date at all
        main.schedule_store.move(slot["id"], schedule.start_for("open", "", ""), "TEST", "Test", "open")
        moved = self._slot_of(SECOND)
        self.assertEqual((moved["kind"], moved["opens"]), ("open", None))
        self.assertFalse(moved["clash"])  # only exact times can clash
        main.schedule_store.cancel(slot["id"], "Test")

    def test_7_deleting_a_participants_data_deletes_their_slots_and_history(self) -> None:
        delete_participant_data(main.DATA_DIR, FIRST, {"P010-S1-A-TR-EXP-F-CL-T"}, by="test")
        data = json.loads((main.DATA_DIR / "data" / "schedule.json").read_text(encoding="utf-8"))
        self.assertFalse([s for s in data["slots"].values() if s["participant_code"] == FIRST])
        self.assertFalse([h for h in data["history"] if h["participant_code"] == FIRST])


if __name__ == "__main__":
    unittest.main()
