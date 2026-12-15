"""Invitations: a code first, a row of the Latin square at the first booking (Dinara, 11 Dec 2026).

A person who signs up gets a 6-character code that is not yet tied to a row of the study plan. The rows
nobody holds yet wait in data/open_rows.csv (the same internal IDs as in participants.csv, without a code).
When the person books their first session on «My sessions», the first open row of their language, in their
mode (text or voice, kept strictly; «either» takes either), becomes theirs: its sessions move to
participants.csv with their code, and from then on they are an ordinary participant. More codes than rows
may be out: the first ones to book get the rows; the others see that the pilot is full (the square can be
widened later by adding rows to open_rows.csv).

data/invitations.json: code -> language, mode, when and by whom it was made, a note (no names: names stay
in the coordinator's sheet), and, once used, the number (P001) and when. Nothing here names a condition.
"""

from __future__ import annotations

import csv
import json
import threading
from datetime import datetime
from pathlib import Path

from server.participants import ID_PARTS, session_of

LANGUAGES = ("EN", "TR", "RU")
MODES = ("text", "voice", "either")
_lock = threading.Lock()  # one claim at a time: two people never get the same row


def mode_of(internal_id: str) -> str:
    return "voice" if internal_id.strip().upper().endswith("-V") else "text"


def language_of(internal_id: str) -> str:
    parts = internal_id.strip().upper().split("-")
    return parts[3] if len(parts) == ID_PARTS else ""


def number_of(internal_id: str) -> str:
    return internal_id.strip().upper().split("-")[0]


