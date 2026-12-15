"""A team task with a short name (TRAINING-08-RU-M) must not break the Sandbox list (12 Dec 2026: «GET
/api/team/sandbox» answered 500 for the member who opened one)."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main  # noqa: E402


class ShortTaskNameTests(unittest.TestCase):
    def test_short_and_long_names(self) -> None:
        run = {"rows": ["TRAINING-08-RU-M"], "task": True, "number": "", "prompt_set": "v2", "owner_name": "Test",
               "created": "2026-12-12T14:48:00+03:00", "mode": "T"}
        view = main._sandbox_view("SBXT22", run)
        self.assertEqual((view["language"], view["gender"], view["character"], view["mode"]), ("RU", "M", "", "T"))
        run = dict(run, rows=["C001-TR-EXP-F-CL-D"], mode="V")
        view = main._sandbox_view("SBXT23", run)
        self.assertEqual((view["language"], view["character"], view["gender"], view["model"], view["mode"]),
                         ("TR", "EXP", "F", "CL", "V"))


if __name__ == "__main__":
    unittest.main()
