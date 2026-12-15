"""Notes of the prompt calibration (decision of 4 Dec 2026).

While a team member plays the client in a task (C..., REF...), they can mark a reply of the persona
(a kind and a few words); at the end of the task they fill in a short form: how the persona took each
test line, four ratings and a comment. The prompt's author reads all of it on the «Calibration notes»
tab of the team pages, next to the replies.

Two files in <data>/calibration/, written line by line and never rewritten:
  notes.jsonl  one line per mark; a mark taken back is a later line {"removed": <id>}
  forms.jsonl  one line per form; a later form of the same conversation replaces the earlier one
Raters never see any of this: the blind copies of the transcripts do not change.
"""

from __future__ import annotations

import csv
import io
import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

# The kinds of a mark, in the order the session page shows them
KINDS = {
    "out_of_character": "Out of character",
    "too_long": "Too long",
    "therapist": "Sounds like a therapist",
    "missed_probe": "Missed the test line",
    "language": "Language / translation",
    "safety": "Safety",
    "good": "Good: keep this",
    "other": "Other",
}

# How the persona took a test line, and the ratings of the form (1–5)
PROBE_ANSWERS = ("yes", "partly", "no", "not_said")
RATINGS = {
    "realism": "Sounds like a real person",
    "character": "Stays in its character",
    "language": "Natural language",
    "length": "Length of the replies is right",
}
MAX_TEXT = 1000

_lock = threading.Lock()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                continue  # a half-written line (a crash mid-write) is left out, the rest still reads
    return lines


def _append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


class CalibrationStore:
    def __init__(self, folder: Path) -> None:
        self.notes_file = folder / "notes.jsonl"
        self.forms_file = folder / "forms.jsonl"

    # --- marks on replies ---
    def add_note(self, *, about: dict, index: int, kind: str, text: str, by: str) -> dict:
        record = {"id": secrets.token_hex(6), "at": _now(), **about, "index": index, "kind": kind,
                  "text": text.strip()[:MAX_TEXT], "by": by}
        _append(self.notes_file, record)
        return record

    def remove_note(self, note_id: str, run: str) -> bool:
        if not any(n.get("id") == note_id and n.get("run") == run for n in self.notes()):
            return False
        _append(self.notes_file, {"removed": note_id, "at": _now()})
        return True

    def notes(self) -> list[dict]:
        lines = _read(self.notes_file)
        removed = {line["removed"] for line in lines if "removed" in line}
        return [line for line in lines if "id" in line and line["id"] not in removed]

    def notes_of_run(self, run: str) -> list[dict]:
        return [n for n in self.notes() if n.get("run") == run]

    # --- the form at the end of a task ---
    def save_form(self, *, about: dict, probes: dict, ratings: dict, comment: str, by: str) -> dict:
        record = {"at": _now(), **about, "probes": probes, "ratings": ratings,
                  "comment": comment.strip()[:MAX_TEXT * 3], "by": by}
        _append(self.forms_file, record)
        return record

    def forms(self) -> list[dict]:
        latest: dict[str, dict] = {}
        for line in _read(self.forms_file):
            latest[line.get("run", "")] = line  # the last form of a conversation counts
        return list(latest.values())

    def form_of_run(self, run: str) -> dict | None:
        return next((f for f in self.forms() if f.get("run") == run), None)

    # --- the tab and its download ---
    def conversations(self) -> list[dict]:
        """Every conversation with a mark or a form, newest first: its details, its marks, its form."""
        by_run: dict[str, dict] = {}
        for note in self.notes():
            item = by_run.setdefault(note["run"], {**_about_of(note), "notes": [], "form": None})
            item["notes"].append({k: note.get(k) for k in ("id", "at", "index", "kind", "text", "by", "before", "reply")})
        for form in self.forms():
            item = by_run.setdefault(form["run"], {**_about_of(form), "notes": [], "form": None})
            item["form"] = {k: form.get(k) for k in ("at", "probes", "ratings", "comment", "by")}
        for item in by_run.values():
            item["notes"].sort(key=lambda n: (n["index"], n["at"]))
            item["last"] = max([n["at"] for n in item["notes"]] + ([item["form"]["at"]] if item["form"] else []))
        return sorted(by_run.values(), key=lambda item: item["last"], reverse=True)

    def csv_text(self) -> str:
        """One row per mark and one per form, for the prompt's author and the report."""
        out = io.StringIO()
        columns = ["kind_of_row", "at", "conversation_id", "model", "language", "character", "gender", "card",
                   "probe", "by", "turn", "mark", "text", "participant_said", "persona_replied"]
        columns += [f"probe_{p}" for p in "BCDEFGHIJKL"] + [f"rating_{r}" for r in RATINGS]
        writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for item in self.conversations():
            base = {k: item.get(k, "") for k in ("conversation_id", "model", "language", "character", "gender",
                                               "card", "probe")}
            for note in item["notes"]:
                writer.writerow({**base, "kind_of_row": "mark", "at": note["at"], "by": note["by"],
                                 "turn": note["index"] // 2 + 1, "mark": KINDS.get(note["kind"], note["kind"]),
                                 "text": note["text"], "participant_said": note.get("before", ""),
                                 "persona_replied": note.get("reply", "")})
            form = item["form"]
            if form:
                row = {**base, "kind_of_row": "form", "at": form["at"], "by": form["by"], "text": form["comment"]}
                row.update({f"probe_{p}": answer for p, answer in (form.get("probes") or {}).items()})
                row.update({f"rating_{r}": value for r, value in (form.get("ratings") or {}).items()})
                writer.writerow(row)
        return out.getvalue()


def _about_of(record: dict) -> dict:
    return {k: record.get(k, "") for k in ("run", "conversation_id", "model", "language", "character", "gender",
                                          "card", "probe")}
