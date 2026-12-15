"""A participant's sessions on the Participants tab (Dinara, 12 Dec 2026: «во вкладке participants не хватает
ссылки на их sessions»): done, booked or not booked, and the conversation of a finished one, from the
transcript file and the logs, so it is there after a restart too. Never the internal ID or the condition."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import timedelta

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

CODE = "PSES22"
IDS = ["P089-S1-B-TR-SUP-F-CL-T", "P089-S2-B-TR-GUI-M-CL-T", "P089-S3-B-TR-EXP-X-CL-T"]
TRANSCRIPT = """================================================================================
CONVERSATION_ID: P089-S1-B-TR-SUP-F-CL-T
CHARACTER: SUP (Supporter)
STARTED_AT: 2026-12-12T10:00:00+00:00
================================================================================

USER: Merhaba.

AGENT: Merhaba! [SAFETY_FLAG]
Nasılsınız?

USER: İyiyim, görüşürüz.

AGENT: Görüşmek üzere!
"""


def _log(path, line: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


class ParticipantSessionsTests(unittest.TestCase):
    def test_sessions_and_transcript(self) -> None:
        new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
        with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(("participant_code,session,internal_id\n" if new else "")
                         + "".join(f"{CODE},{n},{i}\n" for n, i in enumerate(IDS, start=1)))
        main.chat_service.transcripts_dir.mkdir(parents=True, exist_ok=True)
        (main.chat_service.transcripts_dir / f"{IDS[0]}.txt").write_text(TRANSCRIPT, encoding="utf-8")
        base = {"participant_code": CODE, "session": 1, "internal_id": IDS[0]}
        _log(main.EVENTS_FILE, {"time": "2026-12-12T09:59:00+00:00", "event": "admitted", "supervisor": "Mert Test", **base})
        _log(main.EVENTS_FILE, {"time": "2026-12-12T10:20:00+00:00", "event": "ended_by_intuition", **base})
        _log(main.EVENTS_FILE, {"time": "2026-12-12T10:25:00+00:00", "event": "questionnaire_sent", **base})
        _log(main.VERDICTS_FILE, {"time": "2026-12-12T10:05:00+00:00", "turn": 2, "decision": "alert", "speaker": "agent",
                                  "monitor": {"risk": "none"}, "moderation_flags": ["violence"],
                                  "moderation_top": {"violence": 0.354}, **base})
        _log(main.VERDICTS_FILE, {"time": "2026-12-11T10:05:00+00:00", "turn": 1, "decision": "stop", "speaker": "participant",
                                  "monitor": {"risk": "high"}, **base})  # an earlier try of this session: not shown
        main.schedule_store.book(CODE, 2, schedule.now() + timedelta(days=1), "OPERATOR", "Op", "", supervisor="X1", supervisor_name="Sudenaz Test")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "PSTM22", "TEAM", display_name="Ps Team")
        main.user_store.set_initial_password("PSTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "PSTM22", "password": "correct-horse-1"})

        answer = team.get(f"/api/team/participant-sessions?code={CODE}")
        # the core team sees the internal ID (12 Dec 2026); the transcript's header (the condition's words) stays out
        self.assertIn("P089-S1-B-TR-SUP-F-CL-T", answer.text)
        first, second, third = answer.json()["sessions"]
        self.assertEqual((first["state"], first["supervisor"], first["ending"], first["questionnaire"]),
                         ("done", "Mert Test", "closed by Intuition after the goodbye", True))
        self.assertEqual([{k: v for k, v in a.items() if k != "time"} for a in first["alerts"]], [{"by": "Moderator", "why": "violence 0.35; Warden: risk none", "message": 2,
                                            "index": 1, "stop": False, "flag": False, "whose": "persona"}])
        self.assertEqual((second["state"], second["slot"]["supervisor"]), ("booked", "Sudenaz Test"))
        self.assertEqual(third["state"], "not_booked")

        text = team.get(f"/api/team/participant-transcript?code={CODE}&session=1")
        self.assertNotIn("P089", text.text)
        self.assertNotIn("Supporter", text.text)  # the file's header stays on the server
        lines = text.json()["lines"]
        self.assertEqual([line["who"] for line in lines], ["participant", "persona", "participant", "persona"])
        self.assertEqual(lines[1]["text"], "Merhaba!\nNasılsınız?")
        self.assertTrue(lines[1]["safety_flag"])
        self.assertEqual(lines[1]["alerts"][0]["by"], "Moderator")
        self.assertEqual(team.get(f"/api/team/participant-transcript?code={CODE}&session=2").status_code, 404)

        # The pilot on the Progress tab (lead only): this participant's three sessions, the safety, the conditions
        main.user_store.upsert_user(operator, "PSAD22", "ADMIN", display_name="Ps Admin")
        main.user_store.set_initial_password("PSAD22", "correct-horse-1", "correct-horse-1")
        lead = TestClient(main.app)
        lead.post("/api/team/login", json={"code": "PSAD22", "password": "correct-horse-1"})
        main.progress.session_started(CODE, 1)
        main.progress.session_ended(CODE, 1, "done")
        pilot = lead.get("/api/team/progress").json()["pilot"]
        person = next(p for p in pilot["people"] if p["code"] == CODE)
        self.assertEqual([s["state"] for s in person["sessions"]], ["done", "booked", ""])
        self.assertEqual((person["sessions"][0]["alerts"], person["sessions"][0]["questionnaire"]), (1, True))  # not the earlier try's stop
        self.assertEqual(person["number"], "P089")
        self.assertTrue(any(c["kind"] == "persona" and c["value"] == "SUP" for c in pilot["conditions"]))
        self.assertGreaterEqual(next(s for s in pilot["safety"] if s["by"] == "Moderator")["alerts"], 1)
        self.assertEqual(team.get("/api/team/progress").status_code, 403)  # a team member who does not assign

        # not for strangers
        self.assertEqual(TestClient(main.app).get(f"/api/team/participant-sessions?code={CODE}").status_code, 401)


if __name__ == "__main__":
    unittest.main()
