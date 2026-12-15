"""Unit and integration tests for the CBT Persona Chat System."""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from app import (
    APP_CSS,
    GENDER_OPTIONS,
    MODEL_OPTIONS,
    STAGE_OPTIONS,
    SelectionState,
    _format_selection_preview,
    _format_session_banner,
    _format_telemetry_line,
    build_app,
)
from cbt_chat.id_crypto import (
    ALPHABET,
    CODE_LENGTH,
    KeybookStore,
    MissingHmacSecretError,
    TRANSCRIPT_PREFIX,
    make_login_code,
    make_participant_code,
    make_transcript_code,
    reverse_lookup_participant,
    reverse_lookup_transcript,
)
from cbt_chat.llm_client import (
    AnthropicChatClient,
    LLMCallError,
    MissingApiKeyError,
    MultiProviderLLMClient,
    OpenAIChatClient,
    sanitize_error_message,
)
from cbt_chat.protocol import (
    DEFAULT_PROJECT_ROOT,
    ProtocolError,
    build_conversation_id,
    get_persona_name,
    next_trial_id,
    parse_conversation_id,
)
from cbt_chat.service import ChatSessionService

TEST_HMAC_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


class FakeOpenAIResponses:
    """Mock for openai.OpenAI.responses."""

    def __init__(self, reply_text: str = "Merhaba, ben Elif. Bugun ne uzerine konusmak istersiniz?") -> None:
        self.reply_text = reply_text
        self.calls: list[dict] = []
        self.raise_error: Exception | None = None

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.raise_error is not None:
            raise self.raise_error
        return SimpleNamespace(
            output_text=self.reply_text,
            status="completed",
            incomplete_details=None,
            usage=SimpleNamespace(
                input_tokens=320,
                output_tokens=64,
                output_tokens_details=SimpleNamespace(reasoning_tokens=16),
                total_tokens=384,
            ),
        )


class FakeOpenAIClient:
    """Mock root OpenAI client."""

    def __init__(self, responses: FakeOpenAIResponses) -> None:
        self.responses = responses


class FakeAnthropicMessages:
    """Mock for anthropic.Anthropic.messages."""

    def __init__(self, reply_text: str = "Merhaba, ben Elif. Bugun nasilsiniz?") -> None:
        self.reply_text = reply_text
        self.calls: list[dict] = []
        self.raise_error: Exception | None = None

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.raise_error is not None:
            raise self.raise_error
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply_text)],
            stop_reason="end_turn",
            usage=SimpleNamespace(
                input_tokens=410,
                output_tokens=55,
            ),
        )


class FakeAnthropicClient:
    """Mock root Anthropic client."""

    def __init__(self, messages: FakeAnthropicMessages) -> None:
        self.messages = messages


