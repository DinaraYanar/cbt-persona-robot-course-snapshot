"""ROS 2 memory node: the cross-session memory of the persona, made by the site's own Summarizer.

- At start: the summaries of the participant's earlier sessions (session 2: of session 1; session 3: of 1 and 2,
  oldest first, joined as server/main.py _summaries_before joins them) are published once on /session/summary
  {"kind": "previous", "for": <conversation ID>, "text", "sources"} with a latched (transient local) QoS;
  cbt_persona_llm_node puts them into the prompt's {PREVIOUS_SESSION_SUMMARIES} slot. Session 1: "text" is "".
- When a session ends (/session/event "session_ended"): one Summarizer call (server/summaries.py,
  make_summary_ratings_personal: Claude Sonnet, the summariser prompt of the prompt set in use, the transcript as
  data) gives the summary, the in-session ratings (emotion and belief 0-100, server/ratings_extract.py) and the
  personal data in the participant's messages. The Summarizer never reads a reply the participant did not see:
  the replies kept back by a safety stop ("not_shown" of the session_ended event) are left out, the participant's
  own message stays (as server/main.py _summary_turns, 13 Dec 2026). The summary is saved as
  <data_dir>/summaries/<ID>.txt (the server's SummaryStore), the personal data is replaced in the session's copies
  (server/redaction.py); /session/summary {"kind": "saved", "path", "text", "personal_data", ...} and
  /session/ratings {"ratings": [{rating, timepoint, value, user_message, quote}], ...} go out (both latched).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path, pipeline_data_dir

REPO_ROOT = ensure_repo_on_sys_path()
from server import ratings_extract, redaction, summaries  # noqa: E402

MEMORY_QOS = QoSProfile(depth=5, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)


class SessionMemoryNode(Node):
    def __init__(self) -> None:
        super().__init__("session_memory_node")
        self.declare_parameter("conversation_id", "P901-S1-B-EN-GUI-F-CL-V")
        self.declare_parameter("prompt_set", "v2")
        self.declare_parameter("data_dir", "")
        self.declare_parameter("allow_real_data_dir", False)
        self.declare_parameter("redact_personal_data", True)

        self.conversation_id = str(self.get_parameter("conversation_id").value).strip().upper()
        self.persona = logic.persona_of(self.conversation_id)
        prompt_set = str(self.get_parameter("prompt_set").value).strip()
        if prompt_set:
            os.environ["CBT_PROMPTS"] = prompt_set  # server/summaries.py takes the summary section of this set
        self.data_dir = pipeline_data_dir(str(self.get_parameter("data_dir").value),
                                          bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT)
        self.store = summaries.SummaryStore(self.data_dir / "summaries")
        self.redact = bool(self.get_parameter("redact_personal_data").value)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memory-node")

        self.memory_pub = self.create_publisher(String, logic.TOPIC_SUMMARY, MEMORY_QOS)
        self.ratings_pub = self.create_publisher(String, logic.TOPIC_RATINGS, MEMORY_QOS)
        self.event_pub = self.create_publisher(String, logic.TOPIC_EVENT, 10)
        self.create_subscription(String, logic.TOPIC_EVENT, self._on_event, 20)
        self._publish_previous()
        self.get_logger().info(f"session_memory_node ready ({self.conversation_id}, summaries -> {self.store.folder}, "
                               f"summary model {summaries.SUMMARY_MODEL}, section {summaries.section_file().parent.name})")

    def _publish_previous(self) -> None:
        text, sources = logic.earlier_summaries(self.conversation_id, self.store.folder)
        payload = {"kind": "previous", "for": self.conversation_id, "session_number": self.persona["session_number"],
                   "text": text, "sources": sources, "chars": len(text), "ts": time.time()}
        self.memory_pub.publish(String(data=logic.dumps(payload)))
        if self.persona["session_number"] > 1:
            self.get_logger().info(f"earlier summaries for session {self.persona['session_number']}: "
                                   f"{sources or 'none found'} ({len(text)} chars)")

    def _on_event(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        if data.get("kind") == "session_ended" and data.get("transcript_path"):
            self._worker.submit(self._summarise, data)

    def _summarise(self, ended: dict) -> None:
        started = time.monotonic()
        internal_id = str(ended.get("conversation_id") or self.conversation_id)
        session_number = int(ended.get("session_number") or self.persona["session_number"])
        transcript = Path(str(ended["transcript_path"]))
        try:
            all_turns = summaries.turns_from_transcript(transcript)
            turns = logic.summary_turns(all_turns, ended.get("not_shown") or [])
            if len(turns) != len(all_turns):
                self.get_logger().info(f"{len(all_turns) - len(turns)} reply(s) the participant never saw left out of the summary")
            user_messages = sum(1 for turn in turns if turn["role"] == "user")
            if not user_messages:
                self.get_logger().info("nothing was said: no summary")
                return
            self.get_logger().info(f"summarising {internal_id} ({user_messages} participant messages) ...")
            text, ratings_json, personal = summaries.make_summary_ratings_personal(session_number, turns)
            self.store.save(internal_id, text)
            ratings = ratings_extract.parse(ratings_json, user_messages)
            places = 0
            if personal and self.redact:
                places = redaction.redact_session(self.data_dir, internal_id, str(ended.get("session_code", "")), personal,
                                                  self.store.folder, transcript.parent)
                text = self.store.get(internal_id) or text
            payload = {"kind": "saved", "conversation_id": internal_id, "session_number": session_number,
                       "session_code": ended.get("session_code", ""), "path": str(self.store.path_of(internal_id)),
                       "text": text, "chars": len(text), "ratings": len(ratings), "left_out_replies": len(all_turns) - len(turns),
                       "personal_data": [{"message": i.get("message"), "kind": i.get("kind"), "text": i.get("text")} for i in personal],
                       "redacted_places": places, "seconds": round(time.monotonic() - started, 1),
                       "model": summaries.SUMMARY_MODEL, "ratings_prompt": ratings_extract.prompt_version(), "ts": time.time()}
            self.memory_pub.publish(String(data=logic.dumps(payload)))
            self.ratings_pub.publish(String(data=logic.dumps(
                {"conversation_id": internal_id, "session_number": session_number,
                 "session_code": ended.get("session_code", ""), "ratings": ratings, "user_messages": user_messages,
                 "model": summaries.SUMMARY_MODEL, "prompt_version": ratings_extract.prompt_version(), "ts": time.time()})))
            self.get_logger().info(f"summary saved: {self.store.path_of(internal_id)} ({len(text)} chars, "
                                   f"{len(ratings)} ratings, {len(personal)} personal data items, {payload['seconds']} s)")
        except Exception as exc:  # noqa: BLE001 - as on the site: noted; the summary can be made again later
            self.memory_pub.publish(String(data=logic.dumps(
                {"kind": "failed", "conversation_id": internal_id, "error": str(exc)[:300], "ts": time.time()})))
            self.get_logger().error(f"summary of {internal_id} failed: {exc}")

    def shutdown_worker(self) -> None:
        self._worker.shutdown(wait=True, cancel_futures=False)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = SessionMemoryNode()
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
