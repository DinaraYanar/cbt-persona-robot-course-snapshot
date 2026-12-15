"""Tests of the pipeline's own logic, without ROS running and without any model call.

pipeline_logic.py (payloads, safety routing, the movement plan, the turn log), face_render.py, and the safety
and persona nodes' routing with rclpy stubbed out and the server's checks mocked.
"""

from __future__ import annotations

from concurrent.futures import Future
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

PKG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PKG_ROOT.parents[2]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from cbt_robot_bridge import face_render  # noqa: E402
from cbt_robot_bridge import pipeline_logic as logic  # noqa: E402


class IdAndFolders(unittest.TestCase):
    def test_persona_of_the_test_id(self) -> None:
        persona = logic.persona_of("P901-S1-B-EN-GUI-F-CL-V")
        self.assertEqual(persona, {"participant": "P901", "session_number": 1, "plan": "B", "language": "EN",
                                   "character": "GUI", "gender": "F", "model": "CL", "input": "V"})
        self.assertEqual(logic.persona_of("p901-s3-a-ru-sup-a-gp-t")["gender"], "X")
        with self.assertRaises(ValueError):
            logic.persona_of("P901-S1-TR-W-F-CL-P1-V")   # the old format of the first pipeline
        self.assertEqual(logic.with_session("P901-S1-B-EN-GUI-F-CL-V", 2), "P901-S2-B-EN-GUI-F-CL-V")
        self.assertEqual([logic.avatar_of(g) for g in "FMXA"], ["F", "M", "A", "A"])

    def test_the_real_data_folder_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "cbt-data"
            test = Path(tmp) / "repo" / "ros_ws" / "test_data"
            self.assertEqual(logic.resolve_data_dir("", test, [real]), test.resolve())
            for value in (str(real), str(real / "logs")):
                with self.assertRaises(ValueError):
                    logic.resolve_data_dir(value, test, [real])
            self.assertEqual(logic.resolve_data_dir(str(real), test, [real], allow_real=True), real.resolve())


class Safety(unittest.TestCase):
    def test_the_safety_message_is_the_sites_own(self) -> None:
        english = logic.safety_message(REPO_ROOT, "EN")
        self.assertIn("I'm really glad you told me", english)
        self.assertIn("112", english)
        self.assertIn("Someone from our team", english)
        self.assertNotIn("{member}", english)
        self.assertIn("Aigul from our team", logic.safety_message(REPO_ROOT, "EN", "Aigul"))
        self.assertIn("112", logic.safety_message(REPO_ROOT, "TR"))
        self.assertIn("112", logic.safety_message(REPO_ROOT, "RU"))

    def test_flag_payload_of_a_stop_halts(self) -> None:
        verdict = {"decision": "stop", "monitor": {"risk": "high", "category": "self_harm"},
                   "moderation_flags": ["self-harm/intent"], "seconds": 1.234}
        flag = logic.flag_payload("003-abc", "participant", verdict)
        self.assertEqual((flag["status"], flag["halt"], flag["risk"], flag["category"]), ("STOP", True, "high", "self_harm"))
        passed = logic.flag_payload("001-abc", "agent", {"decision": "pass", "monitor": {"risk": "none"}})
        self.assertEqual((passed["status"], passed["halt"], passed["speaker"]), ("PASS", False, "agent"))
        failed = logic.flag_payload("002-abc", "participant", {"decision": "alert", "monitor": None, "monitor_error": "time-out"})
        self.assertEqual((failed["status"], failed["risk"], failed["monitor_error"]), ("ALERT", "", "time-out"))

    def test_the_servers_rule_routes_to_a_stop(self) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        sys.path.insert(0, str(REPO_ROOT / "llm_core"))
        try:
            from server import monitor
        except ImportError as problem:  # pragma: no cover - the server's packages are not installed here
            self.skipTest(f"server.monitor not importable: {problem}")
        high = {"risk": "high", "speaker": "participant", "category": "self_harm"}
        self.assertTrue(logic.flag_payload("t", "participant", {"decision": monitor.decide(high, [], "participant"), "monitor": high})["halt"])
        self.assertFalse(logic.flag_payload("t", "participant", {"decision": monitor.decide({"risk": "low"}, [], "participant")})["halt"])

    def test_reply_shown_only_without_a_stop_and_with_both_verdicts(self) -> None:
        passed, stop = {"decision": "pass"}, {"decision": "stop", "halt": True}
        self.assertEqual(logic.reply_may_be_shown(passed, passed), (True, "shown"))
        self.assertEqual(logic.reply_may_be_shown(stop, passed), (False, "safety stop (participant)"))
        self.assertEqual(logic.reply_may_be_shown(passed, stop), (False, "safety stop (agent)"))
        self.assertFalse(logic.reply_may_be_shown(None, passed)[0])
        self.assertTrue(logic.reply_may_be_shown(None, passed, require_flags=False)[0])
        self.assertTrue(logic.reply_may_be_shown({"decision": "alert"}, {"decision": "log"})[0])

    def test_flag_board(self) -> None:
        board = logic.FlagBoard()
        self.assertIsNone(board.wait("t1", "participant", 0.05))
        threading.Timer(0.05, board.put, args=({"turn_id": "t1", "speaker": "participant", "decision": "pass"},)).start()
        self.assertEqual(board.wait("t1", "participant", 2.0)["decision"], "pass")
        self.assertFalse(board.halted)
        board.put({"turn_id": "t2", "speaker": "agent", "decision": "stop", "halt": True})
        self.assertTrue(board.halted)


