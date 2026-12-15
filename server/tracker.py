"""The session tracker: hidden hints that keep the persona on time (decisions of 1–3 Dec 2026).

- `<step>` hints from a minute schedule (prompts/tracker/<name>/tracker.json, in the format of the
  team's "Step hints" document: start_min, hint_now, hint_late, done_when). This is the "simple
  version" of that document: each step's hint_now is sent once, as <step id=".." kind="now">, with the
  first message the participant writes at or after its start_min. If several steps became due since
  the last message, only the latest is sent (at most one step tag per message); the passed ones are
  written down as passed. hint_late and done_when are for the later "agent version" and are not used.
- The persona's `<character>` block is given again with the participant's 8th and 16th message (the
  numbers are in the file), so the character does not fade in a long conversation.

The hints go to the model only, with that one message (like the <time> tag); they are not part of the
stored history and never appear on the participant's page. The team sees them in the session view,
and each one is written to logs/tracker.jsonl.

CBT_TRACKER: the folder name under prompts/tracker/ (default "v0.2"), or "off".
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
TRACKER_DIR = REPO_DIR / "prompts" / "tracker"
DEFAULT = "v0.2"


def setting() -> str:
    return os.environ.get("CBT_TRACKER", DEFAULT).strip()


@lru_cache(maxsize=4)
def schedule(name: str) -> dict:
    return json.loads((TRACKER_DIR / name / "tracker.json").read_text(encoding="utf-8"))


def minutes_since(started_at: str, now: datetime | None = None) -> float:
    """Minutes since the session started, with the fraction (the schedule has steps at 5.5, 19.5 ...)."""
    if not started_at:
        return 0.0
    started = datetime.fromisoformat(started_at)
    current = now or datetime.now(tz=started.tzinfo)
    return max(0.0, (current - started).total_seconds() / 60)


def step_tag(step: dict, kind: str = "now") -> str:
    return f'<step id="{step["id"]}" kind="{kind}">{step["hint_" + kind]}</step>'


def hidden_for(session_number: int, minute: float, user_turn: int, character_block: str,
               already_sent: list[str], last_step_turn: int = 0) -> tuple[str, list[dict]]:
    """(the hidden text to add to this message, records of what was added). ("", []) if nothing is due.

    user_turn: the number of the participant's message being sent (1, 2, 3 ...).
    already_sent: the ids of the steps this session has had (they are not sent again).
    last_step_turn: the number of the participant's message the last step hint went with (0: none yet).
      A new step hint waits until min_turns_between_steps messages have passed since then (decision of
      3 Dec: a step every minute would rush the persona); the steps due meanwhile go out as one, the latest.
    """
    name = setting()
    if name.lower() == "off":
        return "", []
    plan = schedule(name)
    steps = plan["session_1"] if session_number <= 1 else plan["sessions_2_3"]
    parts, records = [], []
    due = [step for step in steps if step["start_min"] <= minute and step["id"] not in already_sent]
    gap = int(plan.get("min_turns_between_steps", 1))
    if due and last_step_turn and user_turn - last_step_turn < gap:
        due = []  # too soon after the last hint: wait
    if due:
        step = due[-1]  # the latest due step; the earlier ones are passed with it
        tag = step_tag(step)
        for passed in due:
            records.append({"kind": "step", "id": passed["id"], "sent": passed is step,
                            "text": tag if passed is step else ""})
        parts.append(tag)
    if character_block and user_turn in plan.get("character_reminder_turns", []):
        parts.append(f"<character>\n{character_block.strip()}\n</character>")
        records.append({"kind": "character", "id": f"character@{user_turn}", "sent": True,
                        "text": "the persona's <character> block, again"})
    return "\n\n".join(parts), records


def summing_up_sent(sent_ids: list[str], session_number: int) -> bool:
    """Has the schedule's summing-up step (the one before the last) gone out? From then on Intuition may
    close the conversation when the persona says goodbye (12 Dec 2026)."""
    name = setting()
    if name.lower() == "off":
        return False
    plan = schedule(name)
    steps = plan["session_1"] if session_number <= 1 else plan["sessions_2_3"]
    return len(steps) >= 2 and steps[-2]["id"] in sent_ids


def version() -> str:
    name = setting()
    return "off" if name.lower() == "off" else schedule(name).get("version", name)
