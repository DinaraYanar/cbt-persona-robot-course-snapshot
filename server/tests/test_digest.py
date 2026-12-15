"""The morning letter (Dinara, 11–12 Dec 2026): each team member gets what concerns them, if anything;
the lead gets the whole pilot (unused codes, reminders due, silent people, missing bookings, free times,
yesterday). Once a day, from DIGEST_HOUR on. No real mail.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

LEAD, MEMBER, IDLE = "DGLD22", "DGTM22", "DGID22"
PERSON = "DGPA22"


class DigestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            for session, char in ((1, "EXP"), (2, "GUI"), (3, "SUP")):
                handle.write(f"{PERSON},{session},P066-S{session}-B-TR-{char}-F-CL-T\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, role, name in ((LEAD, "ADMIN", "Lea Lead"), (MEMBER, "TEAM", "Tim Member"), (IDLE, "TEAM", "Ida Idle")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
        cls.now = datetime.now(schedule.ZONE).replace(hour=9, minute=5, second=0, microsecond=0)
        start = cls.now.replace(hour=20, minute=0)
        main.schedule_store.book(PERSON, 1, start, MEMBER, "Tim Member", "", "time", supervisor=MEMBER, supervisor_name="Tim Member")
        # two invitations: one two days old (reminder 1 due), one six days old (silent)
        store = main.invitation_store
        store.add("DGIN01", "TR", "text", "test")
        store.add("DGIN02", "EN", "either", "test")
        data = store._read()
        data["DGIN01"]["made_at"] = (cls.now - timedelta(days=2)).isoformat(timespec="seconds")
        data["DGIN02"]["made_at"] = (cls.now - timedelta(days=6)).isoformat(timespec="seconds")
        store._write(data)

    def setUp(self) -> None:
        self.letters = []
        users = [main.user_store.get_user(code) for code in (LEAD, MEMBER, IDLE)]
        contacts = {code: {"name": name, "email": f"{code.lower()}@example.org"}
                    for code, name in ((LEAD, "Lea Lead"), (MEMBER, "Tim Member"), (IDLE, "Ida Idle"))}
        self.patches = [
            mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
            mock.patch.object(main.mailer, "is_configured", lambda: True),
            mock.patch.object(main, "_mail_soon", lambda job: job()),
            mock.patch.object(main, "_supervisors", lambda: users),
            mock.patch.object(main, "_supervisor_contacts", lambda: dict(contacts)),
            mock.patch.object(main, "_team_languages", lambda: {LEAD: {"EN", "TR"}, MEMBER: {"EN", "TR"}, IDLE: {"EN"}}),
        ]
        for patch in self.patches:
            patch.start()
        main.DIGEST_STATE_FILE.unlink(missing_ok=True)

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _member(self, code):
        user = main.user_store.get_user(code)
        return main.TeamLogin(personal_code=code, role=user.role, display_name=user.display_name)

    def test_what_each_one_gets(self) -> None:
        subject, body = main._digest_text(self._member(LEAD), self.now)
        self.assertIn("the pilot this morning", subject)
        self.assertIn("SESSIONS TODAY", body)
        self.assertIn(f"20:00  {PERSON} · TR · text · P066 · session 1 · Tim Member", body)
        self.assertIn("DGIN01 · TR · reminder 1 is due (2 days since the code)", body)
        self.assertIn("DGIN02 · EN · 6 days since the code", body)
        self.assertIn(f"{PERSON} · TR · text · P066 · no time yet for session 2, 3", body)
        self.assertIn("FREE TIMES BY LANGUAGE", body)
        self.assertIn("YESTERDAY", body)
        # a team member: only their own part, without the number of the plan's row
        subject, body = main._digest_text(self._member(MEMBER), self.now)
        self.assertIn("YOUR SESSIONS TODAY", body)
        self.assertIn(f"20:00  {PERSON} · TR · text · session 1", body)
        self.assertNotIn("P066", body)
        self.assertNotIn("DGIN01", body)
        # nothing for Ida (English only, no sessions): no letter
        self.assertIsNone(main._digest_text(self._member(IDLE), self.now))

    def test_once_a_day_from_nine(self) -> None:
        main._digest_tick(self.now.replace(hour=8, minute=50).timestamp())
        self.assertEqual(self.letters, [])
        main._digest_tick(self.now.timestamp())
        self.assertEqual(sorted(to for to, _, _ in self.letters), ["dgld22@example.org", "dgtm22@example.org"])
        main._digest_tick((self.now + timedelta(hours=3)).timestamp())
        self.assertEqual(len(self.letters), 2)  # not twice the same day
        self.assertEqual(json.loads(main.DIGEST_STATE_FILE.read_text())["date"], self.now.date().isoformat())


if __name__ == "__main__":
    unittest.main()
