"""Tests: the microphone route (server/stt.py; decisions of 3 Dec 2026). The model is faked (conftest.py)."""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, stt  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

VOICE_CODE, TEXT_CODE = "MICV22", "MICT22"


class MicrophoneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{VOICE_CODE},1,P016-S1-B-RU-GUI-M-CL-V\n{TEXT_CODE},1,P017-S1-B-RU-GUI-M-CL-T\n")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "MICM22", "TEAM", display_name="Aigerim")
        main.user_store.set_initial_password("MICM22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "MICM22", "password": "correct-horse-1"})
        cls.people = {}
        for code in (VOICE_CODE, TEXT_CODE):
            main.progress.set_consent(code, True)
            person = TestClient(main.app)
            person.post("/api/login", json={"code": code})
            visit_id = cls.team.get("/api/team/overview").json()["waiting"][-1]["id"]
            cls.team.post("/api/team/admit", json={"id": visit_id})
            cls.people[code] = person

    def test_a_voice_participant_has_the_microphone_and_gets_the_words(self) -> None:
        person = self.people[VOICE_CODE]
        self.assertTrue(person.get("/api/participant/session").json()["mic"])
        heard = person.post("/api/participant/transcribe", content=b"webm-bytes",
                            headers={"Content-Type": "audio/webm"})
        self.assertEqual(heard.json(), {"result": "ok", "text": "I keep putting it off."})
        self.assertEqual(person.post("/api/participant/transcribe", content=b"").status_code, 400)
        too_long = person.post("/api/participant/transcribe", content=b"x" * (stt.MAX_BYTES + 1))
        self.assertEqual(too_long.status_code, 413)

    def test_a_text_participant_has_none(self) -> None:
        person = self.people[TEXT_CODE]
        self.assertFalse(person.get("/api/participant/session").json()["mic"])
        self.assertEqual(person.post("/api/participant/transcribe", content=b"webm").status_code, 403)

    def test_nobody_else_can_use_it(self) -> None:
        self.assertEqual(TestClient(main.app).post("/api/participant/transcribe", content=b"webm").status_code, 401)

    def test_a_failure_is_a_problem_line_and_the_participant_can_type(self) -> None:
        saved = stt.transcribe
        stt.transcribe = lambda *a: (_ for _ in ()).throw(RuntimeError("no model"))
        try:
            failed = self.people[VOICE_CODE].post("/api/participant/transcribe", content=b"webm")
        finally:
            stt.transcribe = saved
        self.assertEqual(failed.status_code, 502)
        kinds = [p["kind"] for p in self.team.get("/api/team/overview").json()["problems"]]
        self.assertIn("stt_failed", kinds)


if __name__ == "__main__":
    unittest.main()