class InvitationStore:
    def __init__(self, invitations_path: Path, open_rows_path: Path, participants_path: Path) -> None:
        self.path = invitations_path
        self.open_rows_path = open_rows_path
        self.participants_path = participants_path

    # --- reading and writing ---
    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.path)

    def open_rows(self) -> list[str]:
        """The internal IDs nobody holds yet, in the file's order."""
        if not self.open_rows_path.exists():
            return []
        with self.open_rows_path.open(encoding="utf-8-sig", newline="") as handle:
            return [str(row.get("internal_id") or "").strip().upper()
                    for row in csv.DictReader(handle) if str(row.get("internal_id") or "").strip()]

    def _write_open_rows(self, internal_ids: list[str]) -> None:
        self.open_rows_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.open_rows_path.with_suffix(".csv.tmp")
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["internal_id"])
            writer.writerows([internal_id] for internal_id in internal_ids)
        temporary.replace(self.open_rows_path)

    # --- what the pages ask ---
    def get(self, code: str) -> dict | None:
        return self._read().get(code.strip().upper())

    def all(self) -> dict[str, dict]:
        return self._read()

    def free_places(self) -> dict[str, dict[str, int]]:
        """How many people can still join: language -> mode -> number of open rows (one row = 3 sessions)."""
        found: dict[str, dict[str, int]] = {}
        for number, ids in _by_number(self.open_rows()).items():
            mode = mode_of(ids[0])
            language = language_of(ids[0])
            found.setdefault(language, {"text": 0, "voice": 0})[mode] += 1
        return found

    def has_place(self, code: str) -> bool:
        """Is there an open row for this invitation (its language, its mode)?"""
        invitation = self.get(code)
        return invitation is not None and not invitation.get("closed") and self._first_row(invitation, self.open_rows()) is not None

    def other_mode(self, code: str) -> str:
        """No row in the invitation's mode, but one in the other: that mode ("text"/"voice"), else ""."""
        invitation = self.get(code)
        if invitation is None or invitation.get("number") or self.has_place(code):
            return ""
        for mode in ("text", "voice"):
            if mode != invitation["mode"] and self._first_row({**invitation, "mode": mode}, self.open_rows()):
                return mode
        return ""

    def other_places(self, code: str) -> list[dict]:
        """No row in the invitation's language and mode: every other (language, mode) with an open row, its own
        language first (Dinara, 12 Dec 2026: «чтобы сайт предлагал все свободные слоты»; people often speak
        more than one of the pilot's languages). [] if it has a place, is taken or closed."""
        invitation = self.get(code)
        if invitation is None or invitation.get("number") or invitation.get("closed") or self.has_place(code):
            return []
        open_ids = self.open_rows()
        places = []
        for language in [invitation["language"]] + [l for l in LANGUAGES if l != invitation["language"]]:
            for mode in ("text", "voice"):
                if (language, mode) == (invitation["language"], invitation["mode"]):
                    continue
                if self._first_row({**invitation, "language": language, "mode": mode}, open_ids):
                    places.append({"language": language, "mode": mode})
        return places

    def set_place(self, code: str, language: str, mode: str) -> None:
        """The person takes a place in another language (and mode) they chose on «My sessions»."""
        with _lock:
            data = self._read()
            invitation = data[code.strip().upper()]
            before = f"{invitation['language']} {invitation['mode']}"
            invitation["language"], invitation["mode"] = language, mode
            invitation["note"] = (invitation.get("note", "") + f" · chose {language} {mode} (no place in {before})").strip(" ·")
            self._write(data)

    def set_mode(self, code: str, mode: str) -> None:
        """The person takes a place in the other mode (they were asked, 11 Dec 2026)."""
        with _lock:
            data = self._read()
            invitation = data[code.strip().upper()]
            invitation["mode"] = mode
            invitation["note"] = (invitation.get("note", "") + f" · chose {mode} (no place in their first choice)").strip(" ·")
            self._write(data)

    @staticmethod
    def _first_row(invitation: dict, open_ids: list[str]) -> list[str] | None:
        for number, ids in _by_number(open_ids).items():
            if language_of(ids[0]) != invitation["language"]:
                continue
            if invitation["mode"] != "either" and mode_of(ids[0]) != invitation["mode"]:
                continue
            return ids
        return None

    def add_row(self, internal_ids: list[str], taken_numbers: set[str]) -> str:
        """A new open row at the end of open_rows.csv. ValueError("taken") if its number is in use."""
        number = number_of(internal_ids[0])
        with _lock:
            open_ids = self.open_rows()
            if number in taken_numbers or number in {number_of(i) for i in open_ids}:
                raise ValueError("taken")
            self._write_open_rows(open_ids + internal_ids)
        return number

    def remove_row(self, number: str) -> bool:
        """Take an open row out of the plan (only an open one: a held row is someone's). False if not open."""
        number = number.strip().upper()
        with _lock:
            open_ids = self.open_rows()
            kept = [i for i in open_ids if number_of(i) != number]
            if len(kept) == len(open_ids):
                return False
            self._write_open_rows(kept)
        return True

    def note_reminder(self, code: str, when: str = "") -> int:
        """A reminder went to this invitation's person (sent by hand, with the lead's yes). Returns how many."""
        with _lock:
            data = self._read()
            item = data[code.strip().upper()]
            item.setdefault("reminders", []).append(when or _now())
            self._write(data)
            return len(item["reminders"])

    # --- changes ---
    def add(self, code: str, language: str, mode: str, by: str, note: str = "") -> dict:
        language, mode = language.strip().upper(), mode.strip().lower()
        if language not in LANGUAGES or mode not in MODES:
            raise ValueError("bad_choice")
        with _lock:
            data = self._read()
            if code in data:
                raise ValueError("exists")
            data[code] = {"language": language, "mode": mode, "made_at": _now(), "by": by,
                          "note": note.strip(), "number": "", "claimed_at": ""}
            self._write(data)
            return data[code]

    def claim(self, code: str) -> str | None:
        """The first booking: the first open row of the invitation's language and mode becomes the code's.
        Its sessions are added to participants.csv with the code and leave open_rows.csv.
        Returns the number (P001), or None when there is no row left (the pilot is full for them)."""
        code = code.strip().upper()
        with _lock:
            data = self._read()
            invitation = data.get(code)
            if invitation is None:
                raise KeyError(code)
            if invitation.get("number"):
                return invitation["number"]
            if invitation.get("closed"):
                return None  # withdrawn: no row again
            open_ids = self.open_rows()
            ids = self._first_row(invitation, open_ids)
            if ids is None:
                return None
            # participants.csv first: if this fails, nothing else has changed
            columns = ["participant_code", "internal_id", "date"]
            new_file = not self.participants_path.exists() or not self.participants_path.read_text(encoding="utf-8-sig").strip()
            if not new_file:
                with self.participants_path.open(encoding="utf-8-sig", newline="") as handle:
                    columns = list(csv.DictReader(handle).fieldnames or columns)
                ends_with_newline = self.participants_path.read_bytes().endswith(b"\n")
            with self.participants_path.open("a", encoding="utf-8", newline="") as handle:
                if not new_file and not ends_with_newline:
                    handle.write("\n")
                writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
                if new_file:
                    writer.writeheader()
                for internal_id in sorted(ids, key=session_of):
                    writer.writerow({"participant_code": code, "internal_id": internal_id, "session": session_of(internal_id),
                                     "date": ""})
            self._write_open_rows([internal_id for internal_id in open_ids if internal_id not in ids])
            invitation["number"] = number_of(ids[0])
            invitation["claimed_at"] = _now()
            self._write(data)
            return invitation["number"]

    def close(self, code: str, why: str) -> None:
        """A withdrawn person's code (12 Dec 2026): it never takes a row again; the note says why."""
        code = code.strip().upper()
        with _lock:
            data = self._read()
            if code in data:
                data[code]["closed"] = why
                self._write(data)

    def release(self, code: str, participants: list, by: str, mode: str) -> str:
        """Turn a participant who has not started into an invitation (their code stays; their row goes back
        to the open rows). participants: the rows of participants.csv (server.participants.Assignment)."""
        code = code.strip().upper()
        mine = [row for row in participants if row.participant_code == code]
        if not mine:
            raise KeyError(code)
        with _lock:
            # Every other line stays exactly as it is, with the file's own columns
            with self.participants_path.open(encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                columns = list(reader.fieldnames or [])
                kept = [line for line in reader if str(line.get("participant_code") or "").strip().upper() != code]
            temporary = self.participants_path.with_suffix(".csv.tmp")
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns)
                writer.writeheader()
                writer.writerows(kept)
            temporary.replace(self.participants_path)
            open_ids = self.open_rows()
            ids = [row.internal_id for row in sorted(mine, key=lambda row: row.session)]
            self._write_open_rows(sorted(set(open_ids) | set(ids), key=lambda i: (number_of(i), session_of(i))))
            data = self._read()
            data[code] = {"language": language_of(ids[0]), "mode": mode, "made_at": _now(), "by": by,
                          "note": f"was {number_of(ids[0])} (released before booking)", "number": "", "claimed_at": ""}
            self._write(data)
            return number_of(ids[0])


