"""Personal data out of every copy of a session (Dinara, 12 Dec 2026): the Summarizer lists it, the server
replaces it with labels; the log of it never holds the text."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import redaction  # noqa: E402

ID = "P083-S1-B-TR-SUP-F-CL-T"
ITEMS = [{"message": 3, "text": "Ahmet Yılmaz", "kind": "name"}, {"message": 3, "text": "Ahmet", "kind": "name"},
         {"message": 5, "text": "0532 123 45 67", "kind": "phone"}, {"message": 5, "text": "Иван", "kind": "name"}]


class RedactionTests(unittest.TestCase):
    def test_every_copy(self) -> None:
        data = Path(tempfile.mkdtemp())
        transcripts, summaries, logs = data / "transcripts", data / "summaries", data / "logs"
        for folder in (transcripts / "blind", summaries, logs, data / "debug", data / "answers"):
            folder.mkdir(parents=True, exist_ok=True)
        said = "Benim adım Ahmet Yılmaz, numaram 0532 123 45 67. Ahmet'in kardeşi Иван. Ahmetcan başka biri."
        (transcripts / f"{ID}.txt").write_text("CONVERSATION_ID: " + ID + "\n\nUSER: " + said + "\n", encoding="utf-8")
        (transcripts / "blind" / "TS-ABC123.txt").write_text("USER: " + said + "\n", encoding="utf-8")
        (summaries / f"{ID}.txt").write_text("Ahmet talked about a presentation.", encoding="utf-8")
        (logs / "all_turns.jsonl").write_text(json.dumps({"conversation_id": ID, "user_message": said}) + "\n"
                                              + json.dumps({"conversation_id": "OTHER", "user_message": "Ahmet"}) + "\n", encoding="utf-8")
        (logs / "all_turns.csv").write_text("conversation_id,user_message\n" + ID + ",\"" + said + "\"\nOTHER,Ahmet\n", encoding="utf-8")
        (logs / "monitor_verdicts.jsonl").write_text(json.dumps({"internal_id": ID, "monitor": {"evidence": said}}, ensure_ascii=True) + "\n", encoding="utf-8")
        (data / "answers" / "in_session_ratings.csv").write_text("internal_id,words\n" + ID + ",Ahmet felt 80\n", encoding="utf-8")

        changed = redaction.redact_session(data, ID, "TS-ABC123", ITEMS, summaries, transcripts)
        self.assertGreater(changed, 0)
        transcript = (transcripts / f"{ID}.txt").read_text(encoding="utf-8")
        self.assertIn("Benim adım [NAME], numaram [PHONE]. [NAME]'in kardeşi [NAME]. Ahmetcan başka biri.", transcript)
        self.assertNotIn("Yılmaz", (transcripts / "blind" / "TS-ABC123.txt").read_text(encoding="utf-8"))
        self.assertEqual((summaries / f"{ID}.txt").read_text(encoding="utf-8"), "[NAME] talked about a presentation.")
        lines = (logs / "all_turns.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertNotIn("Ahmet Yılmaz", lines[0])
        self.assertIn("Ahmet", lines[1])  # another session stays as it was
        self.assertIn("OTHER,Ahmet", (logs / "all_turns.csv").read_text(encoding="utf-8"))
        self.assertNotIn("0532", (logs / "all_turns.csv").read_text(encoding="utf-8"))
        self.assertNotIn("Yılmaz", (logs / "monitor_verdicts.jsonl").read_text(encoding="utf-8"))  # also when stored escaped
        self.assertIn("[NAME] felt 80", (data / "answers" / "in_session_ratings.csv").read_text(encoding="utf-8"))
        record = (logs / "redactions.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("Ahmet", record)
        self.assertEqual(json.loads(record)["kinds"], ["name", "phone"])

    def test_the_summarizer_lists_it(self) -> None:
        from unittest import mock
        from server import summaries

        class Block:
            type = "text"
            text = json.dumps({"summary": "The user talked about a talk.", "ratings": {},
                               "personal_data": [{"message": 1, "text": "Ahmet", "kind": "name"}]})

        class Fake:
            def __init__(self, **kwargs):
                self.messages = self

            def create(self, **kwargs):
                self.kwargs = kwargs
                return type("R", (), {"stop_reason": "end_turn", "content": [Block()]})()

        with mock.patch("anthropic.Anthropic", Fake), mock.patch.object(summaries, "load_anthropic_api_key", lambda: "k"):
            text, ratings, personal = summaries.make_summary_ratings_personal(1, [{"role": "user", "content": "Ben Ahmet."},
                                                                                {"role": "assistant", "content": "Merhaba."}])
        self.assertEqual(personal, [{"message": 1, "text": "Ahmet", "kind": "name"}])
        self.assertIn("Personal data", summaries.COMBINED_SYSTEM)


if __name__ == "__main__":
    unittest.main()
