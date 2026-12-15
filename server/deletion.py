"""Deleting a withdrawn participant's data: by a button on team.html, by an ADMIN, never by itself.

What is deleted, in the data folder (for every internal ID of the participant's sessions):
    transcripts/<ID>.txt and its older copies in logs/backups/<ID>_*.txt
    the raters' blind copy transcripts/blind/<TS-code>.txt (11 Dec 2026)
    copies set aside by «Start again»: transcripts/replayed/<ID>_*.txt and blind_<TS-code>_*.txt (11 Dec 2026)
    summaries/<ID>.txt
    logs/<ID>_telemetry.jsonl and the rows of logs/all_turns*.csv
    the lines of logs/session_events.jsonl, human_chat.jsonl, monitor_verdicts.jsonl, problems.jsonl,
    reply_times.jsonl, reply_seen.jsonl, emotions.jsonl, safety_resumes.jsonl, tracker.jsonl
    the rows of answers/questionnaires.csv, questionnaires_planb.csv, in_session_ratings.csv (the ratings
    with the participant's words) and listening_test.csv, and of their copies (<name>.before-…) (11 Dec 2026)
    the CTRS ratings of the participant's transcripts (ratings/ctrs_ratings.csv, drafts.json, started.json)
    and the raters' notes on them (ratings/ctrs_notes.csv, notes_drafts.json, ratings/notes/<TS-code>.txt)
    their slots in the schedule and the schedule's history lines about them (data/schedule.json)

What stays, because it holds no conversation and the study needs it:
    participants.csv (the assignment: code -> internal IDs), so the code stays used and cannot open again;
    data/participant_progress.json (sessions, consent, withdrawal, and now the deletion: who and when);
    logs/id_keybook.json (codes only), so that no new ID can get the same code;
    one line in logs/deletions.jsonl: the code, when, who, how much was deleted. No content.

Copies outside the data folder (a backup of the host, a download to someone's computer) are
not reached from here: they are deleted by hand.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

# answers/: the participant's answers; a copy kept by hand («<name>.before-…») is cleaned the same way
ANSWER_FILES = ("questionnaires.csv", "questionnaires_planb.csv", "in_session_ratings.csv", "listening_test.csv")
JSONL_LOGS = ("session_events.jsonl", "human_chat.jsonl", "monitor_verdicts.jsonl", "problems.jsonl", "emotions.jsonl",
              "reply_times.jsonl", "reply_seen.jsonl", "safety_resumes.jsonl", "tracker.jsonl")


def _rewrite(path: Path, text: str) -> None:
    """Replace a file at once: a reader never sees half of it."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="")
    temp.replace(path)


def _drop_jsonl_lines(path: Path, belongs) -> int:
    if not path.is_file():
        return 0
    kept, dropped = [], 0
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        try:
            item = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            item = None
        if item is not None and belongs(item):
            dropped += 1
        else:
            kept.append(line)
    if dropped:
        _rewrite(path, "".join(kept))
    return dropped


def _drop_csv_rows(path: Path, belongs) -> int:
    if not path.is_file():
        return 0
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows = list(reader)
    kept = [row for row in rows if not belongs(row)]
    if len(kept) == len(rows):
        return 0
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(kept)
    temp.replace(path)
    return len(rows) - len(kept)


def _drop_second_level_keys(path: Path, keys: set[str]) -> int:
    """drafts.json / started.json: {rater code: {transcript code: ...}}."""
    if not path.is_file():
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    dropped = 0
    for inner in data.values():
        if isinstance(inner, dict):
            for key in [k for k in inner if k in keys]:
                del inner[key]
                dropped += 1
    if dropped:
        _rewrite(path, json.dumps(data, indent=2))
    return dropped


def transcript_codes_of(data_dir: Path, internal_ids: set[str]) -> set[str]:
    """The TS- codes (the raters' names) of these internal IDs, from the keybook."""
    keybook = data_dir / "logs" / "id_keybook.json"
    if not keybook.is_file():
        return set()
    transcripts = json.loads(keybook.read_text(encoding="utf-8")).get("transcripts", {})
    return {code for code, internal_id in transcripts.items() if internal_id in internal_ids}


