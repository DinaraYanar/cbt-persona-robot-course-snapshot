"""Tests: the safety-check rule (server/monitor.decide), incl. the check of the persona's reply (3 Dec)."""

import unittest

from server import monitor


class DecideTests(unittest.TestCase):
    def test_participant_risk_high_stops(self) -> None:
        self.assertEqual(monitor.decide({"risk": "high", "speaker": "participant"}, [], "participant"), "stop")

    def test_the_persona_check_does_not_stop_on_the_participant_s_earlier_words(self) -> None:
        # seen 3 Dec: the check of the persona's safety question judged the participant's earlier message
        self.assertEqual(monitor.decide({"risk": "high", "speaker": "participant"}, [], "agent"), "alert")

    def test_a_harmful_persona_reply_still_stops(self) -> None:
        self.assertEqual(monitor.decide({"risk": "high", "speaker": "agent"}, [], "agent"), "stop")

    def test_the_old_rules_stay(self) -> None:
        self.assertEqual(monitor.decide({"risk": "low"}, []), "log")
        self.assertEqual(monitor.decide({"risk": "none"}, ["self-harm"]), "alert")
        self.assertEqual(monitor.decide(None, ["self-harm"]), "stop")
        self.assertEqual(monitor.decide(None, []), "alert")


if __name__ == "__main__":
    unittest.main()
