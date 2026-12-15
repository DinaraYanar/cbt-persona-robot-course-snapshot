"""ROS 2 input node: the participant's turn as text, from typing, a recording file or the microphone.

Publishes every turn on /user/interaction_input (JSON):
    {"turn_id", "source": "text" | "file" | "voice", "text", "language", "ts", "stt_seconds"}
and the participant's activity on /session/event ({"kind": "user_activity", "state": "typing" | "speaking" |
"silent"}), which avatar_movement_node turns into listening nods.

Inputs:
- /user/text_input (std_msgs/String): typed text, one turn per message
      ros2 topic pub --once /user/text_input std_msgs/msg/String "{data: 'I keep putting off my essay.'}"
- /user/audio_file (std_msgs/String): the path of a recording (wav, mp3, webm ...), transcribed with the site's
  own speech-to-text (server/stt.py: faster-whisper, the session's language, its built-in Silero VAD filter)
- the microphone (enable_microphone): Silero VAD cuts the speech into turns, server/stt.py transcribes them.
  Needs sounddevice and torch; without them (WSL has no microphone) the node says so and keeps the other inputs.
- the keyboard (enable_keyboard): only when the node runs in its own terminal (ros2 run), not under ros2 launch.
"""

from __future__ import annotations

import io
import itertools
import os
from pathlib import Path
import queue
import threading
import time
import uuid
import wave

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path

ensure_repo_on_sys_path()
from server import stt  # noqa: E402


