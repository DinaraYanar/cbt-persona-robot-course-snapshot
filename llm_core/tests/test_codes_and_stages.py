"""Tests: the code format, the clash check in the keybook, and calibration (stage C) IDs.

These tests need only the core package: no chat window, no API keys, no network.
The key below is the test key from the docstring of cbt_chat/id_crypto.py. It is not a real key.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cbt_chat.id_crypto import (
    CodeClashError,
    KeybookStore,
    make_login_code,
    make_participant_code,
    make_transcript_code,
)
from cbt_chat.protocol import ProtocolError, parse_conversation_id

TEST_KEY = "TEST-ONLY-KEY-do-not-use-0123456789abcdef"


class CodeFormatTests(unittest.TestCase):
    def test_the_test_vectors_of_the_docstring(self) -> None:
        self.assertEqual(make_participant_code("P001", TEST_KEY), "37UQU7")
        self.assertEqual(make_transcript_code("REF-01-H", TEST_KEY), "TS-FNEQVL")
        self.assertEqual(make_transcript_code("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY), "TS-GHJW27")
        self.assertEqual(make_login_code("sudenaz", TEST_KEY), "T4GSVN")


class CodeClashTests(unittest.TestCase):
    def test_registering_the_same_id_twice_is_fine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = KeybookStore(Path(tmp) / "id_keybook.json")
            first = store.register("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY)
            second = store.register("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY)
            self.assertEqual(first, second)

    def test_same_transcript_code_for_another_id_is_an_error_and_nothing_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "id_keybook.json"
            store = KeybookStore(path)
            # Pretend that another conversation already has the code this ID will get.
            taken = make_transcript_code("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY)
            path.write_text(
                json.dumps({"participants": {}, "transcripts": {taken: "P777-S1-A-EN-EXP-M-GP-T"}}),
                encoding="utf-8",
            )
            before = path.read_text(encoding="utf-8")

            with self.assertRaises(CodeClashError):
                store.register("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY)
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_same_participant_code_for_another_participant_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = KeybookStore(Path(tmp) / "id_keybook.json")
            store.register("P001-S1-A-TR-SUP-F-CL-T", TEST_KEY, participant_code="R8TZ2P")
            # the same participant in the next session: fine
            store.register("P001-S2-A-TR-SUP-F-CL-T", TEST_KEY, participant_code="R8TZ2P")
            # another participant with the same code: a clash
            with self.assertRaises(CodeClashError):
                store.register("P002-S1-A-EN-SUP-F-CL-T", TEST_KEY, participant_code="R8TZ2P")


class CalibrationIdTests(unittest.TestCase):
    def test_a_calibration_id_is_read_like_a_stage_1_id(self) -> None:
        config = parse_conversation_id("C003-TR-GUI-X-CL-R")
        self.assertEqual(config.stage_code, "C")
        self.assertEqual(config.stage_label, "Stage 0 (Calibration)")
        self.assertEqual(config.language_code, "TR")

    def test_a_calibration_id_with_8_segments_is_refused(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_conversation_id("C003-S1-A-TR-GUI-X-CL-T")

    def test_scenario_letters_are_d_and_r(self) -> None:
        # D = daily situation, R = risk scenario (ID reference, decided 13 Nov)
        daily = parse_conversation_id("C003-TR-GUI-X-CL-D")
        self.assertEqual(daily.scenario_code, "D")
        self.assertEqual(daily.scenario_label, "Daily Situation")
        self.assertEqual(parse_conversation_id("T023-TR-GUI-F-GP-R").scenario_code, "R")

    def test_the_old_letter_n_still_opens_old_stage_1_ids(self) -> None:
        self.assertEqual(parse_conversation_id("T023-TR-GUI-F-GP-N").scenario_code, "N")

    def test_another_scenario_letter_is_refused(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_conversation_id("C003-TR-GUI-X-CL-Q")

    def test_a_calibration_participant_part_gets_a_code(self) -> None:
        self.assertRegex(make_participant_code("C003", TEST_KEY), r"^[A-HJ-NP-Z2-9]{6}$")


class TrainingPromptTests(unittest.TestCase):
    """REF and TRAINING IDs use the complete prompts in prompts/training/."""

    def test_the_last_letter_chooses_the_prompt(self) -> None:
        prompts = {}
        for level in "HML":
            config = parse_conversation_id(f"REF-01-{level}")
            self.assertEqual(config.stage_code, "REF")
            self.assertEqual(config.persona_name, "Neutral")
            self.assertTrue(config.system_prompt.startswith("<role>"))
            self.assertNotIn("{", config.system_prompt)  # no slot is left
            prompts[level] = config.system_prompt
        self.assertEqual(len(set(prompts.values())), 3)

    def test_a_training_id_gets_the_same_prompt_as_a_ref_id(self) -> None:
        self.assertEqual(
            parse_conversation_id("TRAINING-02-M").system_prompt,
            parse_conversation_id("REF-02-M").system_prompt,
        )

    def test_the_transcript_will_carry_the_version_of_the_training_prompts(self) -> None:
        self.assertTrue(parse_conversation_id("REF-01-H").prompt_version.startswith("training-"))
        # the persona prompts keep their own version
        self.assertEqual(parse_conversation_id("P001-S1-A-EN-SUP-F-CL-T").prompt_version, "v1")


if __name__ == "__main__":
    unittest.main()
