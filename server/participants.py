"""The assignment file: which participant code belongs to which session.

The file is a CSV with one row per participant per session (decision of 3 Dec 2026):

    participant_code,internal_id,date
    R8TZ2P,P001-S1-A-EN-SUP-F-CL-T,2026-12-07

The session number comes from the internal ID (the part after the first dash: S1, S2, S3), like
the language and the condition. One source, so a row cannot say «session 2» with an «-S1-» ID.
A file that still has a «session» column is accepted only if every row matches its ID.

"date" is optional. With a date, the session opens only on that day. Without one, a session
opens on any day after the day of the participant's previous session (one session per day).

A row that cannot be read stops the server at its start (and, if the file is changed while it
runs, is reported to the team): the message names the line. A wrong row is never skipped quietly,
because a skipped row is a participant who cannot come in.

It lives in the data folder, outside the repository. The internal ID holds the
condition, so it never leaves the server.
"""

from __future__ import annotations

import csv
import hmac
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ID_PARTS = 8  # <STAGE+3 DIGITS>-<SESSION>-<PLAN>-<LANG>-<CHAR>-<GENDER>-<MODEL>-<INPUT>
SESSION_PART = re.compile(r"S([1-9][0-9]*)")
DATE_FORMAT = re.compile(r"\d{4}-\d{2}-\d{2}")


class AssignmentFileError(ValueError):
    """The assignment file has a row that cannot be used; the message names the line."""


@dataclass(frozen=True)
class Assignment:
    """One row of the assignment file."""

    participant_code: str
    session: int
    internal_id: str
    date: str = ""  # "2026-12-07", or "" for any day after the previous session


def session_of(internal_id: str) -> int:
    """The session number in an internal ID: P001-S2-A-TR-SUP-F-CL-T -> 2. ValueError if there is none."""
    parts = internal_id.strip().upper().split("-")
    if len(parts) != ID_PARTS:
        raise ValueError(f"the internal ID {internal_id!r} has {len(parts)} parts, not {ID_PARTS}")
    found = SESSION_PART.fullmatch(parts[1])
    if found is None:
        raise ValueError(f"the internal ID {internal_id!r} has no session (S1, S2 ...) after the first dash")
    return int(found.group(1))


def load_assignments(path: Path) -> list[Assignment]:
    """Read the assignment file. A missing file means: nobody is assigned.

    AssignmentFileError names the first line that cannot be used.
    """
    if not path.exists():
        return []
    rows: list[Assignment] = []
    seen: set[tuple[str, int]] = set()
    # utf-8-sig: a file saved by Excel starts with an invisible mark that would spoil the first column's name
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for line, row in enumerate(reader, start=2):  # line 1 is the header
            code = (row.get("participant_code") or "").strip().upper()
            internal_id = (row.get("internal_id") or "").strip().upper()
            written = (row.get("session") or "").strip()
            day = (row.get("date") or "").strip()
            if not (code or internal_id or written or day):
                continue  # an empty line
            where = f"{path.name}, line {line}"
            if not code or not internal_id:
                raise AssignmentFileError(f"{where}: both participant_code and internal_id are needed")
            try:
                session = session_of(internal_id)
            except ValueError as problem:
                raise AssignmentFileError(f"{where}: {problem}") from None
            if written and written != str(session):
                raise AssignmentFileError(
                    f"{where}: the session column says {written}, but the internal ID {internal_id} says {session}")
            if day and not DATE_FORMAT.fullmatch(day):
                raise AssignmentFileError(f"{where}: the date {day!r} is not written as YYYY-MM-DD")
            if (code, session) in seen:
                raise AssignmentFileError(f"{where}: {code} has session {session} twice")
            seen.add((code, session))
            rows.append(Assignment(code, session, internal_id, day))
    return rows


def rows_of(assignments: list[Assignment], typed_code: str) -> list[Assignment]:
    """All sessions of one participant, in order. [] if the code is unknown."""
    typed = typed_code.strip().upper()
    matches = [
        row
        for row in assignments
        # compare_digest takes the same time for a right and a wrong code,
        # so the time of the answer tells an outsider nothing
        if hmac.compare_digest(row.participant_code.encode(), typed.encode())
    ]
    return sorted(matches, key=lambda row: row.session)


def choose_session(rows: list[Assignment], progress, today: date, same_day_allowed: bool = False):
    """Which session opens for this participant now: (assignment, "open"), or (None, why not).

    why not: "withdrawn" or "on_hold" (a team member decides), "finished" (all sessions done),
    "not_today" (the next session is on another day; the assignment is given so the page can say when).
    progress: a ProgressStore.
    """
    code = rows[0].participant_code
    person = progress.of(code)
    if person.get("withdrawn"):
        return None, "withdrawn"
    if person.get("hold"):
        return None, "on_hold"
    if person.get("consent") == "declined":
        return None, "on_hold"  # they said no at the start: a team member talks with them

    following = next((row for row in rows if not progress.is_complete(code, row.session, today)), None)
    if following is None:
        return None, "finished"

    if following.date:
        if following.date != today.isoformat():
            return following, "not_today"
    elif not same_day_allowed:
        last = progress.last_end_day(code, following.session)
        started_today = (person["sessions"].get(str(following.session)) or {}).get("status") == "started"
        if last is not None and last >= today and not started_today:
            return following, "not_today"
    return following, "open"


def find_assignment(assignments: list[Assignment], typed_code: str) -> Assignment | None:
    """Return the participant's earliest session, or None if the code is unknown."""
    rows = rows_of(assignments, typed_code)
    return rows[0] if rows else None
