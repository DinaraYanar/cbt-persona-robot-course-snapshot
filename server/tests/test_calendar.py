"""The calendar (Dinara, 12 Dec 2026): one's own booked sessions as a calendar file; for the team also a personal
link a calendar can follow, which «New link» replaces. No names in an event."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

MEMBER, PERSON = "CLTM22", "CLPA22"


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, MEMBER, "TEAM", display_name="Cal Member")
        main.user_store.set_initial_password(MEMBER, "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": MEMBER, "password": "correct-horse-1"})
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            for session in (1, 2, 3):
                handle.write(f"{PERSON},{session},P069-S{session}-B-TR-SUP-F-CL-T\n")
        main.progress.set_consent(PERSON, True)
        day = (schedule.now() + timedelta(days=2)).strftime("%Y-%m-%d")
        cls.slot = main.schedule_store.book(PERSON, 1, schedule.parse_local(day, "18:00"), MEMBER, "Cal Member", "", "time",
                                            supervisor=MEMBER, supervisor_name="Cal Member")
        cls.utc = day.replace("-", "") + "T150000Z"  # 18:00 in Turkey = 15:00 UTC

    def test_the_participant_file(self) -> None:
        self.assertEqual(TestClient(main.app).get("/api/participant/sessions.ics").status_code, 401)
        with mock.patch.object(schedule, "LOCK_ON", True), mock.patch.object(main, "PARTICIPANT_PAGE", True):
            person = TestClient(main.app)
            self.assertEqual(person.post("/api/login", json={"code": PERSON}).json(), {"result": "sessions"})
            answer = person.get("/api/participant/sessions.ics")
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(answer.headers["content-type"].startswith("text/calendar"))
        text = answer.text
        self.assertIn(f"UID:{self.slot['id']}@cbtpersonarobot.com", text)
        self.assertIn(f"DTSTART:{self.utc}", text)
        self.assertIn("SUMMARY:CBT Persona Robot – 1. oturum", text)  # in the participant's language
        self.assertNotIn("P069", text)
        self.assertNotIn("Cal Member", text)

    def test_the_team_file_and_link(self) -> None:
        text = self.team.get("/api/team/calendar.ics").text
        self.assertIn(f"SUMMARY:CBT session · {PERSON} · TR · text · S1", text)
        self.assertIn(f"DTSTART:{self.utc}", text)
        url = self.team.get("/api/team/calendar-link").json()["url"]
        token_path = url.split(main.mailer.SITE, 1)[1]
        feed = TestClient(main.app).get(token_path)  # no cookie: the link alone opens it
        self.assertEqual(feed.status_code, 200)
        self.assertIn(f"UID:{self.slot['id']}@cbtpersonarobot.com", feed.text)
        new_url = self.team.post("/api/team/calendar-link/new").json()["url"]
        self.assertNotEqual(new_url, url)
        self.assertEqual(TestClient(main.app).get(token_path).status_code, 404)  # the old link stops working
        self.assertEqual(TestClient(main.app).get(new_url.split(main.mailer.SITE, 1)[1]).status_code, 200)
        self.assertEqual(TestClient(main.app).get("/calendar/" + "0" * 32 + ".ics").status_code, 404)


if __name__ == "__main__":
    unittest.main()
