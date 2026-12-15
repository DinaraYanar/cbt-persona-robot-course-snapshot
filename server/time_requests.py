"""«None of these times suits me» (Dinara, 11–12 Dec 2026): a participant asks for a time of their own.

A request is not a booking. Everyone in the team who speaks the participant's language gets a letter; the
first one who presses «I can supervise» on My page becomes the supervisor and the session is booked. If
nobody has said yes when the time comes, the request ends and the participant chooses another time.

The participant may leave an e-mail address so that we can tell them the answer. It is kept here, with the
request only, and deleted as soon as the answer is sent (or the request is withdrawn): the addresses of the
study otherwise live only in the coordinator's sheet, never with the conversations.

data/time_requests.json: id -> code, session, start (Turkey time, ISO), language, made_at, email (until the
answer), status (waiting, confirmed, expired, full, withdrawn), supervisor (code) and its name, decided_at.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
OPEN = "waiting"


class TimeRequestStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.path)

    def all(self) -> dict[str, dict]:
        return self._read()

    def get(self, request_id: str) -> dict | None:
        return self._read().get(request_id)

    def waiting(self) -> dict[str, dict]:
        return {key: item for key, item in self._read().items() if item["status"] == OPEN}

    def for_page(self, code: str) -> list[dict]:
        """The participant's latest request for each session (any status), session order (12 Dec 2026:
        one request per session may wait at a time)."""
        latest: dict[int, dict] = {}
        for key, item in self._read().items():
            if item["code"] != code:
                continue
            item = dict(item, id=key)
            known = latest.get(item["session"])
            if known is None or (item["status"] == OPEN, item.get("n", 0)) > (known["status"] == OPEN, known.get("n", 0)):
                latest[item["session"]] = item
        return [latest[n] for n in sorted(latest)]

    def unannounced(self) -> dict[str, dict]:
        """Waiting requests the team has not been told of yet (the letters go out together, a minute later)."""
        return {key: item for key, item in self._read().items() if item["status"] == OPEN and not item.get("announced", True)}

    def mark_announced(self, keys: list[str]) -> None:
        with _lock:
            data = self._read()
            for key in keys:
                if key in data:
                    data[key]["announced"] = True
            self._write(data)

    def latest_of(self, code: str) -> dict | None:
        """The participant's latest request (any status), for their page."""
        mine = [dict(item, id=key) for key, item in self._read().items() if item["code"] == code]
        # a waiting one first, else the last one asked (n: two in the same second are still in order)
        return max(mine, key=lambda item: (item["status"] == OPEN, item.get("n", 0))) if mine else None

    def add(self, code: str, session: int, start: str, language: str, email: str, move: bool = False) -> dict:
        """ValueError("already") if the participant has a request waiting for this session (one per session)."""
        with _lock:
            data = self._read()
            if any(item["code"] == code and item["session"] == session and item["status"] == OPEN for item in data.values()):
                raise ValueError("already")
            key = secrets.token_hex(4)
            data[key] = {"n": max((item.get("n", 0) for item in data.values()), default=0) + 1,  # the order of asking
                         "code": code, "session": session, "start": start, "language": language,
                         "made_at": _now(), "email": email.strip(), "status": OPEN,
                         "move": move,  # the session has a time already: the request is to move it (12 Dec 2026)
                         "announced": False,  # the team's letter goes out a minute later, with the other requests
                         "supervisor": "", "supervisor_name": "", "decided_at": ""}
            self._write(data)
            return dict(data[key], id=key)

    def decide(self, request_id: str, status: str, supervisor: str = "", supervisor_name: str = "") -> dict:
        """Close a waiting request. ValueError with the present status if it is no longer waiting (someone was
        faster); KeyError if there is no such request. Returns the request as it was, e-mail included: the
        caller sends the answer with it. The e-mail is removed from the file here."""
        with _lock:
            data = self._read()
            item = data[request_id]
            if item["status"] != OPEN:
                raise ValueError(item["status"])
            before = dict(item, id=request_id)
            item.update(status=status, supervisor=supervisor, supervisor_name=supervisor_name,
                        decided_at=_now(), email="")
            self._write(data)
            return before


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
