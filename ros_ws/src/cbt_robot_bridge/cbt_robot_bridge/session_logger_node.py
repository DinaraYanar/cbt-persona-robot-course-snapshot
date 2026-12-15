"""ROS 2 session logger: every turn's times, latencies, tokens, risk flags, emotion, voice; the anonymised
transcript; the in-session ratings. CSV files in <data_dir>/ros_pipeline/logs/<start time>/:

    turns.csv            one row per participant turn (pipeline_logic.TURN_COLUMNS): input / flag / reply /
                         emotion / voice timestamps, round trip (input -> reply on /llm/response), the model's
                         latency and tokens, both safety verdicts, the persona's own [SAFETY_FLAG], whether the
                         scripted safety message went out, the tracker's step hints, the emotion, the voice file
    transcript_anon.csv  the conversation as the participant saw it, under the session's pseudonymous code (the HMAC
                         transcript code, not the internal ID); e-mail addresses and phone numbers replaced at once,
                         the personal data the Summarizer finds replaced after the session (server/redaction.py)
    ratings.csv          the in-session ratings (emotion / belief, 0-100) the Summarizer read from the conversation
    events.csv           every message on the pipeline's topics (anonymised the same way), for the timeline

Nothing here calls a model.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic
from cbt_robot_bridge._paths import ensure_repo_on_sys_path, pipeline_data_dir

REPO_ROOT = ensure_repo_on_sys_path()
from server import redaction  # noqa: E402

MEMORY_QOS = QoSProfile(depth=5, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)
TOPICS = (logic.TOPIC_INPUT, logic.TOPIC_SAFETY, logic.TOPIC_DRAFT, logic.TOPIC_REPLY, logic.TOPIC_EMOTION,
          logic.TOPIC_MOVEMENT, logic.TOPIC_RENDER, logic.TOPIC_PLAYBACK, logic.TOPIC_EVENT, logic.TOPIC_CONTROL)
LATCHED = (logic.TOPIC_SUMMARY, logic.TOPIC_RATINGS)
EVENT_COLUMNS = ["iso_time", "ts", "topic", "kind", "turn_id", "payload"]
TRANSCRIPT_COLUMNS = ["session_code", "turn", "turn_id", "role", "iso_time", "text"]
RATING_COLUMNS = ["session_code", "rating", "timepoint", "value", "user_message", "quote"]


class SessionLoggerNode(Node):
    def __init__(self) -> None:
        super().__init__("session_logger_node")
        self.declare_parameter("data_dir", "")
        self.declare_parameter("allow_real_data_dir", False)
        self.declare_parameter("log_dir", "")            # empty: <data_dir>/ros_pipeline/logs
        self.declare_parameter("expect_tts", True)       # a shown turn waits for its voice before its row is written
        self.declare_parameter("log_movement", True)

        data_dir = pipeline_data_dir(str(self.get_parameter("data_dir").value),
                                     bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT)
        log_param = str(self.get_parameter("log_dir").value).strip()
        base = pipeline_data_dir(log_param, bool(self.get_parameter("allow_real_data_dir").value), REPO_ROOT) \
            if log_param else data_dir / "ros_pipeline" / "logs"
        self.folder = base / datetime.now().strftime("%Y%m%d_%H%M%S")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.files = {name: self.folder / f"{name}.csv" for name in ("turns", "transcript_anon", "ratings", "events")}
        for name, columns in (("turns", logic.TURN_COLUMNS), ("transcript_anon", TRANSCRIPT_COLUMNS),
                              ("ratings", RATING_COLUMNS), ("events", EVENT_COLUMNS)):
            with self.files[name].open("w", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerow(columns)

        self.log = logic.TurnLog(expect_tts=bool(self.get_parameter("expect_tts").value))
        self.log_movement = bool(self.get_parameter("log_movement").value)
        self._lock = threading.Lock()
        self.rows_written = 0
        for topic in TOPICS:
            self.create_subscription(String, topic, lambda msg, t=topic: self._on_message(t, msg), 50)
        self.personal_patterns: list = []
        for topic in LATCHED:
            self.create_subscription(String, topic, lambda msg, t=topic: self._on_message(t, msg), MEMORY_QOS)
        self.create_timer(1.0, self._flush)
        self.get_logger().info(f"session_logger_node ready -> {self.folder}")

    # --- writing -----------------------------------------------------------------------------------------------------

    def _append(self, name: str, row: dict, columns: list[str]) -> None:
        with self.files[name].open("a", newline="", encoding="utf-8") as handle:
            csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore").writerow(row)

    def _on_message(self, topic: str, msg: String) -> None:
        now = time.time()
        payload = logic.loads(msg.data)
        with self._lock:
            if payload is not None:
                self.log.on_message(topic, payload, now)
            if topic == logic.TOPIC_MOVEMENT and not self.log_movement:
                return
            shown = payload if payload is not None else {"data": msg.data}
            if topic == logic.TOPIC_SUMMARY and payload is not None:
                shown = {k: v for k, v in payload.items() if k != "personal_data"}   # never the personal data itself
                shown["personal_data_kinds"] = sorted({str(i.get("kind")) for i in payload.get("personal_data") or []})
            self._append("events", {
                "iso_time": datetime.fromtimestamp(now).astimezone().isoformat(timespec="milliseconds"),
                "ts": round(now, 3), "topic": topic,
                "kind": (payload or {}).get("kind") or (payload or {}).get("action") or (payload or {}).get("status") or "",
                "turn_id": (payload or {}).get("turn_id", ""), "payload": logic.dumps(logic.scrub_payload(shown))}, EVENT_COLUMNS)
            if topic == logic.TOPIC_SUMMARY and payload is not None and payload.get("kind") == "saved":
                self._after_summary(payload)
            if topic == logic.TOPIC_RATINGS and payload is not None:
                self._ratings(payload)

    def _flush(self, flush_all: bool = False) -> None:
        with self._lock:
            for row, rec in self.log.ready(time.time(), flush_all=flush_all):
                self._append("turns", row, logic.TURN_COLUMNS)
                stamp = datetime.fromtimestamp(rec.t_input).astimezone().isoformat(timespec="seconds")
                code = self.log.session_code
                if rec.user_text:
                    self._append("transcript_anon", {"session_code": code, "turn": row.get("turn", ""), "turn_id": rec.turn_id,
                                                     "role": "participant", "iso_time": stamp,
                                                     "text": logic.scrub(rec.user_text)}, TRANSCRIPT_COLUMNS)
                if rec.reply_text:
                    self._append("transcript_anon", {"session_code": code, "turn": row.get("turn", ""), "turn_id": rec.turn_id,
                                                     "role": "persona", "iso_time": stamp,
                                                     "text": logic.scrub(rec.reply_text)}, TRANSCRIPT_COLUMNS)
                elif row.get("prepared_reply"):
                    self._append("transcript_anon", {"session_code": code, "turn": row.get("turn", ""), "turn_id": rec.turn_id,
                                                     "role": "safety_message", "iso_time": stamp,
                                                     "text": "(the scripted safety message, web/lang stop.safety_1-6)"},
                                 TRANSCRIPT_COLUMNS)
                self.rows_written += 1
                self.get_logger().info(f"turns.csv: turn {row.get('turn') or '?'} ({rec.turn_id}) outcome={row.get('outcome')} "
                                       f"round_trip={row.get('round_trip_s') or '-'} s, risk P={row.get('participant_decision') or '-'} "
                                       f"A={row.get('agent_decision') or '-'}, emotion={row.get('emotion') or '-'}, "
                                       f"voice={row.get('tts_file') or row.get('tts_error') or '-'}")

    def _after_summary(self, payload: dict) -> None:
        """The personal data the Summarizer found is replaced in this logger's own files."""
        patterns = redaction._patterns(payload.get("personal_data") or [])
        self.personal_patterns = patterns
        if patterns:
            for name in ("transcript_anon", "events"):
                path = self.files[name]
                text, count = redaction.clean_text(path.read_text(encoding="utf-8"), patterns)
                if count:
                    path.write_text(text, encoding="utf-8")
            self.get_logger().info(f"personal data replaced in the logger's files ({len(patterns)} items)")

    def _ratings(self, payload: dict) -> None:
        """/session/ratings -> ratings.csv (the quotes without the personal data)."""
        code = str(payload.get("session_code") or self.log.session_code)
        for rating in payload.get("ratings") or []:
            quote, _n = redaction.clean_text(logic.scrub(str(rating.get("quote", ""))), self.personal_patterns)
            self._append("ratings", {"session_code": code, **rating, "quote": quote}, RATING_COLUMNS)
        self.get_logger().info(f"ratings.csv: {len(payload.get('ratings') or [])} in-session ratings")

    def close(self) -> None:
        self._flush(flush_all=True)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = SessionLoggerNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