def _copy_project_assets(tmp_dir: Path) -> Path:
    """Copy Prompts and protocol_config.json into a temporary project root."""
    import json

    cfg = json.loads((DEFAULT_PROJECT_ROOT / "protocol_config.json").read_text(encoding="utf-8"))
    cfg["prompts_dir"] = "Prompts"
    cfg["neutral_prompts_dir"] = "Prompts"
    (tmp_dir / "protocol_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    shutil.copytree(DEFAULT_PROJECT_ROOT / "Prompts", tmp_dir / "Prompts")
    return tmp_dir


class ProtocolAndPromptTests(unittest.TestCase):
    """Verify Stage 1 (6-part) & Pilot/Main (8-part) ID parsing and prompt assembly."""

    def test_parse_main_and_pilot_eight_part_ids(self) -> None:
        cfg_main = parse_conversation_id(
            "m112-s2-a-tr-sup-x-cl-v",
            previous_session_summaries="Session 1 summary.",
        )
        self.assertEqual(cfg_main.conversation_id, "M112-S2-A-TR-SUP-X-CL-V")
        self.assertEqual(cfg_main.stage_code, "M")
        self.assertEqual(cfg_main.trial_id, "M112")
        self.assertEqual(cfg_main.participant_number, "112")
        self.assertEqual(cfg_main.session_number, 2)
        self.assertEqual(cfg_main.plan_code, "A")
        self.assertEqual(cfg_main.language_code, "TR")
        self.assertEqual(cfg_main.character_code, "SUP")
        self.assertEqual(cfg_main.gender_code, "X")
        self.assertEqual(cfg_main.persona_name, "Deniz")
        self.assertEqual(cfg_main.model.code, "CL")
        self.assertEqual(cfg_main.model.model_id, "claude-sonnet-5-5")
        self.assertEqual(cfg_main.input_code, "V")
        self.assertIsNone(cfg_main.scenario_code)
        self.assertIn("Session 1 summary.", cfg_main.system_prompt)

        cfg_pilot = parse_conversation_id("P001-S1-B-EN-EXP-F-GP-T")
        self.assertEqual(cfg_pilot.stage_code, "P")
        self.assertEqual(cfg_pilot.plan_code, "B")
        self.assertEqual(cfg_pilot.persona_name, "Eliza")
        self.assertEqual(cfg_pilot.model.model_id, "gpt-6.1-sol")
        self.assertEqual(cfg_pilot.input_code, "T")

    def test_parse_stage1_six_part_id_and_block_order(self) -> None:
        cfg_gp = parse_conversation_id("t023-tr-gui-f-gp-r")
        self.assertEqual(cfg_gp.conversation_id, "T023-TR-GUI-F-GP-R")
        self.assertEqual(cfg_gp.stage_code, "T")
        self.assertEqual(cfg_gp.trial_id, "T023")
        self.assertEqual(cfg_gp.language_code, "TR")
        self.assertEqual(cfg_gp.character_code, "GUI")
        self.assertEqual(cfg_gp.character_label, "Guide")
        self.assertEqual(cfg_gp.gender_code, "F")
        self.assertEqual(cfg_gp.persona_name, "Elif")
        self.assertEqual(cfg_gp.model.code, "GP")
        self.assertEqual(cfg_gp.model.provider, "openai")
        self.assertEqual(cfg_gp.model.model_id, "gpt-6.1-sol")
        self.assertEqual(cfg_gp.scenario_code, "R")
        self.assertEqual(cfg_gp.session_number, 1)
        self.assertEqual(cfg_gp.prompt_version, "v1")

        self.assertIn("template", cfg_gp.prompt_blocks)
        self.assertIn(cfg_gp.prompt_blocks["character"], cfg_gp.system_prompt)
        self.assertIn(cfg_gp.prompt_blocks["language"], cfg_gp.system_prompt)
        self.assertIn(cfg_gp.prompt_blocks["name"], cfg_gp.system_prompt)

    def test_all_nine_persona_names_map_correctly(self) -> None:
        expected = {
            ("TR", "F"): "Elif",
            ("TR", "M"): "Evren",
            ("TR", "X"): "Deniz",
            ("EN", "F"): "Eliza",
            ("EN", "M"): "Talos",
            ("EN", "X"): "River",
            ("RU", "F"): "Aya",
            ("RU", "M"): "Arman",
            ("RU", "X"): "Nur",
        }
        for (lang, gender), expected_name in expected.items():
            cfg = parse_conversation_id(f"T001-{lang}-EXP-{gender}-CL-N")
            self.assertEqual(cfg.persona_name, expected_name)
            self.assertEqual(cfg.model.model_id, "claude-sonnet-5-5")

        # Legacy A alias still resolves to X cleanly
        cfg_alias = parse_conversation_id("T001-TR-EXP-A-CL-N")
        self.assertEqual(cfg_alias.gender_code, "X")
        self.assertEqual(cfg_alias.persona_name, "Deniz")

    def test_rejects_invalid_and_legacy_model_ids(self) -> None:
        bad_ids = [
            "",
            "T023-TR-GUI",
            "../.env-TR-GUI-F-GP-R",
            "T23-TR-GUI-F-GP-R",          # must be 3 digits
            "M12-S1-A-TR-GUI-F-GP-T",     # must be 3 digits
            "X001-S1-A-TR-GUI-F-GP-T",    # invalid stage
            "M112-TR-GUI-F-GP-R",         # M requires 8 parts
            "T023-S1-A-TR-GUI-F-GP-T",    # T cannot use 8 parts
            "M112-S2-C-TR-SUP-X-CL-V",    # invalid plan C
            "M112-S2-A-TR-SUP-X-CL-Z",    # invalid input Z
            "T023-DE-GUI-F-GP-R",
            "T023-TR-XYZ-F-GP-R",
            "T023-TR-GUI-Z-GP-R",
            "T023-TR-GUI-F-GPT-R",        # legacy model rejected
            "T023-TR-GUI-F-SNT-R",        # legacy model rejected
            "T023-TR-GUI-F-GP-Z",
        ]
        for bad in bad_ids:
            with self.subTest(bad_id=bad):
                with self.assertRaises(ProtocolError):
                    parse_conversation_id(bad)

    def test_auto_id_generation_across_stages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            transcripts = root / "transcripts"
            backups = root / "logs" / "backups"
            transcripts.mkdir(parents=True, exist_ok=True)
            backups.mkdir(parents=True, exist_ok=True)

            self.assertEqual(next_trial_id(transcripts, backups, prefix="T"), "T001")
            self.assertEqual(next_trial_id(transcripts, backups, prefix="P"), "P001")
            self.assertEqual(next_trial_id(transcripts, backups, prefix="M"), "M001")

            (transcripts / "T023-TR-GUI-F-GP-R.txt").write_text("dummy", encoding="utf-8")
            (transcripts / "M112-S1-A-TR-SUP-X-CL-V.txt").write_text("dummy", encoding="utf-8")
            self.assertEqual(next_trial_id(transcripts, backups, prefix="T"), "T024")
            self.assertEqual(next_trial_id(transcripts, backups, prefix="M"), "M113")

            auto_main = build_conversation_id(
                trial_id="M113",
                session_number=2,
                plan_code="A",
                language_code="tr",
                character_code="sup",
                gender_code="x",
                model_code="cl",
                input_code="v",
                project_root=root,
            )
            self.assertEqual(auto_main, "M113-S2-A-TR-SUP-X-CL-V")
            self.assertEqual(get_persona_name("TR", "X", project_root=root), "Deniz")

            sel = SelectionState(
                stage_code="M",
                trial_id="M113",
                session_code="S2",
                plan_code="A",
                language_code="TR",
                character_code="SUP",
                gender_code="X",
                model_code="CL",
                input_code="V",
            )
            self.assertEqual(sel.generated_id(project_root=root), "M113-S2-A-TR-SUP-X-CL-V")
            preview = _format_selection_preview(sel, project_root=root)
            self.assertIn("Deniz", preview)
            self.assertIn("M113-S2-A-TR-SUP-X-CL-V", preview)


class HmacPseudonymizationTests(unittest.TestCase):
    """Verify keyed HMAC codes and reverse lookup functions."""

    def test_hmac_codes_and_reverse_lookup(self) -> None:
        key_a = "secret-key-alpha"
        key_b = "secret-key-beta"

        p_code = make_participant_code("M112", key_a)
        t_code = make_transcript_code("M112-S2-A-TR-SUP-X-CL-V", key_a)
        self.assertEqual(len(p_code), CODE_LENGTH)
        self.assertTrue(all(ch in ALPHABET for ch in p_code))
        self.assertTrue(t_code.startswith(TRANSCRIPT_PREFIX))
        t_body = t_code[len(TRANSCRIPT_PREFIX) :]
        self.assertEqual(len(t_body), CODE_LENGTH)
        self.assertTrue(all(ch in ALPHABET for ch in t_body))

        # Deterministic for same key, distinct for different secret keys
        self.assertEqual(p_code, make_participant_code("m112", key_a))
        self.assertNotEqual(p_code, make_participant_code("M112", key_b))
        self.assertNotEqual(t_code, make_transcript_code("M112-S2-A-TR-SUP-X-CL-V", key_b))

        # Candidate reverse lookup works only with matching secret key
        p_candidates = [f"M{i:03d}" for i in range(100, 120)]
        self.assertEqual(reverse_lookup_participant(p_code, p_candidates, key_a), "M112")
        self.assertIsNone(reverse_lookup_participant(p_code, p_candidates, key_b))

        t_candidates = [
            "M111-S2-A-TR-SUP-X-CL-V",
            "M112-S2-A-TR-SUP-X-CL-V",
            "M112-S2-A-TR-GUI-X-CL-V",
        ]
        self.assertEqual(
            reverse_lookup_transcript(t_code, t_candidates, key_a),
            "M112-S2-A-TR-SUP-X-CL-V",
        )
        self.assertEqual(
            reverse_lookup_transcript(t_body, t_candidates, key_a),
            "M112-S2-A-TR-SUP-X-CL-V",
        )
        self.assertIsNone(reverse_lookup_transcript(t_code, t_candidates, key_b))

        # Persistent keybook reverse lookup
        with tempfile.TemporaryDirectory() as tmp:
            store = KeybookStore(Path(tmp) / "id_keybook.json")
            reg_p, reg_t = store.register("M112-S2-A-TR-SUP-X-CL-V", key_a)
            self.assertEqual(reg_p, p_code)
            self.assertEqual(reg_t, t_code)
            self.assertEqual(store.reverse_lookup(reg_p), "M112")
            self.assertEqual(store.reverse_lookup(reg_t), "M112-S2-A-TR-SUP-X-CL-V")
            self.assertEqual(store.reverse_lookup(reg_t[len(TRANSCRIPT_PREFIX) :]), "M112-S2-A-TR-SUP-X-CL-V")
            self.assertIsNone(store.reverse_lookup("TS-222222"))

    def test_hmac_test_vectors_and_login_codes(self) -> None:
        test_key = "TEST-ONLY-KEY-do-not-use-0123456789abcdef"
        self.assertEqual(make_participant_code("P001", test_key), "37UQU7")
        self.assertEqual(make_transcript_code("REF-01-H", test_key), "TS-FNEQVL")
        self.assertEqual(make_transcript_code("T001-TR-EXP-F-CL-D", test_key), "TS-XEDECL")
        self.assertEqual(make_transcript_code("P001-S1-A-TR-SUP-F-CL-T", test_key), "TS-GHJW27")
        self.assertEqual(make_login_code("sudenaz", test_key), "T4GSVN")

    def test_missing_hmac_secret_raises(self) -> None:
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            (root / ".env").write_text("HMAC_SECRET_KEY=your_hmac_secret_key_here\n", encoding="utf-8")
            with patch.dict(os.environ, {"HMAC_SECRET_KEY": "", "CBT_HMAC_KEY": ""}):
                svc = ChatSessionService(project_root=root)
                with self.assertRaises(MissingHmacSecretError):
                    svc.start_session("M112-S2-A-TR-SUP-X-CL-V")


class SessionTelemetryAndSecurityTests(unittest.TestCase):
    """Verify OpenAI & Anthropic routing, time tag, blind export, telemetry, and key safety."""

    def test_main_study_session_saves_internal_and_blind_transcripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            fake_openai = FakeOpenAIResponses()
            fake_anthropic = FakeAnthropicMessages()
            router = MultiProviderLLMClient(
                project_root=root,
                openai_client=OpenAIChatClient(
                    project_root=root, client=FakeOpenAIClient(fake_openai)
                ),
                anthropic_client=AnthropicChatClient(
                    project_root=root, client=FakeAnthropicClient(fake_anthropic)
                ),
            )
            service = ChatSessionService(
                project_root=root,
                llm_client=router,
                hmac_secret=TEST_HMAC_SECRET,
            )

            state = service.start_session("M112-S2-A-TR-SUP-X-CL-V")
            self.assertEqual(len(state.external_participant_code), CODE_LENGTH)
            self.assertTrue(state.external_transcript_code.startswith(TRANSCRIPT_PREFIX))
            self.assertEqual(
                service.keybook.reverse_lookup(state.external_transcript_code),
                "M112-S2-A-TR-SUP-X-CL-V",
            )

            eight_min_ago = (datetime.now().astimezone() - timedelta(minutes=8, seconds=10)).isoformat(
                timespec="seconds"
            )
            state.started_at = eight_min_ago

            state, metric1, _ = service.send_turn(state, "Merhaba, kendimi gergin hissediyorum.")
            service.end_session(state)

            self.assertEqual(metric1["external_participant_code"], state.external_participant_code)
            self.assertEqual(metric1["external_transcript_code"], state.external_transcript_code)
            self.assertEqual(
                fake_anthropic.calls[0]["system"],
                [{"type": "text", "text": state.config.system_prompt, "cache_control": {"type": "ephemeral"}}],
            )
            self.assertIn("<time>8 min</time>", fake_anthropic.calls[0]["messages"][-1]["content"])

            internal_text = (root / "transcripts" / "M112-S2-A-TR-SUP-X-CL-V.txt").read_text(
                encoding="utf-8"
            )
            self.assertIn("EXTERNAL_PARTICIPANT_CODE: " + state.external_participant_code, internal_text)
            self.assertIn("USER: Merhaba, kendimi gergin hissediyorum.", internal_text)
            self.assertNotIn("<time>", internal_text)

            blind_path = root / "transcripts" / "blind" / f"{state.external_transcript_code}.txt"
            self.assertTrue(blind_path.exists())
            blind_text = blind_path.read_text(encoding="utf-8")
            self.assertIn(state.external_transcript_code, blind_text)
            self.assertIn("USER: Merhaba, kendimi gergin hissediyorum.", blind_text)
            # Blind CTRS transcript must never leak condition labels
            for leaked_token in ("M112", "SUP", "CL", "Deniz", "<time>"):
                self.assertNotIn(leaked_token, blind_text)

    def test_openai_gpt_session_saves_transcript_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            fake_responses = FakeOpenAIResponses()
            fake_anthropic = FakeAnthropicMessages()
            router = MultiProviderLLMClient(
                project_root=root,
                openai_client=OpenAIChatClient(
                    project_root=root, client=FakeOpenAIClient(fake_responses)
                ),
                anthropic_client=AnthropicChatClient(
                    project_root=root, client=FakeAnthropicClient(fake_anthropic)
                ),
            )
            service = ChatSessionService(
                project_root=root,
                llm_client=router,
                hmac_secret=TEST_HMAC_SECRET,
            )

            state = service.start_session("T023-TR-GUI-F-GP-R")
            self.assertTrue((root / "transcripts" / "T023-TR-GUI-F-GP-R.txt").exists())

            state, metric1, _ = service.send_turn(state, "Merhaba, sinav stresim var.")
            self.assertEqual(metric1["turn_index"], 1)
            self.assertEqual(metric1["model_id"], "gpt-6.1-sol")
            self.assertEqual(metric1["input_tokens"], 320)
            self.assertEqual(metric1["output_tokens"], 64)
            self.assertEqual(metric1["thinking_tokens"], 16)
            self.assertEqual(metric1["user_chars"], len("Merhaba, sinav stresim var."))

            eight_min_ago = (datetime.now().astimezone() - timedelta(minutes=8, seconds=15)).isoformat(
                timespec="seconds"
            )
            state.started_at = eight_min_ago

            fake_responses.reply_text = "Bu durumda hissettiginiz ana duygu nedir?"
            state, _, _ = service.send_turn(state, "Anladim, devam edelim.")
            service.end_session(state)

            self.assertEqual(len(fake_anthropic.calls), 0)
            self.assertEqual(len(fake_responses.calls), 2)
            self.assertIn("<time>0 min</time>", fake_responses.calls[0]["input"][-1]["content"])
            second_call = fake_responses.calls[1]
            self.assertIn("<time>8 min</time>", second_call["input"][-1]["content"])
            self.assertEqual(second_call["model"], "gpt-6.1-sol")
            self.assertEqual(second_call["max_output_tokens"], 2000)
            self.assertEqual(second_call["reasoning"], {"effort": "low"})
            self.assertNotIn("temperature", second_call)
            self.assertNotIn("top_p", second_call)
            self.assertNotIn("<time>", state.history[0]["content"])
            self.assertNotIn("<time>", state.history[2]["content"])

            transcript = (root / "transcripts" / "T023-TR-GUI-F-GP-R.txt").read_text(encoding="utf-8")
            self.assertIn("CONVERSATION_ID: T023-TR-GUI-F-GP-R", transcript)
            self.assertIn("USER: Merhaba, sinav stresim var.", transcript)
            self.assertNotIn("CLIENT:", transcript)
            self.assertNotIn("<time>", transcript)

            csv_path = root / "logs" / "all_turns.csv"
            with csv_path.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["user_chars"], str(len("Merhaba, sinav stresim var.")))

            state_new = service.start_session("T023-TR-GUI-F-GP-R")
            self.assertIsNotNone(state_new.backup_path)
            self.assertTrue(state_new.backup_path.exists())

    def test_missing_keys_raise_safe_error_and_redact_secrets(self) -> None:
        openai_leaked = "401 Incorrect API key provided: sk-proj-DummyOpenAISecret1234567890"
        self.assertNotIn("sk-proj-DummyOpenAISecret", sanitize_error_message(openai_leaked))

        anthropic_leaked = "401 Unauthorized for x-api-key: sk-ant-api03-FakeSecretValue123456"
        self.assertNotIn("sk-ant-api03", sanitize_error_message(anthropic_leaked))

        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            (root / ".env").write_text(
                "OPENAI_API_KEY=your_openai_api_key_here\n"
                "ANTHROPIC_API_KEY=your_anthropic_api_key_here\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": ""}):
                openai_llm = OpenAIChatClient(project_root=root)
                cfg_gp = parse_conversation_id("T023-TR-GUI-F-GP-R", project_root=root)
                with self.assertRaises(MissingApiKeyError):
                    openai_llm.generate_reply(cfg_gp, [], "Hello")

                claude_llm = AnthropicChatClient(project_root=root)
                cfg_cl = parse_conversation_id("M112-S2-A-TR-SUP-X-CL-V", project_root=root)
                with self.assertRaises(MissingApiKeyError):
                    claude_llm.generate_reply(cfg_cl, [], "Merhaba")

        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            fake_responses = FakeOpenAIResponses()
            fake_responses.raise_error = RuntimeError("Bearer sk-proj-LeakAttempt1234567890")
            openai_llm = OpenAIChatClient(
                project_root=root, client=FakeOpenAIClient(fake_responses)
            )
            cfg_gp = parse_conversation_id("T023-TR-GUI-F-GP-R", project_root=root)
            with self.assertRaises(LLMCallError) as ctx:
                openai_llm.generate_reply(cfg_gp, [], "Hello")
            self.assertNotIn("LeakAttempt", str(ctx.exception))


