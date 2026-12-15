"""The Summarizer never reads a reply the participant did not see (Dinara, 13 Dec 2026)."""
from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import main  # noqa: E402


class SummaryTurnsTests(unittest.TestCase):
    def test_hidden_reply_left_out(self) -> None:
        turns = [{"role": "user", "content": "I have a deadline."},
                 {"role": "assistant", "content": "Let us look at it."},
                 {"role": "user", "content": "I don't want to live any more."},
                 {"role": "assistant", "content": "Please call 112 now; here are emergency contacts."}]
        visit = SimpleNamespace(not_shown={3})
        kept = main._summary_turns(visit, turns)
        self.assertEqual([t["content"] for t in kept],
                         ["I have a deadline.", "Let us look at it.", "I don't want to live any more."])
        self.assertIs(kept[2], turns[2])  # the same dicts: the ratings keep their message numbers


if __name__ == "__main__":
    unittest.main()
