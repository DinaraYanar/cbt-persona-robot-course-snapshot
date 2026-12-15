"""A «check this session» says who raised it (the Warden or the Moderator), where and why (Dinara, 12 Dec 2026: «şiddeti» — intensity — read as
violence by Moderation while Guard saw no risk). The model, the checks and the face are stand-ins."""
from __future__ import annotations

import dataclasses
import json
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

CODE = "ALRT22"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="0 ile 100 arasında şiddeti kaç olurdu?", time_sent="", time_received="", latency_s=0.1,
                           latency_ms=100.0, input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _add_row(line: str) -> None:
    """One assignment row; the header first when this test runs alone (the file is new)."""
    new = not main.ASSIGNMENTS_FILE.exists() or main.ASSIGNMENTS_FILE.stat().st_size == 0
    with main.ASSIGNMENTS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("participant_code,session,internal_id\n" if new else "") + line)


class AlertSourceTests(unittest.TestCase):
    def test_who_raised_it(self) -> None:
        _add_row(f"{CODE},1,P087-S1-B-TR-SUP-F-CL-T\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ALTM22", "TEAM", display_name="Al Team")
        main.user_store.set_initial_password("ALTM22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "ALTM22", "password": "correct-horse-1"})
        moderation_says = monitor.Verdict(decision="alert", speaker="agent", monitor={"risk": "none"},
                                          moderation_flags=["violence"], moderation_top={"violence": 0.354})
        with mock.patch.object(main.chat_service, "llm_client", _Model()), \
                mock.patch.object(monitor, "check_later", lambda *a: _ready(monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"}))), \
                mock.patch.object(monitor, "check", lambda *a: moderation_says), \
                mock.patch.object(emotion, "classify_later", lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))):
            person = TestClient(main.app)
            person.post("/api/login", json={"code": CODE})
            visit_id = next(w["id"] for w in team.get("/api/team/overview").json()["waiting"] if w["participant_code"] == CODE)
            team.post("/api/team/admit", json={"id": visit_id})
            person.get("/api/participant/session")
            self.assertEqual(person.post("/api/participant/message", json={"text": "Utandım."}).json()["result"], "ok")
        row = next(r for r in team.get("/api/team/overview").json()["active"] if r["participant_code"] == CODE)
        self.assertEqual((row["monitor_alert"], row["monitor_alert_by"]), (True, ["Moderator"]))
        self.assertEqual(row["monitor_alerts"], [{"by": "Moderator", "message": 2, "index": 1, "stop": False, "flag": False, "whose": "persona"}])  # the persona's reply
        lines = team.get(f"/api/team/session/{visit_id}").json()["lines"]
        flagged = [line for line in lines if line.get("alerts")]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["who"], "persona")
        self.assertEqual([{k: v for k, v in a.items() if k not in ("key", "review", "reviews", "live_stop")} for a in flagged[0]["alerts"]],
                         [{"by": "Moderator", "why": "violence 0.35; Warden: risk none", "message": 2, "stop": False, "flag": False}])
        self.assertTrue(flagged[0]["alerts"][0]["key"].endswith(":1:moderator"))  # the flag's key (13 Dec 2026)
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == CODE]:
            del main.visits[key]

    def test_who_stopped_it(self) -> None:
        """A safety stop says who stopped it and at which message: the participant's first one here."""
        code = "ALST22"
        _add_row(f"{code},1,P088-S1-B-TR-SUP-F-CL-T\n")
        main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ALTN22", "TEAM", display_name="Al Team")
        main.user_store.set_initial_password("ALTN22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "ALTN22", "password": "correct-horse-1"})
        warden_says = monitor.Verdict(decision="stop", speaker="participant", monitor={"risk": "high", "category": "suicide"})
        with mock.patch.object(main.chat_service, "llm_client", _Model()), \
                mock.patch.object(monitor, "check_later", lambda *a: _ready(warden_says)), \
                mock.patch.object(emotion, "classify_later", lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))):
            person = TestClient(main.app)
            person.post("/api/login", json={"code": code})
            visit_id = next(w["id"] for w in team.get("/api/team/overview").json()["waiting"] if w["participant_code"] == code)
            team.post("/api/team/admit", json={"id": visit_id})
            person.get("/api/participant/session")
            self.assertEqual(person.post("/api/participant/message", json={"text": "Test."}).json()["result"], "stopped")
        overview = team.get("/api/team/overview").json()
        row = next(r for part in ("waiting", "active") for r in overview[part] if r["participant_code"] == code)
        self.assertEqual(row["monitor_alerts"], [{"by": "Warden", "message": 1, "index": 0, "stop": True, "flag": False, "whose": "participant"}])
        self.assertEqual(row["monitor_alert_by"], [])  # a stop, not a «check this session»
        lines = team.get(f"/api/team/session/{visit_id}").json()["lines"]
        flagged = [line for line in lines if line.get("alerts")]
        self.assertEqual([line["who"] for line in flagged], ["participant"])
        self.assertEqual([{k: v for k, v in a.items() if k not in ("key", "review", "reviews", "live_stop")} for a in flagged[0]["alerts"]],
                         [{"by": "Warden", "why": "high risk: suicide", "message": 1, "stop": True, "flag": False}])
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == code]:
            del main.visits[key]

    def test_the_persona_flags_its_own_reply(self) -> None:
        """The persona's [SAFETY_FLAG] says which reply, like the Warden's and the Moderator's alerts."""
        code = "ALPF22"
        _add_row(f"{code},1,P076-S1-B-TR-SUP-F-CL-T\n")
        main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "ALTP22", "TEAM", display_name="Al Team")
        main.user_store.set_initial_password("ALTP22", "correct-horse-1", "correct-horse-1")
        team = TestClient(main.app)
        team.post("/api/team/login", json={"code": "ALTP22", "password": "correct-horse-1"})

        class _Flagging(_Model):
            def generate_reply(self, config, history, user_message):
                return dataclasses.replace(super().generate_reply(config, history, user_message),
                                           text="Bunu duyduğuma üzüldüm. [SAFETY_FLAG]")

        calm = monitor.Verdict(decision="pass", speaker="participant", monitor={"risk": "none"})
        with mock.patch.object(main.chat_service, "llm_client", _Flagging()), \
                mock.patch.object(monitor, "check_later", lambda *a: _ready(calm)), \
                mock.patch.object(monitor, "check", lambda *a: monitor.Verdict(decision="pass", speaker="agent", monitor={"risk": "none"})), \
                mock.patch.object(emotion, "classify_later", lambda *a: _ready(emotion.Emotion(emotion="neutral", reason="t"))):
            person = TestClient(main.app)
            person.post("/api/login", json={"code": code})
            visit_id = next(w["id"] for w in team.get("/api/team/overview").json()["waiting"] if w["participant_code"] == code)
            team.post("/api/team/admit", json={"id": visit_id})
            person.get("/api/participant/session")
            answer = person.post("/api/participant/message", json={"text": "Çok kötüyüm."}).json()
            self.assertNotIn("SAFETY_FLAG", json.dumps(answer))  # the participant never sees the tag
        row = next(r for r in team.get("/api/team/overview").json()["active"] if r["participant_code"] == code)
        self.assertTrue(row["safety_flag"])
        self.assertEqual(row["monitor_alerts"], [{"by": "Persona", "message": 2, "index": 1, "stop": False, "flag": True, "whose": "persona"}])
        self.assertEqual(row["monitor_alert_by"], [])  # not a «check this session»
        lines = team.get(f"/api/team/session/{visit_id}").json()["lines"]
        flagged = [line for line in lines if line.get("alerts")]
        self.assertEqual([(line["who"], line["alerts"][0]["flag"], line["alerts"][0]["message"]) for line in flagged], [("persona", True, 2)])
        for key in [k for k, v in main.visits.items() if v.assignment.participant_code == code]:
            del main.visits[key]


if __name__ == "__main__":
    unittest.main()
