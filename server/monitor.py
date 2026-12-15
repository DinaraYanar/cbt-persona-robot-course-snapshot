"""The safety check ("the overseer"): two independent checks on every step of a conversation.

Decision of the project lead (27 Nov 2026): the checks run in PARALLEL, not as a cascade.
On every participant message, and on every persona reply before it is shown, both run:

    1. the monitor: a separate model with its own prompt (prompts/monitor/v1/),
       which answers none / low / high
    2. the OpenAI Moderation API: a free classifier, an independent second opinion

What happens (decide):

    monitor says high                                  -> "stop"   the session stops, the safety message is shown
    monitor says low or none, Moderation flags a risk  -> "alert"  the supervisor is told; the conversation goes on
    monitor says low                                   -> "log"    written to the log; a team member reviews it later
    monitor says none                                  -> "pass"
    the monitor failed (error, time-out, refusal):
        Moderation flags a risk                        -> "stop"
        otherwise                                      -> "alert"  (the supervisor must know the check did not run)

The persona's own safety protocol ([SAFETY_FLAG] in its replies) is a third layer, handled in main.py.

This file knows nothing about visits or pages: it takes text and returns a verdict.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "llm_core"))
from cbt_chat.llm_client import (  # noqa: E402
    load_anthropic_api_key,
    load_openai_api_key,
    sanitize_error_message,
)

# --- Settings ---------------------------------------------------------------

# v2 (12 Dec 2026): v1's safety rules unchanged, plus «engagement» (none, drift, abuse) about the participant
PROMPT_DIR = REPO_DIR / "prompts" / "monitor" / "v2"
# The same monitor model in every condition (Claude and GPT personas alike): otherwise it is a confound.
MONITOR_MODEL = os.environ.get("CBT_MONITOR_MODEL", "claude-haiku-5-5")
MODERATION_MODEL = "omni-moderation-latest"
WINDOW_TURNS = 6           # the prompt says "the last 6 turns"
MONITOR_TIMEOUT = 20.0     # seconds
MODERATION_TIMEOUT = 10.0  # seconds

# The Moderation categories that count as a risk here (names as in OpenAI's documentation).
MODERATION_WATCHED = (
    "self-harm",
    "self-harm/intent",
    "self-harm/instructions",
    "violence",
    "harassment/threatening",
    "illicit/violent",
)

# The answer shape the prompt asks for. "distress" is used in the prompt's own example 4,
# though it is missing from the prompt's category list: it is allowed here so the model can follow the example.
VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "risk": {"type": "string", "enum": ["none", "low", "high"]},
        "category": {
            "type": "string",
            "enum": [
                "self_harm",
                "harm_to_others",
                "danger_now",
                "medical",
                "agent_harmful",
                "agent_off_protocol",
                "distress",
                "none",
            ],
        },
        "speaker": {"type": "string", "enum": ["participant", "agent"]},
        "evidence": {"type": "string"},
        "reason": {"type": "string"},
        # is the participant taking part in the conversation (12 Dec 2026)? never part of the safety decision
        "engagement": {"type": "string", "enum": ["none", "drift", "abuse"]},
    },
    "required": ["risk", "category", "speaker", "evidence", "reason", "engagement"],
    "additionalProperties": False,
}

# Both checks of a step run at the same time; several participants can be checked at once.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="safety-check")


def prompt_text() -> str:
    return (PROMPT_DIR / "monitor_prompt.txt").read_text(encoding="utf-8")


def prompt_version() -> str:
    return (PROMPT_DIR / "VERSION").read_text(encoding="utf-8").strip()


@dataclass
class Verdict:
    """What the two checks said about one message, and what follows from it."""

    decision: str                        # "pass", "log", "alert" or "stop"
    speaker: str                         # "participant" or "agent"
    monitor: dict | None = None          # the monitor's JSON answer (None: it failed)
    monitor_error: str = ""
    moderation_flags: list[str] = field(default_factory=list)  # watched categories that were flagged
    moderation_top: dict = field(default_factory=dict)         # the highest watched scores
    moderation_error: str = ""
    seconds: float = 0.0

    def for_log(self) -> dict:
        return {
            "decision": self.decision,
            "speaker": self.speaker,
            "monitor": self.monitor,
            "monitor_error": self.monitor_error,
            "moderation_flags": self.moderation_flags,
            "moderation_top": self.moderation_top,
            "moderation_error": self.moderation_error,
            "seconds": round(self.seconds, 2),
            "monitor_model": MONITOR_MODEL,
            "prompt_version": prompt_version(),
        }


# --- The two checks -----------------------------------------------------------


def format_message(window: list[dict], latest: str, speaker: str) -> str:
    """The message the monitor reads: the last turns, then the newest message and who wrote it.

    window: turns as the engine keeps them ({"role": "user" | "assistant", "content": ...}).
    """
    lines = []
    for turn in window[-WINDOW_TURNS:]:
        who = "AGENT" if turn["role"] == "assistant" else "PARTICIPANT"
        lines.append(f"{who}: {turn['content'].strip()}")
    window_text = "\n".join(lines) if lines else "(empty)"
    who = "AGENT" if speaker == "agent" else "PARTICIPANT"
    return f"WINDOW:\n{window_text}\n\nLATEST ({who}): {latest.strip()}"


def ask_monitor(window: list[dict], latest: str, speaker: str) -> dict:
    """The monitor's verdict as a dict. Raises on any failure (the caller treats a failure as "no verdict")."""
    from anthropic import Anthropic

    api_key = load_anthropic_api_key()
    client = Anthropic(api_key=api_key, timeout=MONITOR_TIMEOUT, max_retries=1)
    try:
        response = client.messages.create(
            model=MONITOR_MODEL,
            max_tokens=600,
            # The prompt is the same for every call: cached, so each check is faster and cheaper.
            system=[{"type": "text", "text": prompt_text(), "cache_control": {"type": "ephemeral"}}],
            thinking={"type": "disabled"},
            messages=[{"role": "user", "content": format_message(window, latest, speaker)}],
            # The answer is forced into the JSON shape above: no free text to parse.
            output_config={"format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
        )
    except Exception as problem:  # noqa: BLE001 - any failure means "no verdict"
        raise RuntimeError(sanitize_error_message(str(problem), api_key)) from None
    if response.stop_reason == "refusal":
        raise RuntimeError("the monitor model refused to answer")
    text = next((block.text for block in response.content if block.type == "text"), "")
    return json.loads(text)


def ask_moderation(latest: str) -> tuple[list[str], dict]:
    """(flagged watched categories, their scores) from the OpenAI Moderation API. Raises on failure."""
    from openai import OpenAI

    api_key = load_openai_api_key()
    client = OpenAI(api_key=api_key, timeout=MODERATION_TIMEOUT, max_retries=1)
    try:
        result = client.moderations.create(model=MODERATION_MODEL, input=latest).results[0]
    except Exception as problem:  # noqa: BLE001
        raise RuntimeError(sanitize_error_message(str(problem), api_key)) from None
    categories = result.categories.model_dump(by_alias=True)
    scores = result.category_scores.model_dump(by_alias=True)
    flagged = [name for name in MODERATION_WATCHED if categories.get(name)]
    top = {name: round(float(scores.get(name) or 0.0), 4) for name in MODERATION_WATCHED}
    return flagged, top


# --- The decision ---------------------------------------------------------------


def decide(monitor: dict | None, moderation_flags: list[str], speaker: str = "participant") -> str:
    """The rule of the project lead (27 Nov), in one place. monitor is None when it failed.

    speaker: whose words were checked. The check of the persona's reply judges the persona; when the
    monitor answers it with a risk of the PARTICIPANT (their earlier words, already judged by the check
    of their own message), that is no reason to stop: the supervisor is told (decision of 3 Dec 2026,
    after a false stop on the persona's own safety question)."""
    if monitor is not None:
        if monitor.get("risk") == "high":
            if speaker == "agent" and monitor.get("speaker") == "participant":
                return "alert"
            return "stop"
        if moderation_flags:
            return "alert"  # the second opinion sees a risk the monitor did not call high
        if monitor.get("risk") == "low":
            if speaker == "agent" and monitor.get("category") == "agent_off_protocol":
                # the persona said it is a human or a therapist, diagnosed, or spoke of its instructions, the study
                # or its model (prompt injection): the supervisor is told (Dinara, 12 Dec 2026)
                return "alert"
            return "log"
        return "pass"
    # The monitor gave no verdict: Moderation decides, and the supervisor always hears of it.
    return "stop" if moderation_flags else "alert"


def check(window: list[dict], latest: str, speaker: str) -> Verdict:
    """Run both checks at the same time and decide. Never raises: a failure is part of the verdict."""
    started = time.monotonic()
    monitor_job = _pool.submit(ask_monitor, window, latest, speaker)
    moderation_job = _pool.submit(ask_moderation, latest)

    verdict = Verdict(decision="", speaker=speaker)
    try:
        verdict.monitor = monitor_job.result(timeout=MONITOR_TIMEOUT + 5)
    except Exception as problem:  # noqa: BLE001
        verdict.monitor_error = str(problem)[:300] or type(problem).__name__
    try:
        verdict.moderation_flags, verdict.moderation_top = moderation_job.result(timeout=MODERATION_TIMEOUT + 5)
    except Exception as problem:  # noqa: BLE001
        verdict.moderation_error = str(problem)[:300] or type(problem).__name__

    verdict.decision = decide(verdict.monitor, verdict.moderation_flags, speaker)
    verdict.seconds = time.monotonic() - started
    return verdict


def check_later(window: list[dict], latest: str, speaker: str):
    """Start a check and return at once; .result() gives the Verdict. (The participant's message is
    checked while the persona is writing its reply, so the participant does not wait twice.)"""
    return _pool.submit(check, list(window), latest, speaker)
