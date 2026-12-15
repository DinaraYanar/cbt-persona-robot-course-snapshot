"""«None of these times suits me» (Dinara, 11–12 Dec 2026): a participant asks for a time of their own;
those who speak their language hear of it; the first «I can supervise» books the session; nobody by the
time it comes: the request ends. The participant's e-mail is kept only until the answer. No real mail.
"""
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

ANN, BEN = "RQAN22", "RQBE22"      # Ann speaks Turkish, Ben only English
TURKISH, ENGLISH = "RQTR22", "RQEN22"


def _day(days: int) -> str:
    return (schedule.now() + timedelta(days=days)).strftime("%Y-%m-%d")


class TimeRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.saved = (schedule.LOCK_ON, main.PARTICIPANT_PAGE)
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = True, True
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            for code, number, language in ((TURKISH, "P061", "TR"), (ENGLISH, "P062", "EN")):
                for session, char in ((1, "EXP"), (2, "GUI"), (3, "SUP")):
                    handle.write(f"{code},{session},{number}-S{session}-B-{language}-{char}-F-CL-T\n")
        for code in (TURKISH, ENGLISH):
            main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        cls.team = {}
        for code, name in ((ANN, "Ann Rq"), (BEN, "Ben Rq")):
            main.user_store.upsert_user(operator, code, "TEAM", display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            cls.team[code] = client
        cls.people = {}
        for code in (TURKISH, ENGLISH):
            person = TestClient(main.app)
            assert person.post("/api/login", json={"code": code}).json() == {"result": "sessions"}
            cls.people[code] = person

    @classmethod
    def tearDownClass(cls) -> None:
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = cls.saved

    def setUp(self) -> None:
        self.letters = []
        contacts = {ANN: {"name": "Ann Rq", "email": "ann@example.org"}, BEN: {"name": "Ben Rq", "email": "ben@example.org"}}
        self.patches = [
            mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
            mock.patch.object(main.mailer, "is_configured", lambda: True),
            mock.patch.object(main, "_mail_soon", lambda job: job()),
            mock.patch.object(main, "_supervisor_contacts", lambda: dict(contacts)),
            mock.patch.object(main, "_supervisors", lambda: [main.user_store.get_user(ANN), main.user_store.get_user(BEN)]),
            mock.patch.object(main, "_team_languages", lambda: {ANN: {"EN", "TR"}, BEN: {"EN"}}),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _announce(self):
        """The team's letters go out a minute after the requests (gathered per participant)."""
        main._time_requests_tick((schedule.now() + timedelta(seconds=main.REQUEST_GATHER_SECONDS + 1)).timestamp())

    def _ask(self, code, session=1, day=1, hour="18:00", email=""):
        return self.people[code].post("/api/participant/request",
                                      json={"session": session, "day": _day(day), "time": hour, "email": email})

    def test_1_asked_confirmed_answered(self) -> None:
        self.assertEqual(self._ask(TURKISH, email="not an address").json()["result"], "bad_email")
        answer = self._ask(TURKISH, email="person@example.org").json()
        self.assertEqual(answer["result"], "asked")
        self.assertEqual(answer["plan"]["requests"][0]["status"], "waiting")
        self.assertEqual(self.letters, [])  # the team hears of it a minute later, with any other requests
        self._announce()
        # only those who speak Turkish hear of it
        self.assertEqual([to for to, _, _ in self.letters], ["ann@example.org"])
        self.assertIn("I can supervise", self.letters[0][2])
        self.assertEqual(self._ask(TURKISH, day=2).json()["result"], "already")  # one request per session
        # My page: Ann sees it, Ben does not; Ben cannot take it
        requests = self.team[ANN].get("/api/team/home").json()["time_requests"]
        self.assertEqual([(r["code"], r["session"]) for r in requests], [(TURKISH, 1)])
        self.assertEqual(self.team[BEN].get("/api/team/home").json()["time_requests"], [])
        self.assertEqual(self.team[BEN].post("/api/team/request/confirm", json={"id": requests[0]["id"]}).json()["result"],
                         "wrong_language")
        self.letters.clear()
        self.assertEqual(self.team[ANN].post("/api/team/request/confirm", json={"id": requests[0]["id"]}).json()["result"],
                         "confirmed")
        slot = next(s for s in main.schedule_store.slots() if s["participant_code"] == TURKISH)
        self.assertEqual((slot["session"], schedule.supervisor_of(slot), slot["start"]),
                         (1, ANN, f"{_day(1)}T18:00+03:00"))
        # the participant hears it, in Turkish; the address is gone from the file
        self.assertEqual([to for to, _, _ in self.letters], ["person@example.org"])
        self.assertIn("onaylandı", self.letters[0][2])
        stored = json.loads(main.time_request_store.path.read_text(encoding="utf-8"))
        self.assertNotIn("person@example.org", json.dumps(stored))
        plan = self.people[TURKISH].get("/api/participant/plan").json()
        self.assertEqual((plan["requests"][0]["status"], plan["requests"][0]["with"]), ("confirmed", "Ann"))
        self.assertEqual(plan["sessions"][0]["status"], "booked")
        # a second click: already taken
        self.assertEqual(self.team[ANN].post("/api/team/request/confirm", json={"id": requests[0]["id"]}).json()["result"],
                         "already")

    def test_2_nobody_by_the_time_it_ends(self) -> None:
        answer = self._ask(ENGLISH, day=1, hour="10:00", email="other@example.org").json()
        self.assertEqual(answer["result"], "asked")
        self._announce()
        self.assertEqual(sorted(to for to, _, _ in self.letters), ["ann@example.org", "ben@example.org"])  # both speak English
        self.letters.clear()
        main._time_requests_tick((schedule.now() + timedelta(days=2)).timestamp())  # after its time
        self.assertEqual([to for to, _, _ in self.letters], ["other@example.org"])
        self.assertIn("choose another time", self.letters[0][2])
        plan = self.people[ENGLISH].get("/api/participant/plan").json()
        self.assertEqual(plan["requests"][0]["status"], "expired")
        self.assertEqual(self.team[ANN].get("/api/team/home").json()["time_requests"], [])

    def test_3_withdraw(self) -> None:
        self.assertEqual(self._ask(ENGLISH, day=3, hour="12:00").json()["result"], "asked")
        self.assertEqual(self.people[ENGLISH].post("/api/participant/request/withdraw").json()["result"], "withdrawn")
        self.assertEqual([r for r in self.people[ENGLISH].get("/api/participant/plan").json()["requests"]
                          if r["status"] == "waiting"], [])
        self.assertEqual(self.people[ENGLISH].post("/api/participant/request/withdraw").json()["result"], "nothing")

    def test_3b_the_lead_declines_and_they_ask_again(self) -> None:
        """«Decline» (the lead only, 12 Dec 2026): the participant gets a letter and may ask again at once. Any time
        of day may be asked for (23:15)."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "RQAD22", "ADMIN", display_name="Dina Rq")
        if main.user_store.get_user("RQAD22").needs_password_setup():
            main.user_store.set_initial_password("RQAD22", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "RQAD22", "password": "correct-horse-1"})
        self.assertEqual(self._ask(ENGLISH, day=4, hour="23:15", email="en.person@example.org").json()["result"], "asked")
        home = lead.get("/api/team/home").json()
        item = next(i for i in home["time_requests"] if i["code"] == ENGLISH)
        self.assertTrue(home["may_decline_requests"])
        self.assertEqual(item["start"][11:16], "23:15")
        self.assertEqual(self.team[BEN].post("/api/team/request/decline", json={"id": item["id"]}).status_code, 403)
        self.letters.clear()
        answer = lead.post("/api/team/request/decline", json={"id": item["id"]}).json()
        self.assertEqual((answer["result"], answer["told"]), ("declined", True))
        self.assertEqual([to for to, _, _ in self.letters], ["en.person@example.org"])
        self.assertIn("cannot hold session 1", self.letters[0][2])
        statuses = [r["status"] for r in self.people[ENGLISH].get("/api/participant/plan").json()["requests"]]
        self.assertIn("declined", statuses)
        self.assertEqual(lead.post("/api/team/request/decline", json={"id": item["id"]}).json()["result"], "already")
        self.assertEqual(self._ask(ENGLISH, day=4, hour="17:40").json()["result"], "asked")  # a new one at once
        self.people[ENGLISH].post("/api/participant/request/withdraw")

    def test_3c_the_requests_tab_and_another_language(self) -> None:
        """The Requests sub-tab (12 Dec 2026): everyone sees every request; Ben (English only) may take a Turkish
        one after the page asked («anyway»)."""
        self.assertEqual(self._ask(TURKISH, session=2, day=5, hour="07:30").json()["result"], "asked")
        listing = self.team[BEN].get("/api/team/requests").json()
        item = next(i for i in listing["waiting"] if i["code"] == TURKISH and i["session"] == 2)
        self.assertEqual((item["language"], item["speaks"], listing["may_decline"]), ("TR", False, False))
        self.assertEqual(self.team[BEN].post("/api/team/request/confirm", json={"id": item["id"]}).json()["result"], "wrong_language")
        taken = self.team[BEN].post("/api/team/request/confirm", json={"id": item["id"], "anyway": True}).json()
        self.assertEqual(taken["result"], "confirmed")
        answered = self.team[ANN].get("/api/team/requests").json()["answered"]
        self.assertTrue(any(a["id"] == item["id"] and a["status"] == "confirmed" and a["by"] == "Ben Rq" for a in answered))
        booked = next(s for s in main.schedule_store.slots() if s["participant_code"] == TURKISH and s["session"] == 2)
        main.schedule_store.cancel(booked["id"], "test")  # the next tests count TURKISH's bookings

    def test_4_a_booked_session_can_be_moved_by_a_request(self) -> None:
        # after test_1, session 1 of TURKISH is booked for tomorrow 18:00 with Ann; they ask for the day after, 19:00
        slot = next(s for s in main.schedule_store.slots() if s["participant_code"] == TURKISH and s["session"] == 1)
        # the same time again (13 Dec 2026): refused, no request, no letter
        self.assertEqual(self._ask(TURKISH, session=1, day=1, hour="18:00").json()["result"], "same_time")
        self.assertEqual(self.people[TURKISH].post("/api/participant/book", json={"session": 1, "start": slot["start"]}).json()["result"],
                         "same_time")
        self.assertEqual(self.team[ANN].get("/api/team/home").json()["time_requests"], [])
        answer = self._ask(TURKISH, session=1, day=2, hour="19:00").json()
        self.assertEqual(answer["result"], "asked")
        self._announce()
        self.assertIn("instead of", self.letters[-1][2])
        requests = self.team[ANN].get("/api/team/home").json()["time_requests"]
        self.assertEqual(requests[0]["instead_of"], slot["start"])
        self.assertEqual(self.team[ANN].post("/api/team/request/confirm", json={"id": requests[0]["id"]}).json()["result"],
                         "confirmed")
        moved = next(s for s in main.schedule_store.slots() if s["participant_code"] == TURKISH and s["session"] == 1)
        self.assertEqual((moved["id"], moved["start"], schedule.supervisor_of(moved)), (slot["id"], f"{_day(2)}T19:00+03:00", ANN))
        self.assertEqual(sum(1 for s in main.schedule_store.slots() if s["participant_code"] == TURKISH), 1)

    def test_5_one_request_per_session_in_order_and_one_letter(self) -> None:
        self.assertEqual(self._ask(ENGLISH, session=1, day=5, hour="10:00").json()["result"], "asked")
        self.assertEqual(self._ask(ENGLISH, session=2, day=4, hour="10:00").json()["result"], "order")  # before session 1's
        self.assertEqual(self._ask(ENGLISH, session=2, day=5, hour="16:00").json()["result"], "same_day")
        answer = self._ask(ENGLISH, session=2, day=6, hour="10:00").json()
        self.assertEqual(answer["result"], "asked")
        self.assertEqual([(r["session"], r["status"]) for r in answer["plan"]["requests"]], [(1, "waiting"), (2, "waiting")])
        self._announce()
        to_ann = [body for to, _, body in self.letters if to == "ann@example.org"]
        self.assertEqual(len(to_ann), 1)  # one letter for both
        self.assertIn("session 1:", to_ann[0])
        self.assertIn("session 2:", to_ann[0])
        # withdraw one of them only
        self.people[ENGLISH].post("/api/participant/request/withdraw", json={"session": 2})
        waiting = [r["session"] for r in self.people[ENGLISH].get("/api/participant/plan").json()["requests"] if r["status"] == "waiting"]
        self.assertEqual(waiting, [1])


class TwoCookiesOneVisitTests(unittest.TestCase):
    """A participant who comes in twice (a second tab) is one row on Supervision, not two (12 Dec 2026)."""

    def test_one_row(self) -> None:
        code = "TWOT22"
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{code},1,P067-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TWTM22", "TEAM", display_name="Tw Team")
        main.user_store.set_initial_password("TWTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "TWTM22", "password": "correct-horse-1"})
        with mock.patch.object(schedule, "LOCK_ON", False):
            for _ in range(2):
                self.assertEqual(TestClient(main.app).post("/api/login", json={"code": code}).json()["result"], "waiting")
        overview = team.get("/api/team/overview").json()
        self.assertEqual(sum(1 for row in overview["waiting"] if row["participant_code"] == code), 1)
        team.post("/api/team/admit", json={"id": next(r["id"] for r in overview["waiting"] if r["participant_code"] == code)})
        overview = team.get("/api/team/overview").json()
        self.assertEqual(sum(1 for row in overview["active"] if row["participant_code"] == code), 1)
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == code]:
            del main.visits[key]


if __name__ == "__main__":
    unittest.main()
