"""ROS 2 avatar display node: the persona's drawn face, following /avatar/emotion_tag; works without a screen.

The faces are the site's own drawings (web/img/faces, the layers and order of web/js/face.js). At start the node
draws each expression of the persona's face once into PNG files (face_render.py, Pillow) under
<data_dir>/ros_pipeline/faces/; then for every emotion tag it publishes /avatar/render_status
{"event": "rendered", "emotion", "face", "avatar", "image", "turn_id", "window", "ts"} and logs it, and keeps
current_face.png (a copy of the face shown now) next to them. A window (pygame) is optional: headless=false and a
display (WSLg on Windows). /llm/response is read only to know which reply the face belongs to.

Expressions: neutral, attentive, empathic, concerned, thoughtful, warm (Intuition, server/emotion.py) and
thinking (while the participant waits); anything else is shown as neutral, as the site does.
Also used by cbt_server_robot.launch.py (server_session_node publishes /avatar/emotion_tag and /llm/response).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import face_render
from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import default_assets_dir, ensure_repo_on_sys_path, pipeline_data_dir

REPO_ROOT = ensure_repo_on_sys_path()


class AvatarDisplayNode(Node):
    """Shows (or, headless, records) the face for /avatar/emotion_tag; publishes /avatar/render_status."""

    def __init__(self) -> None:
        super().__init__("avatar_display_node")
        self.declare_parameter("conversation_id", "")
        self.declare_parameter("avatar", "")             # A, M or F; empty: from the persona's gender
        self.declare_parameter("faces_dir", "")          # empty: <repo>/web/img/faces
        self.declare_parameter("assets_dir", str(default_assets_dir(REPO_ROOT)))  # <emotion>.png here wins, if any
        self.declare_parameter("default_emotion", "neutral")
        self.declare_parameter("headless", True)
        self.declare_parameter("image_width", 480)
        self.declare_parameter("data_dir", "")
        self.declare_parameter("allow_real_data_dir", False)

        conversation_id = str(self.get_parameter("conversation_id").value).strip()
        avatar = str(self.get_parameter("avatar").value).strip().upper()
        if not avatar:
            avatar = logic.avatar_of(logic.persona_of(conversation_id)["gender"]) if conversation_id else "A"
        self.avatar = avatar
        faces = str(self.get_parameter("faces_dir").value).strip()
        self.faces_dir = Path(faces).expanduser() if faces else REPO_ROOT / "web" / "img" / "faces"
        assets = str(self.get_parameter("assets_dir").value).strip()
        self.assets_dir = Path(assets).expanduser() if assets else default_assets_dir(REPO_ROOT)
        self.out_dir = pipeline_data_dir(str(self.get_parameter("data_dir").value),
                                         bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT) / "ros_pipeline" / "faces"
        self.width = int(self.get_parameter("image_width").value)
        self.headless = bool(self.get_parameter("headless").value)
        self.current = ""
        self.last_turn = ""
        self.images: dict[str, Path] = {}
        self._prepare_faces()

        self.status_pub = self.create_publisher(String, logic.TOPIC_RENDER, 10)
        self.create_subscription(String, logic.TOPIC_EMOTION, self._on_emotion, 10)
        self.create_subscription(String, logic.TOPIC_REPLY, self._on_reply, 10)

        self._pygame = None
        self._screen = None
        self._dirty = True
        self._init_window()
        self.create_timer(1.0 / 20.0, self._render_tick)
        self._show(str(self.get_parameter("default_emotion").value).strip() or "neutral")
        self.get_logger().info(f"avatar_display_node ready (face {self.avatar}, {len(self.images)} expressions drawn, "
                               f"window={'yes' if self._screen is not None else 'no (headless)'}, images -> {self.out_dir})")

    # --- the pictures ------------------------------------------------------------------------------------------

    def _prepare_faces(self) -> None:
        for name in face_render.EXPRESSIONS:
            own = self.assets_dir / f"{name}.png"
            if own.is_file():
                self.images[name] = own
                continue
            try:
                self.images[name] = face_render.render(self.faces_dir, self.avatar, name,
                                                       self.out_dir / f"{self.avatar}_{name}.png", self.width)
            except Exception as exc:  # noqa: BLE001 - then the face is shown by its name only
                self.get_logger().warning(f"could not draw {self.avatar}/{name}: {exc}")

    def _init_window(self) -> None:
        if self.headless:
            return
        try:
            import pygame

            pygame.init()
            self._screen = pygame.display.set_mode((self.width, round(self.width * 1.2)))
            pygame.display.set_caption("CBT persona")
            self._pygame = pygame
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(f"no window ({exc}); running headless")
            self._pygame = None
            self._screen = None

    # --- callbacks --------------------------------------------------------------------------------------------------

    def _on_emotion(self, msg: String) -> None:
        data = logic.loads(msg.data)
        name = str(data.get("emotion", "")) if data is not None else msg.data.strip()
        if name:
            self._show(name)

    def _on_reply(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is not None:
            self.last_turn = str(data.get("turn_id", ""))

    def _show(self, emotion: str) -> None:
        face = emotion if emotion in face_render.EXPRESSIONS else "neutral"
        image = self.images.get(face)
        if image is not None:
            try:
                shutil.copyfile(image, self.out_dir / "current_face.png")
            except OSError:
                pass
        if face == "thinking":
            self.last_turn = ""   # the next reply is not here yet
        self.current = face
        self._dirty = True
        payload = {"event": "rendered", "emotion": emotion, "face": face, "avatar": self.avatar,
                   "image": str(image) if image else "", "turn_id": self.last_turn, "window": self._screen is not None,
                   "ts": time.time()}
        self.status_pub.publish(String(data=logic.dumps(payload)))
        self.get_logger().info(f"face -> {face}" + (f" (asked: {emotion})" if face != emotion else "")
                               + (f"  [{image.name}]" if image else ""))

    def _render_tick(self) -> None:
        if self._pygame is None or self._screen is None:
            return
        for event in self._pygame.event.get():
            if event.type == self._pygame.QUIT:
                self._pygame.quit()
                self._pygame = None
                self._screen = None
                return
        if not self._dirty:
            return
        image = self.images.get(self.current)
        if image is not None:
            surface = self._pygame.image.load(str(image))
            self._screen.blit(self._pygame.transform.smoothscale(surface, self._screen.get_size()), (0, 0))
        else:
            self._screen.fill((30, 34, 42))
        self._pygame.display.flip()
        self._dirty = False

    def close_display(self) -> None:
        if self._pygame is not None:
            try:
                self._pygame.quit()
            except Exception:  # noqa: BLE001
                pass


def main(args=None) -> None:
    rclpy.init(args=args)
    node = AvatarDisplayNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close_display()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
