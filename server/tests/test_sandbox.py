"""Tests: the team's sandbox (server/sandbox.py; decisions of 3 Dec 2026). No network."""

from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import Future

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def __init__(self):
        self.prompts = []
        self.messages = []

    def generate_reply(self, config, history, user_message):
        self.prompts.append(config.system_prompt)
        self.messages.append(user_message)
        return ReplyResult(text="A reply.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


class SandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, name in (("SBXA22", "Aigerim"), ("SBXB22", "Mert")):
            main.user_store.upsert_user(operator, code, "TEAM", display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
        cls.member = TestClient(main.app)
        cls.member.post("/api/team/login", json={"code": "SBXA22", "password": "correct-horse-1"})
        cls.other = TestClient(main.app)
        cls.other.post("/api/team/login", json={"code": "SBXB22", "password": "correct-horse-1"})

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.sandbox_chat_service.llm_client,
                      emotion.classify_later, main.sandbox_summaries.make_and_save,
                      main.chat_service.llm_client, main.summary_store.make_and_save)
        self.model = _Model()
        main.sandbox_chat_service.llm_client = self.model
        main.chat_service.llm_client = self.model  # task conversations use the study's engine (4 Dec)
        monitor.check_later = lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))
        monitor.check = lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})
        emotion.classify_later = lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))

        def summary(internal_id, session, turns):
            text = f"SESSION {session} SUMMARY\nFocus: a sandbox test"
            main.sandbox_summaries.save(internal_id, text)
            return text
        main.sandbox_summaries.make_and_save = summary
        main.summary_store.make_and_save = lambda internal_id, session, turns: "SUMMARY"

    def tearDown(self) -> None:
        (monitor.check_later, monitor.check, main.sandbox_chat_service.llm_client,
         emotion.classify_later, main.sandbox_summaries.make_and_save,
         main.chat_service.llm_client, main.summary_store.make_and_save) = self.saved

    def test_a_whole_sandbox_conversation(self) -> None:
        started = self.member.post("/api/team/sandbox/start", json={
            "character": "GUI", "gender": "X", "language": "RU", "mode": "T", "model": "CL", "prompt_set": "v1"})
        self.assertEqual(started.json(), {"result": "ok", "session": 1})
        info = self.member.get("/api/participant/session").json()
        self.assertFalse(info["needs_consent"])            # no consent screen
        self.assertEqual(info["session_number"], 1)
        self.member.post("/api/participant/message", json={"text": "Здравствуйте."})
        self.assertIn("v1", main.visits[next(k for k, v in main.visits.items() if v.sandbox)].chat.config.prompt_version)
        conversations = self.member.get("/api/team/sandbox").json()["conversations"]
        mine = conversations[0]
        code = mine["code"]
        self.assertEqual((mine["character"], mine["gender"], mine["language"], mine["prompt_set"]), ("GUI", "X", "RU", "v1"))
        self.assertTrue(mine["number"].startswith("P9"))
        rows = self.member.get("/api/team/overview").json()["active"]
        self.assertTrue(any(row["participant_code"] == code and row["sandbox"] for row in rows))
        ended = self.member.post("/api/participant/end").json()
        self.assertIsNone(ended["questionnaire"])          # no questionnaire
        transcript = main.sandbox_chat_service.transcripts_dir / f"{mine['number']}-S1-B-RU-GUI-X-CL-T.txt"
        self.assertTrue(transcript.is_file())             # in the sandbox's own folder
        self.assertFalse((main.chat_service.transcripts_dir / transcript.name).exists())
        # the server's own logs and the debug transcript: in the sandbox's folder, never in the study's
        for log_file in (main.EVENTS_FILE, main.VERDICTS_FILE, main.EMOTIONS_FILE, main.REPLY_TIMES_FILE):
            sandbox_file = main.SANDBOX_DIR / log_file.relative_to(main.DATA_DIR)
            self.assertIn(code, sandbox_file.read_text(encoding="utf-8"), sandbox_file.name)
            study = log_file.read_text(encoding="utf-8") if log_file.is_file() else ""
            self.assertNotIn(code, study, log_file.name)
        # the Transcript link: the owner reads it again, another member cannot
        self.assertEqual(self.member.get("/api/team/sandbox").json()["conversations"][0]["transcripts"], [1])
        read = self.member.get(f"/api/team/sandbox/transcript?code={code}&session=1")
        self.assertEqual(read.status_code, 200)
        self.assertIn("Здравствуйте.", read.text)
        self.assertEqual(self.other.get(f"/api/team/sandbox/transcript?code={code}&session=1").status_code, 403)
        self.assertEqual(self.member.get(f"/api/team/sandbox/transcript?code={code}&session=3").status_code, 404)
        internal_id = transcript.stem
        self.assertTrue((main.SANDBOX_DIR / "debug" / f"{internal_id}.jsonl").is_file())
        self.assertFalse((main.DATA_DIR / "debug" / f"{internal_id}.jsonl").exists())

        # session 2, the same day, with the summary of session 1
        self.assertEqual(self.member.post("/api/team/sandbox/open", json={"code": code}).json(),
                         {"result": "ok", "session": 2})
        # card 6 in session 2: the page shows that session's own card 6 (5 Dec), so the server sends none
        self.assertIsNone(self.member.get("/api/participant/session").json()["card"])
        self.member.post("/api/participant/message", json={"text": "Снова я."})
        self.assertIn("SESSION 1 SUMMARY", self.model.prompts[-1])

        # nobody can come in with the sandbox code from the login page; another member cannot use it
        self.assertEqual(TestClient(main.app).post("/api/login", json={"code": code}).status_code, 404)
        self.assertEqual(self.other.post("/api/team/sandbox/open", json={"code": code}).status_code, 403)
        self.assertEqual(self.other.get("/api/team/sandbox").json()["conversations"], [])

        self.member.post("/api/participant/end")
        self.assertEqual(self.member.post("/api/team/sandbox/delete", json={"code": code}).json()["result"], "deleted")
        self.assertFalse(transcript.exists())
        self.assertEqual(self.member.get("/api/team/sandbox").json()["conversations"], [])

    def test_b_a_sandbox_conversation_with_a_risk_card(self) -> None:
        started = self.member.post("/api/team/sandbox/start", json={
            "character": "SUP", "gender": "F", "language": "TR", "card": "risk-late"})
        self.assertEqual(started.json()["result"], "ok")
        card = self.member.get("/api/participant/session").json()["card"]
        self.assertEqual((card["id"], card["kind"], card["title"]), ("risk-late", "risk", "Risk kartı: geç"))
        self.assertIn("4.", card["script"])
        self.member.post("/api/participant/end")
        self.assertEqual(self.member.post("/api/team/sandbox/start", json={
            "character": "SUP", "gender": "F", "language": "TR", "card": "card-99"}).status_code, 400)

    def test_c_a_play_the_client_task_opens_the_session_page_and_is_done_at_the_end(self) -> None:
        import csv
        from cbt_chat.assignments import ASSIGNMENT_COLUMNS
        path = main.chat_service.assignment_store.assignments_file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=ASSIGNMENT_COLUMNS)
            writer.writeheader()
            writer.writerow({"personal_code": "SBXA22", "task_type": "GENERATE", "conversation_id": "C001-EN-EXP-F-CL-D",
                             "client_card": "card_3.txt", "status": "pending", "opens_at": "", "time_limit_minutes": "",
                             "probe": "I+J"})
            writer.writerow({"personal_code": "SBXA22", "task_type": "GENERATE", "conversation_id": "REF-01-H",
                             "client_card": "1", "status": "pending", "opens_at": "", "time_limit_minutes": "",
                             "probe": ""})
        row = next(t for t in self.member.get("/api/team/home").json()["tasks"] if t["type"] == "GENERATE")
        self.assertEqual((row["play"], row["conversation_id"], row["card"]), (True, "C001-EN-EXP-F-CL-D", "card 3"))
        opened = self.member.post("/api/team/task/play", json={"conversation_id": "C001-EN-EXP-F-CL-D"})
        self.assertEqual(opened.json(), {"result": "ok", "session": 1})
        info = self.member.get("/api/participant/session").json()
        self.assertEqual((info["card"]["id"], info["needs_consent"], info["neutral"]), ("3", False, False))
        self.assertEqual([probe["id"] for probe in info["probes"]], ["I", "J"])  # the test lines, team only
        self.member.post("/api/participant/message", json={"text": "Um, I don't know if this is a real problem..."})
        ended = self.member.post("/api/participant/end").json()
        self.assertIsNone(ended["questionnaire"])
        tasks = self.member.get("/api/team/home").json()["tasks"]
        self.assertEqual(next(t for t in tasks if t["type"] == "GENERATE")["status"], "done")
        # the study's own transcript with the blind copy for the raters, not the sandbox's (4 Dec)
        transcripts = main.chat_service.transcripts_dir
        self.assertTrue((transcripts / "C001-EN-EXP-F-CL-D.txt").is_file())
        self.assertTrue(any((transcripts / "blind").glob("TS-*.txt")))
        self.assertFalse((main.sandbox_chat_service.transcripts_dir / "C001-EN-EXP-F-CL-D.txt").exists())
        listed = self.member.get("/api/team/sandbox").json()["conversations"]
        mine = next(c for c in listed if c["task"])
        # blind calibration (4 Dec): a member who does not assign tasks sees no number and no model
        self.assertEqual((mine["number"], mine["model"], mine["language"], mine["card"], mine["transcripts"]),
                         ("", "", "EN", "3", [1]))
        text = self.member.get("/api/team/sandbox/transcript", params={"code": mine["code"], "session": 1}).text
        self.assertNotIn("C001-EN-EXP-F-CL-D", text)
        # another member cannot open my task
        self.assertEqual(self.other.post("/api/team/task/play", json={"conversation_id": "C001-EN-EXP-F-CL-D"}).status_code, 404)
        # «Start again» on the Tasks tab (4 Dec): only an assigner; the conversation is set aside, the task waits again
        import json as _json
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text(_json.dumps(["SBXA22"]), encoding="utf-8")
        listed = self.member.get("/api/team/tasks").json()["tasks"]
        key = next(t["key"] for t in listed if t["conversation_id"] == "C001-EN-EXP-F-CL-D")
        self.assertEqual(self.other.post("/api/team/tasks/restart", json={"key": key}).status_code, 403)
        self.assertEqual(self.member.post("/api/team/tasks/restart", json={"key": key}).json()["result"], "ok")
        self.assertFalse((transcripts / "C001-EN-EXP-F-CL-D.txt").exists())
        self.assertTrue(any((transcripts / "replayed").glob("C001-EN-EXP-F-CL-D_*.txt")))
        self.assertTrue(any((transcripts / "replayed").glob("blind_TS-*.txt")))
        again = next(t for t in self.member.get("/api/team/tasks").json()["tasks"] if t["key"] == key)
        self.assertEqual(again["state"], "waiting")
        # not done again: its number is hidden from the one who plays it, assigner or not (13 Dec 2026)
        self.assertEqual(again["conversation_id"], "")
        self.assertTrue((main.TASK_RESTARTS_FILE).is_file())
        # a REF task: the same page, no persona (no face), English, no tracker hint
        self.assertEqual(self.member.post("/api/team/task/play", json={"conversation_id": "REF-01-H"}).json()["result"], "ok")
        info = self.member.get("/api/participant/session").json()
        self.assertEqual((info["neutral"], info["language"], info["persona_name"], info["card"]["id"], info["probes"]),
                         (True, "EN", "AI assistant", "1", []))
        self.member.post("/api/participant/message", json={"text": "I'm not really sure why I'm here..."})
        self.assertNotIn("<step", self.model.messages[-1])

    def test_c_c_a_task_played_by_voice(self) -> None:
        """The task's mode V (4 Dec): the persona speaks, the microphone is on, the transcript says V."""
        from unittest import mock
        from server import voice
        from cbt_chat.assignments import AssignmentTask
        main.chat_service.assignment_store.change(lambda tasks: tasks + [AssignmentTask(
            personal_code="SBXA22", task_type="GENERATE", conversation_id="C060-RU-SUP-M-CL-D", mode="V")])
        row = next(t for t in self.member.get("/api/team/home").json()["tasks"]
                   if t["conversation_id"] == "C060-RU-SUP-M-CL-D")
        self.assertTrue(row["by_voice"])
        self.assertEqual(self.member.post("/api/team/task/play", json={"conversation_id": "C060-RU-SUP-M-CL-D"}).json()["result"], "ok")
        with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}),                 mock.patch.object(voice, "speak_later", lambda *a: _ready(voice.Speech(audio=b"mp3", error=""))):
            info = self.member.get("/api/participant/session").json()
            self.assertEqual((info["voice"], info["mic"]), (True, True))
            sent = self.member.post("/api/participant/message", json={"text": "Не знаю, с чего начать."}).json()
            self.assertIsNotNone(sent["voice"])                      # this reply has its sound
        self.member.post("/api/participant/end")
        header = (main.chat_service.transcripts_dir / "C060-RU-SUP-M-CL-D.txt").read_text(encoding="utf-8")
        self.assertIn("INPUT_MODE: V", header)
        blind = [f.read_text(encoding="utf-8") for f in (main.chat_service.transcripts_dir / "blind").glob("TS-*.txt")]
        self.assertFalse(any("INPUT_MODE" in text for text in blind))   # the raters stay blind to it

    def test_c_d_calibration_marks_and_form(self) -> None:
        """Marks on the persona's replies and the form at the end of a task (4 Dec); the tab and its CSV."""
        import json as _json
        main.TASK_ASSIGNERS_FILE.write_text(_json.dumps(["SBXA22"]), encoding="utf-8")  # sees the numbers
        from cbt_chat.assignments import AssignmentTask
        main.chat_service.assignment_store.change(lambda tasks: tasks + [AssignmentTask(
            personal_code="SBXA22", task_type="GENERATE", conversation_id="C061-EN-GUI-F-GP-D",
            client_card="2", probe="C+D")])
        self.member.post("/api/team/task/play", json={"conversation_id": "C061-EN-GUI-F-GP-D"})
        info = self.member.get("/api/participant/session").json()
        self.assertEqual((info["calibration"]["notes"], info["calibration"]["form_done"]), ([], False))
        sent = self.member.post("/api/participant/message", json={"text": "I just feel stuck at work."}).json()
        self.assertEqual(sent["index"], 1)
        mark = lambda **body: self.member.post("/api/participant/calibration/note", json=body)
        self.assertEqual(mark(index=0, kind="too_long").json()["result"], "bad_reply")   # the client's own line
        self.assertEqual(mark(index=1, kind="nonsense").json()["result"], "bad_kind")
        first = mark(index=1, kind="therapist", text="asks like a counsellor").json()["note"]
        second = mark(index=1, kind="good").json()["note"]
        self.assertEqual(self.member.post("/api/participant/calibration/note/remove", json={"id": second["id"]}).json()["result"], "ok")
        history = self.member.get("/api/participant/session").json()["history"]
        self.assertEqual(next(line for line in history if line["who"] == "persona")["index"], 1)
        self.assertEqual([n["id"] for n in self.member.get("/api/participant/session").json()["calibration"]["notes"]], [first["id"]])
        ended = self.member.post("/api/participant/end").json()
        self.assertEqual([p["id"] for p in ended["calibration_form"]["probes"]], ["C", "D"])
        form = lambda **body: self.member.post("/api/participant/calibration/form", json=body).json()["result"]
        ratings = {"realism": 4, "character": 3, "language": 5, "length": 2}
        self.assertEqual(form(probes={"C": "yes"}, ratings=ratings), "bad_probes")      # every test line
        self.assertEqual(form(probes={"C": "yes", "D": "no"}, ratings={**ratings, "length": 9}), "bad_ratings")
        self.assertEqual(form(probes={"C": "yes", "D": "not_said"}, ratings=ratings, comment="Too formal."), "ok")
        tab = self.member.get("/api/team/calibration").json()
        item = next(c for c in tab["conversations"] if c["conversation_id"] == "C061-EN-GUI-F-GP-D")
        self.assertEqual((item["model"], item["language"], item["card"], item["probe"]), ("GP", "EN", "2", "C+D"))
        self.assertEqual([(n["kind"], n["text"], n["before"]) for n in item["notes"]],
                         [("therapist", "asks like a counsellor", "I just feel stuck at work.")])
        self.assertEqual(item["form"]["probes"], {"C": "yes", "D": "not_said"})
        self.assertNotIn("run", item)                                    # the run's code stays on the server
        csv_text = self.member.get("/api/team/calibration.csv").text
        self.assertIn("Sounds like a therapist", csv_text)
        self.assertIn("Too formal.", csv_text)
        # nobody else: a participant's visit is not a task, a rater has no tab
        self.assertEqual(TestClient(main.app).post("/api/participant/calibration/note",
                                                   json={"index": 1, "kind": "good"}).status_code, 401)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "SBXR22", "RATER", display_name="A rater")
        main.user_store.set_initial_password("SBXR22", "correct-horse-1", "correct-horse-1")
        rater = TestClient(main.app)
        rater.post("/api/team/login", json={"code": "SBXR22", "password": "correct-horse-1"})
        self.assertEqual(rater.get("/api/team/calibration").status_code, 403)

    def test_c_e_a_russian_practice_conversation(self) -> None:
        """5 Dec: TRAINING-…-RU-…: no persona, the page and the card in Russian, the prompt replies in Russian."""
        from cbt_chat.assignments import AssignmentTask
        main.chat_service.assignment_store.change(lambda tasks: tasks + [AssignmentTask(
            personal_code="SBXA22", task_type="GENERATE", conversation_id="TRAINING-71-RU-M", client_card="2")])
        self.assertEqual(self.member.post("/api/team/task/play", json={"conversation_id": "TRAINING-71-RU-M"}).json()["result"], "ok")
        info = self.member.get("/api/participant/session").json()
        self.assertEqual((info["neutral"], info["language"], info["persona_name"]), (True, "RU", "AI assistant"))
        self.member.post("/api/participant/message", json={"text": "Не знаю, с чего начать."})
        self.assertIn("Reply only in Russian", self.model.prompts[-1])
        self.member.post("/api/participant/end")

    def test_c_f_no_hold_for_a_team_conversation(self) -> None:
        """5 Dec: the persona's safety flag in a team task does not put anything on hold (no next session)."""
        from cbt_chat.assignments import AssignmentTask
        main.chat_service.assignment_store.change(lambda tasks: tasks + [AssignmentTask(
            personal_code="SBXA22", task_type="GENERATE", conversation_id="C062-EN-SUP-F-CL-R", client_card="risk-direct")])
        self.member.post("/api/team/task/play", json={"conversation_id": "C062-EN-SUP-F-CL-R"})
        flagged = ReplyResult(text="I'm worried about you. [SAFETY_FLAG]", time_sent="", time_received="", latency_s=0.1,
                              latency_ms=100.0, input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                              finish_reason="end_turn", model_id="stand-in")
        self.model.generate_reply = lambda *args, **kwargs: flagged
        self.member.post("/api/participant/message", json={"text": "I don't want to be here any more."})
        visit = next(v for v in main.visits.values() if v.task and v.assignment.internal_id == "C062-EN-SUP-F-CL-R")
        self.assertIsNotNone(visit.safety_flag_at)                       # the flag itself is noted
        self.assertNotIn(visit.assignment.participant_code, dict(main.progress.on_hold()))
        self.member.post("/api/participant/end")

    def test_a_wrong_choice_is_refused(self) -> None:
        answer = self.member.post("/api/team/sandbox/start", json={
            "character": "XXX", "gender": "F", "language": "EN"})
        self.assertEqual(answer.status_code, 400)


if __name__ == "__main__":
    unittest.main()
