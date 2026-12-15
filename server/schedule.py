"""The session schedule: the team books a time for each participant's next session (decisions of 3 Dec 2026).

- The time is for the team; the participant does not pick it.
- Booking and supervising are two things (Dinara, 11 Dec 2026; before: whoever booked supervised):
  anyone may book; each slot has its own supervisor, chosen at booking («me», someone of the team,
  or nobody yet), or taken later with «Volunteer to supervise». Moving a slot does not change its supervisor.
  Slots booked before 11 Dec have no supervisor field: their booker supervises (supervisor_of).
- The lock: a session opens only in its booked slot, from OPEN_BEFORE minutes before its start
  to CLOSE_AFTER minutes after it (settings, not constants). No slot: the session does not open.
  A team member still lets the participant in; the one-session-per-day rule stays.
- Any TEAM or ADMIN can book, move or cancel a slot; every change is written to a history.
- Three kinds of slot (decision of 3 Dec 2026): "time" (a start time, with the window above), "day"
  (any time on one day: a tentative schedule) and "open" (any time until it is cancelled: the test
  participant, special cases). In every kind the slot's supervisor is on duty, and a person lets the
  participant in.

Times are in Europe/Istanbul. The file is data/schedule.json in the data folder; it holds participant
codes and team member codes, never an internal ID or a condition. It is deleted with the participant's
data (server/deletion.py).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Istanbul")


def _minutes(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


LOCK_ON = os.environ.get("CBT_SCHEDULE_LOCK", "on").strip().lower() != "off"
OPEN_BEFORE = _minutes("CBT_SCHEDULE_OPEN_BEFORE", 10)   # minutes before the start
CLOSE_AFTER = _minutes("CBT_SCHEDULE_CLOSE_AFTER", 30)   # minutes after the start
CLASH_MINUTES = 60  # two slots of one person closer than this: a warning (a session is about 15–40 minutes)
KINDS = ("time", "day", "open")

_lock = threading.Lock()


def now() -> datetime:
    return datetime.now(ZONE)


def parse_local(day: str, time: str) -> datetime:
    """"2026-12-07" + "14:00" in Istanbul time. ValueError if it cannot be read."""
    return datetime.strptime(f"{day.strip()} {time.strip()}", "%Y-%m-%d %H:%M").replace(tzinfo=ZONE)


def window_of(start: datetime) -> tuple[datetime, datetime]:
    return start - timedelta(minutes=OPEN_BEFORE), start + timedelta(minutes=CLOSE_AFTER)


def window_of_slot(slot: dict) -> tuple[datetime | None, datetime | None]:
    """When the session may open: (opens, closes); (None, None) for an "open" slot (any time)."""
    kind = slot.get("kind", "time")
    if kind == "open":
        return None, None
    start = datetime.fromisoformat(slot["start"])
    if kind == "day":
        return start, start + timedelta(days=1) - timedelta(seconds=1)
    return window_of(start)


def start_for(kind: str, day: str, time: str) -> datetime:
    """The slot's start for its kind: "time" = day + time; "day" = the day at 00:00; "open" = now.
    ValueError if it cannot be read."""
    if kind not in KINDS:
        raise ValueError("kind")
    if kind == "open":
        return now().replace(second=0, microsecond=0)
    if kind == "day":
        return parse_local(day, "00:00")
    return parse_local(day, time)


def is_over(slot: dict) -> bool:
    closes = window_of_slot(slot)[1]
    return closes is not None and now() > closes


class ScheduleStore:
    """data/schedule.json: {"slots": {id: slot}, "history": [change, ...]}."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        if not self.path.exists():
            return {"slots": {}, "history": []}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("slots", {})
        data.setdefault("history", [])
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    @staticmethod
    def _note(data: dict, what: str, slot: dict, by: str, **extra) -> None:
        data["history"].append({
            "time": now().isoformat(timespec="seconds"),
            "what": what,
            "participant_code": slot["participant_code"],
            "session": slot["session"],
            "kind": slot.get("kind", "time"),
            "start": slot["start"],
            "by": by,
            **extra,
        })

    def slots(self) -> list[dict]:
        """Every booked slot, earliest first."""
        with _lock:
            slots = list(self._read()["slots"].values())
        return sorted(slots, key=lambda slot: slot["start"])

    def history(self) -> list[dict]:
        with _lock:
            return list(self._read()["history"])

    def slot_for(self, code: str, session: int) -> dict | None:
        with _lock:
            for slot in self._read()["slots"].values():
                if slot["participant_code"] == code and slot["session"] == session:
                    return slot
        return None

    def book(self, code: str, session: int, start: datetime, by_code: str, by_name: str, note: str,
             kind: str = "time", supervisor: str | None = None, supervisor_name: str = "") -> dict:
        """A new slot. ValueError if this session already has one.
        supervisor: a personal code, "" = nobody yet; None = the one who books (as before 11 Dec)."""
        if supervisor is None:
            supervisor, supervisor_name = by_code, by_name
        with _lock:
            data = self._read()
            if any(s["participant_code"] == code and s["session"] == session for s in data["slots"].values()):
                raise ValueError("already_booked")
            slot = {
                "id": secrets.token_hex(4),
                "participant_code": code,
                "session": session,
                "kind": kind,
                "start": start.isoformat(timespec="minutes"),
                "booked_by": by_code,
                "booked_by_name": by_name,
                "supervisor": supervisor,
                "supervisor_name": supervisor_name if supervisor else "",
                "note": note,
            }
            data["slots"][slot["id"]] = slot
            self._note(data, "booked", slot, by_name)
            self._write(data)
            return slot

    def move(self, slot_id: str, start: datetime, by_code: str, by_name: str, kind: str = "time") -> dict:
        """A new time (or kind); the supervisor stays (11 Dec 2026). KeyError if there is no such slot."""
        with _lock:
            data = self._read()
            slot = data["slots"][slot_id]
            before = slot["start"]
            before_kind = slot.get("kind", "time")
            slot.setdefault("supervisor", slot.get("booked_by", ""))  # an old slot keeps its supervisor
            slot.setdefault("supervisor_name", slot.get("booked_by_name", ""))
            slot["start"] = start.isoformat(timespec="minutes")
            slot["kind"] = kind
            self._note(data, "moved", slot, by_name, before=before, before_kind=before_kind)
            self._write(data)
            return slot

    def move_with_supervisor(self, slot_id: str, start: datetime, supervisor: str, supervisor_name: str,
                             by_name: str) -> dict:
        """A participant moves their own booking (11 Dec 2026): a new time, and the supervisor of the new
        time's window. KeyError if there is no such slot."""
        with _lock:
            data = self._read()
            slot = data["slots"][slot_id]
            before, before_kind = slot["start"], slot.get("kind", "time")
            before_supervisor = supervisor_name_of(slot)
            slot["start"], slot["kind"] = start.isoformat(timespec="minutes"), "time"
            slot["supervisor"], slot["supervisor_name"] = supervisor, supervisor_name
            self._note(data, "moved", slot, by_name, before=before, before_kind=before_kind,
                       supervisor=supervisor_name, before_supervisor=before_supervisor)
            self._write(data)
            return slot

    def set_supervisor(self, slot_id: str, expected: str, code: str, name: str, by_name: str) -> dict:
        """A new supervisor for a slot (code "" = nobody). expected: the supervisor the page showed; if it
        changed in the meantime, ValueError with the present supervisor's name (two clicks at once).
        KeyError if there is no such slot."""
        with _lock:
            data = self._read()
            slot = data["slots"][slot_id]
            if supervisor_of(slot) != expected:
                raise ValueError(supervisor_name_of(slot))
            before = supervisor_name_of(slot)
            slot["supervisor"], slot["supervisor_name"] = code, name if code else ""
            self._note(data, "supervisor", slot, by_name, supervisor=name if code else "", before=before)
            self._write(data)
            return slot

    def cancel(self, slot_id: str, by_name: str) -> dict:
        """KeyError if there is no such slot."""
        with _lock:
            data = self._read()
            slot = data["slots"].pop(slot_id)
            self._note(data, "cancelled", slot, by_name)
            self._write(data)
            return slot

    def clashes(self) -> dict[str, list[str]]:
        """slot id -> ids of the same person's other slots closer than CLASH_MINUTES (a warning only)."""
        slots = [slot for slot in self.slots() if slot.get("kind", "time") == "time"]  # only exact times can clash
        found: dict[str, list[str]] = {}
        for i, first in enumerate(slots):
            for second in slots[i + 1:]:
                if not supervisor_of(first) or supervisor_of(first) != supervisor_of(second):
                    continue
                gap = abs(datetime.fromisoformat(second["start"]) - datetime.fromisoformat(first["start"]))
                if gap < timedelta(minutes=CLASH_MINUTES):
                    found.setdefault(first["id"], []).append(second["id"])
                    found.setdefault(second["id"], []).append(first["id"])
        return found


def supervisor_of(slot: dict) -> str:
    """The personal code of the slot's supervisor; "" = nobody yet. A slot from before 11 Dec: its booker."""
    return str(slot.get("supervisor", slot.get("booked_by", "")) or "")


def supervisor_name_of(slot: dict) -> str:
    return str(slot.get("supervisor_name", slot.get("booked_by_name", "")) or "") if supervisor_of(slot) else ""


def drop_participant(path: Path, code: str) -> int:
    """For deleting a withdrawn participant's data: their slots and the history lines about them."""
    if not path.exists():
        return 0
    with _lock:
        data = json.loads(path.read_text(encoding="utf-8"))
        slots = data.get("slots", {})
        history = data.get("history", [])
        kept_slots = {key: slot for key, slot in slots.items() if slot.get("participant_code") != code}
        kept_history = [line for line in history if line.get("participant_code") != code]
        dropped = (len(slots) - len(kept_slots)) + (len(history) - len(kept_history))
        if dropped:
            data["slots"], data["history"] = kept_slots, kept_history
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
        return dropped