class GradioAppTests(unittest.TestCase):
    """Smoke-test Gradio Blocks assembly and UI formatting helpers."""

    def test_gradio_blocks_builds(self) -> None:
        demo = build_app()
        self.assertIsNotNone(demo)
        self.assertEqual([code for code, _ in STAGE_OPTIONS], ["T", "P", "M"])
        self.assertEqual([code for code, _ in GENDER_OPTIONS], ["F", "M", "X"])
        self.assertEqual([code for code, _ in MODEL_OPTIONS], ["GP", "CL"])
        self.assertIn("var(--block-background-fill)", APP_CSS)

    def test_ui_formatters_omit_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_project_assets(Path(tmp))
            fake_responses = FakeOpenAIResponses()
            router = MultiProviderLLMClient(
                project_root=root,
                openai_client=OpenAIChatClient(
                    project_root=root, client=FakeOpenAIClient(fake_responses)
                ),
            )
            service = ChatSessionService(
                project_root=root,
                llm_client=router,
                hmac_secret=TEST_HMAC_SECRET,
            )
            state = service.start_session("M112-S2-A-TR-SUP-X-GP-V")
            state, _, _ = service.send_turn(state, "Selam")

            banner = _format_session_banner(state)
            telemetry = _format_telemetry_line(state)
            self.assertIn("M112-S2-A-TR-SUP-X-GP-V", banner)
            self.assertIn(state.external_transcript_code, banner)
            self.assertIn("Deniz", banner)
            self.assertIn("Tur 1", telemetry)
            self.assertNotIn(TEST_HMAC_SECRET, banner)
            self.assertNotIn("OPENAI_API_KEY", banner)


if __name__ == "__main__":
    unittest.main()
