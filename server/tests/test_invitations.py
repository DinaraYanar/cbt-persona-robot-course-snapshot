"""Invitations (Dinara, 11 Dec 2026): a code first, a row of the study plan at the first booking.

The first one to book gets the first open row of their language, in their mode (text or voice, strictly;
«either» takes either). The others see that the pilot is full. A participant who has not started can be
turned back into an invitation: their code stays, their row is open again. No real mail.
"""
from __future__ import annotations

import csv
import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

ADMIN, TEAM = "IVAD22", "IVTM22"
OPEN = ["P070-S1-B-TR-EXP-F-CL-T", "P070-S2-B-TR-GUI-M-CL-T", "P070-S3-B-TR-SUP-X-CL-T",
        "P071-S1-B-TR-GUI-F-CL-V", "P071-S2-B-TR-SUP-M-CL-V", "P071-S3-B-TR-EXP-X-CL-V"]
LATE = "IVLT22"  # a participant with a row who never started: released back to an invitation
LATE_IDS = ["P072-S1-B-EN-SUP-F-CL-T", "P072-S2-B-EN-EXP-M-CL-T", "P072-S3-B-EN-GUI-X-CL-T"]


def _day(days: int) -> str:
    return (schedule.now() + timedelta(days=days)).strftime("%Y-%m-%d")


class InvitationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.saved = (schedule.LOCK_ON, main.PARTICIPANT_PAGE)
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = True, True
        store = main.invitation_store
        store.open_rows_path.parent.mkdir(parents=True, exist_ok=True)
        with store.open_rows_path.open("w", encoding="utf-8", newline="") as handle:
            handle.write("internal_id\n" + "".join(i + "\n" for i in OPEN))
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            for internal_id in LATE_IDS:
                handle.write(f"{LATE},{internal_id[6]},{internal_id}\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        cls.team = {}
        for code, role, name in ((ADMIN, "ADMIN", "Iva Admin"), (TEAM, "TEAM", "Ivo Team")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            cls.team[code] = client
        # Ivo speaks Turkish and English; he marks a free day tomorrow and the day after
        cls.languages = mock.patch.object(main, "_team_languages", lambda: {TEAM: {"EN", "TR"}, ADMIN: {"EN"}})
        cls.languages.start()
        for days in (1, 2, 3):
            cls.team[TEAM].post("/api/team/availability/add", json={"day": _day(days), "start": "09:00", "end": "13:00"})

    @classmethod
    def tearDownClass(cls) -> None:
        schedule.LOCK_ON, main.PARTICIPANT_PAGE = cls.saved
        cls.languages.stop()
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == LATE]:
            del main.visits[key]

    def setUp(self) -> None:
        self.quiet = [mock.patch.object(main.mailer, "send", lambda *a: None),
                      mock.patch.object(main.mailer, "is_configured", lambda: True),
                      mock.patch.object(main, "_mail_soon", lambda job: job())]
        for patch in self.quiet:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.quiet:
            patch.stop()

    def _invite(self, language, mode):
        answer = self.team[ADMIN].post("/api/team/plan/invitations", json={"language": language, "mode": mode, "note": "form row 10"})
        self.assertEqual(answer.json()["result"], "made")
        return answer.json()["code"]

    def _person(self, code):
        person = TestClient(main.app)
        self.assertEqual(person.post("/api/login", json={"code": code}).json(), {"result": "sessions"})
        return person

    def test_1_only_an_admin_makes_invitations(self) -> None:
        self.assertEqual(self.team[TEAM].post("/api/team/plan/invitations", json={"language": "TR", "mode": "text"}).status_code, 403)
        self.assertEqual(self.team[ADMIN].post("/api/team/plan/invitations", json={"language": "DE", "mode": "text"}).json()["result"],
                         "bad_choice")
        places = self.team[ADMIN].get("/api/team/plan").json()["free_places"]
        self.assertEqual(places["TR"], {"text": 1, "voice": 1})

    def test_2_the_first_booking_takes_a_row_text_strictly(self) -> None:
        code = self._invite("TR", "text")
        self.assertNotIn(code, {row.participant_code for row in main._assignments()})
        person = self._person(code)
        plan = person.get("/api/participant/plan").json()
        self.assertEqual((plan["invitation"], plan["full"], plan["language"]), (True, False, "tr"))
        self.assertEqual([s["status"] for s in plan["sessions"]], ["open", "open", "open"])
        self.assertTrue(plan["free"])
        self.assertNotIn("P070", str(plan))  # never a number or a condition
        start = plan["free"][0]
        self.assertEqual(person.post("/api/participant/book", json={"session": 2, "start": start}).json()["result"], "order")
        booked = person.post("/api/participant/book", json={"session": 1, "start": start}).json()
        self.assertEqual(booked["result"], "booked")
        mine = main.rows_of(main._assignments(), code)
        self.assertEqual([row.internal_id for row in mine], OPEN[:3])  # P070: Turkish, text
        self.assertNotIn(OPEN[0], main.invitation_store.open_rows())
        self.assertEqual(main.invitation_store.get(code)["number"], "P070")
        self.assertNotIn("invitation", booked["plan"])  # an ordinary participant now
        # a second Turkish «text» invitation: no text row left, a voice one is: they are asked
        second = self._invite("TR", "text")
        other = self._person(second)
        plan = other.get("/api/participant/plan").json()
        self.assertEqual((plan["full"], plan["other_mode"]), (False, "voice"))
        self.assertEqual(other.post("/api/participant/other-mode", json={"mode": "text"}).json()["result"], "taken")
        accepted = other.post("/api/participant/other-mode", json={"mode": "voice"}).json()
        self.assertEqual((accepted["result"], accepted["plan"]["other_mode"], accepted["plan"]["full"]), ("ok", "", False))
        free = accepted["plan"]["free"]
        self.assertEqual(other.post("/api/participant/book", json={"session": 1, "start": free[0]}).json()["result"], "booked")
        self.assertEqual(main.invitation_store.get(second)["number"], "P071")  # the voice row
        # a third Turkish person: nothing left at all
        third = self._invite("TR", "either")
        plan = self._person(third).get("/api/participant/plan").json()
        self.assertEqual((plan["full"], plan["other_mode"], plan["free"]), (True, "", []))

    def test_3_a_participant_who_has_not_started_becomes_an_invitation(self) -> None:
        self.assertEqual(self.team[TEAM].post("/api/team/plan/release",
                                              json={"participant_code": LATE, "mode": "text"}).status_code, 403)
        answer = self.team[ADMIN].post("/api/team/plan/release", json={"participant_code": LATE, "mode": "text"})
        self.assertEqual(answer.json(), {"result": "released", "number": "P072"})
        self.assertEqual(main.rows_of(main._assignments(), LATE), [])
        self.assertTrue(set(LATE_IDS) <= set(main.invitation_store.open_rows()))
        with main.ASSIGNMENTS_FILE.open(encoding="utf-8") as handle:
            self.assertTrue(all(row["participant_code"] for row in csv.DictReader(handle)))  # the file stays whole
        plan = self._person(LATE).get("/api/participant/plan").json()  # the same code still works
        self.assertEqual((plan["invitation"], plan["full"], plan["language"]), (True, False, "en"))
        # someone who has booked cannot be released
        p070 = main.invitation_store.get(next(c for c, i in main.invitation_store.all().items() if i["number"] == "P070"))
        self.assertTrue(p070)
        taken = next(c for c, i in main.invitation_store.all().items() if i["number"] == "P070")
        self.assertEqual(self.team[ADMIN].post("/api/team/plan/release",
                                               json={"participant_code": taken, "mode": "text"}).json()["result"], "started")

    def test_3b_a_place_in_another_language(self) -> None:
        """No Russian place at all, an English one free (test 3 released P072): the page offers it, as
        «English, in writing», and taking it switches the page to English (Dinara, 12 Dec 2026)."""
        code = self._invite("RU", "text")
        person = self._person(code)
        plan = person.get("/api/participant/plan").json()
        self.assertEqual((plan["full"], plan["other_mode"]), (False, ""))
        self.assertIn({"language": "EN", "mode": "text"}, plan["other_places"])
        self.assertEqual(person.post("/api/participant/other-place", json={"language": "TR", "mode": "voice"}).json()["result"], "taken")
        taken = person.post("/api/participant/other-place", json={"language": "EN", "mode": "text"}).json()
        self.assertEqual((taken["result"], taken["plan"]["language"], taken["plan"]["other_places"]), ("ok", "en", []))
        self.assertEqual(main.invitation_store.get(code)["language"], "EN")

    def test_4_rows_of_the_plan(self) -> None:
        self.assertEqual(self.team[TEAM].get("/api/team/plan").status_code, 403)  # only those who see conditions
        plan = self.team[ADMIN].get("/api/team/plan").json()
        numbers = {row["number"]: row for row in plan["rows"]}
        self.assertEqual(numbers["P070"]["state"], "held")
        self.assertEqual(numbers["P070"]["order"], ["EXP F", "GUI M", "SUP X"])
        self.assertEqual(numbers["P072"]["state"], "open")
        nxt = plan["next_number"]
        bad = self.team[ADMIN].post("/api/team/plan/rows", json={"language": "TR", "mode": "text",
                                                                   "order": [["EXP", "F"], ["EXP", "M"], ["SUP", "X"]]})
        self.assertEqual(bad.json()["result"], "not_a_square_row")
        added = self.team[ADMIN].post("/api/team/plan/rows", json={"language": "TR", "mode": "text",
                                                                     "order": [["SUP", "M"], ["EXP", "X"], ["GUI", "F"]]})
        self.assertEqual(added.json(), {"result": "added", "number": nxt})
        self.assertIn(f"{nxt}-S1-B-TR-SUP-M-CL-T", main.invitation_store.open_rows())
        self.assertEqual(self.team[ADMIN].get("/api/team/plan").json()["free_places"]["TR"]["text"], 1)
        # an open row can be removed; a held one cannot
        self.assertEqual(self.team[ADMIN].post("/api/team/plan/rows/remove", json={"number": "P070"}).json()["result"], "not_open")
        self.assertEqual(self.team[ADMIN].post("/api/team/plan/rows/remove", json={"number": nxt}).json()["result"], "removed")
        self.assertNotIn(nxt, str(main.invitation_store.open_rows()))


if __name__ == "__main__":
    unittest.main()