# --- The rows of the plan (the «Study plan» tab, 11 Dec 2026) ---
CHARACTERS = ("EXP", "GUI", "SUP")
GENDERS = ("F", "M", "X")


def row_ids(number: str, language: str, mode: str, order: list[tuple[str, str]]) -> list[str]:
    """The three internal IDs of a new row: P010-S1-B-TR-EXP-F-CL-T ... ValueError if the order is not a
    row of the Latin square (each character once, each gender once)."""
    language, mode = language.strip().upper(), mode.strip().lower()
    if language not in LANGUAGES or mode not in ("text", "voice") or len(order) != 3:
        raise ValueError("bad_choice")
    characters = [c.strip().upper() for c, _ in order]
    genders = [g.strip().upper() for _, g in order]
    if sorted(characters) != sorted(CHARACTERS) or sorted(genders) != sorted(GENDERS):
        raise ValueError("not_a_square_row")
    end = "V" if mode == "voice" else "T"
    return [f"{number}-S{n}-B-{language}-{c}-{g}-CL-{end}" for n, (c, g) in enumerate(zip(characters, genders), start=1)]


def describe(internal_ids: list[str]) -> dict:
    """number, language, mode and the order [«EXP F», ...] of one row."""
    ids = sorted(internal_ids, key=session_of)
    parts = [i.split("-") for i in ids]
    return {"number": number_of(ids[0]), "language": language_of(ids[0]), "mode": mode_of(ids[0]),
            "order": [f"{p[4]} {p[5]}" for p in parts]}


def _by_number(internal_ids: list[str]) -> dict[str, list[str]]:
    """P001 -> its internal IDs, numbers in order."""
    found: dict[str, list[str]] = {}
    for internal_id in internal_ids:
        found.setdefault(number_of(internal_id), []).append(internal_id)
    return dict(sorted(found.items()))


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
