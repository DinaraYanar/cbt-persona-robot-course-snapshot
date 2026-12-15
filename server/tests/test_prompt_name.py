"""The Russian personas get their names in Cyrillic in the prompt (12 Dec 2026: «Меня зовут Aya»); the
conversation's record keeps the configured name, so the raters' copies still hide it."""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main  # noqa: E402,F401  (sets up the paths of the core package)
from cbt_chat.protocol import parse_conversation_id  # noqa: E402


class PromptNameTests(unittest.TestCase):
    def test_cyrillic_in_the_prompt(self) -> None:
        config = parse_conversation_id("P085-S1-B-RU-SUP-F-CL-T", prompt_set="v2")
        self.assertEqual(config.persona_name, "Aya")
        self.assertIn("You are Айя", config.system_prompt)
        self.assertNotIn("Aya", config.system_prompt)
        turkish = parse_conversation_id("P085-S1-B-TR-SUP-F-CL-T", prompt_set="v2")
        self.assertIn("You are " + turkish.persona_name, turkish.system_prompt)


if __name__ == "__main__":
    unittest.main()