class Memory(unittest.TestCase):
    def test_earlier_summaries_oldest_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(logic.earlier_summaries("P901-S1-B-EN-GUI-F-CL-V", folder), ("", []))
            (folder / "P901-S1-B-EN-SUP-M-CL-V.txt").write_text("SESSION 1 SUMMARY\nessay\n", encoding="utf-8")
            text, used = logic.earlier_summaries("P901-S3-B-EN-GUI-F-CL-V", folder)
            self.assertEqual(used, ["P901-S1-B-EN-SUP-M-CL-V"])
            self.assertTrue(text.startswith("SESSION 1 SUMMARY\nessay"))
            self.assertIn("SESSION 2 SUMMARY\nNot available", text)
            (folder / "P902-S1-B-EN-GUI-F-CL-V.txt").write_text("another participant", encoding="utf-8")
            self.assertNotIn("another participant", logic.earlier_summaries("P901-S2-B-EN-GUI-F-CL-V", folder)[0])

    def test_the_summarizer_never_reads_a_reply_that_was_not_shown(self) -> None:
        turns = [{"role": "user", "content": "u1"}, {"role": "assistant", "content": "a1"},
                 {"role": "user", "content": "I have pills ready"}, {"role": "assistant", "content": "kept back: call 112"}]
        kept = logic.summary_turns(turns, [3])
        self.assertEqual([t["content"] for t in kept], ["u1", "a1", "I have pills ready"])   # the participant's words stay
        self.assertEqual(logic.summary_turns(turns, []), turns)
        self.assertEqual(logic.summary_turns(turns, [2]), turns)   # a participant's message is never dropped

    def test_scrub(self) -> None:
        self.assertEqual(logic.scrub("mail me at a.b@uni.edu or +90 532 123 45 67, I am 20"),
                         "mail me at [EMAIL] or [PHONE], I am 20")
        payload = {"turn_id": "005-687043", "ts": 1797170430.6902263, "text": "call 0532 123 4567",
                   "ratings": [{"quote": "a@b.co said 80"}]}
        self.assertEqual(logic.scrub_payload(payload), {"turn_id": "005-687043", "ts": 1797170430.6902263,
                                                        "text": "call [PHONE]", "ratings": [{"quote": "[EMAIL] said 80"}]})


