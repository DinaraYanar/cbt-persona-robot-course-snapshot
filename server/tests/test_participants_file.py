"""Tests: participants.csv takes the session from the internal ID (decision of 3 Dec 2026). No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from server.participants import AssignmentFileError, load_assignments, session_of


def _file(text: str) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="cbt-participants-"))
    path = folder / "participants.csv"
    path.write_text(text, encoding="utf-8")
    return path


class ParticipantsFileTests(unittest.TestCase):
    def test_the_session_comes_from_the_internal_id(self) -> None:
        rows = load_assignments(_file(
            "participant_code,internal_id,date\n"
            "R8TZ2P,P001-S1-A-TR-EXP-F-CL-T,\n"
            "r8tz2p,p001-s2-a-tr-sup-x-cl-t,2026-12-08\n"
            "\n"
        ))
        self.assertEqual([(r.participant_code, r.session, r.date) for r in rows],
                         [("R8TZ2P", 1, ""), ("R8TZ2P", 2, "2026-12-08")])
        self.assertEqual(session_of("M112-S3-A-TR-SUP-X-CL-V"), 3)

    def test_a_file_saved_by_excel_is_read(self) -> None:
        path = _file("")
        path.write_bytes("participant_code,internal_id,date\r\nR8TZ2P,P001-S1-A-TR-EXP-F-CL-T,\r\n".encode("utf-8-sig"))
        self.assertEqual(load_assignments(path)[0].session, 1)

    def test_an_old_session_column_must_match_the_id(self) -> None:
        ok = load_assignments(_file("participant_code,session,internal_id\nR8TZ2P,1,P001-S1-A-TR-EXP-F-CL-T\n"))
        self.assertEqual(ok[0].session, 1)
        with self.assertRaises(AssignmentFileError) as caught:
            load_assignments(_file("participant_code,session,internal_id\nR8TZ2P,2,P001-S1-A-TR-EXP-F-CL-T\n"))
        self.assertIn("line 2", str(caught.exception))
        self.assertIn("says 2", str(caught.exception))

    def test_a_wrong_row_names_its_line(self) -> None:
        cases = {
            "R8TZ2P,P001-A-TR-EXP-F-CL-T,\n": "parts",                        # 7 parts
            "R8TZ2P,P001-X1-A-TR-EXP-F-CL-T,\n": "no session",               # no S<number>
            "R8TZ2P,P001-S0-A-TR-EXP-F-CL-T,\n": "no session",               # S0 is not a session
            ",P001-S1-A-TR-EXP-F-CL-T,\n": "both",                           # no code
            "R8TZ2P,P001-S1-A-TR-EXP-F-CL-T,7.12.2026\n": "YYYY-MM-DD",     # a date in another form
        }
        for row, words in cases.items():
            with self.subTest(row=row), self.assertRaises(AssignmentFileError) as caught:
                load_assignments(_file("participant_code,internal_id,date\nK4MN7Q,P002-S1-A-EN-SUP-F-CL-T,\n" + row))
            self.assertIn("line 3", str(caught.exception))
            self.assertIn(words, str(caught.exception))

    def test_the_same_session_twice_is_refused(self) -> None:
        with self.assertRaises(AssignmentFileError) as caught:
            load_assignments(_file(
                "participant_code,internal_id,date\n"
                "R8TZ2P,P001-S1-A-TR-EXP-F-CL-T,\n"
                "R8TZ2P,P001-S1-A-TR-SUP-F-CL-T,\n"
            ))
        self.assertIn("twice", str(caught.exception))

    def test_no_file_means_nobody(self) -> None:
        self.assertEqual(load_assignments(Path(tempfile.mkdtemp()) / "participants.csv"), [])


if __name__ == "__main__":
    unittest.main()
