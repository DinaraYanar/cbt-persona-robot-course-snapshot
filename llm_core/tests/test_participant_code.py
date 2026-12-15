"""Tests: one participant has one code, and the blind transcript shows no participant code.

These tests need only the core package: no chat window, no API keys, no network.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cbt_chat.llm_client import ReplyResult
from cbt_chat.service import ChatSessionService

TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
CONVERSATION_ID = "P001-S1-A-EN-SUP-F-CL-T"
LOGIN_CODE = "R8TZ2P"


class FakeLLMClient:
    """Stands in for the model: always the same short reply."""

    def generate_reply(self, config, history, user_message) -> ReplyResult:
        return ReplyResult(
            text="A short reply.",
            time_sent="2026-11-27T10:00:00.000+03:00",
            time_received="2026-11-27T10:00:01.000+03:00",
            latency_s=1.0,
            latency_ms=1000.0,
            input_tokens=10,
            output_tokens=5,
            thinking_tokens=0,
            total_tokens=15,
            finish_reason="end_turn",
            model_id=config.model.model_id,
        )


def _one_turn(data_dir: Path, participant_code: str | None):
    service = ChatSessionService(
        llm_client=FakeLLMClient(), hmac_secret=TEST_SECRET, data_dir=data_dir
    )
    state = service.start_session(CONVERSATION_ID, participant_code=participant_code)
    state, _metric, _reply = service.send_turn(state, "Hello.")
    return service, state


class OneParticipantOneCodeTests(unittest.TestCase):
    def test_login_code_is_the_participant_code_in_the_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            _service, state = _one_turn(data_dir, LOGIN_CODE)

            self.assertEqual(state.external_participant_code, LOGIN_CODE)
            transcript = (data_dir / "transcripts" / f"{CONVERSATION_ID}.txt").read_text(encoding="utf-8")
            self.assertIn(f"EXTERNAL_PARTICIPANT_CODE: {LOGIN_CODE}", transcript)
            self.assertNotIn("EXTERNAL_PARTICIPANT_CODE: P-", transcript)

    def test_keybook_maps_the_login_code_back_to_the_participant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            service, _state = _one_turn(data_dir, LOGIN_CODE)

            self.assertEqual(service.keybook.reverse_lookup(LOGIN_CODE), "P001")
            keybook = json.loads((data_dir / "logs" / "id_keybook.json").read_text(encoding="utf-8"))
            self.assertEqual(list(keybook["participants"]), [LOGIN_CODE])

    def test_without_a_given_code_a_code_is_still_computed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _service, state = _one_turn(Path(tmp), None)
            # 6 characters of the code alphabet, no prefix (Sudenaz's format, 27 Nov)
            self.assertRegex(state.external_participant_code, r"^[A-HJ-NP-Z2-9]{6}$")
            self.assertRegex(state.external_transcript_code, r"^TS-[A-HJ-NP-Z2-9]{6}$")


class BlindTranscriptTests(unittest.TestCase):
    def test_blind_copy_has_no_participant_code_and_no_session_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            _service, state = _one_turn(data_dir, LOGIN_CODE)

            blind_path = data_dir / "transcripts" / "blind" / f"{state.external_transcript_code}.txt"
            blind = blind_path.read_text(encoding="utf-8")

            self.assertIn(f"TRANSCRIPT_CODE: {state.external_transcript_code}", blind)
            self.assertIn("USER: Hello.", blind)
            self.assertIn("AGENT: A short reply.", blind)
            for hidden in (LOGIN_CODE, "PARTICIPANT", "SESSION", "P001", CONVERSATION_ID,
                           "SUP", "Supporter", "Eliza", "claude", "Female"):
                self.assertNotIn(hidden, blind, hidden)

    def test_everything_is_written_under_the_data_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            service, _state = _one_turn(data_dir, LOGIN_CODE)
            for folder in (service.transcripts_dir, service.logs_dir, service.backup_dir):
                self.assertTrue(str(folder).startswith(str(data_dir)), folder)


if __name__ == "__main__":
    unittest.main()
