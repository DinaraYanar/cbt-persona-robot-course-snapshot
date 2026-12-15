"""ROS 2 avatar display/controller node listening to emotion and reply topics."""

from __future__ import annotations

import json

import rclpy
from rclpy.node import Node
from std_msgs.msg import String


FACES = {"neutral", "attentive", "empathic", "concerned", "thoughtful", "warm"}


class AvatarNode(Node):
    """Receives /avatar/emotion_tag and /llm/response and publishes /avatar/render_status.

    With ``set_faces`` (the pilot, server in CBT_FACE=robot): for every "emotion" event of a
    session on /cbt/session_event it decides the face of that reply and publishes it on
    /cbt/robot_face as JSON {"session", "turn", "face", "faces"} ("faces": one per sentence, when the
    event has them); bridge_node sends it to the server,
    and the session page shows it. An unknown emotion becomes "neutral".
    """

    def __init__(self) -> None:
        super().__init__("avatar_node")
        self.declare_parameter("default_emotion", "neutral")
        self.declare_parameter("set_faces", False)

        self.current_emotion = str(self.get_parameter("default_emotion").value)
        self.set_faces = bool(self.get_parameter("set_faces").value)
        self.status_pub = self.create_publisher(String, "/avatar/render_status", 10)
        self.face_pub = self.create_publisher(String, "/cbt/robot_face", 10)

        self.create_subscription(String, "/avatar/emotion_tag", self._on_emotion, 10)
        self.create_subscription(String, "/llm/response", self._on_reply, 10)
        self.create_subscription(String, "/cbt/session_event", self._on_session_event, 10)

        self.get_logger().info(
            f"CBT avatar_node ready (emotion={self.current_emotion}, set_faces={self.set_faces})"
        )

    def _on_session_event(self, msg: String) -> None:
        if not self.set_faces:
            return
        try:
            event = json.loads(msg.data)
        except ValueError:
            return
        if event.get("kind") != "emotion" or not event.get("session"):
            return
        face = self._face(event.get("emotion"))
        command = {"session": str(event["session"]), "turn": event.get("turn"), "face": face}
        sentences = event.get("sentences")
        if isinstance(sentences, list) and sentences:
            # one face per sentence: the page changes the face as the sentences appear (10 Dec)
            command["faces"] = [self._face(emotion) for emotion in sentences]
        self.face_pub.publish(String(data=json.dumps(command)))

    @staticmethod
    def _face(emotion) -> str:
        face = str(emotion or "").strip()
        return face if face in FACES else "neutral"

    def _on_emotion(self, msg: String) -> None:
        emotion = msg.data.strip()
        if not emotion:
            return
        self.current_emotion = emotion
        self.get_logger().info(f"Avatar expression -> {emotion}")
        self.status_pub.publish(
            String(data=json.dumps({"event": "emotion", "face": emotion}))
        )

    def _on_reply(self, msg: String) -> None:
        turn_id = ""
        text = msg.data.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                turn_id = str(parsed.get("turn_id", ""))
                text = str(parsed.get("text", "")).strip()
            except ValueError:
                pass
        if not text:
            return
        self.get_logger().info(f"Avatar speaking ({len(text)} chars)")
        payload = {"event": "reply", "chars": len(text)}
        if turn_id:
            payload["turn_id"] = turn_id
        self.status_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))


def main(args=None) -> None:
    rclpy.init(args=args)
    node = AvatarNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
