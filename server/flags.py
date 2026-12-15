"""The team's decision on each flag (Dinara, 13 Dec 2026: «Надо бы еще добавить какую-то систему отчета о
флагах … это должно быть можно решить и во время сессии»).

A flag is anything a helper raised in a study session: a Warden or Moderator alert or stop, the persona's own
safety flag, the Warden's «off task» or «abusing the persona», a participant who ended early because they felt
uncomfortable. Its key: «<internal ID>:<message index>:<kind>» (the index is the message's place in the
conversation, 0 = the first; «end» for the ending).

A team member decides: real, false alarm or unsure, with a short note. Decisions are appended to
logs/flag_reviews.jsonl; the latest one for a key counts (a decision can be changed). The note is the team's
own words: it never quotes the participant (the page says so) and is not exported; the export has the verdict.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

VERDICTS = ("real", "false_alarm", "unsure")
VERDICT_TEXTS = {"real": "real", "false_alarm": "false alarm", "unsure": "unsure"}
MAX_NOTE = 300
_lock = threading.Lock()


class FlagReviews:
    def __init__(self, path: Path) -> None:
        self.path = path

    def review(self, key: str, verdict: str, note: str, by: str) -> dict:
        if verdict not in VERDICTS:
            raise ValueError("bad_verdict")
        line = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "key": key, "verdict": verdict,
                "note": " ".join(note.split())[:MAX_NOTE], "by": by}
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        return line

    def latest(self) -> dict[str, dict]:
        """key -> the latest decision."""
        found: dict[str, dict] = {}
        with _lock:
            if not self.path.exists():
                return found
            for raw in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                found[line.get("key", "")] = line
        return found

    def by_person(self) -> dict[str, list[dict]]:
        """key -> every team member's latest decision on it, oldest first (13 Dec 2026: two decided the same
        flag, the page showed only the last one)."""
        found: dict[str, dict[str, dict]] = {}
        with _lock:
            if not self.path.exists():
                return {}
            for raw in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                people = found.setdefault(line.get("key", ""), {})
                people.pop(line.get("by", ""), None)  # a person's newer decision replaces their older one
                people[line.get("by", "")] = line
        return {key: list(people.values()) for key, people in found.items()}

    def forget(self, internal_ids: set[str]) -> int:
        """With a participant's data (server/deletion.py): their decisions go too."""
        with _lock:
            if not self.path.exists():
                return 0
            lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
            kept = [l for l in lines if not any(f'"{i}:' in l for i in internal_ids)]
            self.path.write_text("".join(kept), encoding="utf-8")
            return len(lines) - len(kept)


def key_of(internal_id: str, index, kind: str) -> str:
    return f"{internal_id}:{index}:{kind}"