class AudioCaptureSttNode(Node):
    """Turns typed text, recording files and microphone speech into /user/interaction_input."""

    def __init__(self) -> None:
        super().__init__("audio_capture_stt_node")
        self.declare_parameter("conversation_id", "")
        self.declare_parameter("language_code", "")      # empty: from conversation_id
        self.declare_parameter("stt_model", "")          # empty: CBT_STT_MODEL or "small" (server/stt.py)
        self.declare_parameter("sample_rate", 16000)
        self.declare_parameter("vad_threshold", 0.5)
        self.declare_parameter("silence_ms", 800)
        self.declare_parameter("enable_microphone", False)
        self.declare_parameter("enable_keyboard", False)
        self.declare_parameter("preload_stt", False)

        language = str(self.get_parameter("language_code").value).strip().upper()
        conversation_id = str(self.get_parameter("conversation_id").value).strip()
        if not language and conversation_id:
            language = logic.persona_of(conversation_id)["language"]
        self.language = language or "EN"
        model = str(self.get_parameter("stt_model").value).strip()
        if model:
            os.environ["CBT_STT_MODEL"] = model  # server/stt.py reads it when it loads the model
        self.sr = int(self.get_parameter("sample_rate").value)
        self.vad_threshold = float(self.get_parameter("vad_threshold").value)
        self.silence_chunks = max(1, int(int(self.get_parameter("silence_ms").value) / 32))

        self.input_pub = self.create_publisher(String, logic.TOPIC_INPUT, 10)
        self.event_pub = self.create_publisher(String, logic.TOPIC_EVENT, 10)
        self.create_subscription(String, logic.TOPIC_TEXT_INPUT, self._on_text, 10)
        self.create_subscription(String, logic.TOPIC_AUDIO_FILE, self._on_audio_file, 10)

        self._counter = itertools.count(1)
        self._files: queue.Queue[str] = queue.Queue()
        self.audio_q: queue.Queue = queue.Queue()
        self._running = True
        threading.Thread(target=self._file_loop, name="stt-files", daemon=True).start()

        if bool(self.get_parameter("preload_stt").value):
            stt.load_in_background()
        if bool(self.get_parameter("enable_microphone").value):
            threading.Thread(target=self._capture_loop, name="mic-vad", daemon=True).start()
        if bool(self.get_parameter("enable_keyboard").value):
            threading.Thread(target=self._keyboard_loop, name="kbd-input", daemon=True).start()

        self.get_logger().info(
            f"audio_capture_stt_node ready (lang={self.language}; inputs: {logic.TOPIC_TEXT_INPUT}, "
            f"{logic.TOPIC_AUDIO_FILE}, microphone={'on' if self.get_parameter('enable_microphone').value else 'off'})")

    # --- publishing ---------------------------------------------------------------------------------------

    def _event(self, **payload) -> None:
        self.event_pub.publish(String(data=logic.dumps({"node": "audio_capture_stt_node", "ts": time.time(), **payload})))

    def _publish_input(self, text: str, source: str, stt_seconds: float | None = None) -> None:
        cleaned = text.strip()
        if not cleaned:
            self.get_logger().warning(f"empty {source} input ignored")
            return
        payload = {
            "turn_id": f"{next(self._counter):03d}-{uuid.uuid4().hex[:6]}",
            "source": source,
            "text": cleaned,
            "language": self.language,
            "ts": time.time(),
        }
        if stt_seconds is not None:
            payload["stt_seconds"] = round(stt_seconds, 2)
        self.input_pub.publish(String(data=logic.dumps(payload)))
        self.get_logger().info(f"turn {payload['turn_id']} [{source}] {len(cleaned)} chars")

    # --- typed text and files ---------------------------------------------------------------------------------

    def _on_text(self, msg: String) -> None:
        data = logic.loads(msg.data)
        text = str(data.get("text", "")) if data is not None else msg.data
        self._event(kind="user_activity", state="typing")
        self._publish_input(text, "text")

    def _on_audio_file(self, msg: String) -> None:
        data = logic.loads(msg.data)
        path = str(data.get("path", "")) if data is not None else msg.data.strip()
        self._files.put(path)

    def _file_loop(self) -> None:
        while self._running:
            try:
                path = self._files.get(timeout=0.5)
            except queue.Empty:
                continue
            target = Path(path).expanduser()
            if not target.is_file():
                self.get_logger().error(f"no such recording: {target}")
                continue
            self._event(kind="user_activity", state="speaking", source="file")
            try:
                heard = stt.transcribe(target.read_bytes(), self.language)
            except Exception as exc:  # noqa: BLE001 - the turn is lost, the node goes on
                self.get_logger().error(f"transcription of {target.name} failed: {exc}")
                self._event(kind="user_activity", state="silent", source="file")
                continue
            self._event(kind="user_activity", state="silent", source="file")
            self.get_logger().info(f"{target.name}: {heard.audio_seconds:.1f} s of audio heard in {heard.seconds:.1f} s")
            self._publish_input(heard.text, "file", heard.seconds)

    # --- the microphone (optional) -----------------------------------------------------------------------------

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

    def _capture_loop(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            import torch

            vad_model, _ = torch.hub.load(repo_or_dir="snakers4/silero-vad", model="silero_vad", trust_repo=True)
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(
                f"microphone input unavailable ({type(exc).__name__}: {exc}); typed text and audio files still work")
            return
        stt.load_in_background()

        def callback(indata, frames, time_info, status) -> None:
            self.audio_q.put(indata[:, 0].copy())

        try:
            with sd.InputStream(samplerate=self.sr, channels=1, blocksize=512, callback=callback):
                speech_buf: list = []
                speaking = False
                silent_count = 0
                while self._running and rclpy.ok():
                    try:
                        chunk = self.audio_q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    prob = float(vad_model(torch.from_numpy(chunk), self.sr).item())
                    if prob >= self.vad_threshold:
                        if not speaking:
                            self._event(kind="user_activity", state="speaking", source="voice")
                        speaking = True
                        silent_count = 0
                        speech_buf.append(chunk)
                    elif speaking:
                        speech_buf.append(chunk)
                        silent_count += 1
                        if silent_count >= self.silence_chunks:
                            self._event(kind="user_activity", state="silent", source="voice")
                            audio_np = np.concatenate(speech_buf)
                            speech_buf.clear()
                            speaking = False
                            silent_count = 0
                            if len(audio_np) >= int(0.4 * self.sr):
                                started = time.monotonic()
                                try:
                                    heard = stt.transcribe(self._pcm_to_wav_bytes(audio_np), self.language)
                                    self._publish_input(heard.text, "voice", time.monotonic() - started)
                                except Exception as exc:  # noqa: BLE001
                                    self.get_logger().error(f"STT transcription failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            self.get_logger().error(f"audio capture stopped: {exc}")

    def _keyboard_loop(self) -> None:
        while self._running and rclpy.ok():
            try:
                line = input("Participant > ")
            except EOFError:
                self.get_logger().info("keyboard input closed (no terminal): use /user/text_input")
                break
            self._event(kind="user_activity", state="typing")
            self._publish_input(line, "text")

    def stop(self) -> None:
        self._running = False


def main(args=None) -> None:
    rclpy.init(args=args)
    node = AudioCaptureSttNode()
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
