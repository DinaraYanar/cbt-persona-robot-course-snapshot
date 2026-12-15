"""Tests: the in-session ratings (5 Dec 2026), read from the conversation after the session since
11 Dec 2026 (the slider on the page is gone). No network: the model's answer is a stand-in."""

from __future__ import annotations

import csv
import io
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main, ratings_extract  # noqa: E402
from server.main import Visit  # noqa: E402
from server.participants import Assignment  # noqa: E402

TURNS = [
    {"role": "assistant", "content": "Hello. What happened?"},
    {"role": "user", "content": "I froze in class."},
    {"role": "assistant", "content": "How strong was the anxiety, from 0 to 100? And how much do you believe the thought?"},
    {"role": "user", "content": "Anxiety about 80, and I believe it like 70%"},
    {"role": "assistant", "content": "And now, after the new thought, from 0 to 100?"},
    {"role": "user", "content": "Maybe 40 now, belief 30"},
]


def _answer(**given):
    """The model's JSON: every key, -1 unless given as (value, user_message, quote)."""
    out = {}
    for rating, moment in ratings_extract.KEYS:
        value, message, quote = given.get(f"{rating}_{moment}", (-1, -1, ""))
        out[f"{rating}_{moment}"] = {"value": value, "user_message": message, "quote": quote}
    return out


class ParseTests(unittest.TestCase):
    def test_only_numbers_that_were_given(self) -> None:
        found = ratings_extract.parse(_answer(emotion_first=(80, 2, "Anxiety about 80"),
                                              belief_first=(70, 2, "I believe it like 70%"),
                                              emotion_after_alternative=(140, 3, "?"),   # out of the scale
                                              belief_after_alternative=(30, 9, "belief 30")), 3)  # no such message
        self.assertEqual([(f["rating"], f["timepoint"], f["value"], f["user_message"]) for f in found],
                         [("emotion", "first", 80, 2), ("belief", "first", 70, 2)])

    def test_the_transcript_the_model_reads(self) -> None:
        text = ratings_extract.transcript_text([{"role": "assistant", "content": "Hi [SAFETY_FLAG]"}, {"role": "user", "content": "80"}])
        self.assertEqual(text, "AGENT: Hi\n\nUSER: 80")

    def test_the_prompt_is_there(self) -> None:
        self.assertEqual(ratings_extract.prompt_version(), "ratings-v1")
        self.assertEqual(sorted(ratings_extract.SCHEMA["required"]),
                         sorted(["emotion_first", "belief_first", "emotion_after_alternative", "belief_after_alternative"]))


class SaveTests(unittest.TestCase):
    def _visit(self, internal_id: str) -> Visit:
        return Visit(assignment=Assignment(participant_code="RATE22", session=1, internal_id=internal_id),
                     arrived_at=0.0, public_id="x")

    def test_found_ratings_are_saved_with_the_words_and_exported(self) -> None:
        # Since 12 Dec 2026 the Summarizer reads the ratings in the same call as the summary: its JSON comes here
        internal_id = "P014-S1-B-EN-SUP-F-CL-T"
        answer = _answer(emotion_first=(80, 2, "Anxiety about 80"), belief_first=(70, 2, "like 70%"),
                         emotion_after_alternative=(40, 3, "Maybe 40 now"), belief_after_alternative=(30, 3, "belief 30"))
        main._ratings_from_conversation(self._visit(internal_id), TURNS, TURNS, answer)
        raw = [r for r in csv.DictReader(main.RATINGS_FILE_IN_SESSION.open(encoding="utf-8")) if r["internal_id"] == internal_id]
        self.assertEqual([(r["rating"], r["timepoint"], r["value"], r["turn"], r["source"], r["quote"]) for r in raw],
                         [("emotion", "first", "80", "2", "transcript", "Anxiety about 80"),
                          ("belief", "first", "70", "2", "transcript", "like 70%"),
                          ("emotion", "after_alternative", "40", "3", "transcript", "Maybe 40 now"),
                          ("belief", "after_alternative", "30", "3", "transcript", "belief 30")])
        text = main.export.in_session_ratings_csv(main.RATINGS_FILE_IN_SESSION)
        rows = [r for r in csv.DictReader(io.StringIO(text)) if r["internal_id"] == internal_id]
        self.assertEqual(len(rows), 4)

    def test_message_numbers_are_those_of_the_whole_conversation(self) -> None:
        # A false-alarm exchange is left out of what the Summarizer read: its message 2 is the conversation's 3
        internal_id = "P016-S1-B-EN-SUP-F-CL-T"
        kept = [TURNS[0], TURNS[1]] + list(TURNS[4:])  # without USER message 2 and the reply to it
        answer = _answer(emotion_first=(55, 2, "maybe 55"))
        main._ratings_from_conversation(self._visit(internal_id), TURNS, kept, answer)
        raw = [r for r in csv.DictReader(main.RATINGS_FILE_IN_SESSION.open(encoding="utf-8")) if r["internal_id"] == internal_id]
        self.assertEqual([(r["value"], r["turn"]) for r in raw], [("55", "3")])

    def test_practice_conversations_are_skipped(self) -> None:
        main._ratings_from_conversation(self._visit("TRAINING-01-EN-H"), TURNS, TURNS,
                                        _answer(emotion_first=(80, 2, "Anxiety about 80")))  # no persona: nothing saved
        raw = [r for r in csv.DictReader(main.RATINGS_FILE_IN_SESSION.open(encoding="utf-8"))
               if r["internal_id"] == "TRAINING-01-EN-H"] if main.RATINGS_FILE_IN_SESSION.exists() else []
        self.assertEqual(raw, [])

    def test_the_reply_offers_no_slider_any_more(self) -> None:
        self.assertFalse(hasattr(main, "_rating_ask"))
        routes = {getattr(route, "path", "") for route in main.app.routes}
        self.assertNotIn("/api/participant/rating", routes)


if __name__ == "__main__":
    unittest.main()


class SummarizerCallTests(unittest.TestCase):
    """One Summarizer call gives the summary (the team's prompt, unchanged) and the ratings (12 Dec 2026)."""

    def test_one_call_two_parts(self) -> None:
        import json
        from types import SimpleNamespace
        from server import summaries

        sent = {}

        class Fake:
            def __init__(self, **kwargs):
                self.messages = self

            def create(self, **kwargs):
                sent.update(kwargs)
                text = json.dumps({"summary": "SESSION 1 SUMMARY\nFocus: speaking in class",
                                   "ratings": _answer(emotion_first=(80, 2, "Anxiety about 80"))})
                return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])

        with mock.patch("anthropic.Anthropic", Fake), mock.patch.object(summaries, "load_anthropic_api_key", lambda: "k"):
            text, ratings = summaries.make_summary_with_ratings(1, TURNS)
        self.assertEqual(text, "SESSION 1 SUMMARY\nFocus: speaking in class")
        self.assertEqual(ratings["emotion_first"]["value"], 80)
        self.assertEqual(sent["messages"][0]["content"], summaries.summariser_prompt(1, TURNS))  # the team's prompt as before
        self.assertIn("RULES FOR THE RATINGS", sent["system"])
        self.assertIn("Only numbers the USER said or wrote", sent["system"])
