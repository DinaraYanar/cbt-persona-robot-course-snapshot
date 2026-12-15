"""Personal data out of a session's copies (Dinara, 12 Dec 2026: a participant told their own name and number).

After a session the Summarizer lists the identifying information in the participant's messages (names, phone
numbers, e-mail and street addresses, workplaces, ID numbers, social media names; server/summaries.py). This
module replaces each of them, as written, with a label such as «[NAME]» or «[PHONE]» in every copy of that
session on the server:

- the transcript and the raters' blind copy, the persona's summary for the next session;
- the logs that quote the messages: the per-session telemetry and debug files, all_turns (jsonl and csv), the
  safety checks, the faces, the team chat, the problems, the in-session ratings.

A name is replaced only as a whole word («Ahmet'in» -> «[NAME]'in»). What was replaced is written to
logs/redactions.jsonl: the session, the message numbers and the kinds, never the text itself. The providers
of the models keep their own copies for a limited time (the consent says so); those cannot be reached from here.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path

LABELS = {"name": "[NAME]", "phone": "[PHONE]", "email": "[EMAIL]", "address": "[ADDRESS]",
          "workplace": "[WORKPLACE]", "id_number": "[ID NUMBER]", "social_media": "[SOCIAL MEDIA]", "other": "[PERSONAL]"}
# logs whose lines name the session by its internal ID and may quote what was said
LOG_FILES = ("all_turns.jsonl", "all_turns.csv", "monitor_verdicts.jsonl", "emotions.jsonl", "human_chat.jsonl",
             "problems.jsonl", "tracker.jsonl", "session_events.jsonl")


def _patterns(items: list[dict]) -> list[tuple[re.Pattern, str]]:
    """Longest first, so that «Ahmet Yılmaz» goes before «Ahmet»."""
    found = {}
    for item in items:
        text = str(item.get("text", "")).strip()
        if len(text) < 2:
            continue
        label = LABELS.get(str(item.get("kind", "other")), LABELS["other"])
        found[text] = label
    patterns = []
    for text in sorted(found, key=len, reverse=True):
        # a whole word or number: not inside another word (Unicode word characters)
        patterns.append((re.compile(r"(?<!\w)" + re.escape(text) + r"(?!\w)", re.IGNORECASE), found[text]))
    return patterns


def clean_text(text: str, patterns: list[tuple[re.Pattern, str]]) -> tuple[str, int]:
    count = 0
    for pattern, label in patterns:
        text, n = pattern.subn(label, text)
        count += n
    return text, count


def _clean_value(value, patterns):
    if isinstance(value, str):
        return clean_text(value, patterns)
    if isinstance(value, list):
        total = 0
        out = []
        for item in value:
            cleaned, n = _clean_value(item, patterns)
            out.append(cleaned)
            total += n
        return out, total
    if isinstance(value, dict):
        total = 0
        out = {}
        for key, item in value.items():
            cleaned, n = _clean_value(item, patterns)
            out[key] = cleaned
            total += n
        return out, total
    return value, 0


def _clean_whole_file(path: Path, patterns) -> int:
    if not path.is_file():
        return 0
    text = path.read_text(encoding="utf-8")
    cleaned, count = clean_text(text, patterns)
    if count:
        path.write_text(cleaned, encoding="utf-8")
    return count


def _clean_jsonl(path: Path, patterns, belongs) -> int:
    """Lines of this session only; the others stay exactly as they are."""
    if not path.is_file():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    total = 0
    for i, line in enumerate(lines):
        if not belongs(line):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        cleaned, count = _clean_value(value, patterns)
        if count:
            lines[i] = json.dumps(cleaned, ensure_ascii=False) + "\n"
            total += count
    if total:
        path.write_text("".join(lines), encoding="utf-8")
    return total


def _clean_csv(path: Path, patterns, belongs) -> int:
    if not path.is_file():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    total = 0
    for i, line in enumerate(lines):
        if i == 0 or not belongs(line):
            continue
        row = next(csv.reader([line]))
        cleaned = []
        count = 0
        for cell in row:
            cell, n = clean_text(cell, patterns)
            cleaned.append(cell)
            count += n
        if count:
            out = io.StringIO()
            csv.writer(out, lineterminator="\n").writerow(cleaned)
            lines[i] = out.getvalue()
            total += count
    if total:
        path.write_text("".join(lines), encoding="utf-8")
    return total


def redact_session(data_dir: Path, internal_id: str, transcript_code: str, items: list[dict], summaries_dir: Path,
                   transcripts_dir: Path) -> int:
    """Replace the personal data of one session everywhere on the server. Returns how many places changed."""
    patterns = _patterns(items)
    if not patterns:
        return 0

    def belongs(line: str) -> bool:
        return internal_id in line

    logs = data_dir / "logs"
    total = _clean_whole_file(transcripts_dir / f"{internal_id}.txt", patterns)
    if transcript_code:
        total += _clean_whole_file(transcripts_dir / "blind" / f"{transcript_code}.txt", patterns)
    total += _clean_whole_file(summaries_dir / f"{internal_id}.txt", patterns)
    total += _clean_jsonl(logs / f"{internal_id}_telemetry.jsonl", patterns, lambda line: True)
    total += _clean_jsonl(data_dir / "debug" / f"{internal_id}.jsonl", patterns, lambda line: True)
    for name in LOG_FILES:
        path = logs / name
        total += (_clean_csv if name.endswith(".csv") else _clean_jsonl)(path, patterns, belongs)
    total += _clean_csv(data_dir / "answers" / "in_session_ratings.csv", patterns, belongs)
    total += _clean_jsonl(data_dir / "session_marks" / "notes.jsonl", patterns, belongs)  # the marks quote the messages
    record = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "internal_id": internal_id,
              "messages": sorted({int(item.get("message", 0)) for item in items}),
              "kinds": sorted({str(item.get("kind", "other")) for item in items}), "replaced": total}
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "redactions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return total