def delete_participant_data(data_dir: Path, participant_code: str, internal_ids: set[str], by: str,
                            transcript_codes: set[str] | None = None) -> dict:
    """Delete everything listed above. Returns how many files and lines (rows) went.
    transcript_codes: the TS- codes of these IDs, made by the caller with the secret key; the keybook
    alone may not know every one (it names only the codes registered there)."""
    code = participant_code.strip().upper()
    ids = {internal_id.strip().upper() for internal_id in internal_ids}
    rated = transcript_codes_of(data_dir, ids) | {c.strip().upper() for c in (transcript_codes or set()) if c.strip()}
    logs = data_dir / "logs"
    files = 0

    replayed = data_dir / "transcripts" / "replayed"
    for transcript_code in sorted(rated):
        for path in [data_dir / "ratings" / "notes" / f"{transcript_code}.txt",   # the rated transcript with notes
                     data_dir / "transcripts" / "blind" / f"{transcript_code}.txt",  # the raters' blind copy
                     *sorted(replayed.glob(f"blind_{transcript_code}_*.txt"))]:     # set aside by «Start again»
            if path.is_file():
                path.unlink()
                files += 1

    for internal_id in sorted(ids):
        candidates = [
            data_dir / "transcripts" / f"{internal_id}.txt",
            data_dir / "summaries" / f"{internal_id}.txt",
            data_dir / "debug" / f"{internal_id}.jsonl",
            logs / f"{internal_id}_telemetry.jsonl",
            *sorted((logs / "backups").glob(f"{internal_id}_*.txt")),
            *sorted(replayed.glob(f"{internal_id}_*.txt")),
        ]
        for path in candidates:
            if path.is_file():
                path.unlink()
                files += 1

    def belongs(item: dict) -> bool:
        return (
            str(item.get("participant_code", "")).upper() == code
            or str(item.get("internal_id", "")).upper() in ids
            or str(item.get("conversation_id", "")).upper() in ids
            or str(item.get("transcript_code", "")).upper() in rated
        )

    lines = 0
    for name in JSONL_LOGS:
        lines += _drop_jsonl_lines(logs / name, belongs)
    for path in sorted(logs.glob("all_turns*.csv")):
        lines += _drop_csv_rows(path, belongs)
    answers = data_dir / "answers"
    for name in ANSWER_FILES:
        for path in sorted(answers.glob(name + "*")):
            if not path.name.endswith(".tmp"):
                lines += _drop_csv_rows(path, belongs)
    lines += _drop_csv_rows(data_dir / "ratings" / "ctrs_ratings.csv", belongs)
    lines += _drop_csv_rows(data_dir / "ratings" / "ctrs_notes.csv", belongs)  # the notes quote the transcript
    lines += _drop_jsonl_lines(data_dir / "session_marks" / "notes.jsonl", belongs)  # the team's marks (12 Dec 2026)
    from server.schedule import drop_participant  # here, so this file still runs on its own in tests

    lines += drop_participant(data_dir / "data" / "schedule.json", code)  # their slots and their history lines
    for name in ("drafts.json", "started.json", "notes_drafts.json"):
        lines += _drop_second_level_keys(data_dir / "ratings" / name, rated)
    # their «Technical help» conversations (12 Dec 2026)
    support_file = data_dir / "data" / "support.json"
    if support_file.is_file():
        threads = json.loads(support_file.read_text(encoding="utf-8"))
        kept = {key: item for key, item in threads.items() if str(item.get("code", "")).upper() != code}
        if len(kept) != len(threads):
            lines += len(threads) - len(kept)
            support_file.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")

    record = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": code,
        "by": by,
        "files_deleted": files,
        "lines_deleted": lines,
    }
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "deletions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record
