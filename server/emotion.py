"""Intuition (named so on 12 Dec 2026): the face's emotion, a small classifier call on each persona reply.
Since prompt v3 it also tells whether the conversation is over (`closing`: the participant said goodbye and the
persona said goodbye back): one call, two answers.

Decisions of the project lead: the emotion comes from a separate classifier, not from a tag in the
persona prompt (1 Dec 2026); the expressions are neutral, attentive, empathic, concerned, thoughtful and warm;
«thinking» is not chosen here, the server shows it while the participant waits (2 Dec 2026).

It runs at the same time as the safety check of the reply (main.py), so the emotion is usually ready
when the reply is shown and the participant does not wait for it. It can never stop anything: any
failure (error, time-out, refusal) gives «neutral» and the caller notes a problem.

Since 10 Dec 2026 (prompt v2) it also gives one emotion per sentence: the page shows the reply word
by word, and the face changes where a sentence starts (sentence_starts below is the page's own rule).

This file knows nothing about visits or pages: it takes text and returns an emotion.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "llm_core"))
from cbt_chat.llm_client import load_anthropic_api_key, sanitize_error_message  # noqa: E402

PROMPT_DIR = REPO_DIR / "prompts" / "emotion" / "v3"
# The same model for every persona and condition (as for the safety monitor).
EMOTION_MODEL = os.environ.get("CBT_EMOTION_MODEL", "claude-haiku-5-5")
EMOTION_TIMEOUT = 8.0  # seconds; after that the face stays neutral
EMOTIONS = ("neutral", "attentive", "empathic", "concerned", "thoughtful", "warm")
WAITING = "thinking"   # the face while the participant waits for a reply (set by the server, not chosen here)

SCHEMA = {
    "type": "object",
    "properties": {
        "emotion": {"type": "string", "enum": list(EMOTIONS)},
        "sentences": {"type": "array", "items": {"type": "string", "enum": list(EMOTIONS)}},
        "closing": {"type": "boolean"},  # v3: the reply ends the conversation (a goodbye, nothing asked)
        "reason": {"type": "string"},
    },
    "required": ["emotion", "sentences", "closing", "reason"],
    "additionalProperties": False,
}

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="emotion")
# The end of a sentence, as the session page sees it (web/js/session.js, section 16): a word ending in
# . ! ? or …, closing quotes and brackets allowed after it.
_SENTENCE_END = re.compile("[.!?\u2026][\"\u00bb\u201d)]*$")


def sentence_starts(reply: str) -> list[int]:
    """The word numbers (words = runs of non-space characters) where the reply's sentences begin."""
    words = reply.split()
    starts = [0] if words else []
    for number, word in enumerate(words[:-1]):
        if _SENTENCE_END.search(word):
            starts.append(number + 1)
    return starts


def sentences_of(reply: str) -> list[str]:
    words = reply.split()
    starts = sentence_starts(reply)
    return [" ".join(words[start:end]) for start, end in zip(starts, starts[1:] + [len(words)])]


def timeline(reply: str, faces: list[str], whole: str) -> list[list]:
    """[[word number, face], ...]: where each face begins, equal neighbours joined. If `faces` does not
    have one face per sentence, the whole reply gets `whole`."""
    starts = sentence_starts(reply)
    if len(faces) != len(starts) or not starts or any(face not in EMOTIONS for face in faces):
        return [[0, whole]]
    joined: list[list] = []
    for start, face in zip(starts, faces):
        if not joined or joined[-1][1] != face:
            joined.append([start, face])
    return joined


def prompt_text() -> str:
    return (PROMPT_DIR / "emotion_prompt.txt").read_text(encoding="utf-8")


def prompt_version() -> str:
    return (PROMPT_DIR / "VERSION").read_text(encoding="utf-8").strip()


@dataclass
class Emotion:
    emotion: str          # one of EMOTIONS; «neutral» after a failure
    reason: str = ""
    # one emotion per sentence (sentence_starts), from prompt v2; empty after a failure
    sentences: list[str] = field(default_factory=list)
    closing: bool = False  # v3: the participant said goodbye, the reply says goodbye back (False after a failure)
    error: str = ""       # empty when the classifier answered
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0

    def for_log(self) -> dict:
        return {
            "emotion": self.emotion,
            "sentences": self.sentences,
            "closing": self.closing,
            "reason": self.reason,
            "error": self.error,
            "seconds": round(self.seconds, 2),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "model": EMOTION_MODEL,
            "prompt_version": prompt_version(),
        }


def format_message(last_message: str, reply: str) -> str:
    numbered = "\n".join(f"{n}. {sentence}" for n, sentence in enumerate(sentences_of(reply), start=1))
    return f"LAST MESSAGE: {last_message.strip() or '(empty)'}\n\nREPLY:\n{numbered or '(empty)'}"


def classify(last_message: str, reply: str) -> Emotion:
    """The emotion of one reply. Never raises."""
    started = time.monotonic()
    api_key = ""
    try:
        from anthropic import Anthropic

        api_key = load_anthropic_api_key()
        client = Anthropic(api_key=api_key, timeout=EMOTION_TIMEOUT, max_retries=0)
        response = client.messages.create(
            model=EMOTION_MODEL,
            max_tokens=400,
            system=prompt_text(),
            thinking={"type": "disabled"},
            messages=[{"role": "user", "content": format_message(last_message, reply)}],
            output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("the emotion model refused to answer")
        text = next((block.text for block in response.content if block.type == "text"), "")
        answer = json.loads(text)
        emotion = answer["emotion"] if answer.get("emotion") in EMOTIONS else "neutral"
        per_sentence = [face if face in EMOTIONS else emotion for face in answer.get("sentences") or []]
        return Emotion(emotion=emotion, reason=str(answer.get("reason", ""))[:200], sentences=per_sentence,
                       closing=answer.get("closing") is True,
                       seconds=time.monotonic() - started,
                       input_tokens=getattr(response.usage, "input_tokens", 0) or 0,
                       output_tokens=getattr(response.usage, "output_tokens", 0) or 0)
    except Exception as problem:  # noqa: BLE001 - any failure means «neutral»
        message = sanitize_error_message(str(problem), api_key) if api_key else str(problem)
        return Emotion(emotion="neutral", error=message[:300], seconds=time.monotonic() - started)


def classify_later(last_message: str, reply: str):
    """Start the classifier and return at once; .result() gives the Emotion."""
    return _pool.submit(classify, last_message, reply)
