"""Tests: the persona's voice, the face's emotion and the robot's door. Stand-ins only: no network, no cost.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main, monitor, voice  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.llm_client import ReplyResult  # noqa: E402

CODE = "VXKRM4"
INTERNAL_ID = "P008-S1-A-TR-EXP-F-CL-V"   # Turkish, female voice; V = a voice participant
VOICE_ENV = {"ELEVENLABS_API_KEY": "test-key-123", "CBT_VOICE_F": "voice-f", "CBT_VOICE": "on"}
MP3 = b"ID3-a-short-test-sound"


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class _Model:
    def generate_reply(self, config, history, user_message):
        return ReplyResult(text="Hoş geldiniz.", time_sent="", time_received="", latency_s=0.1, latency_ms=100.0,
                           input_tokens=10, output_tokens=5, thinking_tokens=0, total_tokens=15,
                           finish_reason="end_turn", model_id="stand-in")


def _pass(speaker):
    return monitor.Verdict(decision="pass", speaker=speaker, monitor={"risk": "none"}, seconds=0.01)


class VoiceModuleTests(unittest.TestCase):
    def test_the_voice_is_chosen_by_gender_and_a_language_can_have_its_own(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_VOICE_F": "f-all", "CBT_VOICE_F_RU": "f-ru"}):
            self.assertEqual(voice.voice_id_for("F", "TR"), "f-all")
            self.assertEqual(voice.voice_id_for("f", "ru"), "f-ru")

    def test_no_key_or_no_voice_or_switched_off_means_no_sound(self) -> None:
        with mock.patch.dict(os.environ, {**VOICE_ENV, "ELEVENLABS_API_KEY": ""}):
            self.assertFalse(voice.available("F", "TR"))
        with mock.patch.dict(os.environ, VOICE_ENV):
            self.assertTrue(voice.available("F", "TR"))
            with mock.patch.object(voice, "DEFAULT_VOICES", {}):
                self.assertFalse(voice.available("M", "TR"))  # no CBT_VOICE_M and no chosen voice
            self.assertEqual(voice.voice_id_for("M", "TR"), voice.DEFAULT_VOICES["M"])
        with mock.patch.dict(os.environ, {**VOICE_ENV, "CBT_VOICE": "off"}):
            self.assertFalse(voice.available("F", "TR"))

    def test_the_call_to_elevenlabs(self) -> None:
        text = "Merhaba. Nasılsın?"
        timed = {"audio_base64": base64.b64encode(MP3).decode(),
                 "alignment": {"characters": list(text),
                               "character_start_times_seconds": [i * 0.05 for i in range(len(text))],
                               "character_end_times_seconds": [i * 0.05 + 0.05 for i in range(len(text))]}}
        answer = mock.Mock(status_code=200)
        answer.json.return_value = timed
        with mock.patch.dict(os.environ, VOICE_ENV), mock.patch("server.voice.requests.post", return_value=answer) as post:
            speech = voice.speak(text, "voice-f", "TR")
        self.assertEqual(speech.audio, MP3)
        self.assertEqual(speech.word_starts, [0.0, 0.45])  # "Merhaba." at 0, "Nasılsın?" at character 9
        url = post.call_args.args[0]
        sent = post.call_args.kwargs
        self.assertEqual(url, "https://api.elevenlabs.io/v1/text-to-speech/voice-f/with-timestamps")
        self.assertEqual(sent["json"]["text"], text)
        self.assertEqual(sent["headers"]["xi-api-key"], "test-key-123")
        self.assertEqual(sent["json"]["language_code"], "tr")  # the default model takes it
        self.assertEqual(sent["params"]["output_format"], "mp3_44100_128")

    def test_word_timings_that_do_not_fit_the_text_are_dropped(self) -> None:
        good = {"characters": list("Bir iki"), "character_start_times_seconds": [0, .1, .2, .3, .4, .5, .6]}
        self.assertEqual(voice.word_starts(good, "Bir iki"), [0.0, 0.4])
        self.assertIsNone(voice.word_starts(good, "Bir üç"))  # another text (e.g. normalised)
        self.assertIsNone(voice.word_starts(None, "Bir iki"))
        self.assertIsNone(voice.word_starts({"characters": list("Bir iki")}, "Bir iki"))

    def test_audio_without_timings_still_plays(self) -> None:
        answer = mock.Mock(status_code=200)
        answer.json.return_value = {"audio_base64": base64.b64encode(MP3).decode(), "alignment": None}
        with mock.patch.dict(os.environ, VOICE_ENV), mock.patch("server.voice.requests.post", return_value=answer):
            speech = voice.speak("Merhaba.", "voice-f", "TR")
        self.assertEqual((speech.audio, speech.word_starts), (MP3, None))

    def test_a_failure_never_raises_and_never_shows_the_key(self) -> None:
        answer = mock.Mock(status_code=401, text="bad key test-key-123")
        with mock.patch.dict(os.environ, VOICE_ENV), mock.patch("server.voice.requests.post", return_value=answer):
            speech = voice.speak("Merhaba.", "voice-f", "TR")
        self.assertIsNone(speech.audio)
        self.assertIn("401", speech.error)
        self.assertNotIn("test-key-123", speech.error)

    def test_the_welcome_texts_come_from_the_page_with_the_persona_name(self) -> None:
        for language in voice.LANGUAGES:
            texts = voice.welcome_texts(language)
            self.assertEqual(set(texts), set(voice.WELCOME_KEYS), language)
            self.assertIn("{name}", texts["welcome.2"])
            self.assertNotIn("<", "".join(texts.values()))
        self.assertEqual(voice.persona_name("RU", "F"), "Айя")
        self.assertEqual(voice.DISPLAY_NAMES, main.DISPLAY_NAMES)

    def test_only_welcome_keys_become_file_names(self) -> None:
        path = voice.welcome_file(Path("/data"), "tr", "f", "welcome.2")
        self.assertEqual(path.as_posix(), "/data/voice/welcome/TR-F/welcome.2.mp3")
        with self.assertRaises(ValueError):
            voice.welcome_file(Path("/data"), "TR", "F", "../../secret")

    def test_making_the_welcome_skips_files_that_exist_and_counts_characters(self) -> None:
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, VOICE_ENV), \
                mock.patch("server.voice.speak", return_value=voice.Speech(audio=MP3)) as speak:
            report = voice.make_welcome(Path(folder), only="TR-F")
            self.assertEqual(speak.call_count, len(voice.WELCOME_KEYS))
            self.assertTrue(any("made 17" in line for line in report))
            self.assertIn("Elif", speak.call_args_list[1].args[0])  # welcome.2: "... Elif."
            again = voice.make_welcome(Path(folder), only="TR-F")
            self.assertEqual(speak.call_count, len(voice.WELCOME_KEYS))  # nothing sent the second time
            self.assertTrue(any("kept 17" in line for line in again))


class VoiceFaceRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            handle.write(f"{CODE},1,{INTERNAL_ID}\n")
        main.progress.set_consent(CODE, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "VCAD22", "ADMIN", display_name="Voice Admin")
        main.user_store.set_initial_password("VCAD22", "correct-horse-1", "correct-horse-1")
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": "VCAD22", "password": "correct-horse-1"})
        cls.person = TestClient(main.app)
        cls.person.post("/api/login", json={"code": CODE})
        waiting = cls.team.get("/api/team/overview").json()["waiting"]
        cls.team.post("/api/team/admit", json={"id": waiting[-1]["id"]})
        cls.robot = TestClient(main.app, client=("127.0.0.1", 50123))

    def setUp(self) -> None:
        self.saved = (monitor.check_later, monitor.check, main.chat_service.llm_client,
                      emotion.classify_later, voice.speak_later)
        monitor.check_later = lambda *args: _ready(_pass("participant"))
        monitor.check = lambda *args: _pass("agent")
        main.chat_service.llm_client = _Model()
        emotion.classify_later = lambda *args: _ready(emotion.Emotion(emotion="warm", reason="a greeting"))
        self.env = mock.patch.dict(os.environ, VOICE_ENV)
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        (monitor.check_later, monitor.check, main.chat_service.llm_client,
         emotion.classify_later, voice.speak_later) = self.saved

    def _send(self, text):
        return self.person.post("/api/participant/message", json={"text": text})

    def test_0_the_page_gets_the_drawn_face_not_more(self) -> None:
        info = self.person.get("/api/participant/session").json()
        self.assertEqual(info["avatar"], "F")  # a female persona: Dinara's face F (11 Dec)
        self.assertNotIn("gender", info)
        self.assertNotIn(INTERNAL_ID, json.dumps(info))

    def test_1_a_reply_comes_with_its_face_and_its_voice(self) -> None:
        sent = []
        voice.speak_later = lambda text, voice_id, language, gender: sent.append((text, voice_id, language, gender)) or _ready(
            voice.Speech(audio=MP3))
        answer = self._send("Merhaba.")
        self.assertEqual(answer.status_code, 200)
        body = answer.json()
        self.assertEqual(body["face"], "warm")
        self.assertEqual(body["voice"], 1)  # the reply is the second turn in the history
        # only the persona's words go to ElevenLabs, with the persona's voice and language; the
        # persona's gender decides the pitch it is levelled to
        self.assertEqual(sent, [("Hoş geldiniz.", "voice-f", "TR", "F")])

        self.assertEqual(body["turn"], 1)  # the page reports with it when the whole reply was shown
        audio = self.person.get("/api/participant/voice/1")
        self.assertEqual((audio.status_code, audio.headers["content-type"], audio.content), (200, "audio/mpeg", MP3))
        self.assertNotIn("x-word-starts", audio.headers)  # this stand-in voice came without timings
        # 6 Dec: never kept by the browser: /voice/1 of the next conversation in this browser is another reply
        self.assertEqual(audio.headers["cache-control"], "no-store")
        self.assertEqual(self.person.get("/api/participant/voice/7").status_code, 204)  # no such reply

        info = self.person.get("/api/participant/session").json()
        self.assertTrue(info["voice"])
        persona_lines = [line for line in info["history"] if line["who"] == "persona"]
        self.assertEqual(persona_lines[-1]["voice"], 1)  # after a reload the reply still has ▶

    def test_1a_the_word_timings_come_with_the_audio_and_the_page_reports_the_shown_reply(self) -> None:
        voice.speak_later = lambda *args: _ready(voice.Speech(audio=MP3, word_starts=[0.0, 0.4]))
        body = self._send("Bir mesaj.").json()
        audio = self.person.get(f"/api/participant/voice/{body['voice']}")
        self.assertEqual(audio.headers["x-word-starts"], "0.000,0.400")

        seen = self.person.post("/api/participant/reply-seen", json={"turn": body["turn"], "seconds": 3.2, "how": "voice"})
        self.assertEqual(seen.json()["result"], "ok")
        lines = [json.loads(line) for line in main.REPLY_SEEN_FILE.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({k: lines[-1][k] for k in ("participant_code", "turn", "shown_s", "how")},
                         {"participant_code": CODE, "turn": body["turn"], "shown_s": 3.2, "how": "voice"})
        for wrong in ({"turn": body["turn"], "seconds": 1, "how": "guess"}, {"turn": 99, "seconds": 1, "how": "pace"},
                      {"turn": body["turn"], "seconds": -1, "how": "pace"}):
            self.assertEqual(self.person.post("/api/participant/reply-seen", json=wrong).status_code, 400)
        self.assertEqual(TestClient(main.app).post("/api/participant/reply-seen",
                                                   json={"turn": 1, "seconds": 1, "how": "pace"}).status_code, 401)

    def test_1b_a_text_participant_has_no_voice(self) -> None:
        visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        typed = main.replace(visit.assignment, internal_id=INTERNAL_ID[:-1] + "T")
        saved = visit.assignment
        try:
            visit.assignment = typed
            config = visit.chat.config
            visit.chat = main.replace(visit.chat, config=main.replace(config, input_code="T"))
            self.assertIsNone(main._persona_voice(visit))
            self.assertEqual(self.person.get("/api/participant/welcome-voice/welcome.1").status_code, 204)
        finally:
            visit.assignment = saved
            visit.chat = main.replace(visit.chat, config=config)

    def test_2_another_browser_cannot_hear_it(self) -> None:
        stranger = TestClient(main.app)
        self.assertEqual(stranger.get("/api/participant/voice/1").status_code, 401)

    def test_3_a_failed_voice_means_text_only_and_one_problem_line(self) -> None:
        voice.speak_later = lambda *args: _ready(voice.Speech(audio=None, error="ElevenLabs answered 500"))
        index = self._send("İkinci mesaj.").json()["voice"]
        self.assertEqual(self.person.get(f"/api/participant/voice/{index}").status_code, 204)
        kinds = [p["kind"] for p in self.team.get("/api/team/overview").json()["problems"]]
        self.assertIn("voice_failed", kinds)
        self.assertFalse(self.person.get("/api/participant/session").json()["voice"])
        # from now on no sound is made in this session (the page has hidden the button)
        calls = []
        voice.speak_later = lambda *args: calls.append(args) or _ready(voice.Speech(audio=MP3))
        self.assertIsNone(self._send("Üçüncü mesaj.").json()["voice"])
        self.assertEqual(calls, [])

    def test_4_the_welcome_voice_is_served_only_for_known_messages(self) -> None:
        path = voice.welcome_file(main.DATA_DIR, "TR", "F", "welcome.1")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(MP3)
        main_visit = next(v for v in main.visits.values() if v.assignment.participant_code == CODE)
        main_visit.voice_failed_at = None  # the failure of the test before does not matter here
        found = self.person.get("/api/participant/welcome-voice/welcome.1")
        self.assertEqual((found.status_code, found.content), (200, MP3))
        self.assertEqual(found.headers["cache-control"], "no-store")  # the address names no voice or language
        self.assertEqual(self.person.get("/api/participant/welcome-voice/welcome.2").status_code, 204)  # no file
        self.assertIn(self.person.get("/api/participant/welcome-voice/..%2F..%2Fusers").status_code, (204, 404))
        self.assertEqual(self.person.get("/api/participant/welcome-voice/welcome.99").status_code, 204)

    def test_5_the_robot_door_is_open_only_on_this_machine(self) -> None:
        self.assertEqual(self.person.get("/api/robot/events").status_code, 403)
        events = self.robot.get("/api/robot/events").json()["events"]
        kinds = {event["kind"] for event in events}
        self.assertTrue({"thinking", "reply_shown"} <= kinds)
        text = repr(events)
        for secret in (CODE, INTERNAL_ID, "Merhaba", "İkinci", "EXP"):
            self.assertNotIn(secret, text)  # no code, no internal ID, no participant's message, no condition
        self.assertIn("Hoş geldiniz", text)  # the persona's own words: the robot may say them
        session = events[-1]["session"]
        self.assertEqual(self.robot.post("/api/robot/face", json={"session": session, "face": "angry"}).status_code, 400)
        self.assertEqual(self.robot.post("/api/robot/face", json={"session": "nobody", "face": "warm"}).status_code, 404)
        self.assertEqual(self.robot.post("/api/robot/face", json={"session": session, "face": "warm"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
