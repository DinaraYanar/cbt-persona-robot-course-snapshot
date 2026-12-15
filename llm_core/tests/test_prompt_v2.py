"""The v2 prompt assembler (prompts/v2: template + personality + style cues + phrase bank + language).

The real prompts/v2/template.txt still has an empty <safety> block, so these tests use a copy of the
folder with a stand-in safety text; one test checks that the empty block is refused.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cbt_chat import protocol
from cbt_chat.protocol import ProtocolError, parse_conversation_id

REPO = Path(__file__).resolve().parents[2]
V2 = REPO / "prompts" / "v2"
SAFETY_STAND_IN = "<safety>\nSTAND-IN SAFETY TEXT FOR TESTS\n</safety>"


class PromptV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="prompts-v2-test-"))
        shutil.copytree(V2, cls.tmp / "v2test", ignore=shutil.ignore_patterns("export", "cut.py"))
        template = cls.tmp / "v2test" / "template.txt"
        text = template.read_text(encoding="utf-8")
        # the block is the tag on its own line (the word <safety> also appears in <priorities>)
        start = text.index("\n<safety>\n") + 1
        end = text.index("\n</safety>", start) + len("\n</safety>")
        template.write_text(text[:start] + SAFETY_STAND_IN + text[end:], encoding="utf-8")
        # CBT_PROMPTS names a folder next to the configured one (prompts/v1): point it at the copy
        cls.env = mock.patch.dict(os.environ, {"CBT_PROMPTS": str(cls.tmp / "v2test")})
        cls.env.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def build(self, conversation_id: str, summaries: str | None = None):
        return parse_conversation_id(conversation_id, previous_session_summaries=summaries)

    def test_every_slot_is_filled(self) -> None:
        config = self.build("P013-S1-A-EN-SUP-F-CL-T")
        prompt = config.system_prompt
        self.assertNotRegex(prompt, r"\{[A-Z_]+\}")
        self.assertIn("You are Eliza, an AI conversation partner.", prompt)
        self.assertIn("STAND-IN SAFETY TEXT FOR TESTS", prompt)
        self.assertIn("<session_number>1</session_number>", prompt)
        self.assertIn("None: this is the first session", prompt)
        self.assertIn("Extraversion: high", prompt)  # SUP personality
        self.assertIn("Reply only in English", prompt)

    def test_style_cues_shared_first_then_own(self) -> None:
        cues = self.build("P013-S1-A-EN-GUI-M-CL-T").prompt_blocks["style_cues"].split("\n")
        self.assertEqual(cues[0], "Shared by every persona:")
        self.assertEqual(cues[1], "Tone: Calm, steady and consistent; never defensive.")
        own = cues.index("Your own style:")
        self.assertEqual(cues[own + 1], "Tone: Straightforward and matter-of-fact; not cold, only economical.")
        # empty cells are left out: the shared column has no "Images and metaphors"
        self.assertFalse(any(line.startswith("Images and metaphors") for line in cues[1:own]))
        self.assertTrue(any(line.startswith("EN: contractions") for line in cues))

    def test_an_english_only_row_is_left_out_in_other_languages(self) -> None:
        cues = self.build("P013-S1-A-TR-GUI-M-CL-T").prompt_blocks["style_cues"]
        self.assertNotIn("EN: contractions", cues)

    def test_examples_one_per_move_in_the_session_language(self) -> None:
        config = self.build("P013-S1-A-RU-EXP-X-CL-T")
        lines = config.prompt_blocks["examples"].split("\n")
        self.assertEqual(len(lines), 10)
        self.assertTrue(lines[0].startswith('Plan at the start: "'))
        self.assertRegex(config.prompt_blocks["examples"], "[а-яё]")
        self.assertNotRegex(config.prompt_blocks["examples"], r"\[\d+\]")
        self.assertEqual(len(config.example_numbers), 10)
        self.assertTrue(all(1 <= n <= 40 for n in config.example_numbers))  # EXP's numbers

    def test_the_close_depends_on_the_session(self) -> None:
        s1 = self.build("P013-S1-A-EN-GUI-F-CL-T")
        s3 = self.build("P013-S3-A-EN-GUI-F-CL-T", summaries="Session 1: ... Session 2: ...")
        self.assertNotEqual(s1.example_numbers[-1], 120)
        self.assertEqual(s3.example_numbers[-1], 120)  # the "(Session 3)" variant
        self.assertNotIn("(Session 3)", s3.system_prompt)

    def test_the_same_session_always_gets_the_same_variants(self) -> None:
        first = self.build("P013-S1-A-EN-SUP-F-CL-T")
        again = self.build("P013-S1-A-EN-SUP-F-CL-T")
        self.assertEqual(first.example_numbers, again.example_numbers)
        others = {self.build(f"P{n:03d}-S1-A-EN-SUP-F-CL-T").example_numbers for n in range(1, 30)}
        self.assertGreater(len(others), 1)  # but different participants get different ones

    def test_the_character_block_for_the_tracker(self) -> None:
        character = self.build("P013-S1-A-EN-EXP-F-CL-T").prompt_blocks["character"]
        self.assertTrue(character.startswith("<personality>"))
        self.assertTrue(character.endswith("</examples>"))
        self.assertIn("<style_cues>", character)

    def test_the_empty_safety_block_is_refused(self) -> None:
        empty = self.tmp / "v2empty"
        shutil.copytree(self.tmp / "v2test", empty)
        template = empty / "template.txt"
        text = template.read_text(encoding="utf-8")
        template.write_text(text.replace(SAFETY_STAND_IN, "<safety>\n[ ]\n</safety>"), encoding="utf-8")
        with mock.patch.dict(os.environ, {"CBT_PROMPTS": str(empty)}):
            with self.assertRaises(ProtocolError) as caught:
                self.build("P013-S1-A-EN-SUP-F-CL-T")
        self.assertIn("<safety>", str(caught.exception))

    def test_the_real_set_builds(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_PROMPTS": str(V2)}):
            config = self.build("P013-S1-A-TR-GUI-X-CL-T")
        self.assertIn("Watch for risk in every message", config.system_prompt)
        self.assertNotRegex(config.system_prompt, r"\{[A-Z_]+\}")


if __name__ == "__main__":
    unittest.main()
