"""Tests for TRAINING/REF neutral prompts, auth, assigned tasks, TEAM sandbox, and UI smoke checks."""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import gradio as gr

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
from cbt_chat.assignments import (
    ASSIGNMENT_COLUMNS,
    AssignmentStore,
    AssignmentTask,
    resolve_client_card,
)
from cbt_chat.auth import (
    AuthError,
    AuthenticationError,
    AuthorizationError,
    PasswordSetupRequiredError,
    User,
    UserStore,
)
from cbt_chat.id_crypto import KeybookStore, make_participant_code
from cbt_chat.llm_client import (
    AnthropicChatClient,
    MultiProviderLLMClient,
    OpenAIChatClient,
)
from cbt_chat.protocol import (
    DEFAULT_PROJECT_ROOT,
    ProtocolError,
    list_sandbox_prompts,
    load_sandbox_prompt,
    parse_conversation_id,
)
from cbt_chat.service import ChatSessionService

TEST_HMAC_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


class _FakeAnthropicMessages:
    def __init__(self, reply_text: str = "Merhaba, bugun nasil hissediyorsunuz?") -> None:
        self.reply_text = reply_text
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply_text)],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=120, output_tokens=30),
        )


class _FakeAnthropicClient:
    def __init__(self, messages: _FakeAnthropicMessages) -> None:
        self.messages = messages


class _FakeOpenAIResponses:
    def __init__(self, reply_text: str = "OpenAI mock yaniti.") -> None:
        self.reply_text = reply_text
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            output_text=self.reply_text,
            status="completed",
            incomplete_details=None,
            usage=SimpleNamespace(
                input_tokens=100,
                output_tokens=25,
                output_tokens_details=SimpleNamespace(reasoning_tokens=0),
                total_tokens=125,
            ),
        )


class _FakeOpenAIClient:
    def __init__(self, responses: _FakeOpenAIResponses) -> None:
        self.responses = responses


