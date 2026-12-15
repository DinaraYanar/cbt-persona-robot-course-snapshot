"""ROS 2 persona node: the conversation engine of the site (llm_core.cbt_chat.ChatSessionService) on topics.

One node = one session of one test conversation (conversation_id, e.g. P901-S1-B-EN-GUI-F-CL-V: Plan B,
English, Guide, female persona, Claude, voice). What happens on a participant turn, in the site's order
(server/main.py participant_message):

1. /avatar/emotion_tag "thinking" (the face thinks while the participant waits)
2. the engine builds the prompt (prompt set v2 by default; the condition from the ID; for sessions 2 and 3 the
   earlier sessions' summaries from session_memory_node), adds the tracker's hidden step hint (server/tracker.py)
   and the <time> tag, calls the model and writes the transcript, in the TEST data folder
3. meanwhile safety_filter_node checks the participant's message -> /safety/alert (a "verdict"). A stop halts the turn: no reply is
   published (if the stop came before the turn started, the model is not even called), the session ends
4. the reply goes to /persona/reply_draft; safety_filter_node checks it -> /safety/alert; at the same time Intuition
   (server/emotion.py) chooses the face. A stop keeps the reply back and ends the session
5. /llm/response (the reply, without [SAFETY_FLAG]) -> tts_synthesis_node speaks it; /avatar/emotion_tag gets
   the emotion; /session/event gets "emotion" and "turn_done" (latency, tokens, step hints) for the logger
6. near the end, when the participant said goodbye and the persona said goodbye back (Intuition's «closing»
   after the tracker's summing-up step), the session ends by itself, as on the site

/session/control "end" ends the session. Every end publishes /session/event "session_ended" with the
transcript's path and "not_shown": the places in the history of the replies the participant never saw (kept back
by a stop or for want of a verdict); session_memory_node then makes the summary for the next session without them.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path, pipeline_data_dir

REPO_ROOT = ensure_repo_on_sys_path()
from cbt_chat.llm_client import LLMCallError, MissingApiKeyError, ModelRefusalError  # noqa: E402
from cbt_chat.protocol import ProtocolError  # noqa: E402
from cbt_chat.service import ChatSessionService, SessionState  # noqa: E402
from server import emotion, tracker  # noqa: E402

SAFETY_TAG = "[SAFETY_FLAG]"
MEMORY_QOS = QoSProfile(depth=5, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)


class CbtPersonaLlmNode(Node):
    """The persona: replies through the site's engine, held back on a safety stop."""

    def __init__(self) -> None:
        super().__init__("cbt_persona_llm_node")
        self.declare_parameter("conversation_id", "P901-S1-B-EN-GUI-F-CL-V")
        self.declare_parameter("prompt_set", "v2")
        self.declare_parameter("data_dir", "")                 # empty: <repo>/ros_ws/test_data
        self.declare_parameter("allow_real_data_dir", False)
        self.declare_parameter("test_hmac_secret", "ros-pipeline-test-copy")  # empty: the study's key (llm_core loader)
        self.declare_parameter("tracker", "")                  # empty: CBT_TRACKER or v0.2; "off": no step hints
        self.declare_parameter("require_safety_flags", True)   # no verdict in time -> the reply is kept back
        self.declare_parameter("safety_wait_s", 45.0)
        self.declare_parameter("emotion_wait_s", 10.0)
        self.declare_parameter("previous_summary_wait_s", 15.0)
        self.declare_parameter("end_on_closing", True)

        self.conversation_id = str(self.get_parameter("conversation_id").value).strip().upper()
        self.persona = logic.persona_of(self.conversation_id)
        self.prompt_set = str(self.get_parameter("prompt_set").value).strip() or None
        if self.prompt_set:
            os.environ["CBT_PROMPTS"] = self.prompt_set  # the same set for anything that reads CBT_PROMPTS
        tracker_name = str(self.get_parameter("tracker").value).strip()
        if tracker_name:
            os.environ["CBT_TRACKER"] = tracker_name
        self.data_dir = pipeline_data_dir(str(self.get_parameter("data_dir").value),
                                          bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT)
        secret = str(self.get_parameter("test_hmac_secret").value)
        self.require_flags = bool(self.get_parameter("require_safety_flags").value)
        self.safety_wait = float(self.get_parameter("safety_wait_s").value)
        self.emotion_wait = float(self.get_parameter("emotion_wait_s").value)
        self.previous_wait = float(self.get_parameter("previous_summary_wait_s").value)
        self.end_on_closing = bool(self.get_parameter("end_on_closing").value)

        # as the server builds it (server/main.py): the project root is llm_core (protocol_config.json), the data the test folder
        self.service = ChatSessionService(data_dir=self.data_dir, hmac_secret=secret or None)
        self.session: SessionState | None = None
        self.ended = False
        self.flags = logic.FlagBoard()
        self.tracker_sent: list[str] = []
        self.not_shown: set[int] = set()   # history places of the replies kept back (never seen by the participant)
        self.last_step_turn = 0
        self.previous_text: str | None = None
        self._previous_ready = threading.Event()

        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-node")
        self.draft_pub = self.create_publisher(String, logic.TOPIC_DRAFT, 10)
        self.reply_pub = self.create_publisher(String, logic.TOPIC_REPLY, 10)
        self.emotion_pub = self.create_publisher(String, logic.TOPIC_EMOTION, 10)
        self.event_pub = self.create_publisher(String, logic.TOPIC_EVENT, 10)

        self.create_subscription(String, logic.TOPIC_INPUT, self._on_input, 10)
        self.create_subscription(String, logic.TOPIC_SAFETY, self._on_flag, 10)
        self.create_subscription(String, logic.TOPIC_SUMMARY, self._on_memory, MEMORY_QOS)
        self.create_subscription(String, logic.TOPIC_CONTROL, self._on_control, 10)
        self.get_logger().info(
            f"cbt_persona_llm_node ready ({self.conversation_id}, prompt set {self.prompt_set or 'default'}, "
            f"tracker {tracker.version()}, data -> {self.data_dir})")

    # --- callbacks (the executor thread) -------------------------------------------------------------------------

    def _on_input(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is None or not str(data.get("turn_id", "")):
            return
        if self.ended or self.flags.halted:
            # As on the site: after a stop the persona takes no message; it would go to the team member.
            self.get_logger().warning(f"turn {data.get('turn_id')}: the session is over, the message does not go to the model")
            self._event(kind="turn_done", turn_id=data["turn_id"], outcome="session_over")
            return
        self._worker.submit(self._turn, data)

    def _on_flag(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is not None and data.get("kind", "verdict") == "verdict":   # not the safety message itself
            self.flags.put(data)

    def _on_memory(self, msg: String) -> None:
        data = logic.loads(msg.data)
        if data is None or data.get("kind") != "previous" or str(data.get("for", "")).upper() != self.conversation_id:
            return
        self.previous_text = str(data.get("text", ""))
        self._previous_ready.set()
        self.get_logger().info(f"earlier summaries received ({len(self.previous_text)} chars, from {data.get('sources')})")

    def _on_control(self, msg: String) -> None:
        if msg.data.strip().lower() == "end":
            self._worker.submit(self._end, "ended_by_control", "")

    # --- helpers ------------------------------------------------------------------------------------------------------

    def _event(self, **payload) -> None:
        self.event_pub.publish(String(data=logic.dumps({"node": "cbt_persona_llm_node", "ts": time.time(), **payload})))

    def _face(self, name: str) -> None:
        self.emotion_pub.publish(String(data=name))

    def _start(self) -> None:
        summaries = None
        if self.persona["session_number"] > 1:
            if not self._previous_ready.wait(self.previous_wait):
                self.get_logger().warning("no earlier summaries from session_memory_node: the slot says «not available»")
            summaries = self.previous_text or None
            if not summaries:
                summaries = "\n\n".join(f"SESSION {n} SUMMARY\nNot available: no summary of this session could be made."
                                        for n in range(1, self.persona["session_number"]))
        self.session = self.service.start_session(self.conversation_id, previous_session_summaries=summaries,
                                                  prompt_set=self.prompt_set)
        config = self.session.config
        self._event(kind="session_started", conversation_id=config.conversation_id,
                    session_code=self.session.external_transcript_code,
                    condition="-".join([config.language_code, config.character_code, config.gender_code,
                                        config.model.code, str(config.input_code)]),
                    session_number=config.session_number, prompt_version=config.prompt_version,
                    model_id=config.model.model_id, tracker=tracker.version(),
                    earlier_summaries=bool(summaries))
        self.get_logger().info(f"session started: {config.conversation_id} ({config.model.model_id}, "
                               f"prompts {config.prompt_version}, persona {config.persona_name})")

    def _hidden(self) -> tuple[str, list[str]]:
        try:
            config = self.session.config
            hidden, records = tracker.hidden_for(
                config.session_number, tracker.minutes_since(self.session.started_at),
                len(self.session.history) // 2 + 1, config.prompt_blocks.get("character", ""),
                self.tracker_sent, last_step_turn=self.last_step_turn)
        except Exception as exc:  # noqa: BLE001 - as on the site: no hint, the conversation goes on
            self.get_logger().warning(f"tracker failed: {exc}")
            return "", []
        sent = []
        for record in records:
            if record["kind"] == "step":
                self.tracker_sent.append(record["id"])
                if record["sent"]:
                    sent.append(record["id"])
                    self.last_step_turn = len(self.session.history) // 2 + 1
            elif record["sent"]:
                sent.append(record["id"])
        return hidden, sent

    def _end(self, reason: str, turn_id: str) -> None:
        if self.ended or self.session is None:
            self.ended = True
            return
        self.ended = True
        self.session = self.service.end_session(self.session)
        config = self.session.config
        self._event(kind="session_ended", reason=reason, turn_id=turn_id, conversation_id=config.conversation_id,
                    session_number=config.session_number, session_code=self.session.external_transcript_code,
                    transcript_path=str(self.session.transcript_path), turns=len(self.session.history) // 2,
                    not_shown=sorted(self.not_shown))
        self.get_logger().info(f"session ended ({reason}): {len(self.session.history) // 2} turns, "
                               f"transcript {self.session.transcript_path}")

    # --- one turn (the worker thread) -------------------------------------------------------------------------------

    def _turn(self, data: dict) -> None:
        turn_id = str(data["turn_id"])
        text = str(data.get("text", "")).strip()
        if self.ended:
            return
        if self.flags.halted:
            # a stop came before this turn started: the model is not called at all
            self._face("neutral")
            self._event(kind="turn_done", turn_id=turn_id, outcome="safety_stop", model_called=False)
            self._end("safety_stop", turn_id)
            return

        self._face(emotion.WAITING)
        self._event(kind="thinking", turn_id=turn_id)
        metrics: dict = {}
        try:
            if self.session is None:
                self._start()
            hidden, steps = self._hidden()
            try:
                self.session, _metric, reply = self.service.send_turn(self.session, text, hidden=hidden)
            except ModelRefusalError as first:
                self.get_logger().warning(f"the model refused ({first.category}): asking once more, as the site does")
                self.session, _metric, reply = self.service.send_turn(self.session, text, hidden=hidden)
        except (LLMCallError, MissingApiKeyError, ModelRefusalError, ProtocolError, ValueError) as exc:
            self.get_logger().error(f"turn {turn_id}: the persona could not answer: {exc}")
            self._face("neutral")
            participant = self.flags.wait(turn_id, "participant", self.safety_wait)
            stop = participant is not None and participant.get("halt")
            self._event(kind="turn_done", turn_id=turn_id, outcome="safety_stop" if stop else "error", error=str(exc)[:300])
            if stop:
                self._end("safety_stop", turn_id)
            return

        turn = len(self.session.history) // 2
        persona_flag = SAFETY_TAG in reply.text
        shown = reply.text.replace(SAFETY_TAG, "").strip()
        metrics = {"turn": turn, "model_id": reply.model_id, "latency_s": reply.latency_s,
                   "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
                   "thinking_tokens": reply.thinking_tokens, "cache_read_tokens": reply.cache_read_tokens,
                   "persona_safety_flag": persona_flag, "step_hints": steps}

        participant = self.flags.wait(turn_id, "participant", self.safety_wait)
        ok, why = logic.reply_may_be_shown(participant, {"decision": "pass"}, self.require_flags)
        if ok and self.flags.halted:
            ok, why = False, "safety stop (another turn)"
        if not ok:
            self._hold_back(turn_id, why, metrics)
            return

        self.draft_pub.publish(String(data=logic.dumps({"turn_id": turn_id, "turn": turn, "text": shown})))
        face_job = emotion.classify_later(text, shown)   # Intuition, while the reply is checked (as on the site)
        agent = self.flags.wait(turn_id, "agent", self.safety_wait)
        ok, why = logic.reply_may_be_shown(participant, agent, self.require_flags)
        if not ok:
            self._hold_back(turn_id, why, metrics)
            return

        config = self.session.config
        self.reply_pub.publish(String(data=logic.dumps({
            "turn_id": turn_id, "turn": turn, "text": shown, "persona_safety_flag": persona_flag,
            "language": config.language_code, "gender": config.gender_code, "persona": config.persona_name,
            "participant_decision": (participant or {}).get("decision", ""), "agent_decision": (agent or {}).get("decision", ""),
            "ts": time.time(), **{k: metrics[k] for k in ("model_id", "latency_s", "input_tokens", "output_tokens")}})))
        self.get_logger().info(f"turn {turn} ({turn_id}) shown: {len(shown)} chars, model {reply.latency_s:.1f} s"
                               + (" [persona SAFETY_FLAG]" if persona_flag else ""))

        try:
            face = face_job.result(timeout=self.emotion_wait)
        except Exception as exc:  # noqa: BLE001 - the face stays neutral
            face = emotion.Emotion(emotion="neutral", error=f"not ready: {exc}"[:200])
        self._face(face.emotion)
        self._event(kind="emotion", turn_id=turn_id, turn=turn, emotion=face.emotion, sentences=face.sentences,
                    closing=face.closing, seconds=round(face.seconds, 2), input_tokens=face.input_tokens,
                    output_tokens=face.output_tokens, error=face.error, model=emotion.EMOTION_MODEL)
        self._event(kind="turn_done", turn_id=turn_id, outcome="shown", **metrics)

        if (self.end_on_closing and face.closing and not face.error and not persona_flag
                and not shown.rstrip().endswith("?")
                and tracker.summing_up_sent(self.tracker_sent, self.session.config.session_number)):
            self._end("ended_by_intuition", turn_id)

    def _hold_back(self, turn_id: str, why: str, metrics: dict) -> None:
        """The reply is not shown: a safety stop ends the session; a missing verdict only keeps this reply back."""
        self._face("neutral")
        if self.session is not None and self.session.history and self.session.history[-1].get("role") == "assistant":
            self.not_shown.add(len(self.session.history) - 1)   # the reply is in the transcript, never on the screen
        stop = why.startswith("safety stop")
        self._event(kind="turn_done", turn_id=turn_id, outcome="safety_stop" if stop else "withheld", why=why, **metrics)
        self.get_logger().warning(f"turn {turn_id}: reply NOT shown ({why})")
        if stop:
            self._end("safety_stop", turn_id)

    def shutdown(self) -> None:
        self._worker.shutdown(wait=False)
        if self.session is not None and not self.session.ended:
            try:
                self.session = self.service.end_session(self.session)   # the transcript is saved
            except Exception:  # noqa: BLE001
                pass


def main(args=None) -> None:
    rclpy.init(args=args)
    node = CbtPersonaLlmNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
