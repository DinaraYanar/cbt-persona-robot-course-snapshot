"""Authenticated HTTP client adapter for the CBT Persona FastAPI server.

Keeps participant session cookies strictly in memory (http.cookiejar.CookieJar)
and enforces server-authoritative consent, mic, voice, busy, and safety-stop
rules without re-implementing LLM or safety logic in ROS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import http.cookiejar
import json
import threading
import urllib.error
import urllib.request
from typing import Any

MAX_MESSAGE_CHARS = 4000
MAX_AUDIO_BYTES = 4_000_000

VALID_FACES = frozenset(
    {
        "neutral",
        "attentive",
        "empathic",
        "concerned",
        "thoughtful",
        "warm",
        "thinking",
    }
)


class SessionPhase(str, Enum):
    """Lifecycle phase of the ROS client's server-authenticated participant session."""

    UNAUTHENTICATED = "unauthenticated"
    WAITING_ADMISSION = "waiting_admission"
    NEEDS_CONSENT = "needs_consent"
    ACTIVE = "active"
    ENDED = "ended"


@dataclass
class ClientState:
    """In-memory state mirrored from the server. Never holds cookies or participant codes."""

    phase: SessionPhase = SessionPhase.UNAUTHENTICATED
    persona_name: str = ""
    language: str = ""
    session_number: int = 0
    total_sessions: int = 0
    needs_consent: bool = False
    paused: bool = False
    stopped: bool = False
    stopped_by: str = ""
    stop_reason: str = ""
    resumed_seen: int = 0
    ended: bool = False
    busy: bool = False
    voice_allowed: bool = False
    mic_allowed: bool = False
    current_face: str = "neutral"
    team_seen: int = 0
    end_reason: str = ""


@dataclass
class ApiOutcome:
    """Structured result of a client operation with explicit error/state reporting."""

    ok: bool
    status: str
    http_status: int = 0
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


