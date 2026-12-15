"""The in-session ratings, read from the conversation after the session (Dinara's decision of 11 Dec 2026).

Before: a slider appeared on the session page when the persona asked for a number; it came at the wrong
moments (Aigerim's reports of 6 and 8 Dec). Now the persona asks in the conversation, as the CBT protocol
does, and after the session one model call reads the transcript and finds the numbers the participant gave:

    emotion   how strong the main feeling is (0-100)
    belief    how strongly they believe the automatic thought (0-100)
    at two moments: first, and after_alternative (after an alternative thought)

It runs together with the session's summary (server/main.py, _summarise_later), with the summary's model
(CBT_RATINGS_MODEL, default Claude Sonnet 5.5). The prompt is prompts/ratings/v1/extract_prompt.txt.
Each found rating is saved with the participant's message number and their own words (answers/
in_session_ratings.csv, source "transcript"), so that the team can check it against the transcript.
A rating the participant did not give stays out.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "llm_core"))
from cbt_chat.llm_client import load_anthropic_api_key, sanitize_error_message  # noqa: E402

PROMPT_DIR = REPO_DIR / "prompts" / "ratings" / "v1"
RATINGS_MODEL = os.environ.get("CBT_RATINGS_MODEL", "claude-sonnet-5-5")
SAFETY_TAG = "[SAFETY_FLAG]"
KEYS = [("emotion", "first"), ("belief", "first"), ("emotion", "after_alternative"), ("belief", "after_alternative")]

_ONE = {
    "type": "object",
    "properties": {
        "value": {"type": "integer"},          # 0-100, or -1: not given
        "user_message": {"type": "integer"},   # the USER message that holds it (1 = the first), or -1
        "quote": {"type": "string"},           # the USER's words with the number, or ""
    },
    "required": ["value", "user_message", "quote"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {f"{rating}_{moment}": _ONE for rating, moment in KEYS},
    "required": [f"{rating}_{moment}" for rating, moment in KEYS],
    "additionalProperties": False,
}


def rules_text() -> str:
    """Our rules for the ratings; since 12 Dec 2026 the Summarizer applies them in its own call."""
    return (PROMPT_DIR / "extract_prompt.txt").read_text(encoding="utf-8")


def prompt_version() -> str:
    return (PROMPT_DIR / "VERSION").read_text(encoding="utf-8").strip()


def transcript_text(turns: list[dict]) -> str:
    """The conversation as the model reads it: «AGENT: …» / «USER: …», no safety tag."""
    return "\n\n".join(("AGENT" if turn["role"] == "assistant" else "USER") + ": "
                       + str(turn["content"]).replace(SAFETY_TAG, "").strip() for turn in turns)


def parse(answer: dict, user_messages: int) -> list[dict]:
    """The model's JSON -> the ratings that were given: [{rating, timepoint, value, user_message, quote}].
    A value outside 0-100 or a message number that does not exist is left out."""
    found = []
    for rating, moment in KEYS:
        item = answer.get(f"{rating}_{moment}") or {}
        value, message = item.get("value"), item.get("user_message")
        if not isinstance(value, int) or not 0 <= value <= 100:
            continue
        if not isinstance(message, int) or not 1 <= message <= user_messages:
            continue
        found.append({"rating": rating, "timepoint": moment, "value": value, "user_message": message,
                      "quote": str(item.get("quote", ""))[:200]})
    return found


def extract(turns: list[dict]) -> list[dict]:
    """Ask the model. Raises RuntimeError on failure (the caller notes a problem)."""
    from anthropic import Anthropic

    user_messages = sum(1 for turn in turns if turn["role"] == "user")
    if user_messages == 0:
        return []
    api_key = load_anthropic_api_key()
    client = Anthropic(api_key=api_key, timeout=90.0, max_retries=2)
    try:
        response = client.messages.create(
            model=RATINGS_MODEL,
            max_tokens=800,
            system=(PROMPT_DIR / "extract_prompt.txt").read_text(encoding="utf-8"),
            # Sonnet 5.5: "between_tools" is the way to have no thinking (as for the summary)
            thinking={"type": "between_tools"},
            messages=[{"role": "user", "content": transcript_text(turns)}],
            output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except Exception as problem:  # noqa: BLE001
        raise RuntimeError(sanitize_error_message(str(problem), api_key)) from None
    if response.stop_reason == "refusal":
        raise RuntimeError("the ratings model refused")
    text = next((block.text for block in response.content if block.type == "text"), "")
    try:
        return parse(json.loads(text), user_messages)
    except ValueError:
        raise RuntimeError(f"the ratings model gave no JSON (stop reason {response.stop_reason})") from None
