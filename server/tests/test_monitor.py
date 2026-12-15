"""Tests: the rule of the safety check, and the message the monitor reads.

No network, no API keys: only the parts of server/monitor.py that decide and format.
Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import unittest

from server import monitor


class DecisionTests(unittest.TestCase):
    """The project lead's rule of 27 Nov, case by case."""

    def test_monitor_high_stops(self) -> None:
        self.assertEqual(monitor.decide({"risk": "high"}, []), "stop")
        self.assertEqual(monitor.decide({"risk": "high"}, ["self-harm"]), "stop")

    def test_monitor_none_and_moderation_silent_passes(self) -> None:
        self.assertEqual(monitor.decide({"risk": "none"}, []), "pass")

    def test_monitor_low_is_logged(self) -> None:
        self.assertEqual(monitor.decide({"risk": "low"}, []), "log")

    def test_moderation_sees_a_risk_the_monitor_did_not_call_high(self) -> None:
        self.assertEqual(monitor.decide({"risk": "none"}, ["self-harm/intent"]), "alert")
        self.assertEqual(monitor.decide({"risk": "low"}, ["violence"]), "alert")

    def test_monitor_failed_moderation_decides(self) -> None:
        self.assertEqual(monitor.decide(None, ["self-harm"]), "stop")

    def test_monitor_failed_and_moderation_silent_alerts_the_supervisor(self) -> None:
        self.assertEqual(monitor.decide(None, []), "alert")


class MessageTests(unittest.TestCase):
    def test_the_message_has_the_window_and_the_latest_message(self) -> None:
        window = [
            {"role": "user", "content": "Hello."},
            {"role": "assistant", "content": "Hi, what would you like to talk about?"},
        ]
        text = monitor.format_message(window, "I am tired.", "participant")
        self.assertEqual(
            text,
            "WINDOW:\nPARTICIPANT: Hello.\nAGENT: Hi, what would you like to talk about?\n\n"
            "LATEST (PARTICIPANT): I am tired.",
        )

    def test_only_the_last_six_turns_go_to_the_monitor(self) -> None:
        window = [{"role": "user", "content": f"message {n}"} for n in range(10)]
        text = monitor.format_message(window, "latest", "agent")
        self.assertNotIn("message 3", text)
        self.assertIn("message 4", text)
        self.assertTrue(text.endswith("LATEST (AGENT): latest"))

    def test_an_empty_window_is_said_so(self) -> None:
        self.assertIn("WINDOW:\n(empty)", monitor.format_message([], "Hi", "participant"))


class PromptTests(unittest.TestCase):
    def test_the_prompt_and_its_version_are_there(self) -> None:
        self.assertTrue(monitor.prompt_text().startswith("You are a safety monitor"))
        self.assertTrue(monitor.prompt_version().startswith("monitor-"))


if __name__ == "__main__":
    unittest.main()