class CbtServerClient:
    """Pure-Python HTTP client for /api/login and /api/participant/* endpoints."""

    def __init__(self, server_url: str = "http://127.0.0.1:8000", timeout_sec: float = 5.0) -> None:
        self.server_url = server_url.rstrip("/")
        self.timeout_sec = float(timeout_sec)
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar)
        )
        self._lock = threading.RLock()
        self.state = ClientState()

    def has_cookie(self) -> bool:
        """Return whether an in-memory session cookie is currently held (never its value)."""
        with self._lock:
            return any(cookie.name == "cbt_visit" for cookie in self._cookie_jar)

    def _reset_to_unauthenticated(self) -> None:
        self._cookie_jar.clear()
        self.state = ClientState(phase=SessionPhase.UNAUTHENTICATED)

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"{self.server_url}{path}"
        req = urllib.request.Request(
            url,
            data=body,
            headers=headers or {},
            method=method,
        )
        effective_timeout = self.timeout_sec if timeout is None else float(timeout)
        try:
            with self._opener.open(req, timeout=effective_timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return int(resp.status), resp_headers, resp.read()
        except urllib.error.HTTPError as exc:
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            try:
                raw = exc.read()
            except Exception:  # noqa: BLE001
                raw = b""
            return int(exc.code), resp_headers, raw

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, Any]]:
        body = None
        headers: dict[str, str] = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status_code, _headers, raw = self._request_raw(
            method, path, body=body, headers=headers, timeout=timeout
        )
        if not raw:
            return status_code, {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return status_code, parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return status_code, {}

    def login(self, participant_code: str) -> ApiOutcome:
        """Authenticate via POST /api/login. Never stores or logs the code."""
        cleaned = participant_code.strip()
        if not cleaned:
            return ApiOutcome(ok=False, status="empty_code", detail="Participant code is empty")

        with self._lock:
            self._cookie_jar.clear()
            self.state = ClientState()
            try:
                http_status, data = self._request_json("POST", "/api/login", {"code": cleaned})
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False,
                    status="unreachable",
                    detail=f"Cannot reach server: {type(exc).__name__}",
                )

            result = str(data.get("result", ""))
            if http_status == 200 and result == "waiting":
                if not self.has_cookie():
                    return ApiOutcome(
                        ok=False,
                        status="missing_cookie",
                        http_status=http_status,
                        detail="Server returned waiting without setting cbt_visit cookie",
                    )
                self.state.phase = SessionPhase.WAITING_ADMISSION
                return ApiOutcome(ok=True, status="waiting", http_status=http_status)

            if http_status == 200 and result == "password":
                return ApiOutcome(
                    ok=False,
                    status="team_code_rejected",
                    http_status=http_status,
                    detail="Team login codes cannot open a participant robot session",
                )

            if http_status == 200 and result in (
                "on_hold",
                "finished",
                "not_today",
                "not_scheduled",
                "not_yet",
            ):
                safe_detail: dict[str, Any] = {}
                for key in ("date", "start"):
                    if key in data:
                        safe_detail[key] = data[key]
                return ApiOutcome(
                    ok=False,
                    status=result,
                    http_status=http_status,
                    detail=f"Session cannot open: {result}",
                    data=safe_detail,
                )

            if http_status == 404 or result == "not_found":
                return ApiOutcome(
                    ok=False, status="not_found", http_status=http_status, detail="Code not found"
                )
            if http_status == 429 or result == "locked":
                return ApiOutcome(
                    ok=False,
                    status="locked",
                    http_status=http_status,
                    detail="Too many wrong login attempts; address temporarily locked",
                )
            if http_status >= 500 or result == "error":
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error during login",
                )

            return ApiOutcome(
                ok=False,
                status="login_failed",
                http_status=http_status,
                detail=f"Unexpected login response (http={http_status}, result={result or 'none'})",
            )

    def check_status(self) -> ApiOutcome:
        """Poll GET /api/participant/status."""
        with self._lock:
            if not self.has_cookie():
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False, status="unauthenticated", detail="No active session cookie"
                )
            try:
                http_status, data = self._request_json("GET", "/api/participant/status")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False,
                    status="unauthenticated",
                    http_status=401,
                    detail="Session cookie is unknown or expired",
                )
            if http_status >= 500:
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error checking admission status",
                )

            state = str(data.get("state", ""))
            if http_status == 200 and state == "waiting":
                self.state.phase = SessionPhase.WAITING_ADMISSION
                return ApiOutcome(ok=True, status="waiting", http_status=200)
            if http_status == 200 and state == "admitted":
                if self.state.phase == SessionPhase.WAITING_ADMISSION:
                    self.state.phase = SessionPhase.ACTIVE
                return ApiOutcome(ok=True, status="admitted", http_status=200)

            return ApiOutcome(
                ok=False,
                status="server_error",
                http_status=http_status,
                detail=f"Unexpected status payload (http={http_status}, state={state or 'none'})",
            )

    def fetch_session(self) -> ApiOutcome:
        """Fetch GET /api/participant/session after admission."""
        with self._lock:
            if not self.has_cookie():
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False, status="unauthenticated", detail="No active session cookie"
                )
            try:
                http_status, data = self._request_json("GET", "/api/participant/session")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 401:
                if self.state.phase == SessionPhase.WAITING_ADMISSION:
                    return ApiOutcome(
                        ok=False,
                        status="not_admitted",
                        http_status=401,
                        detail="Participant has not been admitted yet",
                    )
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False,
                    status="unauthenticated",
                    http_status=401,
                    detail="Session is unknown or not admitted",
                )
            if http_status >= 500:
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error fetching session info",
                )
            if http_status != 200:
                return ApiOutcome(
                    ok=False,
                    status="http_error",
                    http_status=http_status,
                    detail=f"Unexpected HTTP {http_status} from /api/participant/session",
                )

            self.state.persona_name = str(data.get("persona_name", ""))
            self.state.language = str(data.get("language", "")).upper()
            self.state.session_number = int(data.get("session_number", 0) or 0)
            self.state.total_sessions = int(data.get("total_sessions", 0) or 0)
            self.state.needs_consent = bool(data.get("needs_consent", False))
            self.state.team_seen = int(data.get("team_seen", 0) or 0)
            self.state.busy = bool(data.get("waiting_for_reply", False))
            face = str(data.get("face", "neutral") or "neutral")
            self.state.current_face = face if face in VALID_FACES else "neutral"
            self.state.voice_allowed = bool(data.get("voice", False))
            self.state.mic_allowed = bool(data.get("mic", False))

            # Inspect only structural state markers from history; never retain message text.
            for item in data.get("history", []):
                if not isinstance(item, dict):
                    continue
                who = item.get("who")
                if who == "stop" and not item.get("past"):
                    self.state.stopped = True
                    self.state.paused = False
                    self.state.stopped_by = str(item.get("name", ""))
                    self.state.stop_reason = str(item.get("reason", ""))
                elif who == "resumed":
                    self.state.stopped = False
                    self.state.resumed_seen += 1
                elif who == "pause":
                    self.state.paused = True

            if not self.state.ended:
                self.state.phase = (
                    SessionPhase.NEEDS_CONSENT
                    if self.state.needs_consent
                    else SessionPhase.ACTIVE
                )

            sanitized = {
                "persona_name": self.state.persona_name,
                "language": self.state.language,
                "session_number": self.state.session_number,
                "total_sessions": self.state.total_sessions,
                "needs_consent": self.state.needs_consent,
                "waiting_for_reply": self.state.busy,
                "face": self.state.current_face,
                "voice": self.state.voice_allowed,
                "mic": self.state.mic_allowed,
                "paused": self.state.paused,
                "stopped": self.state.stopped,
            }
            return ApiOutcome(ok=True, status="ok", http_status=200, data=sanitized)

    def submit_consent(self, agree: bool) -> ApiOutcome:
        """Explicitly submit participant consent via POST /api/participant/consent."""
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")
            if self.state.phase == SessionPhase.WAITING_ADMISSION:
                return ApiOutcome(
                    ok=False, status="not_admitted", detail="Waiting for team admission"
                )
            try:
                http_status, data = self._request_json(
                    "POST", "/api/participant/consent", {"agree": bool(agree)}
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False,
                    status="unauthenticated",
                    http_status=401,
                    detail="Session unknown or not admitted",
                )
            if http_status >= 500:
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error submitting consent",
                )

            result = str(data.get("result", ""))
            if http_status == 200 and result == "agreed":
                self.state.needs_consent = False
                if not self.state.ended:
                    self.state.phase = SessionPhase.ACTIVE
                return ApiOutcome(ok=True, status="agreed", http_status=200)
            if http_status == 200 and result == "declined":
                self.state.needs_consent = False
                self.state.ended = True
                self.state.end_reason = "consent_declined"
                self.state.phase = SessionPhase.ENDED
                return ApiOutcome(ok=True, status="declined", http_status=200)

            return ApiOutcome(
                ok=False,
                status="http_error",
                http_status=http_status,
                detail=f"Unexpected consent response (http={http_status}, result={result or 'none'})",
            )

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        content_type: str = "audio/wav",
        timeout_sec: float = 30.0,
    ) -> ApiOutcome:
        """Send microphone audio to POST /api/participant/transcribe if mic is permitted."""
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")
            if self.state.phase == SessionPhase.WAITING_ADMISSION:
                return ApiOutcome(
                    ok=False, status="not_admitted", detail="Waiting for team admission"
                )
            if self.state.needs_consent or self.state.phase == SessionPhase.NEEDS_CONSENT:
                return ApiOutcome(
                    ok=False,
                    status="needs_consent",
                    detail="Consent must be completed before microphone input",
                )
            if self.state.ended or self.state.phase == SessionPhase.ENDED:
                return ApiOutcome(ok=False, status="ended", detail="Session has ended")
            if not self.state.mic_allowed:
                return ApiOutcome(
                    ok=False,
                    status="mic_not_allowed",
                    detail="Microphone input is not enabled for this session",
                )
            if not audio_bytes:
                return ApiOutcome(ok=False, status="empty", detail="Audio recording is empty")
            if len(audio_bytes) > MAX_AUDIO_BYTES:
                return ApiOutcome(
                    ok=False,
                    status="too_long",
                    detail=f"Audio exceeds {MAX_AUDIO_BYTES} byte server limit",
                )

            try:
                http_status, _headers, raw = self._request_raw(
                    "POST",
                    "/api/participant/transcribe",
                    body=audio_bytes,
                    headers={"Content-Type": content_type},
                    timeout=timeout_sec,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            data: dict[str, Any] = {}
            if raw:
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                    if isinstance(parsed, dict):
                        data = parsed
                except ValueError:
                    data = {}

            result = str(data.get("result", ""))
            if http_status == 200 and result == "ok":
                return ApiOutcome(
                    ok=True,
                    status="ok",
                    http_status=200,
                    data={"text": str(data.get("text", ""))},
                )
            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False, status="unauthenticated", http_status=401, detail="Not authenticated"
                )
            if http_status == 403 or result == "not_allowed":
                self.state.mic_allowed = False
                return ApiOutcome(
                    ok=False,
                    status="mic_not_allowed",
                    http_status=http_status,
                    detail="Server rejected microphone transcription (not_allowed)",
                )
            if http_status == 400 or result == "empty":
                return ApiOutcome(
                    ok=False, status="empty", http_status=http_status, detail="Empty audio rejected"
                )
            if http_status == 413 or result == "too_long":
                return ApiOutcome(
                    ok=False,
                    status="too_long",
                    http_status=http_status,
                    detail="Audio recording too long for server",
                )
            if http_status >= 500 or result == "error":
                return ApiOutcome(
                    ok=False,
                    status="stt_error",
                    http_status=http_status,
                    detail="Server speech-to-text failed",
                )

            return ApiOutcome(
                ok=False,
                status="http_error",
                http_status=http_status,
                detail=f"Unexpected transcribe response (http={http_status}, result={result or 'none'})",
            )

    def send_message(self, text: str, timeout_sec: float = 45.0) -> ApiOutcome:
        """Send a participant message via POST /api/participant/message."""
        cleaned = text.strip()
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")
            if self.state.phase == SessionPhase.WAITING_ADMISSION:
                return ApiOutcome(
                    ok=False, status="not_admitted", detail="Waiting for team admission"
                )
            if self.state.needs_consent or self.state.phase == SessionPhase.NEEDS_CONSENT:
                return ApiOutcome(
                    ok=False,
                    status="needs_consent",
                    detail="Message blocked until participant consent is completed",
                )
            if self.state.ended or self.state.phase == SessionPhase.ENDED:
                return ApiOutcome(ok=False, status="ended", detail="Session has ended")
            if self.state.busy:
                return ApiOutcome(
                    ok=False,
                    status="busy",
                    detail="A previous message is still waiting for a reply",
                )
            if not cleaned or len(cleaned) > MAX_MESSAGE_CHARS:
                return ApiOutcome(
                    ok=False,
                    status="bad_message",
                    detail=f"Message must be 1..{MAX_MESSAGE_CHARS} characters",
                )

            self.state.busy = True
            try:
                http_status, data = self._request_json(
                    "POST",
                    "/api/participant/message",
                    {"text": cleaned},
                    timeout=timeout_sec,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                self.state.current_face = "neutral"
                return ApiOutcome(
                    ok=False,
                    status="unreachable",
                    detail=f"Cannot reach server: {type(exc).__name__}",
                )
            finally:
                self.state.busy = False

            result = str(data.get("result", ""))
            if http_status == 200 and result == "ok":
                face = data.get("face")
                if isinstance(face, str) and face in VALID_FACES:
                    self.state.current_face = face
                voice_val = data.get("voice")
                voice_index = int(voice_val) if isinstance(voice_val, int) and not isinstance(voice_val, bool) else None
                return ApiOutcome(
                    ok=True,
                    status="ok",
                    http_status=200,
                    data={
                        "reply": str(data.get("reply", "")),
                        "safety_flag": bool(data.get("safety_flag", False)),
                        "face": face if isinstance(face, str) and face in VALID_FACES else None,
                        "voice": voice_index,
                    },
                )

            if http_status == 200 and result == "sent_to_team":
                return ApiOutcome(
                    ok=True,
                    status="sent_to_team",
                    http_status=200,
                    detail="Session paused or stopped; message routed to research team",
                )

            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False,
                    status="unauthenticated",
                    http_status=401,
                    detail="Session unknown or not admitted",
                )
            if http_status == 400 or result == "bad_message":
                return ApiOutcome(
                    ok=False,
                    status="bad_message",
                    http_status=http_status,
                    detail="Server rejected message as empty or too long",
                )
            if http_status == 409:
                if result == "ended":
                    self.state.ended = True
                    self.state.end_reason = "ended"
                    self.state.phase = SessionPhase.ENDED
                    self.state.current_face = "neutral"
                    return ApiOutcome(
                        ok=False, status="ended", http_status=409, detail="Session has ended"
                    )
                if result == "busy":
                    return ApiOutcome(
                        ok=False, status="busy", http_status=409, detail="Server is busy"
                    )
                if result == "stopped":
                    self.state.stopped = True
                    self.state.paused = False
                    self.state.current_face = "neutral"
                    return ApiOutcome(
                        ok=False,
                        status="stopped",
                        http_status=409,
                        detail="Session stopped (safety or team)",
                    )
                if result == "refused":
                    self.state.current_face = "neutral"
                    return ApiOutcome(
                        ok=False,
                        status="refused",
                        http_status=409,
                        detail="Model declined to answer; team notified",
                    )

            self.state.current_face = "neutral"
            if http_status >= 500 or result == "error":
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error generating reply",
                )

            return ApiOutcome(
                ok=False,
                status="http_error",
                http_status=http_status,
                detail=f"Unexpected message response (http={http_status}, result={result or 'none'})",
            )

    def fetch_voice(self, index: int, timeout_sec: float = 20.0) -> ApiOutcome:
        """Download server-synthesized MP3 audio from GET /api/participant/voice/{index}."""
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")
            if self.state.phase == SessionPhase.WAITING_ADMISSION:
                return ApiOutcome(
                    ok=False, status="not_admitted", detail="Waiting for team admission"
                )
            if self.state.needs_consent or self.state.ended or self.state.stopped:
                return ApiOutcome(
                    ok=False,
                    status="voice_blocked",
                    detail="Voice playback blocked by consent, stop, or end state",
                )
            if not self.state.voice_allowed:
                return ApiOutcome(
                    ok=False,
                    status="voice_disabled",
                    detail="Voice is disabled for this session",
                )

            try:
                http_status, headers, raw = self._request_raw(
                    "GET", f"/api/participant/voice/{int(index)}", timeout=timeout_sec
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 200 and raw:
                return ApiOutcome(
                    ok=True,
                    status="ok",
                    http_status=200,
                    data={
                        "audio": raw,
                        "content_type": headers.get("content-type", "audio/mpeg"),
                    },
                )
            if http_status == 204:
                self.state.voice_allowed = False
                return ApiOutcome(
                    ok=False,
                    status="voice_unavailable",
                    http_status=204,
                    detail="No voice audio available; session continues text-only",
                )
            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False,
                    status="unauthenticated",
                    http_status=401,
                    detail="Session unknown or not admitted",
                )
            return ApiOutcome(
                ok=False,
                status="server_error" if http_status >= 500 else "http_error",
                http_status=http_status,
                detail=f"Voice endpoint returned HTTP {http_status}",
            )

    def fetch_updates(self) -> ApiOutcome:
        """Poll GET /api/participant/updates?after=<team_seen>."""
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")

            try:
                http_status, data = self._request_json(
                    "GET", f"/api/participant/updates?after={self.state.team_seen}"
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False, status="unauthenticated", http_status=401, detail="Session unknown"
                )
            if http_status >= 500:
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error polling updates",
                )
            if http_status != 200:
                return ApiOutcome(
                    ok=False,
                    status="http_error",
                    http_status=http_status,
                    detail=f"Unexpected HTTP {http_status} on /api/participant/updates",
                )

            prev_stopped = self.state.stopped
            prev_paused = self.state.paused
            prev_resumed = self.state.resumed_seen

            new_stopped = bool(data.get("stopped", False))
            new_paused = bool(data.get("paused", False))
            new_resumed = int(data.get("resumed", 0) or 0)
            messages = data.get("messages", [])
            if not isinstance(messages, list):
                messages = []

            self.state.stopped = new_stopped
            self.state.paused = new_paused
            self.state.stopped_by = str(data.get("stopped_by", ""))
            self.state.stop_reason = str(data.get("stop_reason", ""))
            self.state.resumed_seen = max(self.state.resumed_seen, new_resumed)
            self.state.team_seen += len(messages)

            face = str(data.get("face", "") or "")
            if face in VALID_FACES and not self.state.busy:
                self.state.current_face = face

            resumed_from_stop = (not new_stopped) and prev_stopped and new_resumed > prev_resumed
            if resumed_from_stop:
                self.state.current_face = "neutral"

            return ApiOutcome(
                ok=True,
                status="ok",
                http_status=200,
                data={
                    "paused": new_paused,
                    "paused_changed": new_paused != prev_paused,
                    "stopped": new_stopped,
                    "stopped_changed": new_stopped != prev_stopped,
                    "resumed_from_stop": resumed_from_stop,
                    "stopped_by": self.state.stopped_by,
                    "stop_reason": self.state.stop_reason,
                    "resumed": self.state.resumed_seen,
                    "face": self.state.current_face,
                    "team_message_count": len(messages),
                    "messages": messages,
                },
            )

    def end_session(self) -> ApiOutcome:
        """End the session via POST /api/participant/end."""
        with self._lock:
            if not self.has_cookie() or self.state.phase == SessionPhase.UNAUTHENTICATED:
                return ApiOutcome(ok=False, status="unauthenticated", detail="Not logged in")

            try:
                http_status, data = self._request_json("POST", "/api/participant/end")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return ApiOutcome(
                    ok=False, status="unreachable", detail=f"Cannot reach server: {type(exc).__name__}"
                )

            if http_status == 401:
                self._reset_to_unauthenticated()
                return ApiOutcome(
                    ok=False, status="unauthenticated", http_status=401, detail="Session unknown"
                )
            if http_status >= 500:
                return ApiOutcome(
                    ok=False,
                    status="server_error",
                    http_status=http_status,
                    detail="Server error ending session",
                )
            if http_status == 200 and str(data.get("result", "")) == "ended":
                self.state.ended = True
                self.state.end_reason = "participant_ended"
                self.state.phase = SessionPhase.ENDED
                self.state.current_face = "neutral"
                return ApiOutcome(
                    ok=True,
                    status="ended",
                    http_status=200,
                    data={"questionnaire": data.get("questionnaire")},
                )

            return ApiOutcome(
                ok=False,
                status="http_error",
                http_status=http_status,
                detail=f"Unexpected end response (http={http_status})",
            )
