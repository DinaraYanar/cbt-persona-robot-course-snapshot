"""A window until midnight (12 Dec 2026): «00:00» at the end is the coming midnight, so 23:00 can be booked."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import availability, schedule  # noqa: E402


class MidnightTests(unittest.TestCase):
    def test_until_midnight(self) -> None:
        begins, ends = availability.parse_window("2026-12-12", "21:00", "00:00")
        self.assertEqual(ends - begins, timedelta(hours=3))
        window = {"member": "DINA", "day": "2026-12-12", "from": "21:00", "to": "00:00"}
        now = schedule.parse_local("2026-12-12", "18:00")
        starts = availability.free_starts([window], [], now)
        self.assertEqual([s[11:16] for s in starts], ["21:00", "22:00", "23:00"])
        with self.assertRaises(ValueError):
            availability.parse_window("2026-12-12", "23:30", "00:00")  # less than an hour


if __name__ == "__main__":
    unittest.main()
