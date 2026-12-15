"""Tests: the token count includes the cached prompt, and a refusal is a clear error. No network.

The model's answer is a stand-in object with the same fields as the SDK's answer.
"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cbt_chat.llm_client import AnthropicChatClient, ModelRefusalError, OpenAIChatClient
from cbt_chat.logger import CSV_COLUMNS, log_turn_telemetry
from cbt_chat.protocol import parse_conversation_id

CONFIG = parse_conversation_id("P001-S1-A-EN-SUP-F-CL-T")
GPT_CONFIG = parse_conversation_id("P001-S1-A-EN-SUP-F-GP-T")


def _anthropic_client(answer):
    """A stand-in for anthropic.Anthropic: messages.create returns the given answer."""
    return SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: answer))


def _openai_client(answer):
    return SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: answer))


class AnthropicTokenTests(unittest.TestCase):
    def test_cached_parts_count_as_input(self) -> None:
        answer = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Hello.")],
            stop_reason="end_turn",
            usage=SimpleNamespace(
                input_tokens=40, cache_read_input_tokens=12000, cache_creation_input_tokens=0, output_tokens=25
            ),
        )
        reply = AnthropicChatClient(client=_anthropic_client(answer)).generate_reply(CONFIG, [], "Hi")
        self.assertEqual(reply.input_tokens, 12040)
        self.assertEqual(reply.cache_read_tokens, 12000)
        self.assertEqual(reply.cache_write_tokens, 0)
        self.assertEqual(reply.total_tokens, 12065)

    def test_a_refusal_is_an_error_with_its_category(self) -> None:
        answer = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="I can")],  # a partial reply is never used
            stop_reason="refusal",
            stop_details=SimpleNamespace(category="self_harm", explanation="test explanation"),
            usage=SimpleNamespace(input_tokens=10, output_tokens=2),
        )
        with self.assertRaises(ModelRefusalError) as caught:
            AnthropicChatClient(client=_anthropic_client(answer)).generate_reply(CONFIG, [], "Hi")
        self.assertEqual(caught.exception.category, "self_harm")
        self.assertIn("test explanation", str(caught.exception))

    def test_a_refusal_without_details_still_says_so(self) -> None:
        answer = SimpleNamespace(content=[], stop_reason="refusal", usage=None)
        with self.assertRaises(ModelRefusalError) as caught:
            AnthropicChatClient(client=_anthropic_client(answer)).generate_reply(CONFIG, [], "Hi")
        self.assertIn("no reason given", str(caught.exception))


class OpenAITests(unittest.TestCase):
    def test_cached_tokens_are_reported(self) -> None:
        answer = SimpleNamespace(
            output_text="Hello.",
            output=[],
            status="completed",
            usage=SimpleNamespace(
                input_tokens=12040,
                input_tokens_details=SimpleNamespace(cached_tokens=11900),
                output_tokens=25,
                output_tokens_details=SimpleNamespace(reasoning_tokens=0),
                total_tokens=12065,
            ),
        )
        reply = OpenAIChatClient(client=_openai_client(answer)).generate_reply(GPT_CONFIG, [], "Hi")
        self.assertEqual((reply.input_tokens, reply.cache_read_tokens), (12040, 11900))

    def test_a_refusal_part_is_an_error(self) -> None:
        answer = SimpleNamespace(
            output_text="",
            output=[SimpleNamespace(type="message", content=[SimpleNamespace(type="refusal", refusal="I can't help.")])],
            status="completed",
            usage=None,
        )
        with self.assertRaises(ModelRefusalError) as caught:
            OpenAIChatClient(client=_openai_client(answer)).generate_reply(GPT_CONFIG, [], "Hi")
        self.assertIn("I can't help.", str(caught.exception))


class TelemetryFileTests(unittest.TestCase):
    def test_new_columns_and_an_old_file_set_aside(self) -> None:
        answer = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Hello.")],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=40, cache_read_input_tokens=12000, cache_creation_input_tokens=0, output_tokens=25),
        )
        reply = AnthropicChatClient(client=_anthropic_client(answer)).generate_reply(CONFIG, [], "Hi")
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp)
            (logs / "all_turns.csv").write_text("conversation_id,input_tokens\nX,40\n", encoding="utf-8")
            log_turn_telemetry(CONFIG, 1, "Hi", reply, logs)
            rows = list(csv.DictReader((logs / "all_turns.csv").open(encoding="utf-8")))
            self.assertEqual(list(rows[0].keys()), CSV_COLUMNS)
            self.assertEqual(rows[0]["cache_read_tokens"], "12000")
            self.assertEqual(len(list(logs.glob("all_turns_old_columns_*.csv"))), 1)


if __name__ == "__main__":
    unittest.main()
