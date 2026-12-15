"""Tests: deleting a withdrawn participant's data deletes theirs, and nobody else's. No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from server.deletion import delete_participant_data  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

GONE, STAYS = "D3LT7Q", "K33P5S"
GONE_IDS = {"P004-S1-A-EN-SUP-F-CL-T", "P004-S2-A-EN-SUP-F-CL-T"}
STAYS_ID = "P005-S1-A-EN-SUP-F-CL-T"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _jsonl(path: Path, items: list[dict]) -> None:
    _write(path, "".join(json.dumps(item) + "\n" for item in items))


def _csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _two_participants(data: Path) -> None:
    """A data folder with everything the server writes, for one who goes and one who stays."""
    for internal_id in [*GONE_IDS, STAYS_ID]:
        _write(data / "transcripts" / f"{internal_id}.txt", "USER: hello")
        _write(data / "summaries" / f"{internal_id}.txt", "SESSION SUMMARY")
        _write(data / "logs" / f"{internal_id}_telemetry.jsonl", "{}\n")
    _write(data / "logs" / "backups" / "P004-S1-A-EN-SUP-F-CL-T_20261207_101010.txt", "old copy")
    _write(data / "logs" / "id_keybook.json", json.dumps({
        "participants": {GONE: "P004", STAYS: "P005"},
        "transcripts": {"TS-GGGGGG": "P004-S1-A-EN-SUP-F-CL-T", "TS-SSSSSS": STAYS_ID},
    }))
    for name in ("session_events.jsonl", "human_chat.jsonl", "monitor_verdicts.jsonl"):
        _jsonl(data / "logs" / name, [
            {"participant_code": GONE, "internal_id": "P004-S1-A-EN-SUP-F-CL-T", "text": "mine"},
            {"participant_code": STAYS, "internal_id": STAYS_ID, "text": "theirs"},
        ])
    _jsonl(data / "logs" / "problems.jsonl", [
        {"participant_code": GONE, "message": "a refused message"}, {"participant_code": "", "kind": "summary"},
    ])
    _csv(data / "logs" / "all_turns.csv", ["conversation_id", "input_tokens"],
         [{"conversation_id": "P004-S2-A-EN-SUP-F-CL-T", "input_tokens": 1},
          {"conversation_id": STAYS_ID, "input_tokens": 2}])
    _csv(data / "answers" / "questionnaires.csv", ["participant_code", "internal_id", "q1"],
         [{"participant_code": GONE, "internal_id": "P004-S2-A-EN-SUP-F-CL-T", "q1": "5"},
          {"participant_code": STAYS, "internal_id": STAYS_ID, "q1": "3"}])
    _csv(data / "ratings" / "ctrs_ratings.csv", ["transcript_code", "rater_code", "total"],
         [{"transcript_code": "TS-GGGGGG", "rater_code": "R1", "total": "40"},
          {"transcript_code": "TS-SSSSSS", "rater_code": "R1", "total": "50"}])
    # Raters' blind copies: TS-GGGGGG is in the keybook, TS-HHHHHH (the second session) only the caller knows
    for transcript_code in ("TS-GGGGGG", "TS-HHHHHH", "TS-SSSSSS"):
        _write(data / "transcripts" / "blind" / f"{transcript_code}.txt", "USER: hello")
    # Set aside by «Start again»
    _write(data / "transcripts" / "replayed" / "P004-S1-A-EN-SUP-F-CL-T_20261208_090000.txt", "old try")
    _write(data / "transcripts" / "replayed" / "blind_TS-GGGGGG_20261208_090000.txt", "old try")
    _write(data / "transcripts" / "replayed" / f"{STAYS_ID}_20261208_090000.txt", "theirs")
    rating_columns = ["participant_code", "internal_id", "rating", "value", "quote"]
    for name in ("in_session_ratings.csv", "in_session_ratings.csv.before-fix-2026-12-06"):
        _csv(data / "answers" / name, rating_columns,
             [{"participant_code": GONE, "internal_id": "P004-S1-A-EN-SUP-F-CL-T", "rating": "emotion",
               "value": "70", "quote": "about 70, I think"},
              {"participant_code": STAYS, "internal_id": STAYS_ID, "rating": "emotion", "value": "40",
               "quote": "theirs"}])
    _csv(data / "answers" / "listening_test.csv", ["participant_code", "internal_id", "heard_voices_before"],
         [{"participant_code": GONE, "internal_id": "P004-S1-A-EN-SUP-F-CL-T", "heard_voices_before": "yes"},
          {"participant_code": STAYS, "internal_id": STAYS_ID, "heard_voices_before": "no"}])
    _write(data / "ratings" / "drafts.json", json.dumps({"R1": {"TS-GGGGGG": {"1": 3}, "TS-SSSSSS": {"1": 4}}}))


class DeletionTests(unittest.TestCase):
    def test_only_the_withdrawn_participants_data_goes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            _two_participants(data)
            record = delete_participant_data(data, GONE, GONE_IDS, by="Test Admin (ADMN22)",
                                             transcript_codes={"TS-HHHHHH"})

            left = sorted(str(p.relative_to(data)).replace("\\", "/") for p in data.rglob("*") if p.is_file())
            self.assertFalse([name for name in left if "P004" in name], left)
            self.assertFalse([name for name in left if "TS-GGGGGG" in name or "TS-HHHHHH" in name], left)
            self.assertIn(f"transcripts/{STAYS_ID}.txt", left)
            self.assertIn("transcripts/blind/TS-SSSSSS.txt", left)
            self.assertIn(f"transcripts/replayed/{STAYS_ID}_20261208_090000.txt", left)
            for name in ("in_session_ratings.csv", "in_session_ratings.csv.before-fix-2026-12-06",
                         "listening_test.csv"):
                kept = (data / "answers" / name).read_text(encoding="utf-8")
                self.assertNotIn(GONE, kept)
                self.assertIn(STAYS, kept)
            everything = "".join(p.read_text(encoding="utf-8") for p in data.rglob("*")
                                 if p.is_file() and p.name not in ("id_keybook.json", "deletions.jsonl"))
            self.assertNotIn(GONE, everything)
            self.assertNotIn("P004", everything)
            self.assertNotIn("TS-GGGGGG", everything)
            self.assertNotIn("a refused message", everything)
            self.assertIn("theirs", everything)
            self.assertIn("TS-SSSSSS", everything)
            # What stays: the keybook (codes only) and one line about the deletion, without content
            self.assertIn(GONE, (data / "logs" / "id_keybook.json").read_text(encoding="utf-8"))
            line = json.loads((data / "logs" / "deletions.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(set(line), {"time", "participant_code", "by", "files_deleted", "lines_deleted"})
            self.assertNotIn("about 70", everything)
            # 2 transcripts, 2 summaries, 2 telemetry files, 1 backup, 2 blind copies, 2 set aside by «Start again»
            self.assertEqual(record["files_deleted"], 11)


class DeleteButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        if not participants.exists():
            _write(participants, "participant_code,session,internal_id\n")
        with participants.open("a", encoding="utf-8") as handle:
            for internal_id in sorted(GONE_IDS):
                handle.write(f"{GONE},{internal_id.split('-')[1][1]},{internal_id}\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, role in (("DLAD22", "ADMIN"), ("DLTM22", "TEAM")):
            main.user_store.upsert_user(operator, code, role, display_name=f"Test {role}")
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")

    def _client(self, code: str) -> TestClient:
        client = TestClient(main.app)
        client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
        return client

    def _delete(self, client: TestClient, typed: str = GONE):
        return client.post("/api/team/delete-data", json={"participant_code": GONE, "typed_code": typed})

    def test_the_button(self) -> None:
        admin, team = self._client("DLAD22"), self._client("DLTM22")
        transcript = main.DATA_DIR / "transcripts" / "P004-S1-A-EN-SUP-F-CL-T.txt"
        _write(transcript, "USER: hello")

        self.assertEqual(self._delete(admin).json()["result"], "not_withdrawn")  # still in the study
        main.progress.hold(GONE, 1, "team_stop")
        main.progress.withdraw(GONE, "Test Admin (DLAD22)")
        self.assertEqual(self._delete(team).status_code, 403)                    # TEAM may not
        self.assertEqual(self._delete(admin, typed="K33P5S").json()["result"], "code_differs")
        self.assertTrue(transcript.exists())

        overview = admin.get("/api/team/overview").json()
        row = [item for item in overview["withdrawn"] if item["participant_code"] == GONE][0]
        self.assertEqual((row["deleted_at"], overview["may_delete"]), ("", True))
        self.assertFalse(team.get("/api/team/overview").json()["may_delete"])

        answer = self._delete(admin, typed=GONE.lower())
        self.assertEqual(answer.json()["result"], "deleted")
        self.assertFalse(transcript.exists())
        self.assertTrue(main.progress.of(GONE)["deleted"])
        self.assertEqual(self._delete(admin).json()["result"], "already_deleted")
        # The code stays used: it does not open a session again
        login = TestClient(main.app).post("/api/login", json={"code": GONE}).json()
        self.assertEqual(login["result"], "on_hold")

    def test_withdraw_any_code(self) -> None:
        admin, team = self._client("DLAD22"), self._client("DLTM22")
        code = "W1THD2"
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{code},1,P006-S1-A-EN-SUP-F-CL-T\n")

        def withdraw(client, who=code):
            return client.post("/api/team/withdraw", json={"participant_code": who})

        self.assertEqual(withdraw(team).status_code, 403)                          # TEAM may not
        self.assertEqual(withdraw(admin, "ZZZZZZ").json()["result"], "unknown_code")
        # In a session now: not withdrawn; the session is stopped first
        person = TestClient(main.app)
        person.post("/api/login", json={"code": code})
        self.assertEqual(withdraw(admin).json()["result"], "in_session")
        for visit in main.visits.values():
            if visit.assignment.participant_code == code:
                visit.stopped_at = 1.0
        self.assertEqual(withdraw(admin, code.lower()).json()["result"], "withdrawn")
        self.assertIsNone(main.progress.of(code)["hold"])
        self.assertEqual(withdraw(admin).json()["result"], "already_withdrawn")
        self.assertIn(code, [row["participant_code"] for row in admin.get("/api/team/overview").json()["withdrawn"]])
        self.assertEqual(TestClient(main.app).post("/api/login", json={"code": code}).json()["result"], "on_hold")


if __name__ == "__main__":
    unittest.main()
