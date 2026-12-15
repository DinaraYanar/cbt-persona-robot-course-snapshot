"""ROS 2 voice node: the persona's replies as audio files, ElevenLabs first, Piper offline as the fallback.

ElevenLabs is the site's own call (server/voice.py): the voice of the persona's gender (F, M, X) and language,
eleven_flash_v2_5 with the language code, and the pitch levelling of server/voice_level.py. The key is read
from llm_core/.env by server/voice.py and never printed. If ElevenLabs gives no audio (no key, no credit, no
network) and piper_model_path names a Piper voice (.onnx), Piper speaks instead (a WAV); otherwise the reply
stays text only and /audio/playback_status says why, as the site does.

Subscribes /llm/response (the persona's replies; a reply the server already voiced in the server-authoritative
flows, "server_voice_handled", is skipped) and, only with speak_safety_reply, the safety message on /safety/alert:
on the site the stop message has no voice (decision of 2 Dec 2026: only the persona's words are voiced).
Publishes /audio/playback_status {"turn_id", "state", "path", "backend", "seconds", "duration_s", "characters",
"error"}: state "synthesized" (the file is ready; "will_play" says whether it is played here), then, with
play_audio, "playing" and "done"; "error" when there is
no voice at all. The files go to <data_dir>/ros_pipeline/tts/ (the test folder).

Playing: in WSL on a Windows laptop, Windows itself plays the file (PowerShell's SoundPlayer), because the sound
through WSLg crackled and once never ended (15 Dec 2026: noise instead of the voice, and the next reply was never
spoken); elsewhere pygame. Either way a file plays at most its length plus 15 seconds, so one stuck sound can
never hold up the next reply.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import os
import shutil
import subprocess
import sys
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path, pipeline_data_dir

REPO_ROOT = ensure_repo_on_sys_path()
from server import voice  # noqa: E402


def audio_seconds(path: Path) -> float:
    """The length of an audio file (Praat reads MP3 and WAV); 0.0 when it cannot be read."""
    try:
        import parselmouth

        return round(float(parselmouth.Sound(str(path)).duration), 2)
    except Exception:  # noqa: BLE001
        return 0.0


class TtsSynthesisNode(Node):
    """Speaks /llm/response into files (and, with play_audio, the speakers); publishes /audio/playback_status."""

    def __init__(self) -> None:
        super().__init__("tts_synthesis_node")
        self.declare_parameter("conversation_id", "")
        self.declare_parameter("tts_backend", "elevenlabs")   # "elevenlabs" (Piper as fallback) or "piper"
        self.declare_parameter("language_code", "")           # empty: from conversation_id
        self.declare_parameter("gender_code", "")             # empty: from conversation_id
        self.declare_parameter("piper_model_path", "")        # empty: CBT_PIPER_MODEL, if set
        self.declare_parameter("data_dir", "")
        self.declare_parameter("allow_real_data_dir", False)
        self.declare_parameter("play_audio", False)           # WSL has no sound device by default
        self.declare_parameter("speak_safety_reply", False)

        conversation_id = str(self.get_parameter("conversation_id").value).strip()
        persona = logic.persona_of(conversation_id) if conversation_id else {"language": "TR", "gender": "F"}
        self.backend = str(self.get_parameter("tts_backend").value).strip().lower()
        self.language = str(self.get_parameter("language_code").value).strip().upper() or persona["language"]
        self.gender = str(self.get_parameter("gender_code").value).strip().upper() or persona["gender"]
        piper_model = str(self.get_parameter("piper_model_path").value).strip() or os.environ.get("CBT_PIPER_MODEL", "")
        self.piper_model = str(Path(piper_model).expanduser()) if piper_model.strip() else ""
        self.out_dir = pipeline_data_dir(str(self.get_parameter("data_dir").value),
                                         bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT) / "ros_pipeline" / "tts"
        self.play = bool(self.get_parameter("play_audio").value)
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        self._pygame = None
        if self.play:
            self._init_mixer()

        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts-node")
        self.audio_pub = self.create_publisher(String, logic.TOPIC_PLAYBACK, 10)
        self.create_subscription(String, logic.TOPIC_REPLY, self._on_text, 10)
        if bool(self.get_parameter("speak_safety_reply").value):
            self.create_subscription(String, logic.TOPIC_SAFETY, self._on_safety, 10)
        ready = "ElevenLabs ready" if voice.available(self.gender, self.language) else "ElevenLabs NOT available (no key or voice)"
        self.get_logger().info(f"tts_synthesis_node ready (backend={self.backend}, {self.language}-{self.gender}, {ready}, "
                               f"piper={'set' if self.piper_model else 'not set'}, files -> {self.out_dir})")

    def _init_mixer(self) -> None:
        if self._windows_player():
            return  # Windows plays the files itself (see the module's text)
        try:
            import pygame

            pygame.mixer.init()
            self._pygame = pygame
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(f"audio playback unavailable (mixer init failed): {exc}")

    def _on_safety(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is not None and data.get("kind") == "prepared_reply":
            self._on_text(msg)

    def _status(self, payload: dict, state: str, **extra) -> None:
        self.audio_pub.publish(String(data=logic.dumps({**payload, "state": state, **extra, "ts": time.time()})))

    def _on_text(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is None:
            return
        turn_id = str(data.get("turn_id", "unknown"))
        text = str(data.get("text", "")).strip()
        # Not twice: the server's own voice already played it (bridge_node / server_session_node), or the
        # server did not allow a voice (consent, CBT_VOICE=off, a typed session, a stop).
        if data.get("server_voice_handled") is True or data.get("tts_allowed") is False:
            return
        if not text:
            return
        self._worker.submit(self._speak, turn_id, text)

    def _synthesize_piper(self, text: str, out_wav: Path) -> None:
        if not self.piper_model:
            raise RuntimeError("piper_model_path is empty")
        beside = Path(sys.executable).with_name("piper")   # the venv's own piper (pip install piper-tts)
        command = str(beside) if beside.is_file() else (shutil.which("piper") or "piper")
        subprocess.run([command, "--model", self.piper_model, "--output_file", str(out_wav)],
                       input=text, text=True, check=True, capture_output=True, timeout=60)

    def _speak(self, turn_id: str, text: str) -> None:
        started = time.monotonic()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        base = self.out_dir / f"{self.stamp}_{turn_id}"
        path: Path | None = None
        backend, errors = "", []
        if self.backend != "piper":
            speech = voice.speak(text, voice.voice_id_for(self.gender, self.language), self.language, self.gender)
            if speech.audio is not None:
                path, backend = base.with_suffix(".mp3"), "elevenlabs"
                path.write_bytes(speech.audio)
            else:
                errors.append(f"elevenlabs: {speech.error}")
        if path is None and (self.backend == "piper" or self.piper_model):
            try:
                path, backend = base.with_suffix(".wav"), "piper"
                self._synthesize_piper(text, path)
            except Exception as exc:  # noqa: BLE001
                path = None
                errors.append(f"piper: {exc}"[:200])
        payload = {"turn_id": turn_id, "path": str(path) if path else "", "backend": backend or "none",
                   "seconds": round(time.monotonic() - started, 2), "duration_s": audio_seconds(path) if path else 0.0,
                   "characters": len(text), "language": self.language, "gender": self.gender,
                   "error": "; ".join(errors)[:300]}
        if not path:
            self._status(payload, "error")
            self.get_logger().error(f"turn {turn_id}: no voice, text only ({payload['error']})")
            return
        will_play = self.play and (self._pygame is not None or (bool(self._windows_player()) and path.suffix.lower() == ".wav"))
        self._status(payload, "synthesized", will_play=will_play)
        self.get_logger().info(f"turn {turn_id}: {backend} {payload['duration_s']} s of audio in {payload['seconds']} s -> {path.name}")
        if will_play:
            self._status(payload, "playing")
            problem = self._play(path)
            if problem:
                self._status(payload, "error", error=f"playback: {problem}"[:300])
            else:
                self._status(payload, "done")

    @staticmethod
    def _windows_player() -> str:
        """PowerShell of Windows when this runs in WSL, else ""."""
        try:
            in_wsl = "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
        except OSError:
            in_wsl = False
        return (shutil.which("powershell.exe") or "") if in_wsl else ""

    def _play(self, audio_path: Path) -> str:
        """Play one file to the end; "" when it played, else the problem. Never longer than its length + 15 s."""
        length = audio_seconds(audio_path)
        if not length and audio_path.suffix.lower() == ".wav":
            try:
                import wave

                with wave.open(str(audio_path)) as sound:
                    length = sound.getnframes() / float(sound.getframerate())
            except Exception:  # noqa: BLE001
                length = 0.0
        limit = (length or 60.0) + 15.0
        player = self._windows_player()
        if player and audio_path.suffix.lower() == ".wav":
            try:
                windows_path = subprocess.run(["wslpath", "-w", str(audio_path)], check=True, capture_output=True,
                                              text=True, timeout=10).stdout.strip().replace("'", "''")
                subprocess.run([player, "-NoProfile", "-NonInteractive", "-Command",
                                f"(New-Object Media.SoundPlayer '{windows_path}').PlaySync()"],
                               check=True, capture_output=True, timeout=limit)
                return ""
            except Exception as exc:  # noqa: BLE001
                self.get_logger().warning(f"playback through Windows failed: {exc}")
                return str(exc)[:200]
        if self._pygame is None:
            return "no player for this file"
        try:
            self._pygame.mixer.music.load(str(audio_path))
            self._pygame.mixer.music.play()
            ends = time.monotonic() + limit
            while self._pygame.mixer.music.get_busy() and rclpy.ok():
                if time.monotonic() > ends:
                    self._pygame.mixer.music.stop()
                    return "the sound did not end: stopped"
                time.sleep(0.05)
            return ""
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(f"playback failed: {exc}")
            return str(exc)

    def shutdown_worker(self) -> None:
        self._worker.shutdown(wait=False)
        if self._pygame is not None:
            try:
                self._pygame.mixer.quit()
            except Exception:  # noqa: BLE001
                pass


def main(args=None) -> None:
    rclpy.init(args=args)
    node = TtsSynthesisNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown_worker()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
