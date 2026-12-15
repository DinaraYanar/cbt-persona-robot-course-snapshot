"""«End the conversation early» (Dinara, 13 Dec 2026: half the pilot sessions were ended by the participant):
before the summing-up step the page explains that the conversation goes on, then asks for a reason; the server
keeps the minute, the step and the reason, and «I feel uncomfortable» tells the team."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import export, main  # noqa: E402

CODE = "TEND22"


class EndEarlyTests(unittest.TestCase):
    def test_texts(self) -> None:
        line = {"event": "ended_by_participant", "early": True, "minute": 14, "step": "S8", "reason": "no_time"}
        self.assertEqual(main._ending_text(line), "ended early by the participant (minute 14, step S8): no time")
        self.assertEqual(main._ending_text({**line, "reason": "other", "other": "busy"}),
                         "ended early by the participant (minute 14, step S8): other («busy»)")
        self.assertEqual(main._ending_text({"event": "ended_by_participant", "early": False}), "ended by the participant")
        self.assertEqual(main._ending_text({"event": "ended_by_intuition"}), "closed by Intuition after the goodbye")

    def test_end_with_a_reason(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,P086-S1-B-EN-SUP-F-CL-T\n")
        main.progress.set_consent(CODE, True)
        person = TestClient(main.app)
        person.post("/api/login", json={"code": CODE})
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        visit.admitted_at = visit.arrived_at
        visit.started_at = visit.arrived_at - 13.5 * 60
        visit.tracker_sent = ["S1", "S2", "character@8", "S3"]
        with mock.patch.object(main, "_ends_early", return_value=True):
            updates = person.get("/api/participant/updates?after=0").json()
            self.assertEqual((updates["early"], updates["minute"]), (True, 14))
            before = len(main.problems)
            answer = person.post("/api/participant/end", json={"reason": "uncomfortable", "other": "ignored"})
        self.assertEqual(answer.json()["result"], "ended")
        self.assertEqual(visit.end_info, {"early": True, "minute": 14, "step": "S3", "reason": "uncomfortable", "other": ""})
        self.assertEqual(main.problems[-1]["kind"], "ended_uncomfortable")
        self.assertEqual(len(main.problems), before + 1)
        line = [json.loads(l) for l in main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()
                if CODE in l and "ended_by_participant" in l][-1]
        self.assertEqual((line["early"], line["minute"], line["step"], line["reason"]), (True, 14, "S3", "uncomfortable"))
        # the export: four columns, never the «Other» text
        text = export.sessions_csv(main.EVENTS_FILE, Path(tempfile.mkdtemp()) / "none.jsonl")
        header, *rows = text.strip().splitlines()
        row = dict(zip(header.split(","), next(r for r in rows if r.startswith("P086")).split(",")))
        self.assertEqual((row["ended_early"], row["end_minute"], row["end_step"], row["end_reason"]),
                         ("yes", "14", "S3", "uncomfortable"))
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
            del main.visits[key]

    def test_plain_end_has_no_reason(self) -> None:
        visit = main.Visit.__new__(main.Visit)
        # a team task never gets the early question
        self.assertFalse(main._ends_early(type("V", (), {"task": True, "chat": object(), "started_at": 1.0})()))


if __name__ == "__main__":
    unittest.main()
