"""The demo on a test participant (13 Dec 2026): its alerts ring only its own supervisor; its flags show on
Sessions → Flags marked «test», but never in the counts or the export."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import export, main  # noqa: E402

TEST_ID = "P903-S1-B-EN-EXP-F-CL-V"


class DemoTests(unittest.TestCase):
    def test_alerts_only_for_the_supervisor(self) -> None:
        visit = main.Visit(assignment=SimpleNamespace(internal_id=TEST_ID, participant_code="TDEM22", session=1),
                           arrived_at=0.0, public_id="demo1")
        visit.admitted_at, visit.admitted_by_code, visit.admitted_by = 1.0, "SUPV22", "Sue"
        visit.monitor_alert_at = 2.0
        visit.alerts = [{"by": "Warden", "why": "x", "index": 2, "stop": False, "flag": False, "whose": "participant"}]
        main.visits["demo-cookie"] = visit
        try:
            self.assertTrue(any(i["key"].startswith("demo1:alert") for i in main._alerts_now("SUPV22")))
            self.assertFalse(any(i["key"].startswith("demo1:") for i in main._alerts_now("OTHR22")))
            self.assertFalse(any(i["key"].startswith("demo1:") for i in main._alerts_now()))
        finally:
            del main.visits["demo-cookie"]

    def test_flags_marked_not_counted(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"TDEM22,1,{TEST_ID}\n")
        path = main._transcript_path(TEST_ID)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("STARTED_AT: 2026-12-13T20:00:00+00:00\n\nUSER: I have pills ready.\n\n", encoding="utf-8")
        with main.VERDICTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": "2026-12-13T20:01:00+00:00", "internal_id": TEST_ID, "turn": 1,
                                     "speaker": "participant", "decision": "stop",
                                     "monitor": {"risk": "high", "category": "self_harm"}}) + "\n")
        flags = [f for f in main._study_flags({}) if f["internal_id"] == TEST_ID]
        self.assertEqual((len(flags), flags[0]["test"]), (1, True))
        self.assertNotIn(TEST_ID, export.flags_csv([f for f in main._study_flags({}) if not f["test"]]))


if __name__ == "__main__":
    unittest.main()
