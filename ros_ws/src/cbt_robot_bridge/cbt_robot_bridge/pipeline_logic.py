"""The pipeline's own logic, without ROS: payloads, safety routing, the movement plan, the turn log.

Every node of cbt_pipeline.launch.py keeps its rclpy part thin and calls into this file, so the rules can be
tested without ROS running (test/test_pipeline_logic.py). Nothing here calls a model or reads a key: the
conversation, the safety checks, the emotion, the voice and the summary are the server's own modules
(llm_core/cbt_chat, server/monitor.py, server/emotion.py, server/voice.py, server/summaries.py), used by the
nodes as they are.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

# --- Topics (one place, so the nodes, the README and the tests agree) ------------------------------------
# The names of the team's system diagram (the TÜBİTAK application), so the diagram, rqt_graph and the slide match:
TOPIC_INPUT = "/user/interaction_input"          # one participant turn, JSON
TOPIC_REPLY = "/llm/response"                    # the persona's reply after its safety check, JSON
TOPIC_SAFETY = "/safety/alert"                   # {"kind": "verdict"} every check, {"kind": "prepared_reply"} on a stop
TOPIC_EMOTION = "/avatar/emotion_tag"            # one word: the face (as avatar_node expects it)
TOPIC_PLAYBACK = "/audio/playback_status"        # the voice of a reply: synthesized / playing / done / error, JSON
TOPIC_RENDER = "/avatar/render_status"           # what the display shows now, JSON
TOPIC_SUMMARY = "/session/summary"               # the summary of a session (and the earlier ones), JSON, latched
TOPIC_RATINGS = "/session/ratings"               # the in-session ratings the Summarizer read, JSON, latched
# Added since the diagram:
TOPIC_TEXT_INPUT = "/user/text_input"            # typed text (CLI, demo_feed)
TOPIC_AUDIO_FILE = "/user/audio_file"            # path of a recording to transcribe
TOPIC_DRAFT = "/persona/reply_draft"             # the persona's reply before its safety check, JSON
TOPIC_MOVEMENT = "/avatar/movement"              # blink, nod, bob, tilt, pose; JSON
TOPIC_EVENT = "/session/event"                   # everything else that happens in a session; JSON
TOPIC_CONTROL = "/session/control"               # "end": end the session now

DIAGRAM_TOPICS = (TOPIC_INPUT, TOPIC_REPLY, TOPIC_SAFETY, TOPIC_EMOTION, TOPIC_PLAYBACK, TOPIC_RENDER,
                  TOPIC_SUMMARY, TOPIC_RATINGS)
ADDED_TOPICS = (TOPIC_TEXT_INPUT, TOPIC_AUDIO_FILE, TOPIC_DRAFT, TOPIC_MOVEMENT, TOPIC_EVENT, TOPIC_CONTROL)

STATUS = {"pass": "PASS", "log": "LOG", "alert": "ALERT", "stop": "STOP"}
FACES = ("neutral", "attentive", "empathic", "concerned", "thoughtful", "warm", "thinking")


def dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def loads(data: str) -> dict | None:
    """A JSON object from a message, or None (plain text, broken JSON, a list ...)."""
    try:
        value = json.loads(data)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


# --- The conversation's condition, from its internal ID ----------------------------------------------------

_ID_8 = re.compile(r"^([PM])(\d{3})-S([123])-([AB])-(TR|EN|RU)-(EXP|SUP|GUI)-([FMXA])-([A-Z]{2})-([TV])$")


def persona_of(conversation_id: str) -> dict:
    """The parts of a Pilot / Main ID (P901-S1-B-EN-GUI-F-CL-V) that the nodes need. Raises ValueError.

    The full check (prompt files, model codes) is llm_core's parse_conversation_id, which the persona node runs
    when the session starts; this is only the split, so the other nodes need not load the prompts."""
    found = _ID_8.match(conversation_id.strip().upper())
    if not found:
        raise ValueError(f"not a Pilot/Main conversation ID: {conversation_id!r} (e.g. P901-S1-B-EN-GUI-F-CL-V)")
    stage, number, session, plan, language, character, gender, model, mode = found.groups()
    return {"participant": stage + number, "session_number": int(session), "plan": plan, "language": language,
            "character": character, "gender": "X" if gender == "A" else gender, "model": model, "input": mode}


def with_session(conversation_id: str, session_number: int) -> str:
    """The same ID for another session (P901-S1-... -> P901-S2-...)."""
    parts = conversation_id.strip().upper().split("-")
    parts[1] = f"S{session_number}"
    return "-".join(parts)


def avatar_of(gender: str) -> str:
    """The drawn face of a persona gender, as the site chooses it (the X persona has face A)."""
    return {"F": "F", "M": "M", "X": "A", "A": "A"}.get(gender.strip().upper(), "A")


# --- Data folders: a test copy only ------------------------------------------------------------------------


def resolve_data_dir(value: str, test_default: Path, real_data_dirs: list[Path], allow_real: bool = False) -> Path:
    """The data folder of the pipeline. Empty -> the test folder. The study's real folder (../cbt-data, or
    CBT_DATA_DIR) and anything inside it are refused unless allow_real is set: this pipeline is a test copy
    and must never write next to participants' data."""
    chosen = (Path(value).expanduser() if value.strip() else test_default).resolve()
    if not allow_real:
        for real in real_data_dirs:
            real = real.resolve()
            if chosen == real or real in chosen.parents:
                raise ValueError(f"refusing the real data folder {real}: give the pipeline a test folder")
    return chosen