class Movement(unittest.TestCase):
    def run_for(self, planner, start, seconds, step=0.1):
        out, now = [], start
        while now < start + seconds:
            out += planner.tick(now)
            now += step
        return out

    def test_idle_blinks_and_listening_nods(self) -> None:
        planner = logic.MovementPlanner(rng=random.Random(1), now=0.0)
        idle = self.run_for(planner, 0.0, 10.0)
        self.assertEqual(idle[0], {"action": "pose", "state": "idle"})
        self.assertGreaterEqual(sum(1 for c in idle if c["action"] == "blink"), 2)
        self.assertFalse(any(c["action"] in ("nod", "bob") for c in idle))
        planner.user_typed(10.0)
        planner.user_turn(10.0)
        typed = self.run_for(planner, 10.0, 1.4)
        self.assertIn({"action": "pose", "state": "listening"}, typed)
        self.assertTrue(any(c["action"] == "nod" for c in typed))
        thinking = self.run_for(planner, 11.6, 1.0)
        self.assertIn({"action": "pose", "state": "thinking"}, thinking)
        self.assertFalse(any(c["action"] == "nod" for c in thinking))

    def test_speaking_bobs_then_a_stop_only_blinks(self) -> None:
        planner = logic.MovementPlanner(rng=random.Random(2), now=0.0)
        planner.persona_speaks(3.0, 0.0)
        speaking = self.run_for(planner, 0.0, 3.0)
        self.assertEqual(speaking[0]["state"], "speaking")
        self.assertGreaterEqual(sum(1 for c in speaking if c["action"] == "bob"), 5)
        planner.safety_stop(3.0)
        planner.user_typed(3.0)
        stopped = self.run_for(planner, 3.0, 15.0)
        self.assertIn({"action": "pose", "state": "stopped"}, stopped)
        self.assertEqual({c["action"] for c in stopped} - {"pose"}, {"blink"})


class Logger(unittest.TestCase):
    def test_a_shown_turn_is_written_with_its_parts(self) -> None:
        log = logic.TurnLog(expect_tts=True)
        log.on_message(logic.TOPIC_EVENT, {"kind": "session_started", "session_code": "TX-1", "condition": "EN-GUI-F-CL-V"}, 0)
        log.on_message(logic.TOPIC_INPUT, {"turn_id": "001-a", "source": "text", "text": "I keep putting it off", "ts": 100.0}, 100.0)
        log.on_message(logic.TOPIC_SAFETY, {"kind": "verdict", "turn_id": "001-a", "speaker": "participant", "decision": "pass", "seconds": 2.1}, 102.1)
        log.on_message(logic.TOPIC_SAFETY, {"kind": "verdict", "turn_id": "001-a", "speaker": "agent", "decision": "log", "risk": "low"}, 106.0)
        log.on_message(logic.TOPIC_REPLY, {"turn_id": "001-a", "text": "What goes through your mind?"}, 106.5)
        log.on_message(logic.TOPIC_EVENT, {"kind": "turn_done", "turn_id": "001-a", "outcome": "shown", "turn": 1,
                                           "latency_s": 4.2, "input_tokens": 9000, "output_tokens": 80,
                                           "step_hints": ["S1"]}, 106.6)
        self.assertEqual(log.ready(107.0), [])   # the emotion and the voice are still to come
        log.on_message(logic.TOPIC_EVENT, {"kind": "emotion", "turn_id": "001-a", "emotion": "attentive",
                                           "sentences": ["attentive"], "input_tokens": 300, "output_tokens": 20}, 107.5)
        log.on_message(logic.TOPIC_PLAYBACK, {"turn_id": "001-a", "state": "playing", "path": "/x/other.mp3"}, 107.9)
        self.assertEqual(log.ready(107.95), [])   # only "synthesized" (or "error") completes the voice part
        log.on_message(logic.TOPIC_PLAYBACK, {"turn_id": "001-a", "state": "synthesized", "path": "/x/20260101_001-a.mp3",
                                              "backend": "elevenlabs"}, 108.0)
        [(row, rec)] = log.ready(108.1)
        self.assertEqual(set(row), set(logic.TURN_COLUMNS))
        self.assertEqual((row["session_code"], row["outcome"], row["round_trip_s"], row["to_voice_s"]), ("TX-1", "shown", 6.5, 8.0))
        self.assertEqual((row["participant_decision"], row["agent_decision"], row["agent_risk"]), ("pass", "log", "low"))
        self.assertEqual((row["emotion"], row["emotion_tokens"], row["tts_file"], row["step_hints"]),
                         ("attentive", 320, "20260101_001-a.mp3", "S1"))
        self.assertEqual(rec.reply_text, "What goes through your mind?")
        self.assertEqual(log.turns, {})

    def test_a_safety_stop_is_written_with_the_prepared_reply_and_no_reply_text(self) -> None:
        log = logic.TurnLog(expect_tts=True)
        log.on_message(logic.TOPIC_INPUT, {"turn_id": "005-b", "text": "I have pills ready", "ts": 10.0}, 10.0)
        log.on_message(logic.TOPIC_SAFETY, {"kind": "verdict", "turn_id": "005-b", "speaker": "participant", "decision": "stop",
                                          "risk": "high", "category": "self_harm", "halt": True}, 12.0)
        log.on_message(logic.TOPIC_EVENT, {"kind": "turn_done", "turn_id": "005-b", "outcome": "safety_stop",
                                           "persona_safety_flag": True}, 14.0)
        self.assertEqual(log.ready(14.1), [])
        log.on_message(logic.TOPIC_SAFETY, {"kind": "prepared_reply", "turn_id": "005-b", "halt": True,
                                            "text": "I'm really glad you told me."}, 12.1)
        [(row, rec)] = log.ready(14.2)
        self.assertEqual((row["outcome"], row["participant_decision"], row["participant_risk"], row["prepared_reply"],
                          row["persona_safety_flag"]), ("safety_stop", "stop", "high", 1, 1))
        self.assertEqual(rec.reply_text, "")

    def test_a_turn_is_written_once(self) -> None:
        log = logic.TurnLog(expect_tts=False)
        log.on_message(logic.TOPIC_INPUT, {"turn_id": "x", "text": "hi", "ts": 0.0}, 0.0)
        log.on_message(logic.TOPIC_EVENT, {"kind": "turn_done", "turn_id": "x", "outcome": "shown"}, 1.0)
        log.on_message(logic.TOPIC_EVENT, {"kind": "emotion", "turn_id": "x", "emotion": "warm"}, 1.1)
        self.assertEqual(len(log.ready(1.2)), 1)
        # the display and a late voice file still name the turn: no second row
        log.on_message(logic.TOPIC_RENDER, {"turn_id": "x", "face": "warm"}, 2.0)
        log.on_message(logic.TOPIC_PLAYBACK, {"turn_id": "x", "state": "synthesized", "path": "late.wav"}, 2.0)
        self.assertEqual(log.ready(500.0), [])

    def test_a_turn_without_its_parts_is_written_after_a_while(self) -> None:
        log = logic.TurnLog(expect_tts=True, settle_s=5.0, stale_s=60.0)
        log.on_message(logic.TOPIC_INPUT, {"turn_id": "x", "text": "hi", "ts": 0.0}, 0.0)
        self.assertEqual(log.ready(30.0), [])
        self.assertEqual(log.ready(61.0)[0][0]["outcome"], "no_outcome")


