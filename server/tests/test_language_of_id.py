"""The session language from an internal ID (12 Dec 2026: two functions had one name, so speech recognition,
the questionnaires and the session rows got an empty language from 11 Dec on)."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main  # noqa: E402


class LanguageOfIdTests(unittest.TestCase):
    def test_both_kinds(self) -> None:
        self.assertEqual(main._language_of_id("P007-S1-B-RU-SUP-X-CL-V"), "RU")
        self.assertEqual(main._language_of_id("C001-TR-EXP-F-CL-D"), "")  # not a study ID
        self.assertIsNot(main._language_of_id, main._language_of)  # two names, two functions


if __name__ == "__main__":
    unittest.main()
