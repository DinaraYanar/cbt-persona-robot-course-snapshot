"""The team's availability (Dinara's decisions of 11 Dec 2026): when each team member can supervise.

- On the Availability sub-tab of Sessions a team member adds free windows: a calendar day and a stretch
  of time, e.g. 12 Dec 2026, 09:00–16:00 (Turkey time). They can remove their own windows.
- A participant books their own sessions from these windows (the participant's page, «My sessions"):
  a session may start every full hour of a window that leaves a whole hour before the window ends
  (09:00–16:00 -> 09:00, 10:00, ..., 15:00). The owner of the window supervises the session.
- One team member supervises at most one session an hour: a start closer than an hour to another
  session they supervise is not free. Of two people free at the same time, the one with fewer
  upcoming sessions gets it.
- A participant books at least BOOK_AHEAD_MINUTES before the start, and moves a booking only until then.

The file is data/availability.json in the data folder: team members' codes and names, days and times;
never a participant code (the bookings themselves are in data/schedule.json, server/schedule.py).
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path

from server import schedule

STEP_MINUTES = 60          # a session may start every hour of a window
LENGTH_MINUTES = 60        # and needs a whole hour of it (a session takes about 20-40 minutes)
BOOK_AHEAD_MINUTES = 120   # a participant books or moves a session at least 2 hours before it starts

_lock = threading.Lock()


def parse_window(day: str, start: str, end: str) -> tuple[datetime, datetime]:
    """«2026-12-12», «09:00», «16:00» -> two Istanbul datetimes. ValueError if wrong or not in order."""
    begins = schedule.parse_local(day, start)
    if end in ("00:00", "24:00"):
        # «until midnight» (12 Dec 2026: a session at 23:00 needs a window to the end of the day; a time field
        # cannot say 24:00, so 00:00 at the end means the coming midnight)
        ends = schedule.parse_local(day, "00:00") + timedelta(days=1)
    else:
        ends = schedule.parse_local(day, end)
    if ends - begins < timedelta(minutes=LENGTH_MINUTES):
        raise ValueError("too_short")
    return begins, ends


class AvailabilityStore:
    """data/availability.json: {"windows": {id: window}, "history": [change, ...]}."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        if not self.path.exists():
            return {"windows": {}, "history": []}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("windows", {})
        data.setdefault("history", [])
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def windows(self) -> list[dict]:
        """Every window, earliest first."""
        with _lock:
            found = list(self._read()["windows"].values())
        return sorted(found, key=lambda window: (window["day"], window["from"], window["member_name"]))

    def add(self, member: str, member_name: str, day: str, start: str, end: str) -> dict:
        """A new window. ValueError: a wrong time, a window in the past, or one that overlaps the
        member's own window on that day."""
        begins, ends = parse_window(day, start, end)
        if ends <= schedule.now():
            raise ValueError("past")
        with _lock:
            data = self._read()
            for other in data["windows"].values():
                if other["member"] != member or other["day"] != day:
                    continue
                other_begins, other_ends = parse_window(other["day"], other["from"], other["to"])
                if begins < other_ends and other_begins < ends:
                    raise ValueError("overlap")
            window = {"id": secrets.token_hex(4), "member": member, "member_name": member_name,
                      "day": day, "from": start, "to": end}
            data["windows"][window["id"]] = window
            data["history"].append({"time": schedule.now().isoformat(timespec="seconds"), "what": "added",
                                    "by": member_name, "day": day, "from": start, "to": end})
            self._write(data)
            return window

    def remove(self, window_id: str, member: str, member_name: str, any_member: bool = False) -> dict:
        """KeyError if there is no such window; PermissionError if it is someone else's."""
        with _lock:
            data = self._read()
            window = data["windows"][window_id]
            if window["member"] != member and not any_member:
                raise PermissionError("not_yours")
            del data["windows"][window_id]
            data["history"].append({"time": schedule.now().isoformat(timespec="seconds"), "what": "removed",
                                    "by": member_name, "day": window["day"], "from": window["from"],
                                    "to": window["to"], "owner": window["member_name"]})
            self._write(data)
            return window

    def history(self) -> list[dict]:
        with _lock:
            return list(self._read()["history"])


def _busy(member: str, start: datetime, slots: list[dict], skip_slot: str = "") -> bool:
    """The member supervises another session that starts less than an hour from this start."""
    for slot in slots:
        if slot["id"] == skip_slot or slot.get("kind", "time") != "time" or schedule.supervisor_of(slot) != member:
            continue
        if abs(datetime.fromisoformat(slot["start"]) - start) < timedelta(minutes=STEP_MINUTES):
            return True
    return False


def free_starts(windows: list[dict], slots: list[dict], now: datetime, skip_slot: str = "") -> dict[str, list[str]]:
    """Every start time a participant may book now -> the members free then (ISO time in Turkey time,
    e.g. «2026-12-12T09:00+03:00»). skip_slot: a booking being moved does not keep its own time busy."""
    earliest = now + timedelta(minutes=BOOK_AHEAD_MINUTES)
    found: dict[str, list[str]] = {}
    for window in windows:
        try:
            begins, ends = parse_window(window["day"], window["from"], window["to"])
        except ValueError:
            continue
        # starts on the full hour: a window from 09:30 offers 10:00 first
        start = begins.replace(minute=0) + (timedelta(hours=1) if begins.minute else timedelta(0))
        while start + timedelta(minutes=LENGTH_MINUTES) <= ends:
            if start >= earliest and not _busy(window["member"], start, slots, skip_slot):
                key = start.isoformat(timespec="minutes")
                if window["member"] not in found.setdefault(key, []):
                    found[key].append(window["member"])
            start += timedelta(minutes=STEP_MINUTES)
    return dict(sorted(found.items()))


def least_busy(members: list[str], slots: list[dict], now: datetime) -> str:
    """Of the members free at a time, the one who supervises the fewest upcoming sessions."""
    def load(member: str) -> int:
        return sum(1 for slot in slots if schedule.supervisor_of(slot) == member and not schedule.is_over(slot))
    return sorted(members, key=lambda member: (load(member), member))[0]


def in_windows_of(member: str, start: datetime, windows: list[dict]) -> bool:
    """The member has a window that holds this start and the hour after it."""
    for window in windows:
        if window["member"] != member:
            continue
        try:
            begins, ends = parse_window(window["day"], window["from"], window["to"])
        except ValueError:
            continue
        if begins <= start and start + timedelta(minutes=LENGTH_MINUTES) <= ends:
            return True
    return False