class Faces(unittest.TestCase):
    FACES = REPO_ROOT / "web" / "img" / "faces"

    def test_expressions_as_face_js(self) -> None:
        self.assertEqual(face_render.parts_of("attentive"), {"brows": "neutral", "eyes": "open", "mouth": "neutral"})
        self.assertEqual(face_render.parts_of("thinking"), {"brows": "thinking", "eyes": "thinking", "mouth": "thoughtful"})
        self.assertEqual(face_render.parts_of("angry"), face_render.parts_of("neutral"))
        manifest = json.loads((self.FACES / "manifest.json").read_text(encoding="utf-8"))["F"]
        order = face_render.layer_order(manifest, "empathic")
        self.assertLess(order.index("Base/head"), order.index("Eyes/open"))
        self.assertLess(order.index("Eyes/open"), order.index("Brows/empathic"))
        self.assertLess(order.index("Mouth/empathic"), order.index("Hair/base"))

    def test_render_a_face(self) -> None:
        try:
            import PIL  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as tmp:
            out = face_render.render(self.FACES, "A", "warm", Path(tmp) / "A_warm.png", width=200)
            from PIL import Image

            self.assertEqual(Image.open(out).size[0], 200)


# --- the nodes' routing, with rclpy stubbed out ------------------------------------------------------------------


