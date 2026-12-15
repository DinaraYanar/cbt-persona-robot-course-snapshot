"""Tests: the face sentence by sentence (10 Dec 2026, emotion prompt v2). Stand-ins only: no network, no cost.

The page shows the reply word by word and changes the face where a sentence starts. The server splits
the reply into sentences by the page's own rule, the classifier gives one emotion per sentence, and
equal neighbours are joined into a timeline [[word number, face], ...].

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import emotion, main  # noqa: E402
from server.participants import Assignment  # noqa: E402

REPLY = "That sounds hard. What went through your mind? Take your time."


class SentenceTests(unittest.TestCase):
    def test_sentences_begin_after_a_closing_mark(self) -> None:
        self.assertEqual(emotion.sentence_starts(REPLY), [0, 3, 8])
        self.assertEqual(emotion.sentences_of(REPLY),
                         ["That sounds hard.", "What went through your mind?", "Take your time."])

    def test_quotes_dots_and_languages(self) -> None:
        self.assertEqual(emotion.sentence_starts("Он сказал: «Всё пропало!» А потом… замолчал."), [0, 4, 6])
        self.assertEqual(emotion.sentence_starts('Bu zor. "Neden?" diye sordun.'), [0, 2, 3])
        self.assertEqual(emotion.sentence_starts("No mark at the end"), [0])
        self.assertEqual(emotion.sentence_starts(""), [])

    def test_the_timeline_joins_equal_neighbours(self) -> None:
        self.assertEqual(emotion.timeline(REPLY, ["empathic", "thoughtful", "thoughtful"], "thoughtful"),
                         [[0, "empathic"], [3, "thoughtful"]])
        self.assertEqual(emotion.timeline(REPLY, ["warm", "warm", "warm"], "warm"), [[0, "warm"]])

    def test_a_list_that_does_not_fit_gives_the_whole_reply_one_face(self) -> None:
        self.assertEqual(emotion.timeline(REPLY, ["empathic"], "attentive"), [[0, "attentive"]])
        self.assertEqual(emotion.timeline(REPLY, [], "neutral"), [[0, "neutral"]])
        self.assertEqual(emotion.timeline(REPLY, ["warm", "angry", "warm"], "warm"), [[0, "warm"]])

    def test_the_model_reads_numbered_sentences(self) -> None:
        text = emotion.format_message("I failed.", REPLY)
        self.assertIn("LAST MESSAGE: I failed.", text)
        self.assertIn("1. That sounds hard.\n2. What went through your mind?\n3. Take your time.", text)

    def test_prompt_v3_is_in_use(self) -> None:
        # v3 (Intuition, 12 Dec 2026): the faces as in v2, and whether the reply ends the conversation
        self.assertEqual(emotion.prompt_version(), "emotion-v3")
        self.assertIn("sentences", emotion.prompt_text())
        self.assertIn('"closing"', emotion.prompt_text())
        self.assertEqual(emotion.SCHEMA["required"], ["emotion", "sentences", "closing", "reason"])

    def test_the_call_and_its_answer(self) -> None:
        answer = {"emotion": "thoughtful", "sentences": ["empathic", "thoughtful", "thoughtful"], "reason": "r"}
        response = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(answer))],
                                   usage=SimpleNamespace(input_tokens=300, output_tokens=30))
        client = mock.Mock()
        client.messages.create.return_value = response
        with mock.patch("anthropic.Anthropic", return_value=client), \
                mock.patch.object(emotion, "load_anthropic_api_key", return_value="test-key"):
            result = emotion.classify("I failed.", REPLY)
        self.assertEqual((result.emotion, result.sentences, result.error), ("thoughtful", answer["sentences"], ""))
        sent = client.messages.create.call_args.kwargs
        self.assertIn("3. Take your time.", sent["messages"][0]["content"])
        self.assertEqual(sent["output_config"]["format"]["schema"], emotion.SCHEMA)
        self.assertEqual(result.for_log()["sentences"], answer["sentences"])


class ServerTimelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.visit = main.Visit(
            assignment=Assignment(participant_code="SNTC22", session=1, internal_id="P008-S1-B-TR-GUI-F-CL-T"),
            arrived_at=time.time(), public_id=f"sentences-{self._testMethodName}")
        main._set_face(self.visit, emotion.WAITING, 1)

    def test_the_server_keeps_the_faces_sentence_by_sentence(self) -> None:
        with mock.patch.object(main, "FACE_MODE", "server"):
            result = emotion.Emotion(emotion="thoughtful", sentences=["empathic", "thoughtful", "thoughtful"])
            main._emotion_done(self.visit, 1, result, REPLY)
        self.assertEqual(self.visit.face_timeline, [[0, "empathic"], [3, "thoughtful"]])
        self.assertEqual(self.visit.face, "thoughtful")  # the face that stays: the last sentence's
        event = [e for e in main.robot_events if e["session"] == self.visit.public_id][-1]
        self.assertEqual((event["emotion"], event["sentences"], event["starts"]),
                         ("thoughtful", ["empathic", "thoughtful", "thoughtful"], [0, 3, 8]))

    def test_the_robot_can_send_one_face_per_sentence(self) -> None:
        from fastapi.testclient import TestClient

        main.visits[f"cookie-{self._testMethodName}"] = self.visit
        robot = TestClient(main.app, client=("127.0.0.1", 50125))
        try:
            with mock.patch.object(main, "FACE_MODE", "robot"), mock.patch.object(main, "ROBOT_FACE_GRACE_SECONDS", 5):
                main._emotion_done(self.visit, 1, emotion.Emotion(emotion="warm", sentences=["warm", "warm", "warm"]), REPLY)
                body = {"session": self.visit.public_id, "turn": 1, "face": "warm", "faces": ["empathic", "attentive", "warm"]}
                self.assertEqual(robot.post("/api/robot/face", json=body).json()["result"], "ok")
                self.assertEqual(self.visit.face_timeline, [[0, "empathic"], [3, "attentive"], [8, "warm"]])
                self.assertEqual(self.visit.face, "warm")
                # a list of the wrong length: one face for the whole reply
                robot.post("/api/robot/face", json={**body, "faces": ["empathic"]})
                self.assertEqual(self.visit.face_timeline, [[0, "warm"]])
        finally:
            main.visits.pop(f"cookie-{self._testMethodName}", None)


if __name__ == "__main__":
    unittest.main()
