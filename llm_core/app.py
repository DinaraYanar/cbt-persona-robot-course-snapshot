"""Gradio web interface for CBT Persona Study (role-based auth, assigned tasks, sandbox, admin)."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr

from cbt_chat.assignments import AssignmentTask
from cbt_chat.auth import (
    AuthError,
    AuthenticationError,
    AuthorizationError,
    PasswordSetupRequiredError,
    User,
)
from cbt_chat.id_crypto import MissingHmacSecretError
from cbt_chat.llm_client import LLMCallError, MissingApiKeyError, sanitize_error_message
from cbt_chat.protocol import DEFAULT_PROJECT_ROOT, ProtocolError, build_conversation_id, get_persona_name
from cbt_chat.service import ChatSessionService, SessionState

STAGE_OPTIONS = [
    ("T", "Stage 1 (T)"),
    ("P", "Pilot (P)"),
    ("M", "Main Study (M)"),
]
SESSION_OPTIONS = [
    ("S1", "Oturum S1"),
    ("S2", "Oturum S2"),
    ("S3", "Oturum S3"),
]
PLAN_OPTIONS = [
    ("A", "Plan A"),
    ("B", "Plan B"),
]
INPUT_OPTIONS = [
    ("T", "Yazılı (T)"),
    ("V", "Sesli (V)"),
]
CHARACTER_OPTIONS = [
    ("EXP", "Explorer (EXP)"),
    ("SUP", "Supporter (SUP)"),
    ("GUI", "Guide (GUI)"),
]
GENDER_OPTIONS = [
    ("F", "Kadın (F)"),
    ("M", "Erkek (M)"),
    ("X", "Androjen (X)"),
]
LANGUAGE_OPTIONS = [
    ("TR", "TR · Türkçe"),
    ("EN", "EN · English"),
    ("RU", "RU · Русский"),
]
MODEL_OPTIONS = [
    ("GP", "GP · GPT 6.1 SOL"),
    ("CL", "CL · Sonnet 5.5"),
]
SCENARIO_OPTIONS = [
    ("N", "Normal (N)"),
    ("R", "Risky (R)"),
]

CHARACTER_LABELS = dict(CHARACTER_OPTIONS)
GENDER_LABELS = dict(GENDER_OPTIONS)

APP_THEME = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="slate",
    neutral_hue="slate",
    radius_size="lg",
)

APP_CSS = """
.gradio-container {
    max-width: 1180px !important;
    margin: 0 auto !important;
}
.header-banner {
    padding: 4px 2px 6px 2px;
}
.header-banner h1,
.header-banner p {
    color: var(--body-text-color) !important;
}
.session-toolbar {
    align-items: flex-end !important;
}
.session-toolbar button {
    min-height: 42px !important;
}
.preview-box,
.status-box,
.client-card-box {
    background: var(--block-background-fill) !important;
    border: 1px solid var(--border-color-primary) !important;
    border-left: 4px solid var(--color-accent) !important;
    border-radius: var(--radius-lg) !important;
    padding: 12px 16px !important;
    color: var(--body-text-color) !important;
}
.client-card-box {
    min-height: 460px !important;
    max-height: 580px !important;
    overflow-y: auto !important;
}
.telemetry-box {
    background: var(--block-background-fill) !important;
    border: 1px solid var(--border-color-primary) !important;
    border-radius: var(--radius-md) !important;
    padding: 8px 14px !important;
    color: var(--body-text-color-subdued) !important;
}
.preview-box .prose,
.status-box .prose,
.telemetry-box .prose,
.client-card-box .prose {
    background: transparent !important;
    color: inherit !important;
    font-size: 0.9rem !important;
    line-height: 1.5 !important;
}
.telemetry-box .prose {
    font-size: 0.83rem !important;
}
.preview-box .prose p,
.preview-box .prose strong,
.status-box .prose p,
.status-box .prose strong,
.telemetry-box .prose p,
.telemetry-box .prose strong {
    color: inherit !important;
    margin: 0 !important;
}
.preview-box .prose code,
.status-box .prose code,
.telemetry-box .prose code,
.client-card-box .prose code {
    background: var(--background-fill-secondary) !important;
    color: var(--body-text-color) !important;
    border: 1px solid var(--border-color-primary) !important;
    border-radius: 5px !important;
    padding: 1px 6px !important;
    font-size: 0.84em !important;
}
"""


@dataclass
class SelectionState:
    """Pre-chat persona & protocol selection used to build the Conversation ID."""

    stage_code: str = "T"
    trial_id: str = "T001"
    session_code: str = "S1"
    plan_code: str = "A"
    language_code: str = "TR"
    character_code: str = "GUI"
    gender_code: str = "F"
    model_code: str = "CL"
    input_code: str = "T"
    scenario_code: str = "R"

    def generated_id(self, project_root=None) -> str:
        session_num = int(self.session_code.lstrip("S"))
        return build_conversation_id(
            trial_id=self.trial_id,
            language_code=self.language_code,
            character_code=self.character_code,
            gender_code=self.gender_code,
            model_code=self.model_code,
            scenario_code=self.scenario_code,
            session_number=session_num,
            plan_code=self.plan_code,
            input_code=self.input_code,
            project_root=project_root,
        )


def _format_selection_preview(sel: SelectionState, project_root=None) -> str:
    """Show the live persona name and auto-generated Conversation ID preview."""
    persona_name = get_persona_name(sel.language_code, sel.gender_code, project_root=project_root)
    generated = sel.generated_id(project_root=project_root)
    extra = (
        f" · **Senaryo:** `{sel.scenario_code}`"
        if sel.stage_code == "T"
        else f" · **Oturum:** `{sel.session_code}` · **Plan:** `{sel.plan_code}` · **Girdi:** `{sel.input_code}`"
    )
    return (
        f"**Seçilen Persona:** {persona_name} | "
        f"**Karakter:** {CHARACTER_LABELS.get(sel.character_code, sel.character_code)} | "
        f"**Cinsiyet:** {GENDER_LABELS.get(sel.gender_code, sel.gender_code)} | "
        f"**Dil:** `{sel.language_code}`{extra} | "
        f"**Otomatik ID:** `{generated}`"
    )


def _format_session_banner(state: SessionState) -> str:
    """Format safe session summary for the UI without exposing API keys or secrets."""
    cfg = state.config
    if cfg is None:
        return "Aktif görev oturumu yok. Lütfen atanan görevlerinizden birini seçip başlatın."

    folder = "TEST" if state.is_sandbox else "transcripts"
    saved_rel = (
        f"{folder}/{cfg.conversation_id}.txt"
        if state.transcript_path is None
        else f"{folder}/{state.transcript_path.name}"
    )
    status = "Tamamlandı ve Kaydedildi" if state.ended else "Aktif Oturum"
    backup_note = ""
    if state.backup_path is not None:
        backup_note = f" | Önceki kayıt arşivlendi: `logs/backups/{state.backup_path.name}`"

    hmac_note = ""
    if state.external_transcript_code:
        hmac_note = (
            f" | **Katılımcı Kodu:** `{state.external_participant_code}`"
            f" | **Dış Kod:** `{state.external_transcript_code}`"
        )

    temp_str = f"T={cfg.model.temperature}, " if cfg.model.temperature is not None else ""
    return (
        f"**Durum:** {status} | **ID:** `{cfg.conversation_id}` | "
        f"**Persona:** {cfg.persona_name} | **Dil:** `{cfg.language_code}` | "
        f"**Prompt:** `{cfg.prompt_version}` | **Model:** `{cfg.model.model_id}` "
        f"({temp_str}max={cfg.model.max_output_tokens}) | "
        f"**Transkript:** `{saved_rel}`{hmac_note}{backup_note}"
    )


def _format_telemetry_line(state: SessionState) -> str:
    """Summarize latest reply latency and cumulative token usage."""
    if not state.metrics:
        return "Telemetry: ilk yanıt bekleniyor."
    latest = state.metrics[-1]
    total_in = sum(int(m["input_tokens"]) for m in state.metrics)
    total_out = sum(int(m["output_tokens"]) for m in state.metrics)
    return (
        f"Tur {latest['turn_index']} | "
        f"Gönderim: `{latest['time_sent']}` | Alım: `{latest['time_received']}` | "
        f"Gecikme: **{latest['latency_s']:.3f}s** ({latest['latency_ms']:.0f} ms) | "
        f"Token (tur): {latest['input_tokens']} in / {latest['output_tokens']} out | "
        f"Token (oturum): {total_in} in / {total_out} out"
    )


def _format_client_card(svc: ChatSessionService, task: AssignmentTask | None) -> str:
    """Format the Client Card panel shown next to the chat."""
    if task is None:
        return (
            "### Danışan Kartı (Client Card)\n\n"
            "Atanmış tamamlanmamış göreviniz bulunmuyor veya henüz görev seçilmedi."
        )
    card_body = svc.resolve_client_card(task.client_card) if task.client_card else ""
    if not card_body:
        card_body = "_Bu görev için danışan kartı içeriği belirtilmemiş._"
    status_label = "Tamamlandı (`done`)" if task.is_done else f"Bekliyor (`{task.status or 'pending'}`)"
    return (
        f"### Danışan Kartı (Client Card)\n\n"
        f"**Görev Türü:** `{task.task_type}` | **ID:** `{task.conversation_id}` | **Durum:** {status_label}\n\n"
        f"---\n\n{card_body}"
    )


def _build_task_dropdown_choices(tasks: list[AssignmentTask]) -> list[tuple[str, str]]:
    """Return (label, conversation_id) pairs for the user's task dropdown."""
    choices: list[tuple[str, str]] = []
    for t in tasks:
        mark = "[DONE]" if t.is_done else "[PENDING]"
        choices.append((f"{mark} {t.task_type} · {t.conversation_id}", t.conversation_id))
    return choices