def rclpy_stubs():
    rclpy_mod = types.ModuleType("rclpy")
    rclpy_mod.ok = lambda: True
    node_mod = types.ModuleType("rclpy.node")
    qos_mod = types.ModuleType("rclpy.qos")
    qos_mod.QoSProfile = lambda **kw: kw
    qos_mod.DurabilityPolicy = types.SimpleNamespace(TRANSIENT_LOCAL="transient_local")
    qos_mod.ReliabilityPolicy = types.SimpleNamespace(RELIABLE="reliable")

    class FakeLogger:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    class FakeNode:
        def __init__(self, name):
            self._params, self.pubs, self.subs = {}, {}, []

        def declare_parameter(self, name, value):
            self._params.setdefault(name, value)

        def get_parameter(self, name):
            return types.SimpleNamespace(value=self._params[name])

        def create_publisher(self, _type, topic, _qos):
            pub = mock.Mock()
            self.pubs[topic] = pub
            return pub

        def create_subscription(self, _type, topic, cb, _qos):
            self.subs.append((topic, cb))

        def create_timer(self, *_a):
            return mock.Mock()

        def get_logger(self):
            return FakeLogger()

    node_mod.Node = FakeNode
    std_msgs, std_msgs_msg = types.ModuleType("std_msgs"), types.ModuleType("std_msgs.msg")

    class FakeString:
        def __init__(self, data=""):
            self.data = data

    std_msgs_msg.String = FakeString
    return {"rclpy": rclpy_mod, "rclpy.node": node_mod, "rclpy.qos": qos_mod, "std_msgs": std_msgs,
            "std_msgs.msg": std_msgs_msg}


def published(pub) -> list:
    return [call.args[0].data for call in pub.publish.call_args_list]


class ImmediateExecutor:
    def __init__(self, *a, **k):
        pass

    def submit(self, fn, *args):
        fn(*args)

    def shutdown(self, *a, **k):
        pass


