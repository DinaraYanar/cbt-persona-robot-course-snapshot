"""«My sessions» and the team's availability (Dinara's decisions of 11 Dec 2026).

The team marks free windows (a day, a stretch of time); a participant books their three sessions from
them, one a day and in order, and moves a booking until 2 hours before it; the owner of the window
supervises and gets a letter. No real mail: mailer.send is a stand-in.
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import availability, main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

ANN, BEN = "MSAN22", "MSBE22"
ME, OTHER, SOON = "MSPA22", "MSPB22", "MSPC22"  # participants (Turkish)
RUSSIAN = "MSPR22"  # a Russian participant: only Ann speaks Russian


def _day(days: int) -> str:
    return (schedule.now() + timedelta(days=days)).strftime("%Y-%m-%d")


def _at(days: int, hour: str) -> str:
    return f"{_day(days)}T{hour}+03:00"


class MySessionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.saved = (schedule.LOCK_ON, main.PARTICIPANT_PAGE)
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = True, True
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            for code, number in ((ME, "P050"), (OTHER, "P051"), (SOON, "P052")):
                for session, char in ((1, "EXP"), (2, "GUI"), (3, "SUP")):
                    handle.write(f"{code},{session},{number}-S{session}-B-TR-{char}-F-CL-T\n")
            for session, char in ((1, "EXP"), (2, "GUI"), (3, "SUP")):
                handle.write(f"{RUSSIAN},{session},P053-S{session}-B-RU-{char}-F-CL-T\n")
        for code in (ME, OTHER, SOON, RUSSIAN):
            main.progress.set_consent(code, True)
        # The team's languages (11 Dec 2026): both speak Turkish, only Ann Russian
        cls.languages_before = (main.TEAM_LANGUAGES_FILE.read_text(encoding="utf-8")
                                if main.TEAM_LANGUAGES_FILE.exists() else None)
        main.TEAM_LANGUAGES_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TEAM_LANGUAGES_FILE.write_text("display_name,languages\nAnn Ms,EN TR RU\nBen Ms,en tr\n", encoding="utf-8")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        cls.team = {}
        for code, name in ((ANN, "Ann Ms"), (BEN, "Ben Ms")):
            main.user_store.upsert_user(operator, code, "TEAM", display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            cls.team[code] = client
        cls.me = TestClient(main.app)
        cls.other = TestClient(main.app)

    @classmethod
    def tearDownClass(cls) -> None:
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = cls.saved
        if cls.languages_before is None:
            main.TEAM_LANGUAGES_FILE.unlink(missing_ok=True)
        else:
            main.TEAM_LANGUAGES_FILE.write_text(cls.languages_before, encoding="utf-8")
        # other test files let in «the first one waiting»: leave nobody of ours waiting
        for key in [key for key, visit in main.visits.items() if visit.assignment.participant_code in (ME, OTHER, SOON, RUSSIAN)]:
            del main.visits[key]

    def setUp(self) -> None:
        self.letters = []
        contacts = {ANN: {"name": "Ann Ms", "email": "ann@example.org"}, BEN: {"name": "Ben Ms", "email": "ben@example.org"}}
        self.patches = [
            mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
            mock.patch.object(main.mailer, "is_configured", lambda: True),
            mock.patch.object(main, "_mail_soon", lambda job: job()),
            mock.patch.object(main, "_supervisor_contacts", lambda: dict(contacts)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _add(self, member, days, start, end):
        return self.team[member].post("/api/team/availability/add", json={"day": _day(days), "start": start, "end": end})

    def _book(self, client, session, start):
        return client.post("/api/participant/book", json={"session": session, "start": start})

    def test_1_the_door_sends_a_participant_without_a_booking_to_their_page(self) -> None:
        answer = self.me.post("/api/login", json={"code": ME})
        self.assertEqual(answer.json(), {"result": "sessions"})
        plan = self.me.get("/api/participant/plan").json()
        self.assertEqual([s["status"] for s in plan["sessions"]], ["open", "open", "open"])
        self.assertEqual((plan["language"], plan["start_now"], plan["test"]), ("tr", None, False))
        self.assertNotIn("P050-S1", str(plan))  # never the internal ID or the condition
        self.assertEqual(TestClient(main.app).get("/api/participant/plan").status_code, 401)  # no cookie
        self.other.post("/api/login", json={"code": OTHER})

    def test_2_the_team_marks_windows(self) -> None:
        self.assertEqual(self._add(ANN, 1, "09:00", "12:00").json()["result"], "added")
        self.assertEqual(self._add(BEN, 1, "10:00", "13:00").json()["result"], "added")
        self.assertEqual(self._add(ANN, 2, "09:00", "11:00").json()["result"], "added")
        self.assertEqual(self._add(BEN, 3, "15:00", "17:00").json()["result"], "added")
        self.assertEqual(self._add(ANN, 1, "11:00", "14:00").json()["result"], "overlap")  # her own 09-12
        self.assertEqual(self._add(ANN, 4, "09:00", "09:30").json()["result"], "too_short")
        self.assertEqual(self._add(ANN, -1, "09:00", "12:00").json()["result"], "past")
        self.assertEqual(self._add(ANN, 4, "nine", "12:00").json()["result"], "bad_time")
        free = self.me.get("/api/participant/plan").json()["free"]
        self.assertEqual([f for f in free if f.startswith(_day(1))],
                         [_at(1, h) for h in ("09:00", "10:00", "11:00", "12:00")])  # the last start leaves an hour

    def test_3_book_in_order_one_a_day_the_supervisor_gets_a_letter(self) -> None:
        booked = self._book(self.me, 1, _at(2, "09:00"))
        self.assertEqual(booked.json()["result"], "booked")
        first = booked.json()["plan"]["sessions"][0]
        self.assertEqual((first["status"], first["start"], first["with"], first["may_move"]), ("booked", _at(2, "09:00"), "Ann", True))
        self.assertEqual([(to, subject) for to, subject, _ in self.letters], [("ann@example.org", "CBT site: A participant booked a session with you")])
        self.assertIn("session 1", self.letters[0][2])
        self.assertNotIn(ME, self.letters[0][2])  # no participant code in a letter
        self.assertEqual(self._book(self.me, 2, _at(1, "10:00")).json()["result"], "order")     # 2 before 1
        self.assertEqual(self._book(self.me, 2, _at(2, "10:00")).json()["result"], "same_day")  # one a day
        self.assertEqual(self._book(self.me, 2, _at(2, "09:30")).json()["result"], "taken")     # not a free start
        self.assertEqual(self._book(self.me, 3, _at(3, "15:00")).json()["result"], "booked")
        slot = next(s for s in main.schedule_store.slots() if s["participant_code"] == ME and s["session"] == 1)
        self.assertEqual((slot["booked_by_name"], schedule.supervisor_of(slot), slot["note"]),
                         ("participant", ANN, "booked by the participant"))
        # the team's Schedule shows it, and Ann's window shows the session in it (number, no code)
        windows = self.team[ANN].get("/api/team/availability").json()["windows"]
        mine = next(w for w in windows if w["mine"] and w["day"] == _day(2))
        self.assertEqual(mine["sessions"], [{"start": _at(2, "09:00"), "session": 1, "code": ME, "number": "P050"}])  # the core team sees the number (12 Dec 2026)

    def test_4_one_hour_of_one_team_member_goes_to_one_participant(self) -> None:
        self.assertNotIn(_at(2, "09:00"), self.other.get("/api/participant/plan").json()["free"])
        self.assertEqual(self._book(self.other, 1, _at(2, "09:00")).json()["result"], "taken")
        booked = self._book(self.other, 1, _at(2, "10:00"))  # Ann's next hour is free: one session an hour
        self.assertEqual((booked.json()["result"], booked.json()["plan"]["sessions"][0]["with"]), ("booked", "Ann"))

    def test_5_move_a_booking_the_old_supervisor_hears_of_it(self) -> None:
        moved = self._book(self.me, 2, _at(1, "12:00"))
        self.assertEqual(moved.json()["result"], "order")  # session 2 must come after session 1 (day 2)
        moved = self._book(self.me, 1, _at(1, "12:00"))  # session 1 to day 1, 12:00: only Ben is free then
        self.assertEqual(moved.json()["result"], "booked")
        self.assertEqual(moved.json()["plan"]["sessions"][0]["with"], "Ben")
        self.assertEqual(sorted((to, subject) for to, subject, _ in self.letters),
                         [("ann@example.org", "CBT site: A session moved away from you"),
                          ("ben@example.org", "CBT site: A participant booked a session with you")])
        self.assertIn(_at(2, "09:00"), self.me.get("/api/participant/plan").json()["free"])  # Ann's hour is free again
        # moved within the same person's window (day 5: only Ben): Ben hears «moved», not «booked»
        main.availability_store.add(BEN, "Ben Ms", _day(5), "09:00", "12:00")
        self.assertEqual(self._book(self.me, 3, _at(5, "09:00")).json()["result"], "booked")  # session 3 -> Ben
        self.letters.clear()
        self.assertEqual(self._book(self.me, 3, _at(5, "10:00")).json()["result"], "booked")
        self.assertEqual([(to, subject) for to, subject, _ in self.letters],
                         [("ben@example.org", "CBT site: A participant moved a session with you")])

    def test_6_too_late_to_move_and_start_in_the_window(self) -> None:
        planner = TestClient(main.app)
        self.assertEqual(planner.post("/api/login", json={"code": SOON}).json(), {"result": "sessions"})
        start = schedule.now() + timedelta(minutes=5)
        self.team[ANN].post("/api/team/schedule/book", json={"participant_code": SOON, "day": start.strftime("%Y-%m-%d"),
                                                             "time": start.strftime("%H:%M")})
        soon = TestClient(main.app)
        self.assertEqual(soon.post("/api/login", json={"code": SOON}).json()["result"], "waiting")  # in time: the door opens
        late = planner  # their «My sessions» page, opened before the session
        plan = late.get("/api/participant/plan").json()
        self.assertEqual((plan["sessions"][0]["may_move"], plan["start_now"]), (False, 1))
        self.assertEqual(self._book(late, 1, _at(1, "09:00")).json()["result"], "too_late")
        self.assertEqual(late.post("/api/participant/start").json()["result"], "waiting")

    def test_7_windows_removed_only_by_their_owner(self) -> None:
        windows = self.team[BEN].get("/api/team/availability").json()["windows"]
        anns = next(w for w in windows if w["name"] == "Ann Ms")
        self.assertEqual(self.team[BEN].post("/api/team/availability/remove", json={"id": anns["id"]}).status_code, 403)
        bens = next(w for w in windows if w["mine"] and w["day"] == _day(3))
        self.assertEqual(self.team[BEN].post("/api/team/availability/remove", json={"id": bens["id"]}).json()["result"], "removed")
        # the session booked in it keeps its supervisor
        slot = next(s for s in main.schedule_store.slots() if s["participant_code"] == ME and s["session"] == 3)
        self.assertEqual(schedule.supervisor_of(slot), BEN)
        history = self.team[ANN].get("/api/team/availability").json()["history"]
        self.assertEqual((history[0]["what"], history[0]["by"]), ("removed", "Ben Ms"))

    def test_8_my_page_lists_the_sessions_i_supervise(self) -> None:
        mine = self.team[BEN].get("/api/team/home").json()["my_sessions"]
        expected = sorted(s["start"] for s in main.schedule_store.slots()
                          if schedule.supervisor_of(s) == BEN and not schedule.is_over(s))
        self.assertEqual([s["start"] for s in mine], expected)
        self.assertTrue(mine)
        self.assertTrue(all(s["by_participant"] for s in mine if s["code"] == ME))
        self.assertTrue(all(s["number"] for s in mine))  # the code and the row's number: the core team (12 Dec 2026)


    def test_9_a_russian_participant_gets_a_supervisor_who_speaks_russian(self) -> None:
        russian = TestClient(main.app)
        self.assertEqual(russian.post("/api/login", json={"code": RUSSIAN}).json(), {"result": "sessions"})
        free = russian.get("/api/participant/plan").json()["free"]
        anns = [w for w in main.availability_store.windows() if w["member"] == ANN]
        only_ann = list(availability.free_starts(anns, main.schedule_store.slots(), schedule.now()))
        self.assertTrue(free)
        self.assertEqual(free, only_ann)  # Ben's windows are not offered: he does not speak Russian
        start = free[0]
        self.assertEqual(self._book(russian, 1, start).json()["result"], "booked")
        slot = next(s for s in main.schedule_store.slots() if s["participant_code"] == RUSSIAN)
        self.assertEqual(schedule.supervisor_of(slot), ANN)
        # The team cannot give it to Ben; the Schedule shows each one's languages
        page = self.team[ANN].get("/api/team/schedule").json()
        ben = next(person for person in page["supervisors"] if person["name"] == "Ben Ms")
        self.assertEqual(ben["languages"], ["EN", "TR"])
        answer = self.team[ANN].post("/api/team/schedule/supervisor",
                                     json={"id": slot["id"], "supervisor": ben["id"], "expected": ""})
        self.assertEqual((answer.status_code, answer.json()["result"], answer.json()["language"]), (409, "wrong_language", "RU"))
        # «Supervise anyway?» answered yes (13 Dec 2026): it is set; then back to nobody for the rest of the test
        before = next(s for s in page["slots"] if s["id"] == slot["id"])["supervisor_id"]
        anyway = self.team[ANN].post("/api/team/schedule/supervisor",
                                     json={"id": slot["id"], "supervisor": ben["id"], "expected": before, "anyway": True})
        self.assertEqual(anyway.json()["result"], "set")
        back = next((p["id"] for p in page["supervisors"] if p["id"] == before), "")
        self.team[ANN].post("/api/team/schedule/supervisor",
                            json={"id": slot["id"], "supervisor": back, "expected": ben["id"], "anyway": True})
        page = self.team[ANN].get("/api/team/schedule").json()
        mine = next(s for s in page["slots"] if s["id"] == slot["id"])
        self.assertFalse(mine["wrong_language"])
        # A slot that went to someone without Russian (before 11 Dec) is shown as such
        main.schedule_store.set_supervisor(slot["id"], ANN, BEN, "Ben Ms", "test")
        mine = next(s for s in self.team[ANN].get("/api/team/schedule").json()["slots"] if s["id"] == slot["id"])
        self.assertTrue(mine["wrong_language"])
        # «Volunteer to supervise» on My page: Ben is not offered Russian sessions
        main.schedule_store.set_supervisor(slot["id"], BEN, "", "", "test")
        self.assertNotIn("RU", [s["language"] for s in self.team[BEN].get("/api/team/home").json()["need_supervisor"]])
        self.assertIn("RU", [s["language"] for s in self.team[ANN].get("/api/team/home").json()["need_supervisor"]])


    def test_9b_a_new_supervisor_and_the_one_before_get_a_letter(self) -> None:
        numbers = {ME: "P050", OTHER: "P051", SOON: "P052"}  # Turkish: both speak it
        slot = next(s for s in main.schedule_store.slots()
                    if s["participant_code"] in numbers and not schedule.is_over(s))
        if schedule.supervisor_of(slot) != ANN:  # Ann supervises it first (no letter: not through the page)
            slot = main.schedule_store.set_supervisor(slot["id"], schedule.supervisor_of(slot), ANN, "Ann Ms", "test")
        self.letters.clear()
        page = self.team[BEN].get("/api/team/schedule").json()
        label = {person["name"]: person["id"] for person in page["supervisors"]}
        ann_label = next(s["supervisor_id"] for s in page["slots"] if s["id"] == slot["id"])
        # Ben takes it: Ann hears that it went to him; Ben, who did it, gets nothing
        answer = self.team[BEN].post("/api/team/schedule/supervisor",
                                     json={"id": slot["id"], "supervisor": "me", "expected": ann_label})
        self.assertEqual(answer.json()["result"], "set")
        self.assertEqual([(to, subject) for to, subject, _ in self.letters],
                         [("ann@example.org", "CBT site: A session went to someone else")])
        body = self.letters[0][2]
        self.assertIn("Ben Ms gave session", body)
        self.assertIn(slot["participant_code"] + ", TR", body)  # the code: how the team knows the person
        self.assertIn("to Ben Ms", body)
        self.assertNotIn(numbers[slot["participant_code"]], body)  # never the number of the plan's row
        # Ben gives it back to Ann: she hears that she supervises it
        self.letters.clear()
        ben_label = self.team[BEN].get("/api/team/schedule").json()
        ben_label = next(s["supervisor_id"] for s in ben_label["slots"] if s["id"] == slot["id"])
        answer = self.team[BEN].post("/api/team/schedule/supervisor",
                                     json={"id": slot["id"], "supervisor": label["Ann Ms"], "expected": ben_label})
        self.assertEqual(answer.json()["result"], "set")
        self.assertEqual([(to, subject) for to, subject, _ in self.letters],
                         [("ann@example.org", "CBT site: You supervise a session now")])
        self.assertIn("Ben Ms made you the supervisor of session", self.letters[0][2])


class FreeStartsTests(unittest.TestCase):
    def test_full_hours_inside_the_window_and_not_too_soon(self) -> None:
        now = schedule.parse_local("2026-12-20", "08:00")
        windows = [{"member": "A", "day": "2026-12-20", "from": "09:30", "to": "13:00"}]
        self.assertEqual(list(availability.free_starts(windows, [], now)), ["2026-12-20T10:00+03:00", "2026-12-20T11:00+03:00",
                                                                           "2026-12-20T12:00+03:00"])
        later = schedule.parse_local("2026-12-20", "09:30")  # 2 hours ahead: 11:30 is the earliest
        self.assertEqual(list(availability.free_starts(windows, [], later)), ["2026-12-20T12:00+03:00"])


if __name__ == "__main__":
    unittest.main()
