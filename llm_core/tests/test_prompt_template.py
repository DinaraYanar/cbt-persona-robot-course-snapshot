"""Tests for prompt assembly from a template with slots (prompt set v1 and later).

These tests need only the core package: no chat window, no API keys, no network.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from cbt_chat.protocol import (
    DEFAULT_PROJECT_ROOT,
    FIRST_SESSION_SUMMARY,
    TEMPLATE_SLOT_PATTERN,
    ProtocolError,
    _fill_template,
    load_protocol_config,
    parse_conversation_id,
)

LANGUAGES = ("TR", "EN", "RU")
CHARACTERS = ("EXP", "SUP", "GUI")
GENDERS = ("F", "M", "X")


def _prompts_dir() -> Path:
    cfg = load_protocol_config(DEFAULT_PROJECT_ROOT)
    return (DEFAULT_PROJECT_ROOT / cfg["prompts_dir"]).resolve()


class RealPromptSetTests(unittest.TestCase):
    """The prompt set that protocol_config.json points to."""

    def test_prompt_set_has_a_template_and_all_blocks(self) -> None:
        prompts = _prompts_dir()
        self.assertTrue((prompts / "template.txt").is_file(), prompts)
        for code in CHARACTERS:
            self.assertTrue((prompts / "characters" / f"{code}.txt").is_file())
        for code in LANGUAGES:
            self.assertTrue((prompts / "languages" / f"{code}.txt").is_file())
        for lang in LANGUAGES:
            for gender in GENDERS:
                self.assertTrue((prompts / "names" / f"{lang}_{gender}.txt").is_file())

    def test_all_27_personas_assemble_with_no_slot_left(self) -> None:
        prompts = _prompts_dir()
        for lang in LANGUAGES:
            for char in CHARACTERS:
                for gender in GENDERS:
                    with self.subTest(lang=lang, char=char, gender=gender):
                        cfg = parse_conversation_id(f"P001-S1-A-{lang}-{char}-{gender}-CL-T")
                        prompt = cfg.system_prompt
                        self.assertEqual(TEMPLATE_SLOT_PATTERN.findall(prompt), [])
                        self.assertTrue(prompt.startswith(f"<role>\nYou are {cfg.persona_name},"))
                        self.assertIn("This is session 1 with this user", prompt)
                        self.assertIn(FIRST_SESSION_SUMMARY, prompt)
                        for folder, name in (
                            ("characters", f"{char}.txt"),
                            ("languages", f"{lang}.txt"),
                            ("names", f"{lang}_{gender}.txt"),
                        ):
                            block = (prompts / folder / name).read_text(encoding="utf-8").strip()
                            self.assertIn(block, prompt)

    def test_only_the_slots_change_between_two_personas(self) -> None:
        """Everything outside the slots is the same text for every persona."""
        template = (_prompts_dir() / "template.txt").read_text(encoding="utf-8").strip()
        fixed_parts = [part for part in TEMPLATE_SLOT_PATTERN.split(template)[::2] if part.strip()]
        for conversation_id in ("P001-S1-A-EN-EXP-F-CL-T", "P002-S1-A-RU-GUI-X-GP-T"):
            prompt = parse_conversation_id(conversation_id).system_prompt
            for part in fixed_parts:
                self.assertIn(part, prompt)

    def test_english_male_persona_is_talos(self) -> None:
        cfg = parse_conversation_id("P001-S1-A-EN-SUP-M-CL-T")
        self.assertEqual(cfg.persona_name, "Talos")
        self.assertIn("You are Talos.", cfg.system_prompt)

    def test_session_two_needs_the_previous_summary(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_conversation_id("P001-S2-A-EN-SUP-F-CL-T")

        summary = "SESSION 1 SUMMARY\nGoal: speak up once in class."
        cfg = parse_conversation_id(
            "P001-S2-A-EN-SUP-F-CL-T", previous_session_summaries=summary
        )
        self.assertIn("This is session 2 with this user", cfg.system_prompt)
        self.assertIn(summary, cfg.system_prompt)
        self.assertNotIn(FIRST_SESSION_SUMMARY, cfg.system_prompt)
        self.assertNotIn("SESSION CONTEXT", cfg.system_prompt)

    def test_braces_inside_a_summary_are_left_alone(self) -> None:
        summary = "The user wrote {LANGUAGE} as a joke."
        cfg = parse_conversation_id(
            "P001-S2-A-EN-SUP-F-CL-T", previous_session_summaries=summary
        )
        self.assertIn(summary, cfg.system_prompt)


class FillTemplateTests(unittest.TestCase):
    def test_fills_every_slot(self) -> None:
        self.assertEqual(_fill_template("Hi {NAME}, {NAME}!", {"NAME": "Eliza"}), "Hi Eliza, Eliza!")

    def test_slot_without_value_is_an_error(self) -> None:
        with self.assertRaises(ProtocolError):
            _fill_template("Hi {NAME} in {LANGUAGE}", {"NAME": "Eliza"})

    def test_value_without_slot_is_an_error(self) -> None:
        with self.assertRaises(ProtocolError):
            _fill_template("Hi {NAME}", {"NAME": "Eliza", "LANGUAGE": "EN"})


class OldPromptSetStillWorksTests(unittest.TestCase):
    """A prompt folder without template.txt is still joined the old way."""

    def test_four_blocks_are_joined_in_the_old_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(DEFAULT_PROJECT_ROOT / "protocol_config.json", root / "protocol_config.json")
            cfg_text = (root / "protocol_config.json").read_text(encoding="utf-8")
            (root / "protocol_config.json").write_text(
                cfg_text.replace('"../prompts/v1"', '"Prompts"'), encoding="utf-8"
            )
            prompts = root / "Prompts"
            for folder in ("characters", "languages", "names"):
                (prompts / folder).mkdir(parents=True)
            (prompts / "core.txt").write_text("CORE_BLOCK", encoding="utf-8")
            (prompts / "characters" / "GUI.txt").write_text("CHARACTER_BLOCK", encoding="utf-8")
            (prompts / "languages" / "TR.txt").write_text("LANGUAGE_BLOCK", encoding="utf-8")
            (prompts / "names" / "TR_F.txt").write_text("NAME_BLOCK", encoding="utf-8")

            cfg = parse_conversation_id("M112-S2-A-TR-GUI-F-CL-V", project_root=root)
            prompt = cfg.system_prompt
            self.assertTrue(
                prompt.index("CORE_BLOCK")
                < prompt.index("CHARACTER_BLOCK")
                < prompt.index("LANGUAGE_BLOCK")
                < prompt.index("NAME_BLOCK")
            )
            self.assertIn("SESSION 2 OF 3", prompt)


if __name__ == "__main__":
    unittest.main()
