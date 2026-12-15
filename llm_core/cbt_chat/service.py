"""Session orchestration service connecting protocol, LLM router, HMAC codes, and loggers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from cbt_chat.assignments import (
    AssignmentStore,
    AssignmentTask,
    resolve_client_card,
)
from cbt_chat.auth import User, UserStore
from cbt_chat.id_crypto import KeybookStore, load_hmac_secret_key
from cbt_chat.llm_client import MultiProviderLLMClient, ReplyResult
from cbt_chat.logger import (
    log_turn_telemetry,
    prepare_transcript_file,
    save_transcript,
)
from cbt_chat.protocol import (
    ConversationConfig,
    DEFAULT_PROJECT_ROOT,
    get_model_spec,
    list_sandbox_prompts,
    load_protocol_config,
    load_sandbox_prompt,
    next_trial_id,
    parse_conversation_id,
)


@dataclass
class SessionState:
    """Per-session state stored per Gradio browser tab."""

    config: ConversationConfig | None = None
    started_at: str = ""
    transcript_path: Path | None = None
    backup_path: Path | None = None
    external_participant_code: str = ""
    external_transcript_code: str = ""
    history: list[dict[str, str]] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)
    ended: bool = False
    is_sandbox: bool = False
    assigned_personal_code: str = ""


def _format_elapsed_time_tag(started_at: str, now: datetime | None = None) -> str:
    """Compute elapsed whole minutes since session start and wrap in <time>X min</time>."""
    if not started_at:
        return "<time>0 min</time>"
    started_dt = datetime.fromisoformat(started_at)
    current_dt = now or datetime.now(tz=started_dt.tzinfo)
    elapsed_min = max(0, int((current_dt - started_dt).total_seconds() // 60))
    return f"<time>{elapsed_min} min</time>"


class ChatSessionService:
    """Coordinates protocol loading, HMAC pseudonymization, LLM calls, and logging."""

    def __init__(
        self,
        project_root: Path | None = None,
        llm_client: Any | None = None,
        hmac_secret: str | bytes | None = None,
        users_file: Path | str | None = None,
        assignments_file: Path | str | None = None,
        client_cards_dir: Path | str | None = None,
        sandbox_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
    ) -> None:
        self.project_root = project_root or DEFAULT_PROJECT_ROOT
        self.llm_client = llm_client or MultiProviderLLMClient(project_root=self.project_root)
        self._hmac_secret = hmac_secret

        # Where data is written (transcripts, logs, users, assignments, client cards, sandbox).
        # With data_dir it all goes under that folder, which can be outside the repository.
        # Without it, it goes under the project root, as before.
        self.data_root = Path(data_dir) if data_dir is not None else self.project_root

        raw_cfg = load_protocol_config(self.project_root)
        transcripts_folder = raw_cfg.get("transcripts_dir") or raw_cfg.get("docs_dir", "transcripts")
        self.transcripts_dir = self.data_root / transcripts_folder
        self.logs_dir = self.data_root / raw_cfg.get("logs_dir", "logs")
        self.backup_dir = self.logs_dir / "backups"
        self.keybook = KeybookStore(self.logs_dir / "id_keybook.json")

        self.sandbox_dir = self._resolve_path(
            sandbox_dir or raw_cfg.get("sandbox_dir", "TEST")
        )
        self.users_file = self._resolve_path(
            users_file or raw_cfg.get("users_file", "data/users.json")
        )
        self.assignments_file = self._resolve_path(
            assignments_file or raw_cfg.get("assignments_file", "data/assignments.csv")
        )
        self.client_cards_dir = self._resolve_path(
            client_cards_dir or raw_cfg.get("client_cards_dir", "data/client_cards")
        )
        self.user_store = UserStore(self.users_file)
        self.assignment_store = AssignmentStore(self.assignments_file)

    def _resolve_path(self, value: Path | str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else self.data_root / path

    def _get_hmac_secret(self) -> str | bytes:
        if self._hmac_secret is not None:
            return self._hmac_secret
        return load_hmac_secret_key(self.project_root)

    def suggest_trial_id(self, prefix: str = "T") -> str:
        """Return the next available sequential ID for stage prefix (T, P, or M)."""
        return next_trial_id(self.transcripts_dir, self.backup_dir, prefix=prefix)

    def list_sandbox_prompts(self) -> list[str]:
        """Return available sandbox prompt names for TEAM/ADMIN dropdowns."""
        return list_sandbox_prompts(project_root=self.project_root)

    def resolve_client_card(self, client_card_value: str) -> str:
        """Resolve a task's client_card value from file (if present) or inline text."""
        return resolve_client_card(client_card_value, client_cards_dir=self.client_cards_dir)

    def _init_official_session(
        self,
        raw_conversation_id: str,
        assigned_personal_code: str = "",
        participant_code: str | None = None,
        previous_session_summaries: str | None = None,
        prompt_set: str | None = None,
    ) -> SessionState:
        config = parse_conversation_id(
            raw_conversation_id,
            project_root=self.project_root,
            previous_session_summaries=previous_session_summaries,
            prompt_set=prompt_set,
        )
        ext_participant, ext_transcript = self.keybook.register(
            config.conversation_id,
            self._get_hmac_secret(),
            participant_code=participant_code,
        )
        transcript_path, backup_path = prepare_transcript_file(
            config=config,
            transcripts_dir=self.transcripts_dir,
            backup_dir=self.backup_dir,
            external_participant_code=ext_participant,
            external_transcript_code=ext_transcript,
        )
        started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        return SessionState(
            config=config,
            started_at=started_at,
            transcript_path=transcript_path,
            backup_path=backup_path,
            external_participant_code=ext_participant,
            external_transcript_code=ext_transcript,
            history=[],
            metrics=[],
            ended=False,
            is_sandbox=False,
            assigned_personal_code=assigned_personal_code,
        )

    def start_session(
        self,
        raw_conversation_id: str,
        participant_code: str | None = None,
        previous_session_summaries: str | None = None,
        prompt_set: str | None = None,
    ) -> SessionState:
        """Validate ID, register HMAC external codes, and initialize transcripts/<ID>.txt.

        participant_code: the code the participant logged in with. When given, the
        transcript header carries this code and no second participant code is computed.
        previous_session_summaries: for sessions 2 and 3, the summaries of the earlier
        sessions (oldest first); they fill {PREVIOUS_SESSION_SUMMARIES} in the prompt.
        """
        return self._init_official_session(
            raw_conversation_id,
            participant_code=participant_code,
            previous_session_summaries=previous_session_summaries,
            prompt_set=prompt_set,
        )

    def start_assigned_task(self, user: User, task: AssignmentTask) -> SessionState:
        """Start an official session for a task assigned to user (TRAINING, REF, or Stage 1)."""
        if user is None:
            raise PermissionError("Login is required to start an assigned task.")
        if task is None:
            raise ValueError("No assignment task provided.")
        if task.personal_code != user.personal_code:
            raise PermissionError(
                f"Task '{task.conversation_id}' is not assigned to '{user.personal_code}'."
            )
        return self._init_official_session(
            task.conversation_id,
            assigned_personal_code=user.personal_code,
        )

    def start_sandbox_session(
        self,
        user: User,
        prompt_name: str,
        model_code: str = "CL",
    ) -> SessionState:
        """Start an isolated TEAM/ADMIN sandbox session saving ONLY to TEST/."""
        if user is None or user.role not in ("TEAM", "ADMIN"):
            raise PermissionError("Sandbox sessions are restricted to TEAM and ADMIN roles.")

        prompt_text = load_sandbox_prompt(prompt_name, project_root=self.project_root)
        model_spec = get_model_spec(model_code, project_root=self.project_root)
        raw_cfg = load_protocol_config(self.project_root)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
        sandbox_id = f"SANDBOX-{stamp}-{model_spec.code}"
        started_at = datetime.now().astimezone().isoformat(timespec="seconds")

        config = ConversationConfig(
            conversation_id=sandbox_id,
            trial_id="SANDBOX",
            stage_code="SANDBOX",
            stage_label="Team Sandbox",
            participant_number="000",
            language_code="NEUTRAL",
            language_name="Neutral",
            character_code="SANDBOX",
            character_label=prompt_name,
            gender_code="NEUTRAL",
            gender_label="Neutral",
            persona_name="Sandbox",
            model=model_spec,
            session_number=1,
            plan_code=None,
            plan_label=None,
            input_code=None,
            input_label=None,
            scenario_code=prompt_name,
            scenario_label=prompt_name,
            prompt_version=str(raw_cfg.get("prompt_version", "sandbox")),
            prompt_blocks={"sandbox": prompt_text},
            system_prompt=prompt_text,
        )

        transcript_path = save_transcript(
            config=config,
            turns=[],
            turn_metrics=[],
            transcripts_dir=self.sandbox_dir,
            started_at=started_at,
        )
        return SessionState(
            config=config,
            started_at=started_at,
            transcript_path=transcript_path,
            backup_path=None,
            external_participant_code="",
            external_transcript_code="",
            history=[],
            metrics=[],
            ended=False,
            is_sandbox=True,
            assigned_personal_code="",
        )

    def send_turn(
        self,
        state: SessionState | None,
        user_message: str,
        hidden: str = "",
        sent: list[str] | None = None,
        history_for_model: list[dict[str, str]] | None = None,
    ) -> tuple[SessionState, dict[str, Any], ReplyResult]:
        """Execute one USER -> AGENT turn and update the session transcript.

        hidden: text for the model only, with this one message (the site's tracker: <step> hints and the
        <character> reminder). Like the <time> tag, it is not stored in the history or the transcript.
        history_for_model: what the model sees of the earlier turns, if not all of them (the site leaves out
        an exchange stopped by the safety check and judged a false alarm). The transcript keeps every turn.
        """
        if state is None or state.config is None:
            raise ValueError("No active session. Enter a Conversation ID and start a session first.")
        if state.ended:
            raise ValueError("This session has ended. Start a new session to continue.")

        cleaned_message = (user_message or "").strip()
        if not cleaned_message:
            raise ValueError("Please enter a non-empty message.")

        hidden_part = f"\n\n{hidden.strip()}" if hidden and hidden.strip() else ""
        model_user_message = f"{cleaned_message}{hidden_part}\n\n{_format_elapsed_time_tag(state.started_at)}"
        if sent is not None:
            sent.append(model_user_message)  # the caller's debug record: the message exactly as sent

        reply = self.llm_client.generate_reply(
            config=state.config,
            history=state.history if history_for_model is None else history_for_model,
            user_message=model_user_message,
        )

        turn_index = len(state.metrics) + 1
        if state.is_sandbox:
            metric = {
                "conversation_id": state.config.conversation_id,
                "turn_index": turn_index,
                "model_code": state.config.model.code,
                "model_id": reply.model_id,
                "time_sent": reply.time_sent,
                "time_received": reply.time_received,
                "latency_s": reply.latency_s,
                "latency_ms": reply.latency_ms,
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                "thinking_tokens": reply.thinking_tokens,
                "total_tokens": reply.total_tokens,
                "finish_reason": reply.finish_reason,
            }
            target_dir = self.sandbox_dir
        else:
            metric = log_turn_telemetry(
                config=state.config,
                turn_index=turn_index,
                user_message=cleaned_message,
                reply=reply,
                logs_dir=self.logs_dir,
                external_participant_code=state.external_participant_code,
                external_transcript_code=state.external_transcript_code,
            )
            target_dir = self.transcripts_dir

        updated_history = [
            *state.history,
            {"role": "user", "content": cleaned_message},
            {"role": "assistant", "content": reply.text},
        ]
        updated_metrics = [*state.metrics, metric]

        transcript_path = save_transcript(
            config=state.config,
            turns=updated_history,
            turn_metrics=updated_metrics,
            transcripts_dir=target_dir,
            started_at=state.started_at,
            external_participant_code=state.external_participant_code,
            external_transcript_code=state.external_transcript_code,
        )

        new_state = SessionState(
            config=state.config,
            started_at=state.started_at,
            transcript_path=transcript_path,
            backup_path=state.backup_path,
            external_participant_code=state.external_participant_code,
            external_transcript_code=state.external_transcript_code,
            history=updated_history,
            metrics=updated_metrics,
            ended=False,
            is_sandbox=state.is_sandbox,
            assigned_personal_code=state.assigned_personal_code,
        )
        return new_state, metric, reply

    def end_session(self, state: SessionState | None) -> SessionState:
        """Finalize and flush transcript; mark assigned task done if applicable."""
        if state is None or state.config is None:
            raise ValueError("No active session to save.")

        target_dir = self.sandbox_dir if state.is_sandbox else self.transcripts_dir
        transcript_path = save_transcript(
            config=state.config,
            turns=state.history,
            turn_metrics=state.metrics,
            transcripts_dir=target_dir,
            started_at=state.started_at,
            external_participant_code=state.external_participant_code,
            external_transcript_code=state.external_transcript_code,
        )

        if not state.is_sandbox and state.assigned_personal_code:
            self.assignment_store.mark_task_done(
                state.assigned_personal_code,
                state.config.conversation_id,
            )

        return SessionState(
            config=state.config,
            started_at=state.started_at,
            transcript_path=transcript_path,
            backup_path=state.backup_path,
            external_participant_code=state.external_participant_code,
            external_transcript_code=state.external_transcript_code,
            history=list(state.history),
            metrics=list(state.metrics),
            ended=True,
            is_sandbox=state.is_sandbox,
            assigned_personal_code=state.assigned_personal_code,
        )
