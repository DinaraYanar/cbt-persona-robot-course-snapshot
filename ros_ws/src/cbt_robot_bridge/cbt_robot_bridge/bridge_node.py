"""ROS 2 bridge node between the CBT Persona FastAPI server and ROS topics."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

VALID_FACES = {
    "neutral",
    "attentive",
    "empathic",
    "concerned",
    "thoughtful",
    "warm",
    "thinking",
}


class ServerBridgeNode(Node):
    """Polls /api/robot/events and optionally posts robot face updates.

    Note: GET /api/robot/events is global across server visits and keyed by public
    session ID. Use ``target_session`` or ``single_session_lock`` so events from
    multiple concurrent sessions are never mixed onto one robot.
    """

    def __init__(self) -> None:
        super().__init__("bridge_node")
        self.declare_parameter("server_url", "http://127.0.0.1:8000")
        self.declare_parameter("poll_interval_sec", 0.25)
        self.declare_parameter("face_mode", "server")
        self.declare_parameter("reply_format", "json")  # "json" or "text" (legacy)
        self.declare_parameter("target_session", "")
        self.declare_parameter("single_session_lock", True)

        self.server_url = str(self.get_parameter("server_url").value).rstrip("/")
        self.poll_interval = float(self.get_parameter("poll_interval_sec").value)
        self.face_mode = str(self.get_parameter("face_mode").value).strip().lower()
        self.reply_format = str(self.get_parameter("reply_format").value).strip().lower() or "json"
        self.target_session = str(self.get_parameter("target_session").value).strip()
        self.single_session_lock = bool(self.get_parameter("single_session_lock").value)

        self.event_pub = self.create_publisher(String, "/cbt/session_event", 10)
        self.reply_pub = self.create_publisher(String, "/llm/response", 10)
        self.emotion_pub = self.create_publisher(String, "/avatar/emotion_tag", 10)

        self.face_sub = self.create_subscription(
            String, "/cbt/robot_face", self._on_robot_face, 10
        )

        self._last_event_id = 0
        self._last_session_id = self.target_session
        self._warned_foreign_sessions: set[str] = set()
        self._published_reply_keys: set[tuple[str, int, int]] = set()
        self._server_reachable: bool | None = None

        self.create_timer(self.poll_interval, self._poll_events)
        self.get_logger().info(
            f"CBT bridge_node started (server={self.server_url}, face_mode={self.face_mode}, "
            f"reply_format={self.reply_format}, single_session_lock={self.single_session_lock})"
        )

    def _accept_session(self, session_id: str) -> bool:
        if not session_id:
            return not self.target_session
        if self.target_session:
            return session_id == self.target_session
        if not self.single_session_lock:
            return True
        if not self._last_session_id:
            self._last_session_id = session_id
            return True
        if session_id == self._last_session_id:
            return True
        if session_id not in self._warned_foreign_sessions:
            self._warned_foreign_sessions.add(session_id)
            self.get_logger().warning(
                "Ignoring /api/robot/events for another concurrent session while "
                "single_session_lock is active."
            )
        return False

    def _poll_events(self) -> None:
        url = f"{self.server_url}/api/robot/events?after={self._last_event_id}"
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if self._server_reachable is not False:
                self.get_logger().warning(
                    f"CBT server returned HTTP {exc.code} on /api/robot/events"
                )
                self._server_reachable = False
            return
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            if self._server_reachable is not False:
                self.get_logger().warning(f"Waiting for CBT server at {self.server_url}: {exc}")
                self._server_reachable = False
            return

        if self._server_reachable is not True:
            self.get_logger().info(f"Connected to CBT server at {self.server_url}")
            self._server_reachable = True

        for event in payload.get("events", []):
            event_id = int(event.get("id", 0))
            if event_id <= self._last_event_id:
                continue
            self._last_event_id = event_id
            session_id = str(event.get("session") or "")
            if not self._accept_session(session_id):
                continue
            if session_id:
                self._last_session_id = session_id

            self.event_pub.publish(String(data=json.dumps(event, ensure_ascii=False)))
            self._dispatch_event(event)

    def _format_reply_payload(self, event: dict) -> str:
        reply = str(event.get("reply", ""))
        if self.reply_format == "text":
            return reply
        session_id = str(event.get("session") or "default")
        turn = event.get("turn", event.get("id", 0))
        payload = {
            "turn_id": f"{session_id}-{turn}",
            "session": session_id,
            "turn": turn,
            "text": reply,
            "language": str(event.get("language", "")),
            "source": "robot_events",
            "server_voice_handled": True,
            "ts": time.time(),
        }
        return json.dumps(payload, ensure_ascii=False)

    def _dispatch_event(self, event: dict) -> None:
        kind = event.get("kind", "")
        if kind == "thinking":
            self.emotion_pub.publish(String(data="thinking"))
        elif kind == "reply_shown":
            reply = str(event.get("reply", "")).strip()
            if not reply:
                return
            key = (
                str(event.get("session") or ""),
                int(event.get("turn", 0) or 0),
                int(event.get("id", 0) or 0),
            )
            if key in self._published_reply_keys:
                return
            self._published_reply_keys.add(key)
            self.reply_pub.publish(String(data=self._format_reply_payload(event)))
        elif kind == "emotion":
            emotion = str(event.get("emotion", "neutral"))
            if emotion in VALID_FACES:
                self.emotion_pub.publish(String(data=emotion))
        elif kind == "session_end":
            self.emotion_pub.publish(String(data="neutral"))

    def _on_robot_face(self, msg: String) -> None:
        if self.face_mode != "robot":
            return

        raw = msg.data.strip()
        session = self._last_session_id
        face = raw
        turn = None
        faces = None
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                session = str(parsed.get("session") or session)
                face = str(parsed.get("face") or "").strip()
                turn = parsed.get("turn")
                faces = parsed.get("faces")
            except ValueError:
                return

        if not session or face not in VALID_FACES:
            return

        command = {"session": session, "face": face}
        if isinstance(turn, int):
            command["turn"] = turn  # the server ignores a face for a turn that is no longer the newest
        if isinstance(faces, list) and faces and all(f in VALID_FACES for f in faces):
            command["faces"] = faces  # one per sentence
        body = json.dumps(command).encode("utf-8")
        req = urllib.request.Request(
            f"{self.server_url}/api/robot/face",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=1.5).close()
        except (urllib.error.URLError, TimeoutError) as exc:
            self.get_logger().warning(f"Failed to post robot face '{face}': {exc}")


def main(args=None) -> None:
    rclpy.init(args=args)
    node = ServerBridgeNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