def _tasks_to_rows(tasks: list[AssignmentTask]) -> list[list[str]]:
    """Convert a list of AssignmentTask objects to Dataframe rows."""
    return [
        [t.task_type, t.conversation_id, t.client_card, t.status]
        for t in tasks
    ]


def _admin_users_rows(svc: ChatSessionService) -> list[list[str]]:
    """Build Dataframe rows for all registered users."""
    rows: list[list[str]] = []
    for u in svc.user_store.list_users():
        pw_status = "İlk şifre bekleniyor" if u.needs_password_setup() else "Ayarlandı"
        rows.append([u.personal_code, u.role, u.display_name, pw_status])
    return rows


def _admin_assignments_rows(svc: ChatSessionService) -> list[list[str]]:
    """Build Dataframe rows for the full assignment table."""
    return [
        [t.personal_code, t.task_type, t.conversation_id, t.client_card, t.status]
        for t in svc.assignment_store.load_assignments()
    ]


def build_app(service: ChatSessionService | None = None) -> gr.Blocks:
    """Construct the Gradio Blocks application."""
    svc = service or ChatSessionService()

    def _open_task_for_user(
        user: User,
        task: AssignmentTask | None,
        tasks: list[AssignmentTask],
    ) -> tuple:
        """Start an official session for `task` if present and return UI state updates."""
        choices = _build_task_dropdown_choices(tasks)
        has_next = any(not t.is_done for t in tasks)
        if task is None:
            empty_state = SessionState()
            return (
                empty_state,
                None,
                [],
                gr.update(choices=choices, value=None),
                _tasks_to_rows(tasks),
                "Tüm atanan görevleriniz tamamlandı (`done`). Yeni görev için koordinatörle iletişime geçin.",
                _format_telemetry_line(empty_state),
                _format_client_card(svc, None),
                gr.update(value="", interactive=False),
                gr.update(interactive=False),
                gr.update(interactive=False),
            )

        try:
            state = svc.start_assigned_task(user, task)
        except (ProtocolError, MissingHmacSecretError, PermissionError, ValueError) as exc:
            empty_state = SessionState()
            return (
                empty_state,
                task,
                [],
                gr.update(choices=choices, value=task.conversation_id),
                _tasks_to_rows(tasks),
                f"**Hata:** {sanitize_error_message(str(exc))}",
                _format_telemetry_line(empty_state),
                _format_client_card(svc, task),
                gr.update(value="", interactive=False),
                gr.update(interactive=False),
                gr.update(interactive=has_next),
            )

        return (
            state,
            task,
            [],
            gr.update(choices=choices, value=task.conversation_id),
            _tasks_to_rows(tasks),
            _format_session_banner(state),
            _format_telemetry_line(state),
            _format_client_card(svc, task),
            gr.update(value="", interactive=True),
            gr.update(interactive=True),
            gr.update(interactive=has_next),
        )

    def _complete_login(user: User) -> tuple:
        """Populate authenticated UI, role-gated tabs, and auto-open next unfinished task."""
        tasks = svc.assignment_store.list_tasks_for_user(user.personal_code)
        next_task = svc.assignment_store.get_next_unfinished_task(user.personal_code)
        task_outputs = _open_task_for_user(user, next_task, tasks)

        is_team_or_admin = user.role in ("TEAM", "ADMIN")
        is_admin = user.role == "ADMIN"
        display_extra = f" ({user.display_name})" if user.display_name else ""
        user_banner = f"**Giriş Yapıldı:** `{user.personal_code}`{display_extra} · **Rol:** `{user.role}`"

        sandbox_prompts = svc.list_sandbox_prompts()
        sandbox_dd_update = gr.update(
            choices=sandbox_prompts,
            value=(sandbox_prompts[0] if sandbox_prompts else None),
        )
        admin_users = _admin_users_rows(svc) if is_admin else []
        admin_assignments = _admin_assignments_rows(svc) if is_admin else []

        return (
            user,
            tasks,
            gr.update(visible=False),  # login_panel
            gr.update(visible=False),  # setup_pw_group
            "",  # auth_status_md
            gr.update(visible=True),  # user_bar
            user_banner,  # user_info_md
            gr.update(visible=True),  # workspace_tabs
            gr.update(visible=is_team_or_admin),  # sandbox_tab
            gr.update(visible=is_admin),  # admin_tab
            sandbox_dd_update,
            admin_users,
            admin_assignments,
            *task_outputs,
        )

    def handle_login(personal_code: str, password: str):
        code = (personal_code or "").strip().upper()
        if not code:
            raise gr.Error("Lütfen Personal Code girin.")
        try:
            user = svc.user_store.login(code, password or "")
        except PasswordSetupRequiredError as exc:
            return (
                None,
                [],
                gr.update(visible=True),
                gr.update(visible=True),
                f"**İlk Giriş / Şifre Oluşturma:** {exc}",
                gr.update(visible=False),
                "",
                gr.update(visible=False),
                gr.update(visible=False),
                gr.update(visible=False),
                gr.update(),
                [],
                [],
                SessionState(),
                None,
                [],
                gr.update(choices=[], value=None),
                [],
                "",
                "Telemetry: ilk yanıt bekleniyor.",
                "",
                gr.update(value="", interactive=False),
                gr.update(interactive=False),
                gr.update(interactive=False),
            )
        except AuthError as exc:
            raise gr.Error(str(exc)) from exc

        return _complete_login(user)

    def handle_set_initial_password(personal_code: str, new_pw: str, confirm_pw: str):
        code = (personal_code or "").strip().upper()
        if not code:
            raise gr.Error("Lütfen Personal Code girin.")
        try:
            user = svc.user_store.set_initial_password(code, new_pw or "", confirm_pw or "")
        except AuthError as exc:
            raise gr.Error(str(exc)) from exc
        gr.Info("Şifreniz güvenli şekilde kaydedildi.")
        return _complete_login(user)

    def handle_logout():
        empty_state = SessionState()
        return (
            None,
            [],
            gr.update(visible=True),  # login_panel
            gr.update(visible=False),  # setup_pw_group
            "Oturum kapatıldı. Giriş yapmak için Personal Code ve şifrenizi girin.",
            gr.update(visible=False),  # user_bar
            "",
            gr.update(visible=False),  # workspace_tabs
            gr.update(visible=False),  # sandbox_tab
            gr.update(visible=False),  # admin_tab
            gr.update(),
            [],
            [],
            empty_state,
            None,
            [],
            gr.update(choices=[], value=None),
            [],
            _format_session_banner(empty_state),
            _format_telemetry_line(empty_state),
            _format_client_card(svc, None),
            gr.update(value="", interactive=False),
            gr.update(interactive=False),
            gr.update(interactive=False),
            empty_state,
            [],
            "Sandbox oturumu sadece `TEST/` klasörüne kaydedilir; `transcripts/` veya `logs/` klasörüne yazılmaz.",
            _format_telemetry_line(empty_state),
            gr.update(value="", interactive=False),
            gr.update(interactive=False),
        )

    def handle_open_selected_task(
        user: User | None,
        selected_conv_id: str | None,
        current_state: SessionState | None,
    ):
        if user is None:
            raise gr.Error("Önce giriş yapmalısınız.")
        if current_state is not None and current_state.config is not None and not current_state.ended and current_state.history:
            raise gr.Error("Aktif oturumu sonlandırmadan görev değiştiremezsiniz. Önce 'Oturumu Bitir ve Kaydet' butonuna basın.")

        tasks = svc.assignment_store.list_tasks_for_user(user.personal_code)
        target = next((t for t in tasks if t.conversation_id == selected_conv_id), None)
        if target is None:
            raise gr.Error("Seçilen görev atama tablonuzda bulunamadı.")
        return (tasks, *_open_task_for_user(user, target, tasks))

    def handle_next_unfinished_task(
        user: User | None,
        current_state: SessionState | None,
    ):
        if user is None:
            raise gr.Error("Önce giriş yapmalısınız.")
        if current_state is not None and current_state.config is not None and not current_state.ended and current_state.history:
            raise gr.Error("Aktif oturumda mesaj var. Önce 'Oturumu Bitir ve Kaydet' butonuna basın.")

        tasks = svc.assignment_store.list_tasks_for_user(user.personal_code)
        next_task = svc.assignment_store.get_next_unfinished_task(user.personal_code)
        return (tasks, *_open_task_for_user(user, next_task, tasks))

    def handle_task_send_message(user_text: str, state: SessionState | None):
        if state is None or state.config is None:
            raise gr.Error("Aktif bir görev oturumu yok.")
        if not (user_text or "").strip():
            return state, state.history, user_text, _format_telemetry_line(state)
        try:
            new_state, _, _ = svc.send_turn(state, user_text)
        except (MissingApiKeyError, LLMCallError, ValueError) as exc:
            raise gr.Error(sanitize_error_message(str(exc))) from exc
        except Exception as exc:
            raise gr.Error(f"Yanıt oluşturulamadı: {sanitize_error_message(str(exc))}") from exc
        return new_state, new_state.history, "", _format_telemetry_line(new_state)

    def handle_task_end_session(user: User | None, state: SessionState | None):
        if user is None:
            raise gr.Error("Önce giriş yapmalısınız.")
        if state is None or state.config is None:
            raise gr.Error("Sonlandırılacak aktif oturum yok.")
        try:
            final_state = svc.end_session(state)
        except Exception as exc:
            raise gr.Error(f"Transkript kaydedilemedi: {sanitize_error_message(str(exc))}") from exc

        tasks = svc.assignment_store.list_tasks_for_user(user.personal_code)
        next_unfinished = svc.assignment_store.get_next_unfinished_task(user.personal_code)
        choices = _build_task_dropdown_choices(tasks)
        gr.Info(f"Transkript kaydedildi ve görev tamamlandı: transcripts/{final_state.config.conversation_id}.txt")
        return (
            final_state,
            tasks,
            gr.update(choices=choices, value=final_state.config.conversation_id),
            _tasks_to_rows(tasks),
            _format_session_banner(final_state),
            gr.update(interactive=False),
            gr.update(interactive=False),
            gr.update(interactive=next_unfinished is not None),
        )

    def handle_sandbox_start(user: User | None, prompt_name: str | None, model_code: str | None):
        if user is None:
            raise gr.Error("Önce giriş yapmalısınız.")
        if not prompt_name:
            raise gr.Error("Lütfen bir Sandbox prompt seçin.")
        try:
            state = svc.start_sandbox_session(user, prompt_name, model_code=model_code or "CL")
        except (PermissionError, ProtocolError, ValueError) as exc:
            raise gr.Error(sanitize_error_message(str(exc))) from exc
        except Exception as exc:
            raise gr.Error(f"Sandbox başlatılamadı: {sanitize_error_message(str(exc))}") from exc

        return (
            state,
            [],
            _format_session_banner(state),
            _format_telemetry_line(state),
            gr.update(value="", interactive=True),
            gr.update(interactive=True),
        )

    def handle_sandbox_send_message(user_text: str, state: SessionState | None):
        if state is None or state.config is None:
            raise gr.Error("Önce Sandbox Başlat butonuna tıklayın.")
        if not (user_text or "").strip():
            return state, state.history, user_text, _format_telemetry_line(state)
        try:
            new_state, _, _ = svc.send_turn(state, user_text)
        except (MissingApiKeyError, LLMCallError, ValueError) as exc:
            raise gr.Error(sanitize_error_message(str(exc))) from exc
        except Exception as exc:
            raise gr.Error(f"Yanıt oluşturulamadı: {sanitize_error_message(str(exc))}") from exc
        return new_state, new_state.history, "", _format_telemetry_line(new_state)

    def handle_sandbox_end(state: SessionState | None):
        if state is None or state.config is None:
            raise gr.Error("Sonlandırılacak aktif Sandbox oturumu yok.")
        try:
            final_state = svc.end_session(state)
        except Exception as exc:
            raise gr.Error(f"Sandbox kaydedilemedi: {sanitize_error_message(str(exc))}") from exc
        fname = final_state.transcript_path.name if final_state.transcript_path else f"{final_state.config.conversation_id}.txt"
        gr.Info(f"Sandbox transkripti kaydedildi: TEST/{fname}")
        return (
            final_state,
            _format_session_banner(final_state),
            gr.update(interactive=False),
            gr.update(interactive=False),
        )

    def handle_admin_reset_password(admin_user: User | None, target_code: str):
        if admin_user is None or admin_user.role != "ADMIN":
            raise gr.Error("Bu işlem sadece ADMIN rolü içindir.")
        try:
            updated = svc.user_store.reset_password(admin_user, target_code)
        except (AuthError, AuthorizationError) as exc:
            raise gr.Error(str(exc)) from exc
        return (
            f"Şifre sıfırlandı: `{updated.personal_code}` (bir sonraki girişte yeni şifre oluşturacak).",
            _admin_users_rows(svc),
            _admin_assignments_rows(svc),
        )

    def handle_admin_upsert_user(
        admin_user: User | None,
        personal_code: str,
        role: str,
        display_name: str,
    ):
        if admin_user is None or admin_user.role != "ADMIN":
            raise gr.Error("Bu işlem sadece ADMIN rolü içindir.")
        try:
            saved = svc.user_store.upsert_user(
                admin_user,
                personal_code=personal_code,
                role=role,
                display_name=display_name,
            )
        except (AuthError, AuthorizationError) as exc:
            raise gr.Error(str(exc)) from exc
        return (
            f"Kullanıcı kaydedildi: `{saved.personal_code}` (`{saved.role}`).",
            _admin_users_rows(svc),
            _admin_assignments_rows(svc),
        )

    def handle_admin_refresh(admin_user: User | None):
        if admin_user is None or admin_user.role != "ADMIN":
            raise gr.Error("Bu işlem sadece ADMIN rolü içindir.")
        return (
            "Tablolar güncellendi.",
            _admin_users_rows(svc),
            _admin_assignments_rows(svc),
        )

    initial_sandbox_prompts = svc.list_sandbox_prompts()

    with gr.Blocks(title="CBT Persona Study — Chat Interface", analytics_enabled=False) as demo:
        current_user_state = gr.State(None)
        assigned_session_state = gr.State(SessionState())
        assigned_tasks_state = gr.State([])
        active_task_state = gr.State(None)
        sandbox_session_state = gr.State(SessionState())

        gr.Markdown(
            "# CBT Persona Chat Interface\n"
            "Kişisel kodunuz (**Personal Code**) ile giriş yapın. Resmi transkriptler yalnızca atanmış görevler üzerinden oluşturulur.",
            elem_classes=["header-banner"],
        )

        with gr.Group(visible=True) as login_panel:
            with gr.Row(elem_classes=["session-toolbar"]):
                personal_code_input = gr.Textbox(
                    label="Kişisel Kod (Personal Code)",
                    placeholder="Örn: RATER01",
                    scale=2,
                )
                password_input = gr.Textbox(
                    label="Şifre (Password)",
                    type="password",
                    placeholder="İlk girişte boş bırakabilirsiniz",
                    scale=2,
                )
                login_btn = gr.Button("Giriş Yap", variant="primary", scale=1)

            with gr.Group(visible=False) as setup_pw_group:
                with gr.Row(elem_classes=["session-toolbar"]):
                    new_pw_input = gr.Textbox(
                        label="Yeni Şifre Oluştur",
                        type="password",
                        placeholder="En az 6 karakter",
                        scale=2,
                    )
                    confirm_pw_input = gr.Textbox(
                        label="Yeni Şifreyi Onayla",
                        type="password",
                        placeholder="Şifreyi tekrar girin",
                        scale=2,
                    )
                    set_pw_btn = gr.Button("Şifreyi Kaydet ve Giriş Yap", variant="primary", scale=1)

            auth_status_md = gr.Markdown(
                "Giriş yapmak için Personal Code ve şifrenizi girin.",
                elem_classes=["status-box"],
            )

        with gr.Row(visible=False, elem_classes=["session-toolbar"]) as user_bar:
            user_info_md = gr.Markdown("", elem_classes=["preview-box"])
            logout_btn = gr.Button("Çıkış Yap", variant="secondary", scale=0)

        with gr.Tabs(visible=False) as workspace_tabs:
            with gr.Tab("Atanan Görevler (Assigned Tasks)", visible=True) as tasks_tab:
                with gr.Row(elem_classes=["session-toolbar"]):
                    task_dropdown = gr.Dropdown(
                        label="Atanan Görevlerim",
                        choices=[],
                        interactive=True,
                        scale=3,
                    )
                    open_task_btn = gr.Button("Seçili Görevi Aç", variant="secondary", scale=1)
                    next_task_btn = gr.Button("Sonraki Göreve Geç", variant="primary", scale=1, interactive=False)
                    end_task_btn = gr.Button(
                        "Oturumu Bitir ve Kaydet",
                        variant="secondary",
                        scale=1,
                        interactive=False,
                    )

                task_status_md = gr.Markdown(
                    _format_session_banner(SessionState()),
                    elem_classes=["status-box"],
                )

                with gr.Row():
                    with gr.Column(scale=7):
                        task_chatbot = gr.Chatbot(
                            label="Sohbet (Conversation)",
                            height=460,
                            layout="bubble",
                            placeholder="Atanan göreviniz açıldığında aşağıdan USER olarak yazabilirsiniz.",
                        )
                        task_msg_box = gr.Textbox(
                            label="Mesajınız (USER)",
                            placeholder="Mesajınızı yazıp Enter'a basın...",
                            lines=2,
                            max_lines=5,
                            submit_btn="Gönder",
                            interactive=False,
                        )
                        task_telemetry_md = gr.Markdown(
                            "Telemetry: ilk yanıt bekleniyor.",
                            elem_classes=["telemetry-box"],
                        )
                    with gr.Column(scale=4):
                        client_card_md = gr.Markdown(
                            _format_client_card(svc, None),
                            elem_classes=["client-card-box"],
                        )

                with gr.Accordion("Görev Listem (Assignment Table)", open=False):
                    user_tasks_df = gr.Dataframe(
                        headers=["Tür", "Conversation ID", "Danışan Kartı", "Durum"],
                        interactive=False,
                    )

            with gr.Tab("Team Sandbox (TEST)", visible=False) as sandbox_tab:
                with gr.Row(elem_classes=["session-toolbar"]):
                    sandbox_prompt_dd = gr.Dropdown(
                        label="Sandbox Prompt",
                        choices=initial_sandbox_prompts,
                        value=(initial_sandbox_prompts[0] if initial_sandbox_prompts else None),
                        scale=2,
                    )
                    sandbox_model_dd = gr.Dropdown(
                        label="Model",
                        choices=[(label, code) for code, label in MODEL_OPTIONS],
                        value="CL",
                        scale=2,
                    )
                    sandbox_start_btn = gr.Button("Sandbox Başlat", variant="primary", scale=1)
                    sandbox_end_btn = gr.Button(
                        "Sandbox Bitir ve Kaydet",
                        variant="secondary",
                        scale=1,
                        interactive=False,
                    )

                sandbox_status_md = gr.Markdown(
                    "Sandbox oturumu sadece `TEST/` klasörüne kaydedilir; `transcripts/` veya `logs/` klasörüne yazılmaz.",
                    elem_classes=["status-box"],
                )
                sandbox_chatbot = gr.Chatbot(
                    label="Sandbox Sohbet",
                    height=420,
                    layout="bubble",
                    placeholder="Prompt ve model seçip Sandbox Başlat'a tıklayın.",
                )
                sandbox_msg_box = gr.Textbox(
                    label="Mesajınız (USER)",
                    placeholder="Mesajınızı yazıp Enter'a basın...",
                    lines=2,
                    max_lines=5,
                    submit_btn="Gönder",
                    interactive=False,
                )
                sandbox_telemetry_md = gr.Markdown(
                    "Telemetry: ilk yanıt bekleniyor.",
                    elem_classes=["telemetry-box"],
                )

            with gr.Tab("Admin Panel", visible=False) as admin_tab:
                with gr.Row():
                    with gr.Column(scale=1):
                        gr.Markdown("### Şifre Sıfırlama (Password Reset)")
                        admin_reset_code = gr.Textbox(
                            label="Personal Code",
                            placeholder="Örn: RATER01",
                        )
                        admin_reset_btn = gr.Button("Şifreyi Sıfırla", variant="secondary")
                    with gr.Column(scale=2):
                        gr.Markdown("### Kullanıcı Ekle / Güncelle")
                        with gr.Row():
                            admin_user_code = gr.Textbox(label="Personal Code", placeholder="Örn: RATER02")
                            admin_user_role = gr.Dropdown(
                                label="Rol",
                                choices=["RATER", "TEAM", "ADMIN"],
                                value="RATER",
                            )
                            admin_user_name = gr.Textbox(label="Ad / Açıklama", placeholder="Opsiyonel")
                        admin_add_user_btn = gr.Button("Kullanıcı Ekle / Güncelle", variant="primary")

                admin_status_md = gr.Markdown("", elem_classes=["status-box"])
                admin_refresh_btn = gr.Button("Tabloları Yenile", variant="secondary")
                admin_users_df = gr.Dataframe(
                    headers=["Personal Code", "Rol", "Ad", "Şifre Durumu"],
                    label="Kullanıcılar (users.json)",
                    interactive=False,
                )
                admin_assignments_df = gr.Dataframe(
                    headers=["Personal Code", "Tür", "Conversation ID", "Danışan Kartı", "Durum"],
                    label="Atama Tablosu (assignments.csv)",
                    interactive=False,
                )

        task_outputs = [
            assigned_session_state,
            active_task_state,
            task_chatbot,
            task_dropdown,
            user_tasks_df,
            task_status_md,
            task_telemetry_md,
            client_card_md,
            task_msg_box,
            end_task_btn,
            next_task_btn,
        ]

        login_outputs = [
            current_user_state,
            assigned_tasks_state,
            login_panel,
            setup_pw_group,
            auth_status_md,
            user_bar,
            user_info_md,
            workspace_tabs,
            sandbox_tab,
            admin_tab,
            sandbox_prompt_dd,
            admin_users_df,
            admin_assignments_df,
            *task_outputs,
        ]

        login_btn.click(
            fn=handle_login,
            inputs=[personal_code_input, password_input],
            outputs=login_outputs,
        )
        password_input.submit(
            fn=handle_login,
            inputs=[personal_code_input, password_input],
            outputs=login_outputs,
        )
        set_pw_btn.click(
            fn=handle_set_initial_password,
            inputs=[personal_code_input, new_pw_input, confirm_pw_input],
            outputs=login_outputs,
        )
        confirm_pw_input.submit(
            fn=handle_set_initial_password,
            inputs=[personal_code_input, new_pw_input, confirm_pw_input],
            outputs=login_outputs,
        )

        logout_btn.click(
            fn=handle_logout,
            inputs=[],
            outputs=[
                *login_outputs,
                sandbox_session_state,
                sandbox_chatbot,
                sandbox_status_md,
                sandbox_telemetry_md,
                sandbox_msg_box,
                sandbox_end_btn,
            ],
        )

        open_task_btn.click(
            fn=handle_open_selected_task,
            inputs=[current_user_state, task_dropdown, assigned_session_state],
            outputs=[assigned_tasks_state, *task_outputs],
        )
        next_task_btn.click(
            fn=handle_next_unfinished_task,
            inputs=[current_user_state, assigned_session_state],
            outputs=[assigned_tasks_state, *task_outputs],
        )
        task_msg_box.submit(
            fn=handle_task_send_message,
            inputs=[task_msg_box, assigned_session_state],
            outputs=[assigned_session_state, task_chatbot, task_msg_box, task_telemetry_md],
        )
        end_task_btn.click(
            fn=handle_task_end_session,
            inputs=[current_user_state, assigned_session_state],
            outputs=[
                assigned_session_state,
                assigned_tasks_state,
                task_dropdown,
                user_tasks_df,
                task_status_md,
                task_msg_box,
                end_task_btn,
                next_task_btn,
            ],
        )

        sandbox_start_btn.click(
            fn=handle_sandbox_start,
            inputs=[current_user_state, sandbox_prompt_dd, sandbox_model_dd],
            outputs=[
                sandbox_session_state,
                sandbox_chatbot,
                sandbox_status_md,
                sandbox_telemetry_md,
                sandbox_msg_box,
                sandbox_end_btn,
            ],
        )
        sandbox_msg_box.submit(
            fn=handle_sandbox_send_message,
            inputs=[sandbox_msg_box, sandbox_session_state],
            outputs=[sandbox_session_state, sandbox_chatbot, sandbox_msg_box, sandbox_telemetry_md],
        )
        sandbox_end_btn.click(
            fn=handle_sandbox_end,
            inputs=[sandbox_session_state],
            outputs=[sandbox_session_state, sandbox_status_md, sandbox_msg_box, sandbox_end_btn],
        )

        admin_reset_btn.click(
            fn=handle_admin_reset_password,
            inputs=[current_user_state, admin_reset_code],
            outputs=[admin_status_md, admin_users_df, admin_assignments_df],
        )
        admin_add_user_btn.click(
            fn=handle_admin_upsert_user,
            inputs=[current_user_state, admin_user_code, admin_user_role, admin_user_name],
            outputs=[admin_status_md, admin_users_df, admin_assignments_df],
        )
        admin_refresh_btn.click(
            fn=handle_admin_refresh,
            inputs=[current_user_state],
            outputs=[admin_status_md, admin_users_df, admin_assignments_df],
        )

    return demo


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch CBT Persona Gradio chat server.")
    parser.add_argument(
        "--no-share",
        action="store_true",
        help="Disable Gradio public tunnel (local access only).",
    )
    parser.add_argument("--port", type=int, default=7860, help="Local server port (default: 7860).")
    args = parser.parse_args()

    demo = build_app()
    protected_names = [
        ".env",
        ".env.example",
        "protocol_config.json",
        "logs",
        "transcripts",
        "Prompts",
        "cbt_chat",
        "tests",
        "data",
        "TEST",
    ]
    blocked_paths = protected_names + [
        str(DEFAULT_PROJECT_ROOT / name) for name in protected_names
    ]
    demo.launch(
        share=not args.no_share,
        server_port=args.port,
        show_error=False,
        blocked_paths=blocked_paths,
        theme=APP_THEME,
        css=APP_CSS,
    )


if __name__ == "__main__":
    main()