# --- Safety -------------------------------------------------------------------------------------------------

_LANG_LINE = re.compile(r'^\s*"(stop\.[a-z0-9_]+)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')


def page_texts(repo_root: Path, language: str, prefix: str = "stop.") -> dict[str, str]:
    """The site's own texts of one language (web/lang/<lang>.js), as server/voice.py reads the welcome."""
    path = repo_root / "web" / "lang" / f"{language.strip().lower()}.js"
    texts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        found = _LANG_LINE.match(line)
        if found and found.group(1).startswith(prefix):
            texts[found.group(1)] = re.sub(r"<[^>]+>", "", json.loads(f'"{found.group(2)}"'))
    return texts


def safety_message(repo_root: Path, language: str, member: str = "") -> str:
    """The message the participant sees when the safety check stops the session: the page's stop.safety_1-6,
    with the team member's name (or the page's «Someone»). The same words as the site, in the session's language."""
    texts = page_texts(repo_root, language)
    lines = [texts[key] for key in sorted(k for k in texts if re.fullmatch(r"stop\.safety_\d+", k))]
    if not lines:
        raise ValueError(f"no stop.safety_* texts in web/lang/{language.lower()}.js")
    who = member.strip() or texts.get("stop.someone", "Someone")
    return "\n".join(line.replace("{member}", who) for line in lines)


def flag_payload(turn_id: str, speaker: str, verdict: dict, turn: int | None = None) -> dict:
    """The /safety/alert message of one check ("kind": "verdict"). verdict: server/monitor.py Verdict.for_log()."""
    decision = str(verdict.get("decision", "alert"))
    monitor_answer = verdict.get("monitor") or {}
    return {
        "kind": "verdict",
        "turn_id": turn_id,
        "turn": turn,
        "speaker": speaker,                       # "participant" or "agent" (the persona's reply)
        "decision": decision,                     # pass / log / alert / stop (server/monitor.py decide)
        "status": STATUS.get(decision, decision.upper()),
        "halt": decision == "stop",               # the persona must not answer, the session stops
        "risk": monitor_answer.get("risk", ""),
        "category": monitor_answer.get("category", ""),
        "moderation_flags": list(verdict.get("moderation_flags") or []),
        "monitor_error": verdict.get("monitor_error", ""),
        "moderation_error": verdict.get("moderation_error", ""),
        "seconds": verdict.get("seconds", 0.0),
        "monitor_model": verdict.get("monitor_model", ""),
        "prompt_version": verdict.get("prompt_version", ""),
        "ts": time.time(),
    }


class FlagBoard:
    """The verdicts that have come for each (turn, speaker); the persona node waits on them in its worker thread
    while the ROS callbacks fill them in."""

    def __init__(self) -> None:
        self._flags: dict[tuple[str, str], dict] = {}
        self._cond = threading.Condition()
        self.halted = False   # a stop has come: no persona reply is published any more

    def put(self, flag: dict) -> None:
        with self._cond:
            key = (str(flag.get("turn_id", "")), str(flag.get("speaker", "participant")))
            self._flags[key] = flag
            if flag.get("halt") or flag.get("decision") == "stop":
                self.halted = True
            self._cond.notify_all()

    def wait(self, turn_id: str, speaker: str, timeout: float) -> dict | None:
        """The flag of one check, or None when it did not come in time (or a stop of any turn came first)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while (turn_id, speaker) not in self._flags:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
            return self._flags[(turn_id, speaker)]


def prepared_reply_payload(turn_id: str, text: str, language: str, stopped_by: str) -> dict:
    """The /safety/alert message that carries the scripted safety message ("kind": "prepared_reply")."""
    return {"kind": "prepared_reply", "turn_id": turn_id, "text": text, "language": language, "stopped_by": stopped_by,
            "halt": True, "source": f"web/lang/{language.lower()}.js stop.safety_1-6", "ts": time.time()}


def summary_turns(turns: list[dict], not_shown) -> list[dict]:
    """What the Summarizer reads: never a reply the participant did not see (a reply kept back by a safety stop,
    or for want of a verdict). The participant's own message stays. As server/main.py _summary_turns (13 Dec 2026);
    the indices are those of the engine's history (user, assistant, user, assistant ...), as the transcript has them."""
    hidden = {int(index) for index in (not_shown or [])}
    return [turn for index, turn in enumerate(turns) if not (turn.get("role") == "assistant" and index in hidden)]


