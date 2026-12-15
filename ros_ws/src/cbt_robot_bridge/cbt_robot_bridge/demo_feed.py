"""A participant for the demo, without a microphone: sends turns to the running pipeline one at a time.

    ros2 run cbt_robot_bridge demo_feed "I keep putting off my essay." "I think I'm just lazy."
    ros2 run cbt_robot_bridge demo_feed --file turns.txt --end
    ros2 run cbt_robot_bridge demo_feed --audio /path/to/recording.mp3

Each turn goes to /user/text_input (or, with --audio, its path to /user/audio_file); the next one waits until the
persona node says the turn is done (/session/event "turn_done") and, with --wait-tts, until its voice file is
there. The persona's replies and the safety message are printed. --end sends "end" on /session/control at the end
(the session ends and session_memory_node makes the summary). Not part of the launch file: a tool, like a
participant at the keyboard.
"""

from __future__ import annotations

import argparse
import threading
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from cbt_robot_bridge import pipeline_logic as logic


class DemoFeed(Node):
    def __init__(self) -> None:
        super().__init__("demo_feed")
        self.text_pub = self.create_publisher(String, logic.TOPIC_TEXT_INPUT, 10)
        self.audio_pub = self.create_publisher(String, logic.TOPIC_AUDIO_FILE, 10)
        self.control_pub = self.create_publisher(String, logic.TOPIC_CONTROL, 10)
        self.done = threading.Event()
        self.voiced = threading.Event()
        self.session_over = False
        self.create_subscription(String, logic.TOPIC_EVENT, self._on_event, 20)
        self.create_subscription(String, logic.TOPIC_REPLY, self._on_reply, 10)
        self.create_subscription(String, logic.TOPIC_SAFETY, self._on_prepared, 10)
        self.create_subscription(String, logic.TOPIC_PLAYBACK, self._on_tts, 10)
        self.create_subscription(String, logic.TOPIC_INPUT, self._on_input, 10)

    def _on_input(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        print(f"\nPARTICIPANT [{data.get('source')}, {data.get('turn_id')}]: {data.get('text')}", flush=True)

    def _on_event(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        if data.get("kind") == "turn_done":
            print(f"  -> turn done: {data.get('outcome')}" + (f" ({data.get('why')})" if data.get("why") else ""), flush=True)
            if data.get("outcome") != "shown":
                self.voiced.set()
            self.done.set()
        elif data.get("kind") == "session_ended":
            self.session_over = True
            print(f"  -> session ended: {data.get('reason')}", flush=True)

    def _on_reply(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        print(f"PERSONA [turn {data.get('turn')}]: {data.get('text')}", flush=True)

    def _on_prepared(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        if data.get("kind") == "prepared_reply":
            print(f"SAFETY MESSAGE: {data.get('text')}", flush=True)

    def _on_tts(self, msg: String) -> None:
        data = logic.loads(msg.data) or {}
        state = data.get("state")
        if state in ("synthesized", "error"):
            print(f"  -> voice: {data.get('backend')} {data.get('path') or data.get('error')}", flush=True)
        # the next turn waits until the voice was heard (played here) or at least made
        if state in ("done", "error") or (state == "synthesized" and not data.get("will_play")):
            self.voiced.set()

    def wait_for_pipeline(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.text_pub.get_subscription_count() > 0 and self.count_subscribers(logic.TOPIC_INPUT) > 0:
                return True
            time.sleep(0.2)
        return False


def main(args=None) -> None:
    parser = argparse.ArgumentParser(description="Send participant turns to the running CBT pipeline.")
    parser.add_argument("turns", nargs="*", help="the participant's messages, one per turn")
    parser.add_argument("--file", help="a text file, one turn per line")
    parser.add_argument("--audio", action="append", default=[], help="a recording to transcribe (can repeat)")
    parser.add_argument("--wait-tts", action="store_true", help="wait for each reply's voice file too")
    parser.add_argument("--timeout", type=float, default=150.0, help="seconds to wait for one turn")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between turns")
    parser.add_argument("--end", action="store_true", help="end the session after the last turn")
    options, ros_args = parser.parse_known_args(args)

    turns = [("text", t) for t in options.turns]
    if options.file:
        with open(options.file, encoding="utf-8") as handle:
            turns += [("text", line.strip()) for line in handle if line.strip()]
    turns += [("audio", path) for path in options.audio]

    rclpy.init(args=ros_args)
    node = DemoFeed()
    spinner = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spinner.start()
    try:
        if not node.wait_for_pipeline(30.0):
            print("the pipeline is not running (no subscriber on /user/text_input)")
            return
        time.sleep(1.0)
        for kind, value in turns:
            if node.session_over:
                print("the session is over: the remaining turns are not sent")
                break
            node.done.clear()
            node.voiced.clear()
            (node.text_pub if kind == "text" else node.audio_pub).publish(String(data=value))
            if not node.done.wait(options.timeout):
                print(f"  -> no answer within {options.timeout} s")
            elif options.wait_tts and not node.voiced.wait(60.0):
                print("  -> no voice file within 60 s")
            time.sleep(options.pause)
        if options.end and not node.session_over:
            node.control_pub.publish(String(data="end"))
            print("sent: end", flush=True)
            time.sleep(2.0)
    finally:
        if rclpy.ok():
            rclpy.shutdown()     # ends rclpy.spin in the spinner thread first
        spinner.join(timeout=3.0)
        node.destroy_node()


if __name__ == "__main__":
    main()
