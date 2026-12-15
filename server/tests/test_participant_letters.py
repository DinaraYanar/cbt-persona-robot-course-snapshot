"""Letters to participants (Dinara, 12 Dec 2026: «Включай все 5»): a code not used (after 1 and 3 days), a
booking (at once), the evening before and an hour before, a missed session, the next session not booked. In
the participant's language, only to an address on file, each once, at most one limited letter a day."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main, schedule  # noqa: E402

BOOKS, MISSES, NEXT, NO_ADDRESS = "LTBK22", "LTMS22", "LTNX22", "LTNA22"


def _rows(code: str, number: str, language: str) -> None:
    new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
    with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("participant_code,session,internal_id\n" if new else "") + "".join(
            f"{code},{n},{number}-S{n}-B-{language}-{c}-F-CL-T\n" for n, c in ((1, "SUP"), (2, "GUI"), (3, "EXP"))))


class ParticipantLetterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.letters = []
        self.patches = [mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
                        mock.patch.object(main.mailer, "is_configured", lambda: True),
                        mock.patch.object(main, "_mail_soon", lambda job: job())]
        for patch in self.patches:
            patch.start()
        main._letters_tick(force=True)  # the first run: older bookings count as confirmed

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _tick(self, now, to: str = "") -> list:
        """The letters of one run; to: only those to this address (other tests' people get theirs too)."""
        self.letters.clear()
        main._letters_tick(now, force=True)
        return [letter for letter in self.letters if not to or letter[0] == to]

    def test_a_booking_the_evening_before_and_an_hour_before(self) -> None:
        _rows(BOOKS, "P075", "TR")
        _rows(NO_ADDRESS, "P077", "EN")
        main.email_store.set(BOOKS, "books@example.org", "test")
        now = schedule.now()
        start = (now + timedelta(days=3)).replace(hour=14, minute=0, second=0, microsecond=0)
        main.schedule_store.book(BOOKS, 1, start, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Mert Test")
        main.schedule_store.book(NO_ADDRESS, 1, start, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Mert Test")

        sent = self._tick(now, "books@example.org")
        self.assertEqual([(to, subject) for to, subject, _ in sent], [("books@example.org", "CBT Persona Robot – 1. oturum: "
                                                                        + main._local_when(start.isoformat(), "tr")[0])])
        self.assertIn("Sayın katılımcı", sent[0][2])
        self.assertIn("14:00", sent[0][2])
        self.assertIn("LTBK22", sent[0][2])  # the code and the steps: at a session's time nobody finds the old letter
        self.assertIn("13:50", sent[0][2])     # the door opens 10 minutes before
        self.assertNotIn("mikrofon", sent[0][2])  # a text session: no microphone step
        self.assertIn("Henüz saati seçilmemiş oturum: 2, 3", sent[0][2])  # the later sessions with no time yet
        self.assertEqual(self._tick(now, "books@example.org"), [])  # once

        evening = (start - timedelta(days=1)).replace(hour=19, minute=5)
        self.assertEqual([s for _, s, _ in self._tick(evening, "books@example.org")], ["CBT Persona Robot – oturumunuz yarın"])
        self.assertEqual([s for _, s, _ in self._tick(start - timedelta(minutes=50), "books@example.org")],
                         ["CBT Persona Robot – oturumunuz bir saat sonra başlıyor"])
        self.assertEqual(self._tick(start - timedelta(minutes=40), "books@example.org"), [])

        # a move: a new confirmation for the new time
        later = start + timedelta(days=1)
        slot = main.schedule_store.slot_for(BOOKS, 1)
        main.schedule_store.move(slot["id"], later, "TEST", "Test")
        self.assertEqual(len(self._tick(now, "books@example.org")), 1)
        log = main.PARTICIPANT_LETTERS_LOG.read_text(encoding="utf-8")
        self.assertNotIn("example.org", log)  # the log has the code and the kind, never the address

    def test_a_team_member_is_waiting(self) -> None:
        """14 Dec 2026: 5 minutes after the start, if the participant is not on the site: once, with the code."""
        _rows("LTWT22", "P074", "RU")
        main.email_store.set("LTWT22", "waits@example.org", "test")
        start = (schedule.now() + timedelta(days=2)).replace(hour=19, minute=0, second=0, microsecond=0)
        main.schedule_store.book("LTWT22", 1, start, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Mert Test")
        self._tick(schedule.now(), "waits@example.org")  # the confirmation
        self.assertEqual(self._tick(start + timedelta(minutes=3), "waits@example.org"), [])  # not yet
        sent = self._tick(start + timedelta(minutes=6), "waits@example.org")
        self.assertEqual([s for _, s, _ in sent], ["CBT Persona Robot – член команды ждёт вас"])
        self.assertIn("с 19:00", sent[0][2])
        self.assertIn("до 19:30", sent[0][2])
        self.assertIn("LTWT22", sent[0][2])
        self.assertEqual(self._tick(start + timedelta(minutes=8), "waits@example.org"), [])  # once

    def test_no_waiting_letter_while_on_the_site(self) -> None:
        from types import SimpleNamespace
        _rows("LTWS22", "P073", "EN")
        main.email_store.set("LTWS22", "here@example.org", "test")
        start = (schedule.now() + timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
        main.schedule_store.book("LTWS22", 1, start, "OPERATOR", "Op", "", supervisor="SUP1", supervisor_name="Mert Test")
        self._tick(schedule.now(), "here@example.org")
        main.visits["here-cookie"] = main.Visit(assignment=SimpleNamespace(participant_code="LTWS22", session=1,
                                                                           internal_id="P073-S1-B-EN-SUP-F-CL-T"),
                                                arrived_at=0.0, public_id="here1")
        try:
            self.assertEqual(self._tick(start + timedelta(minutes=6), "here@example.org"), [])  # in the waiting room
        finally:
            del main.visits["here-cookie"]

    def test_missed_and_next(self) -> None:
        _rows(MISSES, "P078", "RU")
        _rows(NEXT, "P079", "EN")
        main.email_store.set(MISSES, "misses@example.org", "test")
        main.email_store.set(NEXT, "next@example.org", "test")
        main.schedule_store.book(MISSES, 1, schedule.now() - timedelta(hours=2), "OPERATOR", "Op", "", supervisor="SUP1",
                                 supervisor_name="Aigerim Test")
        self.letters.clear()
        main._missed_tick()
        self.assertEqual([(to, s) for to, s, _ in self.letters if to == "misses@example.org"], [("misses@example.org", "CBT Persona Robot – новое время для сессии 1")])

        main.progress.session_started(NEXT, 1)
        main.progress.session_ended(NEXT, 1, "done")
        self.assertEqual(self._tick(schedule.now() + timedelta(hours=2), "next@example.org"), [])  # not on the same day
        sent = self._tick(schedule.now() + timedelta(hours=25))
        self.assertIn(("next@example.org", "CBT Persona Robot – please book session 2"), [(to, s) for to, s, _ in sent])
        self.assertEqual([to for to, _, _ in self._tick(schedule.now() + timedelta(hours=26)) if to == "next@example.org"], [])

    def test_a_code_not_used(self) -> None:
        main.invitation_store.add("LTIN22", "EN", "text", "test")
        main.email_store.set("LTIN22", "code@example.org", "test")
        now = schedule.now()
        self.assertEqual([to for to, _, _ in self._tick(now + timedelta(hours=2)) if to == "code@example.org"], [])
        first = [s for to, s, _ in self._tick(now + timedelta(days=1, hours=1)) if to == "code@example.org"]
        self.assertEqual(first, ["CBT Persona Robot – please book your sessions"])
        self.assertEqual(len(main.invitation_store.get("LTIN22")["reminders"]), 1)
        self.assertEqual([to for to, _, _ in self._tick(now + timedelta(days=2)) if to == "code@example.org"], [])
        self.assertEqual(len([to for to, _, _ in self._tick(now + timedelta(days=3, hours=1)) if to == "code@example.org"]), 1)
        self.assertEqual([to for to, _, _ in self._tick(now + timedelta(days=6)) if to == "code@example.org"], [])  # only two



if __name__ == "__main__":
    unittest.main()
