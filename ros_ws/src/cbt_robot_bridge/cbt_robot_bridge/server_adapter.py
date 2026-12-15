"""Server-authoritative session orchestration shared by the ROS 2 node and tests."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from cbt_robot_bridge.server_client import ApiOutcome, CbtServerClient, SessionPhase


class ServerSessionOrchestrator:
    """Coordinates login, admission, consent gating, mic transcription, replies, and voice.

    All outputs emitted through callbacks are sanitized: participant codes, session
    cookies, and participant messages are never passed to events, logs, or topics.
    """

    def __init__(
        self,
        client: CbtServerClient,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_reply: Callable[[dict[str, Any]], None] | None = None,
        on_emotion: Callable[[str], None] | None = None,
        on_audio_status: Callable[[dict[str, Any]], None] | None = None,
        play_audio: Callable[[bytes, str], None] | None = None,
        stop_audio: Callable[[], None] | None = None,
        allow_local_tts_fallback: bool = False,
    ) -> None:
        self.client = client
        self._on_event = on_event or (lambda _evt: None)
        self._on_reply = on_reply or (lambda _msg: None)
        self._on_emotion = on_emotion or (lambda _emo: None)
        self._on_audio_status = on_audio_status or (lambda _st: None)
        self._play_audio = play_audio
        self._stop_audio = stop_audio
        self.allow_local_tts_fallback = bool(allow_local_tts_fallback)

        self._lock = threading.Lock()
        self._turn_seq = 0
        self._handled_turns: set[str] = set()
        self._last_emotion = ""
        self._speaking = False

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def _emit_event(self, kind: str, **fields: Any) -> None:
        payload = {"kind": kind, "ts": time.time(), **fields}
        self._on_event(payload)

    def _emit_emotion(self, emotion: str) -> None:
        if not emotion or emotion == self._last_emotion:
            return
        self._last_emotion = emotion
        self._on_emotion(emotion)

    def _emit_audio_status(self, turn_id: str, status: str, detail: str = "") -> None:
        self._on_audio_status(
            {"turn_id": turn_id, "status": status, "detail": detail, "ts": time.time()}
        )

    def _halt_audio(self) -> None:
        if self._stop_audio is not None:
            try:
                self._stop_audio()
            except Exception:  # noqa: BLE001
                pass

    def login(self, participant_code: str) -> ApiOutcome:
        outcome = self.client.login(participant_code)
        if outcome.ok:
            self._emit_event("waiting_admission", status=outcome.status)
        else:
            self._emit_event(
                "login_rejected",
                status=outcome.status,
                http_status=outcome.http_status,
                detail=outcome.detail,
                **outcome.data,
            )
        return outcome

    def poll_step(self) -> ApiOutcome | None:
        """Advance admission, consent, or active session updates according to current phase."""
        phase = self.client.state.phase
        if phase == SessionPhase.UNAUTHENTICATED or phase == SessionPhase.ENDED:
            return None

        if phase == SessionPhase.WAITING_ADMISSION:
            status_out = self.client.check_status()
            if not status_out.ok:
                self._emit_event(
                    status_out.status,
                    http_status=status_out.http_status,
                    detail=status_out.detail,
                )
                return status_out
            if status_out.status == "admitted":
                self._emit_event("admitted")
                return self._refresh_after_admit()
            return status_out

        if phase == SessionPhase.NEEDS_CONSENT:
            session_out = self.client.fetch_session()
            if not session_out.ok:
                self._emit_event(
                    session_out.status,
                    http_status=session_out.http_status,
                    detail=session_out.detail,
                )
                return session_out
            if not self.client.state.needs_consent:
                self._emit_event(
                    "consent_agreed",
                    language=self.client.state.language,
                    voice=self.client.state.voice_allowed,
                    mic=self.client.state.mic_allowed,
                )
                self._emit_emotion(self.client.state.current_face)
            return session_out

        if phase == SessionPhase.ACTIVE:
            updates_out = self.client.fetch_updates()
            if not updates_out.ok:
                self._emit_event(
                    updates_out.status,
                    http_status=updates_out.http_status,
                    detail=updates_out.detail,
                )
                return updates_out
            data = updates_out.data
            if data.get("stopped_changed") and data.get("stopped"):
                self._halt_audio()
                self._emit_emotion("neutral")
                self._emit_event(
                    "stopped",
                    stop_reason=data.get("stop_reason", ""),
                    stopped_by=data.get("stopped_by", ""),
                )
            elif data.get("resumed_from_stop"):
                self._emit_emotion("neutral")
                self._emit_event("resumed_from_stop", resumed=data.get("resumed", 0))

            if data.get("paused_changed"):
                if data.get("paused"):
                    self._halt_audio()
                    self._emit_event("paused")
                else:
                    self._emit_event("resumed_from_pause")

            if data.get("team_message_count", 0) > 0:
                self._emit_event("team_message", count=int(data["team_message_count"]))

            face = data.get("face")
            if isinstance(face, str) and not self.client.state.busy:
                self._emit_emotion(face)
            return updates_out

        return None

    def _refresh_after_admit(self) -> ApiOutcome:
        session_out = self.client.fetch_session()
        if not session_out.ok:
            self._emit_event(
                session_out.status,
                http_status=session_out.http_status,
                detail=session_out.detail,
            )
            return session_out

        info = session_out.data
        self._emit_emotion(info.get("face", "neutral"))
        if info.get("needs_consent"):
            self._emit_event(
                "needs_consent",
                language=info.get("language", ""),
                session_number=info.get("session_number", 0),
                total_sessions=info.get("total_sessions", 0),
            )
        else:
            self._emit_event(
                "session_ready",
                persona_name=info.get("persona_name", ""),
                language=info.get("language", ""),
                session_number=info.get("session_number", 0),
                total_sessions=info.get("total_sessions", 0),
                voice=info.get("voice", False),
                mic=info.get("mic", False),
            )
        return session_out

    def submit_consent(self, agree: bool) -> ApiOutcome:
        outcome = self.client.submit_consent(agree)
        if outcome.ok and outcome.status == "agreed":
            self._emit_event("consent_agreed")
            return self._refresh_after_admit()
        if outcome.ok and outcome.status == "declined":
            self._halt_audio()
            self._emit_emotion("neutral")
            self._emit_event("consent_declined")
            return outcome
        self._emit_event(
            outcome.status, http_status=outcome.http_status, detail=outcome.detail
        )
        return outcome

    def handle_microphone_audio(
        self, audio_bytes: bytes, content_type: str = "audio/wav"
    ) -> ApiOutcome:
        """Transcribe permitted microphone audio on server and submit non-empty text."""
        transcribe_out = self.client.transcribe_audio(audio_bytes, content_type=content_type)
        if not transcribe_out.ok:
            self._emit_event(
                transcribe_out.status,
                http_status=transcribe_out.http_status,
                detail=transcribe_out.detail,
            )
            return transcribe_out

        text = str(transcribe_out.data.get("text", "")).strip()
        if not text:
            self._emit_event("stt_empty")
            return ApiOutcome(ok=True, status="stt_empty", http_status=200)

        return self.send_user_message(text)

    def send_user_message(self, text: str) -> ApiOutcome:
        """Send a participant message through POST /api/participant/message and handle reply/voice."""
        if self.client.state.phase == SessionPhase.ACTIVE and not (
            self.client.state.paused or self.client.state.stopped
        ):
            self._emit_emotion("thinking")
            self._emit_event("thinking")

        msg_out = self.client.send_message(text)
        if not msg_out.ok:
            if msg_out.status in ("stopped", "refused", "server_error", "unreachable", "ended"):
                self._emit_emotion("neutral")
            self._emit_event(
                msg_out.status, http_status=msg_out.http_status, detail=msg_out.detail
            )
            if msg_out.status == "stopped":
                self._halt_audio()
                # Fetch /updates immediately to get stop_reason and stopped_by
                self.client.fetch_updates()
                self._emit_event(
                    "stopped",
                    stop_reason=self.client.state.stop_reason,
                    stopped_by=self.client.state.stopped_by,
                )
            return msg_out

        if msg_out.status == "sent_to_team":
            self._emit_event("sent_to_team")
            return msg_out

        # Successful persona reply (result == "ok")
        with self._lock:
            self._turn_seq += 1
            turn_id = f"srv-{self._turn_seq}"
            if turn_id in self._handled_turns:
                return msg_out
            self._handled_turns.add(turn_id)

        reply_text = str(msg_out.data.get("reply", ""))
        safety_flag = bool(msg_out.data.get("safety_flag", False))
        face = msg_out.data.get("face")
        voice_index = msg_out.data.get("voice")

        if isinstance(face, str):
            self._emit_emotion(face)

        # Resolve voice strictly according to server permission & voice index
        voice_handled_by_server = True
        tts_allowed = False
        audio_payload: bytes | None = None
        audio_type = "audio/mpeg"

        if (
            voice_index is not None
            and self.client.state.voice_allowed
            and not self.client.state.needs_consent
            and not self.client.state.stopped
            and not self.client.state.ended
            and not self.client.state.paused
        ):
            voice_out = self.client.fetch_voice(voice_index)
            if voice_out.ok:
                audio_payload = voice_out.data.get("audio")
                audio_type = str(voice_out.data.get("content_type", "audio/mpeg"))
            elif voice_out.status == "voice_unavailable":
                # Server returned 204 and disabled voice for this session: do not fall back to TTS
                self._emit_audio_status(turn_id, "unavailable", voice_out.detail)
            else:
                self._emit_audio_status(turn_id, "error", voice_out.detail)
                if self.allow_local_tts_fallback and self.client.state.voice_allowed:
                    voice_handled_by_server = False
                    tts_allowed = True

        reply_payload = {
            "turn_id": turn_id,
            "text": reply_text,
            "safety_flag": safety_flag,
            "face": face,
            "voice": voice_index,
            "source": "server",
            "server_voice_handled": voice_handled_by_server,
            "tts_allowed": tts_allowed,
            "ts": time.time(),
        }
        self._on_reply(reply_payload)
        self._emit_event(
            "reply_shown",
            turn_id=turn_id,
            safety_flag=safety_flag,
            face=face,
            voice=voice_index,
        )

        if audio_payload and self._play_audio is not None:
            self._play_server_audio(turn_id, audio_payload, audio_type)

        return msg_out

    def _play_server_audio(self, turn_id: str, audio_bytes: bytes, content_type: str) -> None:
        self._speaking = True
        self._emit_audio_status(turn_id, "started")
        try:
            self._play_audio(audio_bytes, content_type)  # type: ignore[misc]
            self._emit_audio_status(turn_id, "finished")
        except Exception as exc:  # noqa: BLE001
            self._emit_audio_status(turn_id, "error", str(exc)[:200])
        finally:
            self._speaking = False

    def end_session(self) -> ApiOutcome:
        self._halt_audio()
        outcome = self.client.end_session()
        if outcome.ok:
            self._emit_emotion("neutral")
            self._emit_event("ended", has_questionnaire=outcome.data.get("questionnaire") is not None)
        else:
            self._emit_event(
                outcome.status, http_status=outcome.http_status, detail=outcome.detail
            )
        return outcome
