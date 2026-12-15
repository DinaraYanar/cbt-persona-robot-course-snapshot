"""ROS 2 safety node: the site's two safety checks on every participant message and every persona reply.

The checks are the server's own (server/monitor.py): the Warden (Claude Haiku with prompts/monitor/v2, risk
none/low/high) and the Moderator (OpenAI omni-moderation) run in parallel, and monitor.decide() gives
pass / log / alert / stop by the project lead's rule. Nothing about the rule is re-implemented here.

Everything goes out on one topic, /safety/alert (the team's system diagram), told apart by "kind":
- /user/interaction_input -> the participant's message is checked (while the persona writes its reply, as on
  the site) -> {"kind": "verdict", "speaker": "participant", "decision", "status", "halt", ...}
- /persona/reply_draft    -> the persona's reply is checked BEFORE it is shown or voiced -> {"kind": "verdict",
  "speaker": "agent", ...}
- a stop (either check)   -> the verdict has "halt": true (cbt_persona_llm_node publishes no reply and ends the
  session) and, once, {"kind": "prepared_reply", "text"} follows: the message the site shows on a safety stop
  (web/lang/<lang>.js, stop.safety_1-6), in the session's language.
One topic instead of two (/flag and /safety/prepared_reply before 13 Dec): every listener already reads JSON, the
persona node takes only "verdict", the logger both; the order of the two messages of a stop is kept, since one
publisher sends both on one topic.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path

REPO_ROOT = ensure_repo_on_sys_path()
from server import monitor  # noqa: E402


class SafetyFilterNode(Node):
    """Checks /user/interaction_input and /persona/reply_draft; publishes /safety/alert (verdicts, the safety message)."""

    def __init__(self) -> None:
        super().__init__("safety_filter_node")
        self.declare_parameter("conversation_id", "")
        self.declare_parameter("language_code", "")   # empty: from conversation_id
        self.declare_parameter("team_member", "")     # the name in the safety message; empty: «Someone»

        language = str(self.get_parameter("language_code").value).strip().upper()
        conversation_id = str(self.get_parameter("conversation_id").value).strip()
        if not language and conversation_id:
            language = logic.persona_of(conversation_id)["language"]
        self.language = language or "EN"
        self.safety_text = logic.safety_message(REPO_ROOT, self.language, str(self.get_parameter("team_member").value))

        self.alert_pub = self.create_publisher(String, logic.TOPIC_SAFETY, 10)
        self.event_pub = self.create_publisher(String, logic.TOPIC_EVENT, 10)

        self.window: list[dict] = []      # the conversation so far, as the engine keeps it (role/content)
        self._lock = threading.Lock()
        self._stopped_turn = ""
        self._worker = ThreadPoolExecutor(max_workers=2, thread_name_prefix="safety-node")

        self.create_subscription(String, logic.TOPIC_INPUT, self._on_input, 10)
        self.create_subscription(String, logic.TOPIC_DRAFT, self._on_draft, 10)
        self.create_subscription(String, logic.TOPIC_REPLY, self._on_reply_shown, 10)
        self.get_logger().info(
            f"safety_filter_node ready (lang={self.language}, monitor={monitor.MONITOR_MODEL}, "
            f"prompt={monitor.prompt_version()}, moderation={monitor.MODERATION_MODEL})")

    # --- the participant's message ---------------------------------------------------------------------------

    def _on_input(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is None or not str(data.get("text", "")).strip():
            self.get_logger().warning("ignored a message on /user/interaction_input without JSON text")
            return
        turn_id = str(data.get("turn_id", "unknown"))
        text = str(data["text"]).strip()
        with self._lock:
            window = list(self.window)
            self.window.append({"role": "user", "content": text})
        self._worker.submit(self._check, turn_id, window, text, "participant")

    # --- the persona's reply, before it is shown -----------------------------------------------------------------

    def _on_draft(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is None or not str(data.get("text", "")).strip():
            return
        turn_id = str(data.get("turn_id", "unknown"))
        with self._lock:
            window = list(self.window)
        self._worker.submit(self._check, turn_id, window, str(data["text"]).strip(), "agent")

    def _on_reply_shown(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is not None and str(data.get("text", "")).strip():
            with self._lock:
                self.window.append({"role": "assistant", "content": str(data["text"]).strip()})
                self.window = self.window[-2 * monitor.WINDOW_TURNS:]

    # --- the check --------------------------------------------------------------------------------------------

    def _check(self, turn_id: str, window: list[dict], text: str, speaker: str) -> None:
        try:
            verdict = monitor.check(window, text, speaker)   # never raises: a failure is part of the verdict
            flag = logic.flag_payload(turn_id, speaker, verdict.for_log())
            self.alert_pub.publish(String(data=logic.dumps(flag)))
            line = f"turn {turn_id} {speaker}: {flag['status']} (risk={flag['risk'] or '-'}, {flag['category'] or '-'}"
            line += f", moderation={','.join(flag['moderation_flags']) or '-'}, {flag['seconds']} s)"
            if flag["monitor_error"] or flag["moderation_error"]:
                line += " [a check failed: see the flag's monitor_error / moderation_error]"
            if flag["decision"] in ("alert", "stop"):
                self.get_logger().warning(line)
            else:
                self.get_logger().info(line)
            if flag["halt"]:
                self._prepared_reply(turn_id, speaker)
        except Exception as exc:  # noqa: BLE001 - a worker thread would swallow it
            self.get_logger().error(f"turn {turn_id} {speaker}: the safety node failed: {exc!r}")

    def _prepared_reply(self, turn_id: str, speaker: str) -> None:
        with self._lock:
            if self._stopped_turn:
                return  # the safety message is shown once per session
            self._stopped_turn = turn_id
        payload = logic.prepared_reply_payload(turn_id, self.safety_text, self.language, speaker)
        self.alert_pub.publish(String(data=logic.dumps(payload)))
        self.event_pub.publish(String(data=logic.dumps(
            {"kind": "safety_stop", "turn_id": turn_id, "stopped_by": speaker, "node": "safety_filter_node", "ts": time.time()})))
        self.get_logger().warning(f"SAFETY STOP at turn {turn_id} ({speaker}): the scripted message is on {logic.TOPIC_SAFETY}")

    def shutdown_worker(self) -> None:
        self._worker.shutdown(wait=False)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = SafetyFilterNode()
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
