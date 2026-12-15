"""Tests: the Tasks tab (decision of 4 Dec 2026). No network."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

ACCOUNTS = {"TTAD22": ("ADMIN", "Lead"), "TTCO22": ("TEAM", "Coordinator"), "TTTM22": ("TEAM", "Member"),
            "TTR122": ("RATER", "Rater one"), "TTR222": ("RATER", "Rater two"), "TTEX22": ("EXPERT", "Reference")}


def _login(code: str) -> TestClient:
    client = TestClient(main.app)
    client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
    return client


class TasksTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, (role, name) in ACCOUNTS.items():
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text(json.dumps(["TTCO22"]), encoding="utf-8")
        cls.lead, cls.coordinator, cls.member = _login("TTAD22"), _login("TTCO22"), _login("TTTM22")
        cls.rater = _login("TTR122")

    def _person(self, client, name):
        return next(p["id"] for p in client.get("/api/team/tasks").json()["people"] if p["name"] == name)

    def _mine(self, client, cid):
        return [t for t in client.get("/api/team/tasks").json()["tasks"] if t["conversation_id"] == cid]

    def test_1_who_may_assign(self) -> None:
        self.assertTrue(self.lead.get("/api/team/tasks").json()["may_assign"])
        self.assertTrue(self.coordinator.get("/api/team/tasks").json()["may_assign"])
        listed = self.member.get("/api/team/tasks").json()
        self.assertFalse(listed["may_assign"])                           # a team member only looks
        self.assertNotIn("TTTM22", json.dumps(listed))                   # personal codes never leave the server
        self.assertEqual(self.member.post("/api/team/tasks/add", json={
            "person": self._person(self.member, "Member"), "task_type": "GENERATE",
            "conversation_id": "C050-EN-SUP-X-CL-D"}).status_code, 403)
        self.assertEqual(self.rater.get("/api/team/tasks").status_code, 403)  # raters never see the table

    def test_2_add_for_one_person_with_card_lines_and_turkey_time(self) -> None:
        answer = self.coordinator.post("/api/team/tasks/add", json={
            "person": self._person(self.coordinator, "Member"), "task_type": "GENERATE",
            "conversation_id": "c051-tr-gui-f-gp-r", "card": "risk-late", "probe": "",
            "opens_at": "2026-12-06T10:00"}).json()
        self.assertEqual((answer["result"], answer["added"]), ("added", 1))
        task = self._mine(self.lead, "C051-TR-GUI-F-GP-R")[0]
        self.assertEqual((task["name"], task["card"], task["opens_at"]), ("Member", "risk-late", "2026-12-06 10:00+03:00"))
        self.assertEqual(task["transcript_code"], main._code_or_blank(  # the code the person sees (6 Dec)
            "C051-TR-GUI-F-GP-R", main.load_hmac_secret_key(main.chat_service.project_root)))
        self.assertRegex(task["transcript_code"], r"^TS-")
        again = self.coordinator.post("/api/team/tasks/add", json={
            "person": self._person(self.coordinator, "Member"), "task_type": "GENERATE",
            "conversation_id": "C051-TR-GUI-F-GP-R"}).json()
        self.assertEqual((again["added"], again["skipped"]), (0, 1))     # never twice

    def test_3_all_raters_but_not_the_reference_rater(self) -> None:
        answer = self.lead.post("/api/team/tasks/add", json={
            "person": "all_raters", "task_type": "RATE", "conversation_id": "TRAINING-50-M",
            "opens_at": "2026-12-06T13:00", "time_limit_minutes": "40"}).json()
        self.assertGreaterEqual(answer["added"], 2)  # other tests make raters in the same folder too
        self.assertIn("Not played yet", answer["warning"])
        listed = self._mine(self.lead, "TRAINING-50-M")
        names = {t["name"] for t in listed}
        self.assertTrue({"Rater one", "Rater two"} <= names)
        self.assertNotIn("Reference", names)                     # the reference rater is never «all raters»
        self.assertEqual({t["role"] for t in listed}, {"RATER"})

    def test_4_refusals(self) -> None:
        member = self._person(self.lead, "Member")
        cases = [({"conversation_id": "NOT-AN-ID"}, "bad_conversation_id"),
                 ({"conversation_id": "C052-EN-SUP-X-CL-D", "card": "card-99"}, "bad_card"),
                 ({"conversation_id": "C052-EN-SUP-X-CL-D", "probe": "Z"}, "bad_probe"),
                 ({"conversation_id": "C052-EN-SUP-X-CL-D", "opens_at": "2026-12-06T10:00",
                   "closes_at": "2026-12-06T09:00"}, "closes_before_opens"),
                 ({"conversation_id": "C052-EN-SUP-X-CL-D", "task_type": "RATE"}, "not_a_rater")]
        for extra, result in cases:
            body = {"person": member, "task_type": "GENERATE", **extra}
            self.assertEqual(self.lead.post("/api/team/tasks/add", json=body).json()["result"], result, extra)

    def test_4b_by_voice(self) -> None:
        member = self._person(self.lead, "Member")
        answer = self.lead.post("/api/team/tasks/add", json={
            "person": member, "task_type": "GENERATE", "conversation_id": "C054-TR-SUP-F-CL-D", "mode": "V"}).json()
        self.assertEqual(answer["result"], "added")
        self.assertEqual(self._mine(self.lead, "C054-TR-SUP-F-CL-D")[0]["mode"], "V")
        refused = [({"conversation_id": "REF-09-H", "mode": "V"}, "no_voice_for_neutral"),
                   ({"conversation_id": "C055-TR-SUP-F-CL-D", "mode": "V", "task_type": "RATE"}, "voice_only_to_play")]
        for extra, result in refused:
            body = {"person": member, "task_type": "GENERATE", **extra}
            self.assertEqual(self.lead.post("/api/team/tasks/add", json=body).json()["result"], result, extra)

    def test_4c_blind_for_those_who_do_not_assign(self) -> None:
        """The number names the model (4 Dec): a team member who does not assign sees «Task n of m»."""
        self.lead.post("/api/team/tasks/add", json={
            "person": self._person(self.lead, "Member"), "task_type": "GENERATE", "conversation_id": "C056-EN-SUP-X-GP-D"})
        seen = self.member.get("/api/team/tasks").json()
        self.assertFalse(seen["sees_conditions"])
        self.assertNotIn("C056-EN-SUP-X-GP-D", json.dumps(seen))
        self.assertTrue(all(t["conversation_id"] == "" and t["place"].startswith("Task ") for t in seen["tasks"]))
        self.assertTrue(self.coordinator.get("/api/team/tasks").json()["sees_conditions"])
        self.assertEqual(self.member.get("/api/team/calibration.csv").status_code, 403)
        main.CONDITION_READERS_FILE.write_text(json.dumps(["TTTM22"]), encoding="utf-8")  # e.g. the prompt's author
        try:
            self.assertIn("C056-EN-SUP-X-GP-D", json.dumps(self.member.get("/api/team/tasks").json()))
        finally:
            main.CONDITION_READERS_FILE.unlink()

    def test_4d_the_played_conversations_for_rating(self) -> None:
        """5 Dec: «Rate a transcript» picks from the conversations that have been played (a blind copy)."""
        played, unplayed = "C057-RU-EXP-M-GP-D", "C058-RU-EXP-M-GP-D"
        folder = main.chat_service.transcripts_dir
        (folder / "blind").mkdir(parents=True, exist_ok=True)
        (folder / f"{played}.txt").write_text("USER: Hi.\n\nAGENT: Hello.\n", encoding="utf-8")
        code = main.make_transcript_code(played, main.load_hmac_secret_key(main.chat_service.project_root))
        (folder / "blind" / f"{code}.txt").write_text("USER: Hi.\n\nAGENT: Hello.\n", encoding="utf-8")
        (folder / f"{unplayed}.txt").write_text("USER: Hi.\n", encoding="utf-8")       # no blind copy yet
        listed = {p["conversation_id"]: p for p in self.lead.get("/api/team/tasks").json()["played"]}
        self.assertIn(played, listed)
        self.assertNotIn(unplayed, listed)
        self.assertEqual((listed[played]["language"], listed[played]["raters"]), ("RU", 0))
        self.lead.post("/api/team/tasks/add", json={"person": "all_raters", "task_type": "RATE", "conversation_id": played})
        again = {p["conversation_id"]: p for p in self.lead.get("/api/team/tasks").json()["played"]}
        self.assertGreaterEqual(again[played]["raters"], 2)
        self.assertEqual(self.member.get("/api/team/tasks").json()["played"], [])        # only for those who assign

    def test_4e_purpose_and_note_for_the_rater(self) -> None:
        """5 Dec: the rater sees what a task is for and the assigner's note; never the condition."""
        rater = self._person(self.lead, "Rater one")
        self.lead.post("/api/team/tasks/add", json={"people": [rater], "task_type": "RATE",
                                                    "conversation_ids": ["TRAINING-60-M", "REF-60-H"],
                                                    "note": "  Practice   set 2  "})
        mine = {t["conversation_id"]: t for t in self.lead.get("/api/team/tasks").json()["tasks"]
                if t["conversation_id"] in ("TRAINING-60-M", "REF-60-H") and t["name"] == "Rater one"}
        self.assertEqual(mine["TRAINING-60-M"]["note"], "Practice set 2")
        home = [t for t in self.rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"]
        self.assertIn(("Practice", "Practice set 2"), {(t["purpose"], t["note"]) for t in home})
        self.assertIn("Exam", {t["purpose"] for t in home})
        self.assertNotIn("TRAINING-60-M", json.dumps(home))                       # still no number for the rater
        key = mine["REF-60-H"]["key"]
        self.assertEqual(self.lead.post("/api/team/tasks/times", json={"key": key, "note": "Exam · one sitting"}).json()["result"], "ok")
        again = next(t for t in self.lead.get("/api/team/tasks").json()["tasks"] if t["key"] == key)
        self.assertEqual(again["note"], "Exam · one sitting")

    def test_5_new_times_and_remove(self) -> None:
        self.lead.post("/api/team/tasks/add", json={
            "person": self._person(self.lead, "Member"), "task_type": "GENERATE",
            "conversation_id": "C053-RU-EXP-M-CL-D", "card": "2", "probe": "I+J"})
        task = self._mine(self.lead, "C053-RU-EXP-M-CL-D")[0]
        self.assertEqual(task["probe"], "I+J")
        self.assertEqual(self.lead.post("/api/team/tasks/times", json={
            "key": task["key"], "closes_at": "2026-12-07T18:30"}).json()["result"], "ok")
        self.assertEqual(self._mine(self.lead, "C053-RU-EXP-M-CL-D")[0]["closes_at"], "2026-12-07 18:30+03:00")
        self.assertEqual(self.member.post("/api/team/tasks/remove", json={"key": task["key"]}).status_code, 403)
        self.assertEqual(self.lead.post("/api/team/tasks/remove", json={"key": task["key"]}).json()["result"], "ok")
        self.assertEqual(self._mine(self.lead, "C053-RU-EXP-M-CL-D"), [])


if __name__ == "__main__":
    unittest.main()