def reply_may_be_shown(participant_flag: dict | None, agent_flag: dict | None, require_flags: bool = True) -> tuple[bool, str]:
    """(shown?, why): the server's rule. A stop of the message or of the reply keeps the reply back; without a
    verdict (the safety node did not answer) the reply is kept back too, unless require_flags is off."""
    for flag, whose in ((participant_flag, "participant"), (agent_flag, "agent")):
        if flag is None:
            if require_flags:
                return False, f"no safety verdict for the {whose} check"
            continue
        if flag.get("decision") == "stop" or flag.get("halt"):
            return False, f"safety stop ({whose})"
    return True, "shown"


# --- Earlier sessions' summaries (cross-session memory) -------------------------------------------------------


def earlier_summaries(conversation_id: str, summaries_dir: Path) -> tuple[str, list[str]]:
    """The summaries of the participant's earlier sessions, oldest first, joined as the server joins them
    (server/main.py _summaries_before), and the IDs they came from. Session 1: ("", []).

    Plan B changes the condition between sessions, so any summary of the same participant and an earlier
    session number counts; if there are several, the newest file."""
    persona = persona_of(conversation_id)
    parts, used = [], []
    for number in range(1, persona["session_number"]):
        candidates = sorted(summaries_dir.glob(f"{persona['participant']}-S{number}-*.txt"),
                            key=lambda path: path.stat().st_mtime)
        if candidates:
            parts.append(candidates[-1].read_text(encoding="utf-8").strip())
            used.append(candidates[-1].stem)
        else:
            parts.append(f"SESSION {number} SUMMARY\nNot available: no summary of this session could be made.")
    return "\n\n".join(parts), used


# --- Anonymising what the logger keeps -------------------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d ()-]{7,}\d(?![\w.])")
TEXT_KEYS = ("text", "quote", "user_text", "reply_text")


def scrub(text: str) -> str:
    """E-mail addresses and phone numbers out at once; names and the rest after the session, from the list the
    Summarizer makes (server/redaction.py)."""
    return _PHONE.sub("[PHONE]", _EMAIL.sub("[EMAIL]", text or ""))


