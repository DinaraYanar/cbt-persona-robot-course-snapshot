"""The debug transcript of a session (decision of 3 Dec 2026): everything the model got and gave, for
the project lead to see what happened in a turn.

One file per session, <data>/debug/<internal ID>.jsonl:
    {"kind": "start", ...}  the whole system prompt, as assembled for this session, and its version;
    {"kind": "turn", ...}   per participant message: the message exactly as it went to the model (with
                            the hidden <step>, <character> and <time> parts), the persona's raw reply
                            (with [SAFETY_FLAG]), the safety-check verdicts and what happened to it.

Only an ADMIN sees it (the Debug button in a session on the Sessions tab). It holds what the
transcript holds and more, so it is deleted with the participant's data (server/deletion.py).

CBT_DEBUG_LOG: "on" (default) or "off".
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()


def is_on() -> bool:
    return os.environ.get("CBT_DEBUG_LOG", "on").strip().lower() != "off"


def path_of(data_dir: Path, internal_id: str) -> Path:
    return data_dir / "debug" / f"{internal_id}.jsonl"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _append(path: Path, record: dict) -> None:
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": _now(), **record}, ensure_ascii=False) + "\n")


def write_start(data_dir: Path, internal_id: str, config) -> None:
    if not is_on():
        return
    _append(path_of(data_dir, internal_id), {
        "kind": "start",
        "internal_id": internal_id,
        "prompt_version": getattr(config, "prompt_version", ""),
        "persona_name": getattr(config, "persona_name", ""),
        "model": getattr(getattr(config, "model", None), "model_id", ""),
        "example_numbers": list(getattr(config, "example_numbers", ()) or ()),
        "system_prompt": getattr(config, "system_prompt", ""),
    })


def write_turn(data_dir: Path, internal_id: str, *, turn: int, sent_to_model: str, reply_raw: str | None,
               verdicts: list[dict], outcome: str, latency_s: float | None = None,
               tokens: dict | None = None) -> None:
    if not is_on():
        return
    _append(path_of(data_dir, internal_id), {
        "kind": "turn", "turn": turn, "sent_to_model": sent_to_model, "reply_raw": reply_raw,
        "verdicts": verdicts, "outcome": outcome, "latency_s": latency_s, "tokens": tokens or {},
    })


def render(data_dir: Path, internal_id: str, emotions: dict[int, str] | None = None) -> str:
    """The debug file as plain text to read. emotions: turn → the face's emotion, if known."""
    path = path_of(data_dir, internal_id)
    if not path.is_file():
        return "No debug record for this session (it started before the debug log, or CBT_DEBUG_LOG=off)."
    out: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("kind") == "start":
            out += [f"=== SESSION START {record.get('time', '')} · {record.get('internal_id', '')} ===",
                    f"prompt version: {record.get('prompt_version', '')} · persona: {record.get('persona_name', '')}"
                    f" · model: {record.get('model', '')}",
                    f"examples: {', '.join(str(n) for n in record.get('example_numbers', [])) or '—'}",
                    "", "--- SYSTEM PROMPT ---", record.get("system_prompt", ""), "--- END OF SYSTEM PROMPT ---", ""]
        elif record.get("kind") == "turn":
            turn = record.get("turn")
            tokens = record.get("tokens") or {}
            head = f"=== TURN {turn} · {record.get('time', '')} · {record.get('outcome', '')}"
            if record.get("latency_s") is not None:
                head += f" · model {record['latency_s']:.1f} s"
            if tokens:
                head += f" · tokens in {tokens.get('input', '?')} / out {tokens.get('output', '?')}"
            out += [head + " ===", "", "USER (as sent to the model):", record.get("sent_to_model", ""), ""]
            out += ["AGENT (raw):", record.get("reply_raw") if record.get("reply_raw") is not None else "(no reply)", ""]
            # Two checks per turn, each by two independent systems (server/monitor.py):
            # the monitor (an LLM with the safety prompt: risk + reason) and OpenAI Moderation (scores 0-1).
            for verdict in record.get("verdicts", []):
                monitor = verdict.get("monitor") or {}
                if not isinstance(monitor, dict):
                    monitor = {}
                whose = {"participant": "the participant's message",
                         "agent": "the persona's reply, before it was shown"}.get(verdict.get("speaker"), "?")
                out.append(f"SAFETY CHECK of {whose} -> decision: {verdict.get('decision', '?')}")
                if verdict.get("monitor_error"):
                    out.append(f"  monitor: FAILED ({verdict.get('monitor_error')})")
                elif monitor:
                    out.append(f"  monitor: risk {monitor.get('risk', '?')}"
                               + (f" · about the {monitor.get('speaker')}" if monitor.get("speaker") else "")
                               + (f" · {monitor.get('category')}" if monitor.get("category") not in (None, "", "none") else ""))
                    if monitor.get("evidence"):
                        out.append(f"  monitor's quote: {monitor.get('evidence')}")
                    if monitor.get("reason"):
                        out.append(f"  monitor's reason: {monitor.get('reason')}")
                if verdict.get("moderation_error"):
                    out.append(f"  OpenAI Moderation: FAILED ({verdict.get('moderation_error')})")
                else:
                    flags = verdict.get("moderation_flags") or []
                    out.append("  OpenAI Moderation: " + (f"FLAGGED {', '.join(flags)}" if flags else "not flagged")
                               + (f" · scores {verdict.get('moderation_top')}" if verdict.get("moderation_top") else ""))
            if emotions and turn in emotions:
                out.append(f"face: {emotions[turn]}")
            out.append("")
    return "\n".join(out)
