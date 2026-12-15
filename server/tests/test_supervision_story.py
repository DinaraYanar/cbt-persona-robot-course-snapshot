"""Who supervised a session, in order (Dinara, 13 Dec 2026): on the team's pages and in sessions.csv."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import export, main  # noqa: E402

BASE = {"participant_code": "TSUP22", "session": 2, "internal_id": "P095-S2-B-EN-SUP-F-CL-T"}
EVENTS = [
    {"time": "2026-12-13T13:57:57+00:00", "event": "admitted", "by": "X", "supervisor": "Aigerim Z", **BASE},
    {"time": "2026-12-13T13:59:40+00:00", "event": "supervisor_lost", "by": "X", **BASE},
    {"time": "2026-12-13T13:59:41+00:00", "event": "started", **BASE},
    {"time": "2026-12-13T14:00:09+00:00", "event": "team_away", "last_seen": "2026-12-13T13:58:40+00:00", **BASE},
    {"time": "2026-12-13T14:01:17+00:00", "event": "team_back", **BASE},
    {"time": "2026-12-13T14:02:49+00:00", "event": "taken_over", "by": "Y", "supervisor": "Dinara A", **BASE},
    {"time": "2026-12-13T14:03:46+00:00", "event": "taken_over", "by": "X", "supervisor": "Aigerim Z", **BASE},
    {"time": "2026-12-13T14:20:00+00:00", "event": "ended_by_participant", **BASE},
]


class SupervisionStoryTests(unittest.TestCase):
    def test_story(self) -> None:
        self.assertEqual(main._supervision_story(EVENTS),
                         "Aigerim Z (16:57) → connection lost 16:59 → Dinara A (17:02) → Aigerim Z (17:03) · unwatched 3 min")

    def test_export(self) -> None:
        folder = Path(tempfile.mkdtemp())
        events = folder / "events.jsonl"
        events.write_text("".join(json.dumps(line) + "\n" for line in EVENTS), encoding="utf-8")
        header, row = export.sessions_csv(events, folder / "none.jsonl").strip().splitlines()[:2]
        values = dict(zip(header.split(","), row.split(",")))
        self.assertEqual((values["handovers"], values["supervisor_lost"], values["unwatched_seconds"]), ("2", "1", "157"))


if __name__ == "__main__":
    unittest.main()
