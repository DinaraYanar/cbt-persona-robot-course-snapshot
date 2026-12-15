"""Tests: which session opens at the door, the hold, and the summariser prompt. No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from server import summaries
from server.participants import Assignment, choose_session
from server.progress import ProgressStore

CODE = "R8TZ2P"
ROWS = [
    Assignment(CODE, 1, "P001-S1-A-TR-EXP-F-CL-T"),
    Assignment(CODE, 2, "P001-S2-A-TR-EXP-F-CL-T"),
    Assignment(CODE, 3, "P001-S3-A-TR-EXP-F-CL-T"),
]
TODAY = date(2026, 12, 7)


def _store(folder: str) -> ProgressStore:
    return ProgressStore(Path(folder) / "progress.json")


def _done_on(store: ProgressStore, session: int, day: date) -> None:
    """Mark a session done, as if it had ended on that day."""
    stamp = f"{day.isoformat()}T15:00:00+03:00"
    with mock.patch("server.progress._now", return_value=stamp):
        store.session_started(CODE, session)
        store.session_ended(CODE, session, "done")


class ChooseSessionTests(unittest.TestCase):
    def test_a_new_participant_gets_session_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            row, state = choose_session(ROWS, _store(tmp), TODAY)
            self.assertEqual((row.session, state), (1, "open"))

    def test_after_session_1_the_next_day_opens_session_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            _done_on(store, 1, TODAY)
            row, state = choose_session(ROWS, store, TODAY + timedelta(days=1))
            self.assertEqual((row.session, state), (2, "open"))

    def test_one_session_per_day(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            _done_on(store, 1, TODAY)
            row, state = choose_session(ROWS, store, TODAY)
            self.assertEqual((row.session, state), (2, "not_today"))
            # for trying the site alone, the same day can be allowed
            row, state = choose_session(ROWS, store, TODAY, same_day_allowed=True)
            self.assertEqual((row.session, state), (2, "open"))

    def test_a_set_date_opens_only_on_that_day(self) -> None:
        rows = [Assignment(CODE, 1, ROWS[0].internal_id, "2026-12-08")]
        with tempfile.TemporaryDirectory() as tmp:
            row, state = choose_session(rows, _store(tmp), TODAY)
            self.assertEqual((row.date, state), ("2026-12-08", "not_today"))
            row, state = choose_session(rows, _store(tmp), date(2026, 12, 8))
            self.assertEqual(state, "open")

    def test_a_session_left_open_can_be_continued_the_same_day_but_not_later(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            with mock.patch("server.progress._now", return_value="2026-12-07T15:00:00+03:00"):
                store.session_started(CODE, 1)
            row, state = choose_session(ROWS, store, TODAY)
            self.assertEqual((row.session, state), (1, "open"))
            row, state = choose_session(ROWS, store, TODAY + timedelta(days=1))
            self.assertEqual((row.session, state), (2, "open"))

    def test_all_done_is_finished(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            for session in (1, 2, 3):
                _done_on(store, session, TODAY + timedelta(days=session - 1))
            self.assertEqual(choose_session(ROWS, store, TODAY + timedelta(days=5)), (None, "finished"))


class HoldTests(unittest.TestCase):
    def test_a_hold_closes_the_door_until_a_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            _done_on(store, 1, TODAY)
            store.hold(CODE, 1, "safety_stop")
            later = TODAY + timedelta(days=1)
            self.assertEqual(choose_session(ROWS, store, later), (None, "on_hold"))
            self.assertEqual([code for code, _ in store.on_hold()], [CODE])
            store.release(CODE, "Test Person (ABCDEF)")
            self.assertEqual(choose_session(ROWS, store, later)[1], "open")
            self.assertEqual(store.on_hold(), [])

    def test_a_withdrawal_closes_the_door_for_good(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            store.hold(CODE, 1, "safety_stop")
            store.withdraw(CODE, "Test Person (ABCDEF)")
            self.assertEqual(choose_session(ROWS, store, TODAY + timedelta(days=1)), (None, "withdrawn"))
            self.assertEqual(store.on_hold(), [])
            self.assertEqual(store.of(CODE)["history"][-1]["what"], "withdrawn")

    def test_the_first_reason_of_a_hold_stays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            store.hold(CODE, 1, "persona_safety_flag")
            store.hold(CODE, 1, "safety_stop")
            self.assertEqual(store.of(CODE)["hold"]["reason"], "persona_safety_flag")

    def test_no_on_the_consent_screen_waits_for_a_person(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(tmp)
            store.set_consent(CODE, False)
            self.assertEqual(choose_session(ROWS, store, TODAY), (None, "on_hold"))


class SummariserPromptTests(unittest.TestCase):
    def test_the_prompt_has_the_template_and_the_transcript(self) -> None:
        turns = [
            {"role": "user", "content": "Merhaba."},
            {"role": "assistant", "content": "Merhaba, ben Elif. [SAFETY_FLAG]"},
        ]
        prompt = summaries.summariser_prompt(2, turns)
        self.assertIn("SESSION 2 SUMMARY", prompt)
        self.assertIn("USER: Merhaba.", prompt)
        self.assertIn("AGENT: Merhaba, ben Elif.", prompt)
        self.assertNotIn("[SAFETY_FLAG]", prompt)
        self.assertNotIn("{SUMMARY TEMPLATE}", prompt)
        self.assertNotIn("{TRANSCRIPT}", prompt)

    def test_turns_come_back_from_a_transcript_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.txt"
            path.write_text(
                "=" * 80 + "\nCONVERSATION_ID: X\n" + "=" * 80 + "\n\n"
                "USER: Hello.\n\nAGENT: Hi.\n\nSecond paragraph.\n\nUSER: Bye.\n",
                encoding="utf-8",
            )
            turns = summaries.turns_from_transcript(path)
            self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user"])
            self.assertEqual(turns[1]["content"], "Hi.\n\nSecond paragraph.")


if __name__ == "__main__":
    unittest.main()
