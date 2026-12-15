"""«Mark» under a persona's reply in a pilot session (Dinara, 12 Dec 2026): on Supervision during the session or
on Participants → Open transcript after it; bound to the conversation and the reply; on Transcript notes →
Sessions; × by its author or the lead."""
from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import Future
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "MKPA22"
ID = "P082-S1-B-EN-GUI-M-CL-T"


def _ready(value):
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="Have you tried just not worrying?", time_sent="", time_received="", latency_s=0.1,
                           latency_ms=100.0, input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _password(code):
    if main.user_store.get_user(code).needs_password_setup():
        main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")


class SessionMarkTests(unittest.TestCase):
    def test_marks(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "") + f"{CODE},1,{ID}\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        teams = {}
        for code, role, name in (("MKTA22", "TEAM", "Mia Team"), ("MKTB22", "TEAM", "Moe Team")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            _password(code)
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            teams[code] = client
        mia, moe = teams["MKTA22"], teams["MKTB22"]
        calm = monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"})
        with mock.patch.object(main.chat_service, "llm_client", _Model()), \
                mock.patch.object(monitor, "check_later", lambda *a: _ready(calm)), \
                mock.patch.object(monitor, "check", lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})), \
                mock.patch.object(emotion, "classify_later", lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))):
            person = TestClient(main.app)
            person.post("/api/login", json={"code": CODE})
            visit_id = next(w["id"] for w in mia.get("/api/team/overview").json()["waiting"] if w["participant_code"] == CODE)
            mia.post("/api/team/admit", json={"id": visit_id})
            person.get("/api/participant/session")
            person.post("/api/participant/message", json={"text": "I get nervous before talks."})

        # during the session, on Supervision
        self.assertEqual(mia.post("/api/team/mark", json={"id": visit_id, "index": 1, "kind": "nope"}).status_code, 400)
        self.assertEqual(mia.post("/api/team/mark", json={"id": visit_id, "index": 0, "kind": "other"}).json()["result"], "bad_reply")
        made = mia.post("/api/team/mark", json={"id": visit_id, "index": 1, "kind": "therapist", "text": "gives advice"}).json()
        self.assertEqual(made["result"], "ok")
        lines = mia.get(f"/api/team/session/{visit_id}").json()["lines"]
        persona = next(line for line in lines if line["who"] == "persona")
        self.assertEqual([(m["kind"], m["text"], m["by"]) for m in persona["marks"]], [("therapist", "gives advice", "Mia Team")])

        # after it, from the transcript (Participants → Open transcript)
        later = moe.post("/api/team/mark", json={"code": CODE, "session": 1, "index": 1, "kind": "too_long"}).json()
        self.assertEqual(later["result"], "ok")
        shown = mia.get(f"/api/team/participant-transcript?code={CODE}&session=1").json()["lines"][1]["marks"]
        self.assertEqual(sorted(m["kind"] for m in shown), ["therapist", "too_long"])

        # Transcript notes → Sessions
        notes = mia.get("/api/team/session-marks").json()
        session = next(s for s in notes["sessions"] if s["participant_code"] == CODE)
        self.assertEqual(session["internal_id"], ID)  # the core team sees the conditions (12 Dec 2026)
        self.assertEqual([(m["message"], m["kind"]) for m in session["marks"]], [(2, "therapist"), (2, "too_long")])
        self.assertIn("not worrying", session["marks"][0]["reply"])

        # × by its author only (or the lead)
        self.assertEqual(moe.post("/api/team/mark/remove", json={"id": made["mark"]["id"]}).status_code, 403)
        self.assertEqual(mia.post("/api/team/mark/remove", json={"id": made["mark"]["id"]}).json()["result"], "removed")
        left = mia.get(f"/api/team/session/{visit_id}").json()["lines"]
        self.assertEqual([m["kind"] for m in next(l for l in left if l["who"] == "persona")["marks"]], ["too_long"])
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
            del main.visits[key]


if __name__ == "__main__":
    unittest.main()