def _create_temp_project(tmp_dir: Path) -> Path:
    """Create a self-contained project root with protocol_config.json and Prompts/."""
    import json

    cfg = json.loads((DEFAULT_PROJECT_ROOT / "protocol_config.json").read_text(encoding="utf-8"))
    cfg["prompts_dir"] = "Prompts"
    cfg["neutral_prompts_dir"] = "Prompts"
    (tmp_dir / "protocol_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    prompts_dir = tmp_dir / "Prompts"
    (prompts_dir / "characters").mkdir(parents=True, exist_ok=True)
    (prompts_dir / "languages").mkdir(parents=True, exist_ok=True)
    (prompts_dir / "names").mkdir(parents=True, exist_ok=True)

    (prompts_dir / "VERSION").write_text("v1.0-test", encoding="utf-8")
    (prompts_dir / "core.txt").write_text("CORE_CBT_BLOCK", encoding="utf-8")
    (prompts_dir / "prompt_H.txt").write_text("NEUTRAL_PROMPT_HIGH", encoding="utf-8")
    (prompts_dir / "prompt_M.txt").write_text("NEUTRAL_PROMPT_MEDIUM", encoding="utf-8")
    (prompts_dir / "prompt_L.txt").write_text("NEUTRAL_PROMPT_LOW", encoding="utf-8")

    for char_code in ("EXP", "SUP", "GUI"):
        (prompts_dir / "characters" / f"{char_code}.txt").write_text(
            f"CHAR_{char_code}", encoding="utf-8"
        )
    for lang_code in ("TR", "EN", "RU"):
        (prompts_dir / "languages" / f"{lang_code}.txt").write_text(
            f"LANG_{lang_code}", encoding="utf-8"
        )
        for gender_code in ("F", "M", "X"):
            (prompts_dir / "names" / f"{lang_code}_{gender_code}.txt").write_text(
                f"NAME_{lang_code}_{gender_code}", encoding="utf-8"
            )

    return tmp_dir


def _build_mock_service(root: Path) -> tuple[ChatSessionService, _FakeAnthropicMessages, _FakeOpenAIResponses]:
    anthropic_msgs = _FakeAnthropicMessages()
    openai_resps = _FakeOpenAIResponses()
    router = MultiProviderLLMClient(
        project_root=root,
        anthropic_client=AnthropicChatClient(
            project_root=root, client=_FakeAnthropicClient(anthropic_msgs)
        ),
        openai_client=OpenAIChatClient(
            project_root=root, client=_FakeOpenAIClient(openai_resps)
        ),
    )
    service = ChatSessionService(
        project_root=root,
        llm_client=router,
        hmac_secret=TEST_HMAC_SECRET,
    )
    return service, anthropic_msgs, openai_resps


class NeutralTrainingRefProtocolTests(unittest.TestCase):
    """Verify TRAINING and REF conversation IDs load neutral prompts with no persona block."""

    def test_ref_and_training_ids_select_neutral_prompts_without_persona(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _create_temp_project(Path(tmp))

            cases = [
                ("ref-01-h", "REF-01-H", "REF", "H", "NEUTRAL_PROMPT_HIGH", "CL"),
                ("TRAINING-02-M", "TRAINING-02-M", "TRAINING", "M", "NEUTRAL_PROMPT_MEDIUM", "CL"),
                ("Ref-03-l", "REF-03-L", "REF", "L", "NEUTRAL_PROMPT_LOW", "CL"),
                ("REF-04-GP-H", "REF-04-GP-H", "REF", "H", "NEUTRAL_PROMPT_HIGH", "GP"),
            ]
            for raw_id, expected_id, expected_stage, expected_level, expected_prompt, expected_model in cases:
                cfg = parse_conversation_id(raw_id, project_root=root)
                self.assertEqual(cfg.conversation_id, expected_id)
                self.assertEqual(cfg.stage_code, expected_stage)
                self.assertEqual(cfg.persona_name, "Neutral")
                self.assertEqual(cfg.character_code, "NEUTRAL")
                self.assertEqual(cfg.language_code, "NEUTRAL")
                self.assertEqual(cfg.gender_code, "NEUTRAL")
                self.assertEqual(cfg.scenario_code, expected_level)
                self.assertEqual(cfg.model.code, expected_model)
                self.assertEqual(cfg.prompt_blocks, {"neutral": expected_prompt})
                self.assertEqual(cfg.system_prompt, expected_prompt)
                self.assertNotIn("CORE_CBT_BLOCK", cfg.system_prompt)
                self.assertNotIn("CHAR_", cfg.system_prompt)
                self.assertNotIn("LANG_", cfg.system_prompt)
                self.assertNotIn("NAME_", cfg.system_prompt)

    def test_neutral_ids_work_with_hmac_keybook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            keybook = KeybookStore(Path(tmp) / "id_keybook.json")
            p_ref, t_ref = keybook.register("REF-01-H", TEST_HMAC_SECRET)
            p_trn, t_trn = keybook.register("TRAINING-02-M", TEST_HMAC_SECRET)
            self.assertEqual(p_ref, make_participant_code("REF", TEST_HMAC_SECRET))
            self.assertTrue(t_ref.startswith("TS-"))
            self.assertEqual(p_trn, make_participant_code("TRAINING", TEST_HMAC_SECRET))
            self.assertTrue(t_trn.startswith("TS-"))

    def test_invalid_neutral_ids_raise_protocol_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _create_temp_project(Path(tmp))
            for bad_id in ("REF", "TRAINING", "REF-01-Z", "TRAINING-02-X"):
                with self.assertRaises(ProtocolError):
                    parse_conversation_id(bad_id, project_root=root)


class AuthAndRoleTests(unittest.TestCase):
    """Verify personal-code auth, first-login password setup, salted hashing, reset, and roles."""

    def test_first_login_password_creation_and_salted_hash_storage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            users_path = Path(tmp) / "data" / "users.json"
            store = UserStore(users_path)
            admin = User(personal_code="ADM01", role="ADMIN", must_set_password=False, password_hash="scrypt$00$00")
            store.upsert_user(admin, "R01", "RATER", display_name="Rater One")
            store.upsert_user(admin, "R02", "RATER", display_name="Rater Two")

            with self.assertRaises(PasswordSetupRequiredError):
                store.login("r01", "anything")

            with self.assertRaises(AuthError):
                store.set_initial_password("R01", "Sifre123!", "Farkli123!")

            secret_pw = "CokGizliParola!99"
            user1 = store.set_initial_password("r01", secret_pw, secret_pw)
            user2 = store.set_initial_password("R02", secret_pw, secret_pw)
            self.assertFalse(user1.needs_password_setup())
            self.assertIsNotNone(user1.password_hash)
            self.assertTrue(
                user1.password_hash.startswith("scrypt$")
                or user1.password_hash.startswith("bcrypt$")
            )
            self.assertNotEqual(user1.password_hash, user2.password_hash)

            raw_json = users_path.read_text(encoding="utf-8")
            self.assertNotIn(secret_pw, raw_json)

            logged_in = store.login("R01", secret_pw)
            self.assertEqual(logged_in.personal_code, "R01")
            self.assertEqual(logged_in.role, "RATER")

            with self.assertRaises(AuthenticationError):
                store.login("R01", "YanlisParola")

            with self.assertRaises(AuthenticationError):
                store.login("UNKNOWN99", secret_pw)

    def test_admin_reset_password_and_role_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            users_path = Path(tmp) / "data" / "users.json"
            store = UserStore(users_path)
            admin = User(personal_code="ADM01", role="ADMIN", must_set_password=False, password_hash="scrypt$00$00")
            rater = store.upsert_user(admin, "R01", "RATER")
            team = store.upsert_user(admin, "T01", "TEAM")
            store.set_initial_password("R01", "Pass1!", "Pass1!")
            store.set_initial_password("T01", "Pass2!", "Pass2!")

            # RATER and TEAM cannot reset passwords or manage users
            for non_admin in (rater, team):
                with self.assertRaises(AuthorizationError):
                    store.reset_password(non_admin, "R01")
                with self.assertRaises(AuthorizationError):
                    store.upsert_user(non_admin, "NEW01", "RATER")

            # ADMIN can reset password and force re-setup
            reset_target = store.reset_password(admin, "R01")
            self.assertIsNone(reset_target.password_hash)
            self.assertTrue(reset_target.must_set_password)
            with self.assertRaises(PasswordSetupRequiredError):
                store.login("R01", "Pass1!")

            store.set_initial_password("R01", "NewPass9!", "NewPass9!")
            self.assertEqual(store.login("R01", "NewPass9!").personal_code, "R01")

            with self.assertRaises(AuthError):
                store.upsert_user(admin, "BAD01", "SUPERUSER")


class AssignmentTableAndOfficialTranscriptTests(unittest.TestCase):
    """Verify CSV assignment table, auto-opening next unfinished task, saving, and blocking."""

    def test_assignment_csv_next_task_generate_and_mark_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _create_temp_project(Path(tmp))
            service, anthropic_msgs, _ = _build_mock_service(root)

            admin = User(personal_code="ADM01", role="ADMIN", must_set_password=False, password_hash="scrypt$00$00")
            rater1 = service.user_store.upsert_user(admin, "R01", "RATER")
            rater2 = service.user_store.upsert_user(admin, "R02", "RATER")

            cards_dir = service.client_cards_dir
            cards_dir.mkdir(parents=True, exist_ok=True)
            (cards_dir / "card_ref_01.md").write_text("Danisan Karti: Sosyal kaygi.", encoding="utf-8")

            assignments_path = service.assignments_file
            assignments_path.parent.mkdir(parents=True, exist_ok=True)
            with assignments_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=ASSIGNMENT_COLUMNS)
                writer.writeheader()
                writer.writerows([
                    {
                        "personal_code": "R01",
                        "task_type": "TRAINING",
                        "conversation_id": "TRAINING-01-M",
                        "client_card": "Inline card text",
                        "status": "done",
                    },
                    {
                        "personal_code": "R01",
                        "task_type": "REF",
                        "conversation_id": "REF-01-H",
                        "client_card": "card_ref_01.md",
                        "status": "pending",
                    },
                    {
                        "personal_code": "R01",
                        "task_type": "STAGE1",
                        "conversation_id": "T023-TR-GUI-F-GP-R",
                        "client_card": "Stage 1 inline card",
                        "status": "pending",
                    },
                    {
                        "personal_code": "R02",
                        "task_type": "REF",
                        "conversation_id": "REF-03-L",
                        "client_card": "Other user card",
                        "status": "pending",
                    },
                ])

            # Client card resolution (file vs inline) and path traversal guard
            self.assertEqual(service.resolve_client_card("card_ref_01.md"), "Danisan Karti: Sosyal kaygi.")
            self.assertEqual(service.resolve_client_card("Inline card text"), "Inline card text")
            self.assertEqual(
                resolve_client_card("../protocol_config.json", client_cards_dir=cards_dir),
                "../protocol_config.json",
            )

            # Next unfinished task skips already-done TRAINING-01-M and picks REF-01-H
            next_task = service.assignment_store.get_next_unfinished_task("R01")
            self.assertIsNotNone(next_task)
            self.assertEqual(next_task.conversation_id, "REF-01-H")

            # Starting another user's task is blocked
            r2_task = service.assignment_store.get_next_unfinished_task("R02")
            self.assertIsNotNone(r2_task)
            with self.assertRaises(PermissionError):
                service.start_assigned_task(rater1, r2_task)
            with self.assertRaises(PermissionError):
                service.start_assigned_task(None, next_task)  # type: ignore[arg-type]

            # Start assigned task, send turn, end session -> saves transcripts/REF-01-H.txt & marks done
            state = service.start_assigned_task(rater1, next_task)
            self.assertFalse(state.is_sandbox)
            self.assertEqual(state.assigned_personal_code, "R01")
            state, _, _ = service.send_turn(state, "Merhaba, baslayalim.")
            self.assertEqual(
                anthropic_msgs.calls[0]["system"],
                [{"type": "text", "text": "NEUTRAL_PROMPT_HIGH", "cache_control": {"type": "ephemeral"}}],
            )

            final_state = service.end_session(state)
            self.assertTrue(final_state.ended)
            expected_transcript = service.transcripts_dir / "REF-01-H.txt"
            self.assertTrue(expected_transcript.exists())
            self.assertIn("Merhaba, baslayalim.", expected_transcript.read_text(encoding="utf-8"))

            # Task is now marked done; next unfinished task advances to T023-TR-GUI-F-GP-R
            updated_tasks = service.assignment_store.list_tasks_for_user("R01")
            ref_task = next(t for t in updated_tasks if t.conversation_id == "REF-01-H")
            self.assertTrue(ref_task.is_done)
            following_task = service.assignment_store.get_next_unfinished_task("R01")
            self.assertIsNotNone(following_task)
            self.assertEqual(following_task.conversation_id, "T023-TR-GUI-F-GP-R")

            # Complete remaining tasks for R01 and verify get_next_unfinished_task becomes None
            state2 = service.start_assigned_task(rater1, following_task)
            state2, _, _ = service.send_turn(state2, "Stage 1 mesaji.")
            service.end_session(state2)
            self.assertTrue((service.transcripts_dir / "T023-TR-GUI-F-GP-R.txt").exists())
            self.assertIsNone(service.assignment_store.get_next_unfinished_task("R01"))
            self.assertEqual(rater2.role, "RATER")


class TeamSandboxTests(unittest.TestCase):
    """Verify TEAM/ADMIN sandbox prompt dropdown, TEST/ isolation, and RATER restriction."""

    def test_sandbox_prompts_and_test_folder_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _create_temp_project(Path(tmp))
            (root / "Prompts" / "sandbox").mkdir(parents=True, exist_ok=True)
            (root / "Prompts" / "sandbox" / "experiment_v2.txt").write_text(
                "SANDBOX_EXPERIMENT_V2", encoding="utf-8"
            )

            prompts = list_sandbox_prompts(project_root=root)
            self.assertEqual(prompts, ["experiment_v2", "prompt_H", "prompt_L", "prompt_M"])
            self.assertEqual(load_sandbox_prompt("prompt_M", project_root=root), "NEUTRAL_PROMPT_MEDIUM")
            self.assertEqual(load_sandbox_prompt("experiment_v2", project_root=root), "SANDBOX_EXPERIMENT_V2")

            service, anthropic_msgs, _ = _build_mock_service(root)
            rater = User(personal_code="R01", role="RATER")
            team = User(personal_code="T01", role="TEAM")

            # RATER is blocked from sandbox
            with self.assertRaises(PermissionError):
                service.start_sandbox_session(rater, "prompt_H", model_code="CL")

            # TEAM can run sandbox session
            state = service.start_sandbox_session(team, "experiment_v2", model_code="CL")
            self.assertTrue(state.is_sandbox)
            self.assertIsNotNone(state.transcript_path)
            self.assertEqual(state.transcript_path.parent, service.sandbox_dir)

            state, _, _ = service.send_turn(state, "Sandbox deneme mesaji")
            final_state = service.end_session(state)
            self.assertTrue(final_state.ended)
            self.assertEqual(
                anthropic_msgs.calls[0]["system"],
                [{"type": "text", "text": "SANDBOX_EXPERIMENT_V2", "cache_control": {"type": "ephemeral"}}],
            )

            # Saved ONLY in TEST/, never in transcripts/ or logs/
            test_files = list(service.sandbox_dir.glob("*.txt"))
            self.assertEqual(len(test_files), 1)
            self.assertIn("Sandbox deneme mesaji", test_files[0].read_text(encoding="utf-8"))
            self.assertFalse(service.transcripts_dir.exists())
            self.assertFalse(service.logs_dir.exists())


class AppUiSmokeTests(unittest.TestCase):
    """Smoke checks for app.py build_app() and compatibility helpers."""

    def test_build_app_with_temp_service_and_default_service(self) -> None:
        default_demo = build_app()
        self.assertIsInstance(default_demo, gr.Blocks)

        with tempfile.TemporaryDirectory() as tmp:
            root = _create_temp_project(Path(tmp))
            service, _, _ = _build_mock_service(root)
            demo = build_app(service=service)
            self.assertIsInstance(demo, gr.Blocks)

            team = User(personal_code="T01", role="TEAM")
            sb_state = service.start_sandbox_session(team, "prompt_L", model_code="CL")
            banner = _format_session_banner(sb_state)
            telemetry = _format_telemetry_line(sb_state)
            self.assertIn("Sandbox", banner)
            self.assertIn("ilk yanıt bekleniyor", telemetry)

            preview = _format_selection_preview(SelectionState(), project_root=root)
            self.assertIn("T", preview)
            self.assertEqual([c for c, _ in STAGE_OPTIONS], ["T", "P", "M"])
            self.assertEqual([c for c, _ in GENDER_OPTIONS], ["F", "M", "X"])
            self.assertEqual([c for c, _ in MODEL_OPTIONS], ["GP", "CL"])
            self.assertIn(".client-card-box", APP_CSS)


if __name__ == "__main__":
    unittest.main()
