"""Tests: a rater opens any open rating task, not only the next one (decision of 5 Dec 2026). No network."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from cbt_chat.assignments import AssignmentTask  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

RATER = "ANYR22"
FIRST, SECOND = "TRAINING-93-M", "TRAINING-94-L"


def _blind_copy(conversation_id: str) -> None:
    code = main._transcript_code_of(AssignmentTask(personal_code=RATER, task_type="RATE", conversation_id=conversation_id))
    folder = main.chat_service.transcripts_dir / "blind"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{code}.txt").write_text(
        f"{'=' * 80}\nTRANSCRIPT_CODE: {code}\nLANGUAGE: NEUTRAL\n{'=' * 80}\n\nUSER: Hello.\n\nAGENT: Hi.\n",
        encoding="utf-8")


def _explain_every_item(client, code: str) -> None:
    """A note (a highlighted passage with an explanation) for every CTRS item: needed to submit (5 Dec)."""
    for item in range(1, 12):
        client.post("/api/team/rate/note", json={"transcript_code": code, "turn": 0, "start": 0, "end": 5,
                                                 "item": item, "text": f"Why item {item}."})


class RateAnyOrderTests(unittest.TestCase):
    def test_the_second_transcript_first(self) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, RATER, "RATER", display_name="Rater")
        main.user_store.set_initial_password(RATER, "correct-horse-1", "correct-horse-1")
        rater = TestClient(main.app)
        rater.post("/api/team/login", json={"code": RATER, "password": "correct-horse-1"})
        for cid in (FIRST, SECOND):
            _blind_copy(cid)
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code=RATER, task_type="RATE", conversation_id=cid) for cid in (FIRST, SECOND)])

        rows = [t for t in rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"]
        self.assertTrue(all(t["rate_key"] for t in rows))
        self.assertNotIn(SECOND, json.dumps(rows))                       # the number never reaches the rater
        code_second = main._transcript_code_of(AssignmentTask(personal_code=RATER, task_type="RATE", conversation_id=SECOND))
        self.assertEqual(rater.post("/api/team/rate/choose", json={"key": rows[1]["rate_key"]}).json()["result"], "ok")
        self.assertEqual(rater.post("/api/team/rate/start").json()["transcript_code"], code_second)
        for item in range(1, main.CTRS_ITEMS + 1):
            rater.post("/api/team/rate/score", json={"transcript_code": code_second, "item": item, "score": 3})
        self.assertEqual(rater.post("/api/team/rate/submit", json={"transcript_code": code_second}).json()["result"],
                         "notes_missing")                                # every item needs a note first (5 Dec)
        _explain_every_item(rater, code_second)
        self.assertEqual(rater.post("/api/team/rate/submit", json={"transcript_code": code_second}).json()["result"],
                         "submitted")
        statuses = [t["status"] for t in rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"]
        self.assertEqual(statuses, ["open", "done"])                     # the first one is still open
        self.assertNotEqual(rater.post("/api/team/rate/start").json()["transcript_code"], code_second)
        self.assertEqual(rater.post("/api/team/rate/choose", json={"key": "nonsense"}).status_code, 404)
        self.assertEqual({t["transcript_code"] for t in rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"},
                         {code_second, main._transcript_code_of(AssignmentTask(personal_code=RATER, task_type="RATE",
                                                                                conversation_id=FIRST))})

    def test_the_team_rates_practice_transcripts_only(self) -> None:
        """Decision of 5 Dec: a team member may rate TRAINING-… (no persona, no condition), nothing else."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ANYT22", "TEAM", display_name="Aigerim")
        main.user_store.set_initial_password("ANYT22", "correct-horse-1", "correct-horse-1")
        member = TestClient(main.app)
        member.post("/api/team/login", json={"code": "ANYT22", "password": "correct-horse-1"})
        _blind_copy("TRAINING-95-H")
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="ANYT22", task_type="GENERATE", conversation_id="C070-RU-SUP-F-CL-D"),
            AssignmentTask(personal_code="ANYT22", task_type="RATE", conversation_id="TRAINING-95-H"),
            AssignmentTask(personal_code="ANYT22", task_type="RATE", conversation_id="C070-RU-SUP-F-CL-D")])
        rows = [t for t in member.get("/api/team/home").json()["tasks"] if t["type"] == "RATE"]
        practice, real = rows
        self.assertTrue(practice["rate_key"] and practice["has_page"])
        self.assertEqual((real["rate_key"], real["has_page"]), ("", False))          # a study conversation: no
        self.assertEqual(member.post("/api/team/rate/choose", json={"key": practice["rate_key"]}).json()["result"], "ok")
        code = practice["transcript_code"]
        self.assertEqual(member.post("/api/team/rate/start").json()["transcript_code"], code)
        for item in range(1, main.CTRS_ITEMS + 1):
            member.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": 2})
        _explain_every_item(member, code)
        done = member.post("/api/team/rate/submit", json={"transcript_code": code}).json()
        self.assertEqual((done["result"], done["more"]), ("submitted", False))       # no rating left for her
        import csv
        with main.RATINGS_FILE.open(encoding="utf-8", newline="") as handle:
            row = [r for r in csv.DictReader(handle) if r["rater_code"] == "ANYT22"][-1]
        self.assertEqual(row["rater_role"], "TEAM")

    def test_a_trainer_reads_practice_ratings_and_the_transcript(self) -> None:
        """Decision of 5 Dec: CTRS trainers see TRAINING / REF ratings and can read those transcripts."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, role, name in (("ANYB22", "TEAM", "Bella"), ("ANYQ22", "RATER", "Trainee")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
        trainee, trainer = TestClient(main.app), TestClient(main.app)
        trainee.post("/api/team/login", json={"code": "ANYQ22", "password": "correct-horse-1"})
        trainer.post("/api/team/login", json={"code": "ANYB22", "password": "correct-horse-1"})
        _blind_copy("TRAINING-96-M")
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="ANYQ22", task_type="RATE", conversation_id="TRAINING-96-M")])
        code = main._transcript_code_of(AssignmentTask(personal_code="", task_type="RATE", conversation_id="TRAINING-96-M"))
        trainee.post("/api/team/rate/start")
        for item in range(1, main.CTRS_ITEMS + 1):
            trainee.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": 4})
        _explain_every_item(trainee, code)
        trainee.post("/api/team/rate/submit", json={"transcript_code": code})
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text("[]", encoding="utf-8")
        main.TRAINERS_FILE.write_text(json.dumps(["ANYB22"]), encoding="utf-8")
        try:
            self.assertTrue(trainer.get("/api/team/me").json()["rating_notes"])
            seen = trainer.get("/api/team/rating-notes").json()["submissions"]
            mine = next(e for e in seen if e["transcript_code"] == code)
            self.assertEqual((mine["rater"], mine["total"], mine["readable"]), ("Trainee", "44", True))
            text = trainer.get("/api/team/rating-notes/transcript", params={"code": code}).text
            self.assertIn("USER: Hello.", text)
            self.assertNotIn("TRAINING-96-M", text)
        finally:
            main.TRAINERS_FILE.unlink()

    def test_every_task_opens_in_any_order_unless_it_waits_for_its_time(self) -> None:
        """5 Dec: no «pending»: every task is open, except one whose opening time has not come."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ANYP22", "TEAM", display_name="Player")
        main.user_store.set_initial_password("ANYP22", "correct-horse-1", "correct-horse-1")
        player = TestClient(main.app)
        player.post("/api/team/login", json={"code": "ANYP22", "password": "correct-horse-1"})
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="ANYP22", task_type="GENERATE", conversation_id="C090-EN-SUP-F-CL-D"),
            AssignmentTask(personal_code="ANYP22", task_type="GENERATE", conversation_id="C091-EN-SUP-F-CL-D"),
            AssignmentTask(personal_code="ANYP22", task_type="GENERATE", conversation_id="C092-EN-SUP-F-CL-D",
                           opens_at="2099-01-01 10:00+03:00")])
        rows = {t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}
        self.assertEqual([rows[c]["status"] for c in ("C090-EN-SUP-F-CL-D", "C091-EN-SUP-F-CL-D", "C092-EN-SUP-F-CL-D")],
                         ["open", "open", "waiting"])
        self.assertEqual(player.post("/api/team/task/play", json={"conversation_id": "C091-EN-SUP-F-CL-D"}).json()["result"], "ok")

        # 6 Dec: a started conversation says «Continue» on My page (opened but nothing said yet: still «Start»)
        def in_progress() -> bool:
            rows = {t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}
            return rows["C091-EN-SUP-F-CL-D"]["in_progress"]
        self.assertFalse(in_progress())
        # 6 Dec: a «Play the client» task shows its transcript code, to name the task to the team
        played = {t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}["C091-EN-SUP-F-CL-D"]
        self.assertEqual(played["transcript_code"], main._transcript_code_of(
            AssignmentTask(personal_code="ANYP22", task_type="GENERATE", conversation_id="C091-EN-SUP-F-CL-D")))
        self.assertRegex(played["transcript_code"], r"^TS-")
        code, _run = main.sandbox_store.task_run("ANYP22", "C091-EN-SUP-F-CL-D")
        from unittest import mock
        with mock.patch.object(main, "_save_live_state", lambda: None):  # the stand-in chat is not saved
            main._live_sandbox_visit(code).chat = object()
            try:
                self.assertTrue(in_progress())
                self.assertFalse({t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}
                                 ["C090-EN-SUP-F-CL-D"]["in_progress"])
            finally:
                main._live_sandbox_visit(code).chat = None

    def test_start_again_my_own_play_task_with_a_reason(self) -> None:
        """6 Dec: «Start again» on My page: one's own «Play the client», with a reason; REF too (13 Dec 2026)."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "AGNP22", "TEAM", display_name="Again Player")
        main.user_store.set_initial_password("AGNP22", "correct-horse-1", "correct-horse-1")
        player = TestClient(main.app)
        player.post("/api/team/login", json={"code": "AGNP22", "password": "correct-horse-1"})
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="AGNP22", task_type="GENERATE", conversation_id="C095-EN-SUP-F-CL-D", status="done"),
            AssignmentTask(personal_code="AGNP22", task_type="GENERATE", conversation_id="REF-95-M", status="done")])
        rows = {t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}
        self.assertEqual((rows["C095-EN-SUP-F-CL-D"]["may_restart"], rows["REF-95-M"]["may_restart"]), (True, True))

        again = lambda cid, reason: player.post("/api/team/task/restart", json={"conversation_id": cid, "reason": reason})
        self.assertEqual(again("C095-EN-SUP-F-CL-D", "  ").json()["result"], "no_reason")
        self.assertEqual(again("REF-95-M", "the card was misread").json()["result"], "ok")
        self.assertEqual(again("C096-EN-SUP-F-CL-D", "not mine").status_code, 404)
        self.assertEqual(again("C095-EN-SUP-F-CL-D", "pressed End   by mistake").json()["result"], "ok")
        rows = {t["conversation_id"]: t for t in player.get("/api/team/home").json()["tasks"]}
        self.assertEqual(rows["C095-EN-SUP-F-CL-D"]["status"], "open")
        listed = next(t for t in player.get("/api/team/tasks").json()["tasks"]
                      if t["name"] == "Again Player" and t["type"] == "GENERATE" and t["place"] == "Task 1 of 2")
        self.assertEqual([(r["by_self"], r["reason"]) for r in listed["restarts"]], [(True, "pressed End by mistake")])

    def test_start_again_a_rating_draft_never_a_submitted_one(self) -> None:
        """13 Dec 2026: a rater clears their draft and starts the same transcript again; after Submit, never
        (another rating could sway the second try)."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "AGNR22", "RATER", display_name="Again Rater")
        main.user_store.set_initial_password("AGNR22", "correct-horse-1", "correct-horse-1")
        rater = TestClient(main.app)
        rater.post("/api/team/login", json={"code": "AGNR22", "password": "correct-horse-1"})
        cid = "TRAINING-97-M"
        _blind_copy(cid)
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="AGNR22", task_type="RATE", conversation_id=cid)])
        row = lambda: next(t for t in rater.get("/api/team/home").json()["tasks"] if t["type"] == "RATE")
        self.assertFalse(row()["may_restart"])                            # nothing to clear yet
        rater.post("/api/team/rate/choose", json={"key": row()["rate_key"]})
        code = rater.post("/api/team/rate/start").json()["transcript_code"]
        rater.post("/api/team/rate/score", json={"transcript_code": code, "item": 1, "score": 2})
        _explain_every_item(rater, code)
        self.assertTrue(row()["may_restart"])
        again = lambda reason: rater.post("/api/team/task/restart", json={"rate_key": row()["rate_key"], "reason": reason})
        self.assertEqual(again(" ").json()["result"], "no_reason")
        self.assertEqual(again("I misread item 1").json()["result"], "ok")
        opened = rater.post("/api/team/rate/start").json()
        self.assertEqual((opened["transcript_code"], opened["scores"]), (code, {}))
        self.assertEqual(main._read_note_drafts().get("AGNR22", {}).get(code), None)
        self.assertFalse(row()["may_restart"])
        # the assigners see it on the Tasks tab
        self.assertEqual([r["reason"] for r in main._restarts_of()[(cid, "Again Rater")]], ["I misread item 1"])
        for item in range(1, main.CTRS_ITEMS + 1):
            rater.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": 3})
        _explain_every_item(rater, code)
        self.assertEqual(rater.post("/api/team/rate/submit", json={"transcript_code": code}).json()["result"], "submitted")
        self.assertFalse(row()["may_restart"])
        key = row()["rate_key"]
        self.assertEqual(rater.post("/api/team/task/restart", json={"rate_key": key, "reason": "once more"}).json()["result"],
                         "submitted_already")

    def test_a_task_left_open_comes_back_on_a_later_day(self) -> None:
        """7 Dec (Mert): a task started on an earlier day and never ended said «finished» on Continue, and
        «press End first» on Start again. It must open again."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "OLDP22", "TEAM", display_name="Old Player")
        main.user_store.set_initial_password("OLDP22", "correct-horse-1", "correct-horse-1")
        player = TestClient(main.app)
        player.post("/api/team/login", json={"code": "OLDP22", "password": "correct-horse-1"})
        cid = "C097-TR-SUP-X-GP-R"
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code="OLDP22", task_type="GENERATE", conversation_id=cid)])
        self.assertEqual(player.post("/api/team/task/play", json={"conversation_id": cid}).json()["result"], "ok")
        code, _run = main.sandbox_store.task_run("OLDP22", cid)
        main.progress.session_started(code, 1)
        data = main.progress._read()
        data[code]["sessions"]["1"]["started_at"] = "2026-12-01T10:00:00+00:00"  # started days ago, no End
        main.progress._write(data)
        self.assertEqual(main._next_session_of(code)[0], None)  # the participants' rule says «over»
        visit = main._live_sandbox_visit(code)
        self.assertEqual(player.post("/api/team/task/play", json={"conversation_id": cid}).json()["result"], "ok")
        self.assertIs(main._live_sandbox_visit(code), visit)  # the same conversation, not a new one

    def test_compare_with_the_trainers_after_my_own_rating(self) -> None:
        """5 Dec: a rater sees the trainers' practice ratings only after submitting their own; trainers do not
        see each other's before their own."""
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        people = {"FBR122": ("RATER", "Learner"), "FBT122": ("TEAM", "Trainer A"), "FBT222": ("TEAM", "Trainer B")}
        clients = {}
        for code, (role, name) in people.items():
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            clients[code] = TestClient(main.app)
            clients[code].post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
        cid = "TRAINING-97-M"
        _blind_copy(cid)
        main.chat_service.assignment_store.change(lambda tasks: tasks + [
            AssignmentTask(personal_code=code, task_type="RATE", conversation_id=cid) for code in people])
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text("[]", encoding="utf-8")
        main.TRAINERS_FILE.write_text(json.dumps(["FBT122", "FBT222"]), encoding="utf-8")
        code = main._transcript_code_of(AssignmentTask(personal_code="", task_type="RATE", conversation_id=cid))

        def rate(who: str, score: int) -> None:
            client = clients[who]
            row = next(t for t in client.get("/api/team/home").json()["tasks"] if t.get("transcript_code") == code)
            client.post("/api/team/rate/choose", json={"key": row["rate_key"]})
            client.post("/api/team/rate/start")
            for item in range(1, 12):
                client.post("/api/team/rate/score", json={"transcript_code": code, "item": item, "score": score})
            _explain_every_item(client, code)
            self.assertEqual(client.post("/api/team/rate/submit", json={"transcript_code": code}).json()["result"], "submitted")

        try:
            learner = clients["FBR122"]
            row = next(t for t in learner.get("/api/team/home").json()["tasks"] if t.get("transcript_code") == code)
            self.assertFalse(row["feedback"])
            self.assertEqual(learner.get("/api/team/rate/feedback", params={"key": row["rate_key"]}).json()["result"], "rate_first")
            rate("FBT122", 5)
            # trainer B does not see trainer A's rating before her own
            seen_b = clients["FBT222"].get("/api/team/rating-notes").json()["submissions"]
            self.assertFalse([e for e in seen_b if e["transcript_code"] == code])
            rate("FBT222", 4)
            seen_b = clients["FBT222"].get("/api/team/rating-notes").json()["submissions"]
            self.assertEqual({e["rater"] for e in seen_b if e["transcript_code"] == code}, {"Trainer A", "Trainer B"})
            self.assertTrue(all(e["trainer"] for e in seen_b if e["transcript_code"] == code))
            rate("FBR122", 2)
            row = next(t for t in learner.get("/api/team/home").json()["tasks"] if t.get("transcript_code") == code)
            self.assertTrue(row["feedback"])
            data = learner.get("/api/team/rate/feedback", params={"key": row["rate_key"]}).json()
            self.assertEqual(data["you"]["scores"]["1"], "2")
            self.assertEqual(sorted(t["name"] for t in data["trainers"]), ["Trainer A", "Trainer B"])
            self.assertEqual(len(data["trainers"][0]["notes"]), 11)
            self.assertNotIn(cid, json.dumps(data))                    # still no conversation number
        finally:
            main.TRAINERS_FILE.unlink()


if __name__ == "__main__":
    unittest.main()
