"""Tests: the data export for the analysis (server/export.py; decision of 5 Dec 2026). No network."""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

STUDY, SANDBOX = "P012-S1-B-TR-SUP-F-CL-V", "P950-S1-B-TR-SUP-F-CL-V"


def _login(code: str, role: str) -> TestClient:
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
    main.user_store.upsert_user(operator, code, role, display_name=code)
    main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for internal_id in (STUDY, SANDBOX):
            row = {c: "" for c in main.ANSWER_COLUMNS}
            row.update({"internal_id": internal_id, "care_1": "4", "care_2": "na", "tipi_1": "6",
                        "femininity": "5", "masculinity": "2", "rosas_1": "3"})
            main.ANSWERS_FILE.parent.mkdir(parents=True, exist_ok=True)
            main._append_rows(main.ANSWERS_FILE, main.ANSWER_COLUMNS, [row])
            main.LISTENING_FILE.parent.mkdir(parents=True, exist_ok=True)
            main._append_rows(main.LISTENING_FILE, ["submitted_at", "participant_code", "internal_id", "heard_voices_before"],
                              [{"internal_id": internal_id, "heard_voices_before": "no"}])
            main.EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            with main.EVENTS_FILE.open("a", encoding="utf-8") as handle:
                for event in ("arrived", "consent_agreed", "started", "monitor_alert", "stopped_by_safety_check"):
                    handle.write(json.dumps({"time": "2026-12-07T10:00:00+03:00", "event": event,
                                             "participant_code": "ABCDEF", "session": 1, "internal_id": internal_id}) + "\n")
            with main.VERDICTS_FILE.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"time": "2026-12-07T10:01:00+03:00", "internal_id": internal_id, "turn": 1,
                                         "speaker": "participant", "decision": "stop",
                                         "monitor": {"risk": "high", "category": "suicide", "evidence": "…"},
                                         "moderation_flags": []}) + "\n")
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        cls.coordinator = _login("EXPC22", "TEAM")
        cls.member = _login("EXPM22", "TEAM")

    def setUp(self) -> None:
        main.TASK_ASSIGNERS_FILE.write_text(json.dumps(["EXPC22"]), encoding="utf-8")

    def test_questionnaires_in_long_format_without_the_sandbox(self) -> None:
        text = self.coordinator.get("/api/team/export/questionnaires.csv").text
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(list(rows[0]), ["internal_id", "questionnaire", "item", "value"])
        self.assertNotIn(SANDBOX, text)
        mine = {(r["questionnaire"], r["item"]): r["value"] for r in rows if r["internal_id"] == STUDY}
        self.assertEqual((mine[("CARE", "1")], mine[("CARE", "2")], mine[("CARE", "3")]), ("4", "na", ""))
        self.assertEqual((mine[("GENDER", "1")], mine[("GENDER", "2")], mine[("LISTENING_TEST", "1")]), ("5", "2", "no"))
        self.assertEqual(sum(1 for k in mine if k[0] == "RoSAS"), 6)

    def test_sessions_say_when_the_monitor_stopped_one(self) -> None:
        rows = list(csv.DictReader(io.StringIO(self.coordinator.get("/api/team/export/sessions.csv").text)))
        mine = next(r for r in rows if r["internal_id"] == STUDY)
        self.assertEqual((mine["stopped_by_monitor"], mine["end"], mine["monitor_alerts"], mine["participant_messages"]),
                         ("yes", "stopped_by_monitor", "1", "1"))
        self.assertFalse(any(r["internal_id"] == SANDBOX for r in rows))

    def test_monitor_lines_are_flat(self) -> None:
        lines = [json.loads(l) for l in self.coordinator.get("/api/team/export/monitor.jsonl").text.splitlines()]
        mine = next(l for l in lines if l["internal_id"] == STUDY)
        self.assertEqual((mine["turn"], mine["risk"], mine["category"]), (1, "high", "suicide"))
        self.assertIn("timestamp", mine)

    def test_only_the_lead_and_the_coordinator(self) -> None:
        self.assertEqual(self.member.get("/api/team/export/sessions.csv").status_code, 403)
        self.assertFalse(self.member.get("/api/team/me").json()["may_export"])
        self.assertTrue(self.coordinator.get("/api/team/me").json()["may_export"])
        ctrs = self.coordinator.get("/api/team/export/ctrs.csv").text
        self.assertTrue(ctrs.startswith("internal_id,stage,transcript_code,rater,rater_role,item_1"))


if __name__ == "__main__":
    unittest.main()
