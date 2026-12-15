"""Where each participant is in the study: which sessions are done, and whether the next one may open.

Kept in the data folder (data/participant_progress.json), so a restart of the server forgets nothing:

    {
      "R8TZ2P": {
        "sessions": {"1": {"status": "done", "started_at": "...", "ended_at": "..."}},
        "consent": "agreed" | "declined" | "",
        "hold": {"reason": "safety_stop", "since": "...", "session": 1} | null,
        "withdrawn": {"by": "...", "at": "..."} | null,
        "history": [ {"time": ..., "what": ..., "by": ...}, ... ]
      }
    }

Session statuses: "started" (the first message was sent), "done" (the participant ended it),
"stopped" (a team member or the safety check stopped it).

A hold (decision of the project lead, 28 Nov 2026): after a stop by the safety check, a stop
by a team member, or the persona's own safety flag, the next session does not open until a
team member has talked with the participant and either releases them or withdraws them.
"""

from __future__ import annotations

import json
import threading
from datetime import date, datetime
from pathlib import Path

_lock = threading.Lock()

DONE_STATUSES = ("done", "stopped")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _day_of(stamp: str) -> date | None:
    try:
        return datetime.fromisoformat(stamp).astimezone().date()
    except (TypeError, ValueError):
        return None


class ProgressStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    # --- reading and writing the file -------------------------------------------

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def _person(self, data: dict, code: str) -> dict:
        person = data.setdefault(code, {})
        person.setdefault("sessions", {})
        person.setdefault("consent", "")
        person.setdefault("hold", None)
        person.setdefault("withdrawn", None)
        person.setdefault("history", [])
        return person

    def of(self, code: str) -> dict:
        """What is known about one participant (an empty record if nothing yet)."""
        with _lock:
            return self._person(self._read(), code)

    def all(self) -> dict:
        with _lock:
            return self._read()

    def _change(self, code: str, what: str, by: str = "", **changes) -> dict:
        with _lock:
            data = self._read()
            person = self._person(data, code)
            for key, value in changes.items():
                person[key] = value
            person["history"].append({"time": _now(), "what": what, "by": by})
            self._write(data)
            return person

    # --- sessions -------------------------------------------------------------------

    def session_started(self, code: str, session: int) -> None:
        with _lock:
            data = self._read()
            person = self._person(data, code)
            record = person["sessions"].setdefault(str(session), {})
            record["status"] = "started"
            record["started_at"] = _now()
            record.pop("ended_at", None)
            self._write(data)

    def session_resumed(self, code: str, session: int, by: str) -> None:
        """A safety stop was undone by a team member: the session is running again."""
        with _lock:
            data = self._read()
            person = self._person(data, code)
            record = person["sessions"].setdefault(str(session), {})
            record["status"] = "started"
            record.pop("ended_at", None)
            person["history"].append({"time": _now(), "what": f"session {session} resumed after a safety stop", "by": by})
            self._write(data)

    def session_ended(self, code: str, session: int, status: str) -> None:
        """status: "done" (ended by the participant) or "stopped" (by a team member or the safety check)."""
        with _lock:
            data = self._read()
            person = self._person(data, code)
            record = person["sessions"].setdefault(str(session), {})
            record["status"] = status
            record["ended_at"] = _now()
            self._write(data)

    def is_complete(self, code: str, session: int, today: date) -> bool:
        """Is this session behind the participant?

        Done or stopped: yes. Started but never ended (the page was closed): yes, but only from
        the next day on; on the same day the participant can come back into it.
        """
        record = self.of(code)["sessions"].get(str(session))
        if not record:
            return False
        if record.get("status") in DONE_STATUSES:
            return True
        started = _day_of(record.get("started_at", ""))
        return started is not None and started < today

    def last_end_day(self, code: str, before_session: int) -> date | None:
        """The day the latest earlier session ended (or was started), to keep one session per day."""
        days = []
        for number, record in self.of(code)["sessions"].items():
            if int(number) < before_session:
                day = _day_of(record.get("ended_at") or record.get("started_at", ""))
                if day is not None:
                    days.append(day)
        return max(days) if days else None

    # --- consent ---------------------------------------------------------------------

    def set_consent(self, code: str, agreed: bool) -> None:
        self._change(code, "consent agreed" if agreed else "consent declined",
                     consent="agreed" if agreed else "declined")

    def reset_consent(self, code: str, by: str) -> None:
        """After a talk with a team member: the consent screen comes again at the next login."""
        self._change(code, "consent reset after a talk", by=by, consent="")

    # --- hold, release, withdraw -------------------------------------------------------

    def hold(self, code: str, session: int, reason: str) -> None:
        """The next session does not open until a team member releases the participant."""
        if self.of(code)["hold"] is not None:
            return  # already on hold: the first reason stays
        self._change(code, f"on hold: {reason}",
                     hold={"reason": reason, "since": _now(), "session": session})

    def release(self, code: str, by: str) -> None:
        self._change(code, "released", by=by, hold=None)

    def withdraw(self, code: str, by: str) -> None:
        self._change(code, "withdrawn", by=by, hold=None, withdrawn={"by": by, "at": _now()})

    def forget(self, code: str) -> None:
        """A test participant starts again: everything about them is removed (server/main.py, test-reset)."""
        with _lock:
            data = self._read()
            data.pop(code, None)
            self._write(data)

    def data_deleted(self, code: str, by: str) -> None:
        """An ADMIN deleted the withdrawn participant's data (server/deletion.py): who and when."""
        self._change(code, "data deleted", by=by, deleted={"by": by, "at": _now()})

    def withdrawn(self) -> list[tuple[str, dict]]:
        """Everyone who left the study, newest first."""
        people = [(code, person) for code, person in self.all().items() if person.get("withdrawn")]
        return sorted(people, key=lambda item: item[1]["withdrawn"].get("at", ""), reverse=True)

    def on_hold(self) -> list[tuple[str, dict]]:
        """Everyone who waits for a team member's decision, oldest first."""
        people = [(code, person) for code, person in self.all().items()
                  if person.get("hold") and not person.get("withdrawn")]
        return sorted(people, key=lambda item: item[1]["hold"].get("since", ""))
