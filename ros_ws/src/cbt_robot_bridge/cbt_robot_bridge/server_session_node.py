"""ROS 2 server-authoritative participant session node.

Connects directly to the CBT Persona FastAPI server using an in-memory HTTP
cookie jar, keeping login, consent, LLM, safety checks, STT, TTS audio, and
research logs authoritative on the server.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import getpass
import io
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import wave

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge.server_adapter import ServerSessionOrchestrator
from cbt_robot_bridge.server_client import CbtServerClient, MAX_AUDIO_BYTES, SessionPhase


class ServerSessionNode(Node):
    """Bridges microphone/keyboard input and ROS avatar/audio topics to the CBT server."""

    def __init__(self) -> None:
        super().__init__("server_session_node")
        self.declare_parameter("server_url", "http://127.0.0.1:8000")
        self.declare_parameter("poll_interval_sec", 1.0)
        self.declare_parameter("request_timeout_sec", 5.0)
        self.declare_parameter("enable_microphone", True)
        self.declare_parameter("enable_keyboard", False)
        self.declare_parameter("interactive_login", True)
        self.declare_parameter("sample_rate", 16000)
        self.declare_parameter("vad_threshold", 0.5)
        self.declare_parameter("silence_ms", 800)
        self.declare_parameter("max_record_seconds", 60)
        self.declare_parameter("allow_local_tts_fallback", False)

        server_url = str(self.get_parameter("server_url").value).rstrip("/")
        poll_interval = float(self.get_parameter("poll_interval_sec").value)
        timeout_sec = float(self.get_parameter("request_timeout_sec").value)
        self.enable_microphone = bool(self.get_parameter("enable_microphone").value)
        self.enable_keyboard = bool(self.get_parameter("enable_keyboard").value)
        self.interactive_login = bool(self.get_parameter("interactive_login").value)
        self.sr = int(self.get_parameter("sample_rate").value)
        self.vad_threshold = float(self.get_parameter("vad_threshold").value)
        self.silence_chunks = max(1, int(int(self.get_parameter("silence_ms").value) / 32))
        self.max_record_chunks = max(
            1, int((int(self.get_parameter("max_record_seconds").value) * self.sr) / 512)
        )
        allow_fallback = bool(self.get_parameter("allow_local_tts_fallback").value)

        self.event_pub = self.create_publisher(String, "/cbt/session_event", 10)
        self.reply_pub = self.create_publisher(String, "/llm/response", 10)
        self.emotion_pub = self.create_publisher(String, "/avatar/emotion_tag", 10)
        self.audio_status_pub = self.create_publisher(String, "/audio/playback_status", 10)

        self._pygame = None
        self._mixer_ready = False
        self._init_mixer()

        self._running = True
        self._mic_denied_logged = False
        self._consent_logged = False
        self._poll_inflight = False
        self._turn_inflight = False
        self._state_lock = threading.Lock()
        self._audio_q: queue.Queue = queue.Queue()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cbt-server-session")

        self.client = CbtServerClient(server_url=server_url, timeout_sec=timeout_sec)
        self.orchestrator = ServerSessionOrchestrator(
            self.client,
            on_event=self._publish_event,
            on_reply=self._publish_reply,
            on_emotion=self._publish_emotion,
            on_audio_status=self._publish_audio_status,
            play_audio=self._play_mp3_bytes,
            stop_audio=self._stop_audio,
            allow_local_tts_fallback=allow_fallback,
        )

        self.create_timer(poll_interval, self._poll_tick)
        self._worker.submit(self._authenticate_ephemeral)

        if self.enable_microphone:
            threading.Thread(target=self._capture_loop, name="server-mic-vad", daemon=True).start()
        if self.enable_keyboard:
            threading.Thread(target=self._keyboard_loop, name="server-kbd-input", daemon=True).start()

        self.get_logger().info(
            f"server_session_node started (server={server_url}, mic={self.enable_microphone}, "
            f"keyboard={self.enable_keyboard})"
        )

    def _init_mixer(self) -> None:
        try:
            import pygame

            pygame.mixer.init()
            self._pygame = pygame
            self._mixer_ready = True
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(f"Audio playback unavailable (mixer init failed): {exc}")

    def _publish_event(self, payload: dict) -> None:
        self.event_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))
        kind = payload.get("kind", "")
        if kind in (
            "login_rejected",
            "unauthenticated",
            "not_admitted",
            "mic_not_allowed",
            "busy",
            "stopped",
            "ended",
            "refused",
            "bad_message",
            "server_error",
            "unreachable",
            "consent_declined",
        ):
            self.get_logger().warning(
                f"Session status [{kind}] http={payload.get('http_status', 0)}: "
                f"{payload.get('detail', '')}"
            )
        elif kind == "needs_consent" and not self._consent_logged:
            self._consent_logged = True
            self.get_logger().info(
                "Participant consent required before messages can be sent. "
                "Waiting for consent completion (web UI or '/consent agree'|'/consent decline')."
            )
        elif kind in ("admitted", "session_ready", "consent_agreed", "waiting_admission"):
            self.get_logger().info(f"Session status [{kind}]")

    def _publish_reply(self, payload: dict) -> None:
        self.reply_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))

    def _publish_emotion(self, emotion: str) -> None:
        self.emotion_pub.publish(String(data=emotion))

    def _publish_audio_status(self, payload: dict) -> None:
        self.audio_status_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))

    def _play_mp3_bytes(self, audio_bytes: bytes, _content_type: str) -> None:
        if not self._mixer_ready or self._pygame is None:
            raise RuntimeError("Audio mixer is not initialized")
        with tempfile.TemporaryDirectory(prefix="cbt-srv-voice-") as tmp_dir:
            audio_path = Path(tmp_dir) / "reply.mp3"
            audio_path.write_bytes(audio_bytes)
            self._pygame.mixer.music.load(str(audio_path))
            self._pygame.mixer.music.play()
            while self._running and self._pygame.mixer.music.get_busy() and rclpy.ok():
                time.sleep(0.05)

    def _stop_audio(self) -> None:
        if self._mixer_ready and self._pygame is not None:
            try:
                self._pygame.mixer.music.stop()
            except Exception:  # noqa: BLE001
                pass

    def _authenticate_ephemeral(self) -> None:
        # Read participant code once and remove from env; never declare as ROS param or log it.
        code = os.environ.pop("CBT_PARTICIPANT_CODE", "").strip()
        if not code and self.interactive_login and sys.stdin and sys.stdin.isatty():
            try:
                code = getpass.getpass("Participant code (not logged): ").strip()
            except (EOFError, KeyboardInterrupt):
                code = ""
        if not code:
            self._publish_event(
                {
                    "kind": "unauthenticated",
                    "detail": (
                        "No ephemeral participant code supplied. Set CBT_PARTICIPANT_CODE "
                        "or run with an interactive TTY to log in."
                    ),
                    "ts": time.time(),
                }
            )
            return

        self.orchestrator.login(code)
        # Drop local reference immediately
        code = ""

    def _poll_tick(self) -> None:
        if not self._running:
            return
        with self._state_lock:
            if self._poll_inflight or self._turn_inflight:
                return
            self._poll_inflight = True

        def _run_poll() -> None:
            try:
                self.orchestrator.poll_step()
            finally:
                with self._state_lock:
                    self._poll_inflight = False

        self._worker.submit(_run_poll)

    def _pcm_to_wav_bytes(self, samples) -> bytes:
        import numpy as np

        pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sr)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def _can_capture_mic(self) -> bool:
        st = self.client.state
        return (
            st.phase == SessionPhase.ACTIVE
            and not st.needs_consent
            and not st.ended
            and not st.busy
            and not self._turn_inflight
            and st.mic_allowed
            and not self.orchestrator.is_speaking
        )

    def _capture_loop(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            import torch

            vad_model, _ = torch.hub.load(
                repo_or_dir="snakers4/silero-vad",
                model="silero_vad",
                trust_repo=True,
            )
        except Exception as exc:  # noqa: BLE001
            self.get_logger().error(f"Microphone/Silero VAD unavailable: {exc}")
            return

        def callback(indata, frames, time_info, status) -> None:
            if status:
                self.get_logger().debug(f"Audio stream status: {status}")
            self._audio_q.put(indata[:, 0].copy())

        try:
            with sd.InputStream(samplerate=self.sr, channels=1, blocksize=512, callback=callback):
                speech_buf = []
                speaking = False
                silent_count = 0

                while self._running and rclpy.ok():
                    try:
                        chunk = self._audio_q.get(timeout=0.2)
                    except queue.Empty:
                        continue

                    st = self.client.state
                    if st.phase == SessionPhase.ACTIVE and not st.mic_allowed:
                        if not self._mic_denied_logged:
                            self._mic_denied_logged = True
                            self._publish_event(
                                {
                                    "kind": "mic_not_allowed",
                                    "detail": "Microphone input not permitted by server session",
                                    "ts": time.time(),
                                }
                            )
                        speech_buf.clear()
                        speaking = False
                        silent_count = 0
                        continue

                    if not self._can_capture_mic():
                        speech_buf.clear()
                        speaking = False
                        silent_count = 0
                        continue

                    prob = float(vad_model(torch.from_numpy(chunk), self.sr).item())
                    if prob >= self.vad_threshold:
                        speaking = True
                        silent_count = 0
                        speech_buf.append(chunk)
                        if len(speech_buf) >= self.max_record_chunks:
                            audio_np = np.concatenate(speech_buf)
                            speech_buf.clear()
                            speaking = False
                            silent_count = 0
                            self._submit_audio(audio_np)
                    elif speaking:
                        speech_buf.append(chunk)
                        silent_count += 1
                        if silent_count >= self.silence_chunks:
                            audio_np = np.concatenate(speech_buf)
                            speech_buf.clear()
                            speaking = False
                            silent_count = 0
                            if len(audio_np) >= int(0.4 * self.sr):
                                self._submit_audio(audio_np)
        except Exception as exc:  # noqa: BLE001
            self.get_logger().error(f"Audio capture stopped: {exc}")

    def _submit_audio(self, audio_np) -> None:
        wav_bytes = self._pcm_to_wav_bytes(audio_np)
        if len(wav_bytes) > MAX_AUDIO_BYTES:
            self._publish_event(
                {
                    "kind": "too_long",
                    "detail": "Recorded audio exceeds server limit",
                    "ts": time.time(),
                }
            )
            return
        with self._state_lock:
            if self._turn_inflight:
                return
            self._turn_inflight = True

        def _run_voice_turn() -> None:
            try:
                self.orchestrator.handle_microphone_audio(wav_bytes, "audio/wav")
            finally:
                with self._state_lock:
                    self._turn_inflight = False

        self._worker.submit(_run_voice_turn)

    def _keyboard_loop(self) -> None:
        while self._running and rclpy.ok():
            try:
                line = input("Session > ")
            except EOFError:
                break
            cmd = line.strip()
            if not cmd:
                continue
            if cmd == "/consent agree":
                self._worker.submit(self.orchestrator.submit_consent, True)
            elif cmd == "/consent decline":
                self._worker.submit(self.orchestrator.submit_consent, False)
            elif cmd == "/end":
                self._worker.submit(self.orchestrator.end_session)
            else:
                self._worker.submit(self.orchestrator.send_user_message, cmd)

    def stop(self) -> None:
        self._running = False
        self._stop_audio()
        self._worker.shutdown(wait=False)
        if self._mixer_ready and self._pygame is not None:
            try:
                self._pygame.mixer.quit()
            except Exception:  # noqa: BLE001
                pass


def main(args=None) -> None:
    rclpy.init(args=args)
    node = ServerSessionNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
