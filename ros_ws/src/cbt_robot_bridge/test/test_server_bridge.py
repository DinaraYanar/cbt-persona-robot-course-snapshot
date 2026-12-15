"""Targeted tests for the server-authoritative ROS 2 client and adapter.

Uses a local ThreadingHTTPServer mock and an in-memory CookieJar without calling
external APIs or touching real participant data.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest import mock

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from cbt_robot_bridge.server_adapter import ServerSessionOrchestrator  # noqa: E402
from cbt_robot_bridge.server_client import (  # noqa: E402
    CbtServerClient,
    MAX_MESSAGE_CHARS,
    SessionPhase,
)

FAKE_CODE = "TEST99"
FAKE_COOKIE = "opaque-session-token-do-not-leak"
FAKE_MP3 = b"ID3-mock-mp3-audio"


class _MockServerState:
    def __init__(self) -> None:
        self.admitted = False
        self.needs_consent = True
        self.mic = True
        self.voice = True
        self.paused = False
        self.stopped = False
        self.stopped_by = ""
        self.stop_reason = ""
        self.resumed = 0
        self.ended = False
        self.busy = False
        self.face = "neutral"
        self.next_message_mode = "ok"  # ok | busy | stopped | refused | error | sent_to_team | ended
        self.next_transcribe_mode = "ok"  # ok | 403 | 502
        self.next_voice_mode = "ok"  # ok | 204
        self.received_messages: list[str] = []
        self.received_audio: list[bytes] = []
        self.team_messages: list[dict] = []
        self.last_cookie_seen = ""
        self.voice_fetches: list[int] = []
        self.requests: list[tuple[str, str]] = []


def _make_handler(state: _MockServerState):
    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict, cookie: str | None = None) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            if cookie:
                self.send_header(
                    "Set-Cookie", f"cbt_visit={cookie}; HttpOnly; Path=/; SameSite=lax"
                )
            self.end_headers()
            self.wfile.write(raw)

        def _has_valid_cookie(self) -> bool:
            cookie_hdr = self.headers.get("Cookie", "")
            state.last_cookie_seen = cookie_hdr
            return f"cbt_visit={FAKE_COOKIE}" in cookie_hdr

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            state.requests.append(("POST", path))
            raw = self._read_body()

            if path == "/api/login":
                data = json.loads(raw.decode("utf-8"))
                code = data.get("code", "")
                if code == FAKE_CODE:
                    self._send_json(200, {"result": "waiting"}, cookie=FAKE_COOKIE)
                elif code == "HOLD01":
                    self._send_json(200, {"result": "on_hold"})
                elif code == "TEAM01":
                    self._send_json(200, {"result": "password", "first_time": False})
                elif code == "LOCK01":
                    self._send_json(429, {"result": "locked"})
                else:
                    self._send_json(404, {"result": "not_found"})
                return

            if not self._has_valid_cookie() or not state.admitted:
                self._send_json(401, {"result": "unknown"})
                return

            if path == "/api/participant/consent":
                data = json.loads(raw.decode("utf-8"))
                if data.get("agree"):
                    state.needs_consent = False
                    self._send_json(200, {"result": "agreed"})
                else:
                    state.ended = True
                    self._send_json(200, {"result": "declined"})
                return

            if path == "/api/participant/transcribe":
                if state.next_transcribe_mode == "403" or not state.mic or state.ended:
                    self._send_json(403, {"result": "not_allowed"})
                    return
                if state.next_transcribe_mode == "502":
                    self._send_json(502, {"result": "error"})
                    return
                if not raw:
                    self._send_json(400, {"result": "empty"})
                    return
                state.received_audio.append(raw)
                self._send_json(200, {"result": "ok", "text": "Bugün biraz gerginim."})
                return

            if path == "/api/participant/message":
                data = json.loads(raw.decode("utf-8"))
                text = str(data.get("text", "")).strip()
                if not text or len(text) > MAX_MESSAGE_CHARS:
                    self._send_json(400, {"result": "bad_message"})
                    return
                if state.ended or state.next_message_mode == "ended":
                    state.ended = True
                    self._send_json(409, {"result": "ended"})
                    return
                if state.next_message_mode == "busy" or state.busy:
                    self._send_json(409, {"result": "busy"})
                    return
                if state.next_message_mode == "stopped":
                    state.stopped = True
                    state.stop_reason = "safety"
                    state.stopped_by = "Dr. Lee"
                    self._send_json(409, {"result": "stopped"})
                    return
                if state.next_message_mode == "refused":
                    self._send_json(409, {"result": "refused"})
                    return
                if state.next_message_mode == "error":
                    self._send_json(502, {"result": "error"})
                    return
                if state.stopped or state.paused or state.next_message_mode == "sent_to_team":
                    state.received_messages.append(text)
                    self._send_json(200, {"result": "sent_to_team"})
                    return

                state.received_messages.append(text)
                state.face = "warm"
                voice_idx = 1 if state.voice else None
                self._send_json(
                    200,
                    {
                        "result": "ok",
                        "reply": "Seni dinliyorum, bunu birlikte ele alabiliriz.",
                        "safety_flag": False,
                        "face": "warm",
                        "voice": voice_idx,
                    },
                )
                return

            if path == "/api/participant/end":
                state.ended = True
                self._send_json(200, {"result": "ended", "questionnaire": {"care": 10}})
                return

            self._send_json(404, {"result": "not_found"})

        def do_GET(self) -> None:  # noqa: N802
            path, _, query = self.path.partition("?")
            state.requests.append(("GET", path))

            if path == "/api/participant/status":
                if not self._has_valid_cookie():
                    self._send_json(401, {"state": "unknown"})
                    return
                self._send_json(200, {"state": "admitted" if state.admitted else "waiting"})
                return

            if path == "/api/participant/updates":
                if not self._has_valid_cookie():
                    self._send_json(401, {"result": "unknown"})
                    return
                after = 0
                for part in query.split("&"):
                    if part.startswith("after="):
                        after = int(part.split("=", 1)[1] or 0)
                self._send_json(
                    200,
                    {
                        "paused": state.paused,
                        "stopped": state.stopped,
                        "stopped_by": state.stopped_by,
                        "stop_reason": state.stop_reason,
                        "resumed": state.resumed,
                        "messages": state.team_messages[after:],
                        "face": state.face,
                    },
                )
                return

            if not self._has_valid_cookie() or not state.admitted:
                self._send_json(401, {"state": "unknown"})
                return

            if path == "/api/participant/session":
                self._send_json(
                    200,
                    {
                        "persona_name": "Elif",
                        "language": "TR",
                        "session_number": 1,
                        "total_sessions": 3,
                        "needs_consent": state.needs_consent,
                        "history": [],
                        "team_seen": 0,
                        "waiting_for_reply": state.busy,
                        "face": state.face,
                        "voice": state.voice,
                        "mic": state.mic,
                    },
                )
                return

            if path.startswith("/api/participant/voice/"):
                idx = int(path.rsplit("/", 1)[-1])
                state.voice_fetches.append(idx)
                if state.next_voice_mode == "204":
                    state.voice = False
                    self.send_response(204)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(FAKE_MP3)))
                self.end_headers()
                self.wfile.write(FAKE_MP3)
                return

            self._send_json(404, {"result": "not_found"})

    return MockHandler


class ServerBridgeAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _MockServerState()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"

        self.events: list[dict] = []
        self.replies: list[dict] = []
        self.emotions: list[str] = []
        self.audio_statuses: list[dict] = []
        self.played_audio: list[bytes] = []

        self.client = CbtServerClient(server_url=self.base_url, timeout_sec=2.0)
        self.orch = ServerSessionOrchestrator(
            self.client,
            on_event=self.events.append,
            on_reply=self.replies.append,
            on_emotion=self.emotions.append,
            on_audio_status=self.audio_statuses.append,
            play_audio=lambda data, _ct: self.played_audio.append(data),
        )

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_1_login_stores_cookie_in_memory_and_blocks_before_admission_and_consent(self) -> None:
        # Unauthenticated check
        self.assertEqual(self.client.check_status().status, "unauthenticated")
        self.assertEqual(self.client.send_message("Merhaba").status, "unauthenticated")

        # Login stores HttpOnly cookie in memory jar
        login_out = self.orch.login(FAKE_CODE)
        self.assertTrue(login_out.ok)
        self.assertEqual(login_out.status, "waiting")
        self.assertTrue(self.client.has_cookie())
        self.assertEqual(self.client.state.phase, SessionPhase.WAITING_ADMISSION)

        # While waiting for admission: cannot fetch session or send message or transcribe
        status_out = self.orch.poll_step()
        self.assertIsNotNone(status_out)
        self.assertEqual(status_out.status, "waiting")
        self.assertEqual(self.orch.send_user_message("Merhaba").status, "not_admitted")
        self.assertEqual(self.orch.handle_microphone_audio(b"RIFFdata").status, "not_admitted")
        self.assertEqual(self.state.received_messages, [])

        # Admit participant -> session requires consent -> messages MUST remain blocked
        self.state.admitted = True
        admit_out = self.orch.poll_step()
        self.assertIsNotNone(admit_out)
        self.assertTrue(admit_out.ok)
        self.assertEqual(self.client.state.phase, SessionPhase.NEEDS_CONSENT)
        self.assertIn("needs_consent", [e["kind"] for e in self.events])

        blocked = self.orch.send_user_message("Onay olmadan mesaj")
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.status, "needs_consent")
        self.assertEqual(
            self.orch.handle_microphone_audio(b"RIFFdata").status, "needs_consent"
        )
        self.assertEqual(self.state.received_messages, [])
        # Ensure consent was never auto-submitted
        self.assertNotIn(("POST", "/api/participant/consent"), self.state.requests)

    def test_2_consent_mic_transcribe_message_voice_and_no_double_speak(self) -> None:
        self.orch.login(FAKE_CODE)
        self.state.admitted = True
        self.orch.poll_step()
        self.assertEqual(self.client.state.phase, SessionPhase.NEEDS_CONSENT)

        consent_out = self.orch.submit_consent(True)
        self.assertTrue(consent_out.ok)
        self.assertEqual(self.client.state.phase, SessionPhase.ACTIVE)

        # Microphone allowed -> transcribe -> message -> reply + voice/{index}
        turn_out = self.orch.handle_microphone_audio(b"RIFFmockwav", content_type="audio/wav")
        self.assertTrue(turn_out.ok)
        self.assertEqual(turn_out.status, "ok")
        self.assertEqual(self.state.received_audio, [b"RIFFmockwav"])
        self.assertEqual(self.state.received_messages, ["Bugün biraz gerginim."])

        # Reply emitted once to ROS contract with server_voice_handled=True
        self.assertEqual(len(self.replies), 1)
        reply = self.replies[0]
        self.assertEqual(reply["text"], "Seni dinliyorum, bunu birlikte ele alabiliriz.")
        self.assertEqual(reply["voice"], 1)
        self.assertEqual(reply["face"], "warm")
        self.assertTrue(reply["server_voice_handled"])
        self.assertFalse(reply["tts_allowed"])

        # Voice fetched once and played once (never spoken twice)
        self.assertEqual(self.state.voice_fetches, [1])
        self.assertEqual(self.played_audio, [FAKE_MP3])
        self.assertEqual(
            [s["status"] for s in self.audio_statuses],
            ["started", "finished"],
        )
        self.assertIn("thinking", self.emotions)
        self.assertEqual(self.emotions[-1], "warm")

        # Privacy check: participant code, cookie token, and participant text never leak into events/replies
        serialized = json.dumps(
            {
                "events": self.events,
                "replies": self.replies,
                "emotions": self.emotions,
                "audio": self.audio_statuses,
            },
            ensure_ascii=False,
        )
        for secret in (FAKE_CODE, FAKE_COOKIE, "Bugün biraz gerginim."):
            self.assertNotIn(secret, serialized)

    def test_3_http_error_statuses_401_403_409_502_and_voice_204(self) -> None:
        # Login rejections
        self.assertEqual(self.orch.login("HOLD01").status, "on_hold")
        self.assertEqual(self.orch.login("TEAM01").status, "team_code_rejected")
        self.assertEqual(self.orch.login("LOCK01").status, "locked")
        self.assertEqual(self.orch.login("NOPE01").status, "not_found")

        # Activate valid session
        self.orch.login(FAKE_CODE)
        self.state.admitted = True
        self.state.needs_consent = False
        self.orch.poll_step()

        # 403 mic not allowed
        self.state.next_transcribe_mode = "403"
        mic_403 = self.orch.handle_microphone_audio(b"RIFFmockwav")
        self.assertFalse(mic_403.ok)
        self.assertEqual(mic_403.status, "mic_not_allowed")
        self.assertEqual(mic_403.http_status, 403)
        self.assertFalse(self.client.state.mic_allowed)

        # 409 busy
        self.state.next_message_mode = "busy"
        busy_out = self.orch.send_user_message("Selam")
        self.assertFalse(busy_out.ok)
        self.assertEqual(busy_out.status, "busy")
        self.assertEqual(busy_out.http_status, 409)
        self.assertEqual(self.replies, [])

        # 502 server error -> explicit error, emotion reset to neutral, no fake reply
        self.state.next_message_mode = "error"
        err_out = self.orch.send_user_message("Selam")
        self.assertFalse(err_out.ok)
        self.assertEqual(err_out.status, "server_error")
        self.assertEqual(err_out.http_status, 502)
        self.assertEqual(self.emotions[-1], "neutral")
        self.assertEqual(self.replies, [])

        # Message length guard (> 4000 chars blocked before network)
        too_long = self.orch.send_user_message("x" * (MAX_MESSAGE_CHARS + 1))
        self.assertFalse(too_long.ok)
        self.assertEqual(too_long.status, "bad_message")

        # 204 voice unavailable -> disables voice for session without playing/fallback
        self.state.next_message_mode = "ok"
        self.state.next_voice_mode = "204"
        ok_no_voice = self.orch.send_user_message("Ses yok testi")
        self.assertTrue(ok_no_voice.ok)
        self.assertEqual(len(self.replies), 1)
        self.assertEqual(self.played_audio, [])
        self.assertFalse(self.client.state.voice_allowed)
        self.assertEqual(self.audio_statuses[-1]["status"], "unavailable")

        # 409 stopped -> marks stopped and fetches /updates for stop_reason
        self.state.next_message_mode = "stopped"
        stop_out = self.orch.send_user_message("Durdurulacak")
        self.assertFalse(stop_out.ok)
        self.assertEqual(stop_out.status, "stopped")
        self.assertTrue(self.client.state.stopped)
        self.assertEqual(self.client.state.stop_reason, "safety")

        # End session + 401 when cookie invalidated
        end_out = self.orch.end_session()
        self.assertTrue(end_out.ok)
        self.assertEqual(self.client.state.phase, SessionPhase.ENDED)
        self.assertEqual(self.orch.send_user_message("Sonrası").status, "ended")

        # Simulate expired/401 cookie on updates
        self.client._cookie_jar.clear()
        self.assertEqual(self.client.fetch_updates().status, "unauthenticated")

    def test_4_consent_decline_ends_session(self) -> None:
        self.orch.login(FAKE_CODE)
        self.state.admitted = True
        self.orch.poll_step()
        out = self.orch.submit_consent(False)
        self.assertTrue(out.ok)
        self.assertEqual(out.status, "declined")
        self.assertEqual(self.client.state.phase, SessionPhase.ENDED)
        self.assertEqual(self.orch.send_user_message("Merhaba").status, "ended")


class BridgeAndTtsContractTests(unittest.TestCase):
    """Verify bridge_node single-session/JSON formatting and tts_synthesis_node duplicate guard."""

    def _rclpy_stubs(self):
        rclpy_mod = types.ModuleType("rclpy")
        rclpy_mod.ok = lambda: True
        rclpy_node_mod = types.ModuleType("rclpy.node")

        class FakeLogger:
            def info(self, *_a, **_kw): pass
            def warning(self, *_a, **_kw): pass
            def error(self, *_a, **_kw): pass
            def debug(self, *_a, **_kw): pass

        class FakeParam:
            def __init__(self, value): self.value = value

        class FakeNode:
            def __init__(self, name):
                self._name = name
                self._params = {}
                self._pubs = []
                self._subs = []
                self._timers = []

            def declare_parameter(self, name, value):
                self._params[name] = value

            def get_parameter(self, name):
                return FakeParam(self._params[name])

            def create_publisher(self, _type, topic, _qos):
                pub = mock.Mock()
                pub.topic = topic
                self._pubs.append(pub)
                return pub

            def create_subscription(self, _type, topic, cb, _qos):
                self._subs.append((topic, cb))
                return mock.Mock()

            def create_timer(self, period, cb):
                self._timers.append((period, cb))
                return mock.Mock()

            def get_logger(self):
                return FakeLogger()

        rclpy_node_mod.Node = FakeNode
        std_msgs_mod = types.ModuleType("std_msgs")
        std_msgs_msg_mod = types.ModuleType("std_msgs.msg")

        class FakeString:
            def __init__(self, data=""): self.data = data

        std_msgs_msg_mod.String = FakeString
        return {
            "rclpy": rclpy_mod,
            "rclpy.node": rclpy_node_mod,
            "std_msgs": std_msgs_mod,
            "std_msgs.msg": std_msgs_msg_mod,
        }

    def test_bridge_node_json_contract_and_single_session_lock(self) -> None:
        with mock.patch.dict(sys.modules, self._rclpy_stubs()):
            from importlib import reload
            from cbt_robot_bridge import bridge_node

            reload(bridge_node)
            node = bridge_node.ServerBridgeNode()
            self.assertTrue(node._accept_session("sessA"))
            self.assertTrue(node._accept_session("sessA"))
            # Second concurrent session must be rejected under single_session_lock
            self.assertFalse(node._accept_session("sessB"))

            node._dispatch_event(
                {"id": 1, "kind": "reply_shown", "session": "sessA", "turn": 1, "reply": "Merhaba"}
            )
            # Same reply event must not be published twice
            node._dispatch_event(
                {"id": 1, "kind": "reply_shown", "session": "sessA", "turn": 1, "reply": "Merhaba"}
            )
            self.assertEqual(node.reply_pub.publish.call_count, 1)
            published = json.loads(node.reply_pub.publish.call_args.args[0].data)
            self.assertEqual(published["text"], "Merhaba")
            self.assertTrue(published["server_voice_handled"])

    def test_pilot_avatar_sets_the_face_and_the_bridge_sends_it_with_the_turn(self) -> None:
        with mock.patch.dict(sys.modules, self._rclpy_stubs()):
            from importlib import import_module

            # fresh imports under the stubs (a module imported by another test is gone from sys.modules)
            sys.modules.pop("cbt_robot_bridge.avatar_node", None)
            sys.modules.pop("cbt_robot_bridge.bridge_node", None)
            avatar_node = import_module("cbt_robot_bridge.avatar_node")
            bridge_node = import_module("cbt_robot_bridge.bridge_node")
            msg_cls = sys.modules["std_msgs.msg"].String

            avatar = avatar_node.AvatarNode()
            avatar.set_faces = True
            event = {"id": 7, "kind": "emotion", "session": "sessB", "turn": 3, "emotion": "empathic"}
            avatar._on_session_event(msg_cls(data=json.dumps(event)))
            avatar._on_session_event(msg_cls(data=json.dumps({**event, "kind": "reply_shown"})))
            self.assertEqual(avatar.face_pub.publish.call_count, 1)  # only emotion events
            command = json.loads(avatar.face_pub.publish.call_args.args[0].data)
            self.assertEqual(command, {"session": "sessB", "turn": 3, "face": "empathic"})
            avatar._on_session_event(msg_cls(data=json.dumps({**event, "emotion": "angry"})))
            self.assertEqual(json.loads(avatar.face_pub.publish.call_args.args[0].data)["face"], "neutral")

            bridge = bridge_node.ServerBridgeNode()
            bridge.face_mode = "robot"
            with mock.patch.object(bridge_node.urllib.request, "urlopen") as urlopen:
                bridge._on_robot_face(msg_cls(data=json.dumps(command)))
            sent = urlopen.call_args.args[0]
            self.assertTrue(sent.full_url.endswith("/api/robot/face"))
            self.assertEqual(json.loads(sent.data), {"session": "sessB", "face": "empathic", "turn": 3})

            # sentence by sentence: the event's "sentences" become "faces", sent on to the server
            with_sentences = {**event, "emotion": "warm", "sentences": ["thoughtful", "angry", "warm"], "starts": [0, 5, 9]}
            avatar._on_session_event(msg_cls(data=json.dumps(with_sentences)))
            command = json.loads(avatar.face_pub.publish.call_args.args[0].data)
            self.assertEqual(command["faces"], ["thoughtful", "neutral", "warm"])
            with mock.patch.object(bridge_node.urllib.request, "urlopen") as urlopen:
                bridge._on_robot_face(msg_cls(data=json.dumps(command)))
            self.assertEqual(json.loads(urlopen.call_args.args[0].data)["faces"], ["thoughtful", "neutral", "warm"])

    def test_tts_node_skips_server_voice_handled_replies(self) -> None:
        with mock.patch.dict(sys.modules, self._rclpy_stubs()):
            from importlib import reload
            from cbt_robot_bridge import tts_synthesis_node

            reload(tts_synthesis_node)
            node = tts_synthesis_node.TtsSynthesisNode()
            node._worker = mock.Mock()
            msg_cls = sys.modules["std_msgs.msg"].String

            # Server-handled voice reply must NOT be synthesized a second time
            node._on_text(
                msg_cls(
                    data=json.dumps(
                        {
                            "turn_id": "srv-1",
                            "text": "Merhaba",
                            "server_voice_handled": True,
                            "tts_allowed": False,
                        }
                    )
                )
            )
            node._worker.submit.assert_not_called()

            # Standalone LLM reply (no server_voice_handled flag) still triggers TTS
            node._on_text(msg_cls(data=json.dumps({"turn_id": "t-1", "text": "Merhaba"})))
            node._worker.submit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