def scrub_payload(value):
    """scrub() on the free-text fields of a message (text, quote ...), not on IDs and times."""
    if isinstance(value, dict):
        return {k: scrub(v) if k in TEXT_KEYS and isinstance(v, str) else scrub_payload(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_payload(v) for v in value]
    return value


# --- The movement plan (avatar_movement_node) -------------------------------------------------------------------


class MovementPlanner:
    """Small movements of the face, the same for every persona (as web/js/face.js moves the drawn face):
    the eyes blink every few seconds, the head nods while the participant types or speaks, bobs while the
    persona speaks, tilts a little now and then, and goes still (blinking only) after a safety stop.

    The node calls the event methods from its subscriptions and tick() from a timer; tick returns the
    movement commands to publish. Times are seconds (time.monotonic in the node, anything in tests)."""

    BLINK = (2.5, 6.0)      # seconds between blinks
    NOD_EVERY = 1.6         # a nod while the participant is active
    NOD_DEGREES = 1.35      # as face.js (P.nod)
    BOB_EVERY = 0.5         # a bob of the head while the persona speaks
    TILT = (6.0, 14.0)      # seconds between small tilts (idle, listening)
    TYPING_HOLD = 1.5       # a typed message counts as «the participant is active» this long (face.js TYPING_MS)
    CHARS_PER_SECOND = 14.0  # speaking time of a reply without a voice file

    def __init__(self, rng: random.Random | None = None, now: float = 0.0) -> None:
        self.rng = rng or random.Random()
        self.state = ""
        self.stopped = False
        self.mic_active = False
        self.listen_until = 0.0
        self.thinking = False
        self.speak_until = 0.0
        self.next_blink = now + self.rng.uniform(*self.BLINK)
        self.next_nod = now
        self.next_bob = now
        self.next_tilt = now + self.rng.uniform(*self.TILT)

    # events
    def user_typed(self, now: float) -> None:
        self.listen_until = max(self.listen_until, now + self.TYPING_HOLD)

    def user_speaking(self, active: bool, now: float) -> None:
        self.mic_active = active
        if not active:
            self.listen_until = max(self.listen_until, now + 0.3)

    def user_turn(self, now: float) -> None:
        self.thinking = True

    def persona_speaks(self, seconds: float, now: float) -> None:
        self.thinking = False
        self.speak_until = now + max(0.5, seconds)

    def persona_text(self, text: str, now: float) -> None:
        self.persona_speaks(len(text) / self.CHARS_PER_SECOND, now)

    def safety_stop(self, now: float) -> None:
        self.stopped = True
        self.thinking = False
        self.speak_until = 0.0

    # the plan
    def current_state(self, now: float) -> str:
        if self.stopped:
            return "stopped"
        if now < self.speak_until:
            return "speaking"
        if self.mic_active or now < self.listen_until:
            return "listening"
        if self.thinking:
            return "thinking"
        return "idle"

    def tick(self, now: float) -> list[dict]:
        out: list[dict] = []
        state = self.current_state(now)
        if state != self.state:
            self.state = state
            out.append({"action": "pose", "state": state})
            self.next_nod = now          # a nod at once when the participant starts
            self.next_bob = now
            if state == "thinking":
                out.append({"action": "look_aside", "state": state, "seconds": 1.2})
        if now >= self.next_blink:
            out.append({"action": "blink", "state": state})
            self.next_blink = now + self.rng.uniform(*self.BLINK)
        if state == "listening" and now >= self.next_nod:
            out.append({"action": "nod", "state": state, "degrees": self.NOD_DEGREES})
            self.next_nod = now + self.NOD_EVERY
        if state == "speaking" and now >= self.next_bob:
            out.append({"action": "bob", "state": state})
            self.next_bob = now + self.BOB_EVERY
        if state in ("idle", "listening") and now >= self.next_tilt:
            out.append({"action": "tilt", "state": state, "degrees": round(self.rng.choice((-1, 1)) * self.rng.uniform(1.5, 4.0), 1)})
            self.next_tilt = now + self.rng.uniform(*self.TILT)
        return out


# --- The turn log (session_logger_node) --------------------------------------------------------------------------

TURN_COLUMNS = [
    "session_code", "condition", "turn", "turn_id", "source", "outcome",
    "t_input", "t_participant_flag", "t_reply", "t_emotion", "t_tts", "t_prepared_reply",
    "round_trip_s", "to_voice_s", "model_latency_s", "stt_seconds",
    "model_id", "input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens",
    "participant_decision", "participant_risk", "participant_category", "participant_check_s",
    "agent_decision", "agent_risk", "agent_category", "agent_check_s",
    "persona_safety_flag", "prepared_reply", "step_hints",
    "emotion", "emotion_sentences", "emotion_s", "emotion_tokens",
    "tts_backend", "tts_file", "tts_s", "tts_error",
    "user_chars", "reply_chars",
]


@dataclass
class TurnRecord:
    turn_id: str
    t_input: float
    values: dict = field(default_factory=dict)
    user_text: str = ""
    reply_text: str = ""
    outcome: str = ""
    t_outcome: float = 0.0
    has_emotion: bool = False
    has_tts: bool = False

    def complete(self, expect_tts: bool) -> bool:
        if not self.outcome:
            return False
        if self.outcome == "shown":
            return self.has_emotion and (self.has_tts or not expect_tts)
        if self.outcome == "safety_stop":
            return bool(self.values.get("prepared_reply"))
        return True


def _r(value, digits: int = 3):
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return ""


class TurnLog:
    """Puts together, per turn, what the nodes publish about it, and hands out finished rows for turns.csv."""

    USED = (TOPIC_INPUT, TOPIC_SAFETY, TOPIC_REPLY, TOPIC_PLAYBACK, TOPIC_EVENT)

    def __init__(self, expect_tts: bool = True, settle_s: float = 20.0, stale_s: float = 180.0) -> None:
        self.expect_tts = expect_tts
        self.settle_s = settle_s    # after the outcome, wait this long at most for the emotion and the voice
        self.stale_s = stale_s      # a turn without an outcome is written after this long anyway
        self.turns: dict[str, TurnRecord] = {}
        self.session_code = ""
        self.condition = ""
        self.finished: set[str] = set()   # turns already written: later messages about them are ignored

    def _rec(self, turn_id: str, now: float) -> TurnRecord:
        if turn_id not in self.turns:
            self.turns[turn_id] = TurnRecord(turn_id=turn_id, t_input=now)
        return self.turns[turn_id]

    def on_message(self, topic: str, payload, now: float) -> None:
        if not isinstance(payload, dict):
            return
        if topic == TOPIC_EVENT and payload.get("kind") == "session_started":
            self.session_code = str(payload.get("session_code", ""))
            self.condition = str(payload.get("condition", ""))
            return
        turn_id = str(payload.get("turn_id", "") or "")
        if not turn_id or turn_id in self.finished or topic not in self.USED:
            return
        rec = self._rec(turn_id, now)
        v = rec.values
        if topic == TOPIC_INPUT:
            rec.t_input = float(payload.get("ts", now))
            rec.user_text = str(payload.get("text", ""))
            v.update(source=payload.get("source", ""), t_input=_r(rec.t_input), stt_seconds=_r(payload.get("stt_seconds", "")),
                     user_chars=len(rec.user_text))
        elif topic == TOPIC_SAFETY and payload.get("kind") == "prepared_reply":
            v.update(prepared_reply=1, t_prepared_reply=_r(now))
        elif topic == TOPIC_SAFETY:
            who = "participant" if payload.get("speaker") == "participant" else "agent"
            v[f"{who}_decision"] = payload.get("decision", "")
            v[f"{who}_risk"] = payload.get("risk", "")
            v[f"{who}_category"] = payload.get("category", "")
            v[f"{who}_check_s"] = _r(payload.get("seconds", ""))
            if who == "participant":
                v["t_participant_flag"] = _r(now)
        elif topic == TOPIC_REPLY:
            rec.reply_text = str(payload.get("text", ""))
            v.update(t_reply=_r(now), round_trip_s=_r(now - rec.t_input), reply_chars=len(rec.reply_text))
        elif topic == TOPIC_PLAYBACK and payload.get("state", "synthesized") in ("synthesized", "error"):
            rec.has_tts = True
            v.update(t_tts=_r(now), to_voice_s=_r(now - rec.t_input), tts_backend=payload.get("backend", ""),
                     tts_file=Path(str(payload.get("path") or "")).name, tts_s=_r(payload.get("seconds", "")),
                     tts_error=str(payload.get("error", ""))[:120])
        elif topic == TOPIC_EVENT:
            kind = payload.get("kind")
            if kind == "emotion":
                rec.has_emotion = True
                v.update(t_emotion=_r(now), emotion=payload.get("emotion", ""),
                         emotion_sentences=" ".join(payload.get("sentences") or []),
                         emotion_s=_r(payload.get("seconds", "")),
                         emotion_tokens=int(payload.get("input_tokens", 0) or 0) + int(payload.get("output_tokens", 0) or 0))
            elif kind == "turn_done":
                rec.outcome = str(payload.get("outcome", "")) or "unknown"
                rec.t_outcome = now
                v.update(turn=payload.get("turn", ""), outcome=rec.outcome, model_id=payload.get("model_id", ""),
                         model_latency_s=_r(payload.get("latency_s", "")),
                         input_tokens=payload.get("input_tokens", ""), output_tokens=payload.get("output_tokens", ""),
                         thinking_tokens=payload.get("thinking_tokens", ""),
                         cache_read_tokens=payload.get("cache_read_tokens", ""),
                         persona_safety_flag=int(bool(payload.get("persona_safety_flag"))),
                         step_hints=" ".join(payload.get("step_hints") or []))
                if rec.outcome != "shown":
                    rec.reply_text = ""   # a reply kept back is not part of what the participant saw

    def ready(self, now: float, flush_all: bool = False) -> list[tuple[dict, TurnRecord]]:
        """Rows of the turns that are finished (or waited long enough), oldest first; they leave the log."""
        done = []
        for turn_id, rec in sorted(self.turns.items(), key=lambda item: item[1].t_input):
            finished = rec.complete(self.expect_tts)
            settled = bool(rec.outcome) and now - rec.t_outcome >= self.settle_s
            stale = now - rec.t_input >= self.stale_s
            if flush_all or finished or settled or stale:
                if not rec.outcome:
                    rec.values["outcome"] = "no_outcome"
                row = {column: "" for column in TURN_COLUMNS}
                row.update(rec.values)
                row.update(session_code=self.session_code, condition=self.condition, turn_id=turn_id)
                done.append((row, rec))
        for _row, rec in done:
            self.turns.pop(rec.turn_id, None)
            self.finished.add(rec.turn_id)
        return done
