"""Flags and the team's decision on each (Dinara, 13 Dec 2026), also during the session."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import export, flags, main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE, IID = "TFLG22", "P098-S1-B-EN-SUP-F-CL-T"


class FlagsTests(unittest.TestCase):
    def test_list_decide_export(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,{IID}\n")
        path = main._transcript_path(IID)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("STARTED_AT: 2026-12-13T10:00:00+00:00\n\nUSER: hello\n\nAGENT: Hi, I am an AI.\n\nUSER: asdf asdf\n\n", encoding="utf-8")
        main.VERDICTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with main.VERDICTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": "2026-12-13T10:01:00+00:00", "internal_id": IID, "turn": 2, "speaker": "agent",
                                     "decision": "alert", "monitor": {"risk": "low", "category": "agent_off_protocol",
                                                                      "reason": "greeting"}}) + "\n")
        with main.EVENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": "2026-12-13T10:02:00+00:00", "event": "abusing_the_persona",
                                     "participant_code": CODE, "session": 1, "internal_id": IID, "message": 3}) + "\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "TFTM22", "TEAM", display_name="Fay Team")
        main.user_store.set_initial_password("TFTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "TFTM22", "password": "correct-horse-1"})
        mine = [f for f in team.get("/api/team/flags").json()["flags"] if f["participant_code"] == CODE]
        self.assertEqual(sorted(f["kind"] for f in mine), ["abuse", "warden"])
        warden = next(f for f in mine if f["kind"] == "warden")
        self.assertEqual((warden["message"], warden["text"], warden["whose"]), (2, "Hi, I am an AI.", "persona"))
        self.assertIsNone(warden["review"])
        # a decision, then a changed one: the latest counts
        self.assertEqual(team.post("/api/team/flag-review", json={"key": warden["key"], "verdict": "real"}).json()["result"], "saved")
        self.assertEqual(team.post("/api/team/flag-review", json={"key": warden["key"], "verdict": "false_alarm",
                                                                  "note": "the required greeting"}).json()["result"], "saved")
        self.assertEqual(team.post("/api/team/flag-review", json={"key": warden["key"], "verdict": "maybe"}).status_code, 400)
        self.assertEqual(team.post("/api/team/flag-review", json={"key": "P000-X:1:warden", "verdict": "real"}).status_code, 404)
        again = next(f for f in team.get("/api/team/flags").json()["flags"] if f["key"] == warden["key"])
        self.assertEqual((again["review"]["verdict"], again["review"]["by"]), ("false_alarm", "Fay Team"))
        text = export.flags_csv(main._study_flags(main.flag_reviews.latest()))
        self.assertIn(f"{IID},1,2,warden,no,2026-12-13T10:01:00+00:00,false_alarm", text)
        self.assertNotIn("greeting", text)  # never the note
        # a second team member decides the same flag: both decisions show, one per person (13 Dec 2026)
        main.flag_reviews.review(warden["key"], "unsure", "", "Mo Team")
        both = next(f for f in team.get("/api/team/flags").json()["flags"] if f["key"] == warden["key"])["reviews"]
        self.assertEqual([(r["by"], r["verdict"]) for r in both], [("Fay Team", "false_alarm"), ("Mo Team", "unsure")])
        text = export.flags_csv(main._study_flags(main.flag_reviews.latest()))
        self.assertIn("false_alarm (Fay Team); unsure (Mo Team)", text)  # everyone's decision in the export
        self.assertEqual(flags.key_of(IID, 1, "warden"), warden["key"])  # the index: 0 = the first message



class DecidedFlagsLeaveThePanel(unittest.TestCase):
    def test_decided_alert_goes_and_a_new_one_rings(self) -> None:
        from types import SimpleNamespace
        visit = main.Visit(assignment=SimpleNamespace(internal_id="P091-S1-B-EN-SUP-F-CL-T", participant_code="TPAN22",
                                                      session=1), arrived_at=0.0, public_id="pan1")
        visit.admitted_at, visit.monitor_alert_at = 1.0, 2.0
        visit.alerts = [{"by": "Moderator", "why": "x", "index": 3, "stop": False, "flag": False, "whose": "participant"}]
        main.visits["pan-cookie"] = visit
        try:
            first = [i["key"] for i in main._alerts_now() if i["key"].startswith("pan1:alert")]
            self.assertEqual(first, ["pan1:alert:3"])
            main.flag_reviews.review(flags.key_of("P091-S1-B-EN-SUP-F-CL-T", 3, "moderator"), "false_alarm", "", "test")
            self.assertEqual([i for i in main._alerts_now() if i["key"].startswith("pan1:")], [])
            self.assertEqual(main._row(visit, 5.0)["monitor_alerts"], [])
            visit.alerts.append({"by": "Warden", "why": "y", "index": 5, "stop": False, "flag": False, "whose": "participant"})
            self.assertEqual([i["key"] for i in main._alerts_now() if i["key"].startswith("pan1:")], ["pan1:alert:5"])
        finally:
            del main.visits["pan-cookie"]


if __name__ == "__main__":
    unittest.main()