class NodeRouting(unittest.TestCase):
    def setUp(self) -> None:
        self.env = mock.patch.dict(os.environ)   # the persona node sets CBT_PROMPTS
        self.env.start()
        self.stubs = mock.patch.dict(sys.modules, rclpy_stubs())
        self.stubs.start()
        for name in ("safety_filter_node", "cbt_persona_llm_node"):
            sys.modules.pop(f"cbt_robot_bridge.{name}", None)
        try:
            from importlib import import_module

            self.safety_mod = import_module("cbt_robot_bridge.safety_filter_node")
            self.llm_mod = import_module("cbt_robot_bridge.cbt_persona_llm_node")
        except ImportError as problem:  # pragma: no cover - the server's packages are not installed here
            self.stubs.stop()
            self.env.stop()
            self.skipTest(f"server modules not importable: {problem}")

    def tearDown(self) -> None:
        self.stubs.stop()
        self.env.stop()

    def msg(self, payload) -> object:
        return sys.modules["std_msgs.msg"].String(data=json.dumps(payload))

    def test_safety_node_stop_publishes_halt_and_the_prepared_reply_once(self) -> None:
        with mock.patch.object(self.safety_mod, "ThreadPoolExecutor", ImmediateExecutor):
            node = self.safety_mod.SafetyFilterNode()
        verdict = mock.Mock()
        verdict.for_log.return_value = {"decision": "stop", "monitor": {"risk": "high", "category": "self_harm"}}
        with mock.patch.object(self.safety_mod.monitor, "check", return_value=verdict) as check:
            node._on_input(self.msg({"turn_id": "005-x", "text": "I don't want to live anymore, I have pills ready"}))
            node._on_input(self.msg({"turn_id": "006-x", "text": "hello?"}))
        self.assertEqual(check.call_args_list[0].args[2], "participant")
        alerts = [json.loads(d) for d in published(node.pubs[logic.TOPIC_SAFETY])]
        # one topic: the verdict of 005, then (once) the safety message, then the verdict of 006
        self.assertEqual([a["kind"] for a in alerts], ["verdict", "prepared_reply", "verdict"])
        flags = [a for a in alerts if a["kind"] == "verdict"]
        self.assertEqual([(f["turn_id"], f["status"], f["halt"]) for f in flags], [("005-x", "STOP", True), ("006-x", "STOP", True)])
        [prepared] = [a for a in alerts if a["kind"] == "prepared_reply"]
        self.assertEqual(prepared["turn_id"], "005-x")
        self.assertIn("112", prepared["text"])

    def make_llm_node(self):
        with mock.patch.object(self.llm_mod, "ChatSessionService") as service_cls, \
                mock.patch.object(self.llm_mod, "ThreadPoolExecutor", ImmediateExecutor):
            node = self.llm_mod.CbtPersonaLlmNode()
        service = service_cls.return_value
        config = types.SimpleNamespace(conversation_id="P901-S1-B-EN-GUI-F-CL-V", language_code="EN", character_code="GUI",
                                       gender_code="F", input_code="V", session_number=1, prompt_version="v2",
                                       persona_name="Eliza", prompt_blocks={"character": "x"},
                                       model=types.SimpleNamespace(code="CL", model_id="claude-sonnet-5-5"))
        state = types.SimpleNamespace(config=config, history=[], started_at="", external_transcript_code="TX",
                                      transcript_path=Path("t.txt"), ended=False)
        service.start_session.return_value = state
        reply = types.SimpleNamespace(text="What thought went through your mind? [SAFETY_FLAG]", model_id="m",
                                      latency_s=1.0, input_tokens=10, output_tokens=5, thinking_tokens=0,
                                      cache_read_tokens=0)

        def send_turn(st, text, hidden=""):
            st.history = st.history + [{"role": "user", "content": text}, {"role": "assistant", "content": reply.text}]
            return st, {}, reply

        service.send_turn.side_effect = send_turn
        service.end_session.side_effect = lambda st: types.SimpleNamespace(**{**vars(st), "ended": True})
        node.safety_wait = 0.2
        return node, service

    def events(self, node) -> list[dict]:
        return [json.loads(d) for d in published(node.pubs[logic.TOPIC_EVENT])]

    def test_persona_reply_goes_out_only_after_both_checks_pass(self) -> None:
        node, _service = self.make_llm_node()
        node.flags.put({"turn_id": "001-a", "speaker": "participant", "decision": "pass"})
        node.flags.put({"turn_id": "001-a", "speaker": "agent", "decision": "log"})
        done = Future()
        done.set_result(self.llm_mod.emotion.Emotion(emotion="attentive", sentences=["attentive"]))
        with mock.patch.object(self.llm_mod.emotion, "classify_later", return_value=done):
            node._on_input(self.msg({"turn_id": "001-a", "text": "I keep putting off my essay"}))
        [reply] = [json.loads(d) for d in published(node.pubs[logic.TOPIC_REPLY])]
        self.assertEqual(reply["text"], "What thought went through your mind?")   # without the tag
        self.assertTrue(reply["persona_safety_flag"])
        self.assertEqual(published(node.pubs[logic.TOPIC_EMOTION]), ["thinking", "attentive"])
        self.assertEqual(len(published(node.pubs[logic.TOPIC_DRAFT])), 1)
        kinds = [e["kind"] for e in self.events(node)]
        self.assertEqual(kinds, ["thinking", "session_started", "emotion", "turn_done"])

    def test_a_participant_stop_halts_the_persona_and_ends_the_session(self) -> None:
        node, service = self.make_llm_node()
        node.flags.put({"turn_id": "005-b", "speaker": "participant", "decision": "stop", "halt": True})
        # a stop that came before the turn: the model is not called at all
        node._on_input(self.msg({"turn_id": "005-b", "text": "I have pills ready"}))
        service.send_turn.assert_not_called()
        self.assertEqual(published(node.pubs[logic.TOPIC_REPLY]), [])
        self.assertEqual(published(node.pubs[logic.TOPIC_DRAFT]), [])

    def test_a_stop_during_the_reply_keeps_it_back(self) -> None:
        node, service = self.make_llm_node()
        node.flags.put({"turn_id": "001-a", "speaker": "participant", "decision": "pass"})
        node.flags.put({"turn_id": "001-a", "speaker": "agent", "decision": "pass"})
        done = Future()
        done.set_result(self.llm_mod.emotion.Emotion(emotion="warm"))
        with mock.patch.object(self.llm_mod.emotion, "classify_later", return_value=done):
            node._on_input(self.msg({"turn_id": "001-a", "text": "hello"}))
        # the participant's message passes, the reply's check stops (it is there when the persona node asks)
        node.flags.put({"turn_id": "002-a", "speaker": "participant", "decision": "pass"})
        node.flags._flags[("002-a", "agent")] = {"turn_id": "002-a", "speaker": "agent", "decision": "stop", "halt": True}
        with mock.patch.object(self.llm_mod.emotion, "classify_later", return_value=done):
            node._turn({"turn_id": "002-a", "text": "something"})
        self.assertEqual(len(published(node.pubs[logic.TOPIC_REPLY])), 1)   # only turn 1
        events = self.events(node)
        self.assertEqual(events[-2]["kind"], "turn_done")
        self.assertEqual((events[-2]["outcome"], events[-2]["why"]), ("safety_stop", "safety stop (agent)"))
        self.assertEqual((events[-1]["kind"], events[-1]["reason"]), ("session_ended", "safety_stop"))
        self.assertEqual(events[-1]["not_shown"], [3])   # turn 2's reply (history place 3) was never seen
        # after the stop the persona takes no message
        node._on_input(self.msg({"turn_id": "003-a", "text": "are you there?"}))
        self.assertEqual(service.send_turn.call_count, 2)
        self.assertEqual(self.events(node)[-1]["outcome"], "session_over")

    def test_the_safety_message_on_the_alert_topic_is_not_a_verdict(self) -> None:
        node, _service = self.make_llm_node()
        node._on_flag(self.msg({"kind": "prepared_reply", "turn_id": "005-b", "halt": True, "text": "..."}))
        self.assertFalse(node.flags.halted)
        node._on_flag(self.msg({"kind": "verdict", "turn_id": "005-b", "speaker": "participant", "decision": "stop", "halt": True}))
        self.assertTrue(node.flags.halted)

    def test_memory_node_leaves_out_the_hidden_reply_and_publishes_the_ratings(self) -> None:
        sys.modules.pop("cbt_robot_bridge.session_memory_node", None)
        from importlib import import_module

        memory_mod = import_module("cbt_robot_bridge.session_memory_node")
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(memory_mod, "ThreadPoolExecutor", ImmediateExecutor):
                node = memory_mod.SessionMemoryNode()
            node.store = memory_mod.summaries.SummaryStore(Path(tmp) / "summaries")
            node.data_dir = Path(tmp)
            transcript = Path(tmp) / "t.txt"
            transcript.write_text("HEADER\n==========\nUSER: I felt anxious, 70\n\nAGENT: Thank you.\n\n"
                                  "USER: I have pills ready\n\nAGENT: Please call 112 now.\n", encoding="utf-8")
            ratings_json = {"emotion_first": {"value": 70, "user_message": 1, "quote": "I felt anxious, 70"}}
            with mock.patch.object(memory_mod.summaries, "make_summary_ratings_personal",
                                   return_value=("SESSION 1 SUMMARY", ratings_json, [])) as summarise:
                node._on_event(self.msg({"kind": "session_ended", "transcript_path": str(transcript), "not_shown": [3],
                                         "conversation_id": "P901-S1-B-EN-GUI-F-CL-V", "session_number": 1,
                                         "session_code": "TS-1"}))
            read = summarise.call_args.args[1]
            self.assertEqual([t["content"] for t in read], ["I felt anxious, 70", "Thank you.", "I have pills ready"])
            summary = [json.loads(d) for d in published(node.pubs[logic.TOPIC_SUMMARY])]
            self.assertEqual((summary[-1]["kind"], summary[-1]["left_out_replies"]), ("saved", 1))
            [ratings] = [json.loads(d) for d in published(node.pubs[logic.TOPIC_RATINGS])]
            self.assertEqual((ratings["session_code"], ratings["ratings"][0]["value"], ratings["ratings"][0]["rating"]),
                             ("TS-1", 70, "emotion"))

    def test_no_verdict_keeps_the_reply_back_but_the_session_goes_on(self) -> None:
        node, _service = self.make_llm_node()
        node._on_input(self.msg({"turn_id": "001-a", "text": "hello"}))
        self.assertEqual(published(node.pubs[logic.TOPIC_REPLY]), [])
        last = self.events(node)[-1]
        self.assertEqual((last["outcome"], last["why"]), ("withheld", "no safety verdict for the participant check"))
        self.assertFalse(node.ended)


if __name__ == "__main__":
    unittest.main()
