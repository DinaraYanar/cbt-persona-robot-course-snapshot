"""ROS 2 movement node: blinking, listening nods, small head movements; the same for every persona.

As the drawn face moves on the site (web/js/face.js): the eyes blink every few seconds, the head nods while the
participant types or speaks, bobs while the persona speaks, looks aside for a moment while the persona thinks,
and tilts a little now and then. After a safety stop only the blinking goes on. The plan itself is
pipeline_logic.MovementPlanner (tested without ROS); this node feeds it the events and publishes its commands.

Listens to: /session/event (user_activity from the input node), /user/interaction_input (a turn: thinking),
/llm/response and /audio/playback_status (speaking, for the length of the voice), /safety/alert (a stop).
Publishes /avatar/movement {"action": pose | blink | nod | bob | tilt | look_aside, "state", ...}.
"""

from __future__ import annotations

import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic


class AvatarMovementNode(Node):
    def __init__(self) -> None:
        super().__init__("avatar_movement_node")
        self.declare_parameter("rate_hz", 10.0)
        self.declare_parameter("log_actions", "pose,nod")   # which actions also go to the log (all are published)
        self.planner = logic.MovementPlanner(now=time.monotonic())
        self.log_actions = {a.strip() for a in str(self.get_parameter("log_actions").value).split(",") if a.strip()}
        self.move_pub = self.create_publisher(String, logic.TOPIC_MOVEMENT, 20)
        self.create_subscription(String, logic.TOPIC_EVENT, self._on_event, 20)
        self.create_subscription(String, logic.TOPIC_INPUT, self._on_input, 10)
        self.create_subscription(String, logic.TOPIC_REPLY, self._on_reply, 10)
        self.create_subscription(String, logic.TOPIC_PLAYBACK, self._on_tts, 10)
        self.create_subscription(String, logic.TOPIC_SAFETY, self._on_flag, 10)
        self.create_timer(1.0 / max(1.0, float(self.get_parameter("rate_hz").value)), self._tick)
        self.get_logger().info("avatar_movement_node ready (blink, listening nods, speaking bob, tilt; same for every persona)")

    def _on_event(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        if data.get("kind") == "user_activity":
            state = data.get("state")
            now = time.monotonic()
            if state == "typing":
                self.planner.user_typed(now)
            elif state in ("speaking", "silent"):
                self.planner.user_speaking(state == "speaking", now)
        elif data.get("kind") == "safety_stop":
            self.planner.safety_stop(time.monotonic())

    def _on_input(self, _msg: String) -> None:
        self.planner.user_turn(time.monotonic())

    def _on_reply(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        self.planner.persona_text(str(data.get("text", "")), time.monotonic())

    def _on_tts(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        # the voice's length counts from when it starts: "playing" when it is played here, else "synthesized"
        starts = data.get("state") == "playing" or (data.get("state") == "synthesized" and not data.get("will_play"))
        if starts and float(data.get("duration_s") or 0) > 0:
            self.planner.persona_speaks(float(data["duration_s"]), time.monotonic())

    def _on_flag(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        if data.get("halt"):
            self.planner.safety_stop(time.monotonic())

    def _tick(self) -> None:
        for command in self.planner.tick(time.monotonic()):
            command["ts"] = time.time()
            self.move_pub.publish(String(data=logic.dumps(command)))
            if command["action"] in self.log_actions:
                self.get_logger().info(f"{command['action']} ({command['state']})")


def main(args=None) -> None:
    rclpy.init(args=args)
    node = AvatarMovementNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
