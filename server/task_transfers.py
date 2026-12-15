"""«Give it up» for a task (Dinara, 13 Dec 2026): a team member or a rater asks someone else to take one of their
tasks, to anyone who may do it or to one person, always with a reason.

- Who may take a task: «Rate a transcript» only the raters (RATER, EXPERT), except the practice transcripts
  (TRAINING-…), which the core team may rate too; «Play the client» only the core team (TEAM, ADMIN). Never someone
  who has that conversation already (server/main.py checks, as when a task is added).
- One open request per task. The one asked accepts (the task becomes theirs, in their list) or declines (with a
  reason): then the task stays with the one who asked, who may ask again, as often as they like. A request to
  anyone stays open until someone accepts it or the asker withdraws it.
- Every request has an expiry (Dinara, 13 Dec 2026: «У реквестов должен быть expiration date»): chosen by the asker,
  two days if not, at most three; never after the task closes. Until someone accepts it, the task stays with the asker; at the
  expiry an open request ends as «expired».
- The project lead sees every request with its reasons (Tasks page). The file: data/task_transfers.json.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
MAX_REASON = 300
STATUSES = ("open", "accepted", "declined", "withdrawn", "gone", "expired")  # gone: the task was done, removed or changed hands


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clean(text: str) -> str:
    return " ".join((text or "").split())[:MAX_REASON]


class TransferStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        """The requests; an open one past its expiry is «expired» from now on (written at once)."""
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        now = datetime.now().astimezone()
        changed = False
        for item in data.values():
            if item["status"] == "open" and item.get("expires_at") and datetime.fromisoformat(item["expires_at"]) <= now:
                item.update({"status": "expired", "answered_at": item["expires_at"]})
                changed = True
        if changed:
            self._write(data)
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.path)

    def all(self) -> list[dict]:
        with _lock:
            return sorted(self._read().values(), key=lambda item: item["asked_at"], reverse=True)

    def open_for_task(self, owner: str, conversation_id: str) -> dict | None:
        return next((item for item in self.all() if item["status"] == "open" and item["from"] == owner
                     and item["conversation_id"] == conversation_id), None)

    def ask(self, owner: str, owner_name: str, task_type: str, conversation_id: str, to: str, to_name: str,
            reason: str, expires_at: str = "") -> dict:
        """ValueError: «no_reason» or «already_asked»."""
        reason = clean(reason)
        if not reason:
            raise ValueError("no_reason")
        with _lock:
            data = self._read()
            if any(item["status"] == "open" and item["from"] == owner and item["conversation_id"] == conversation_id
                   for item in data.values()):
                raise ValueError("already_asked")
            item = {"id": secrets.token_hex(4), "from": owner, "from_name": owner_name, "task_type": task_type,
                    "conversation_id": conversation_id, "to": to, "to_name": to_name, "reason": reason,
                    "asked_at": _now(), "expires_at": expires_at, "status": "open", "answered_by": "", "answered_by_name": "",
                    "answered_at": "", "answer_reason": ""}
            data[item["id"]] = item
            self._write(data)
            return dict(item)

    def get(self, request_id: str) -> dict | None:
        with _lock:
            item = self._read().get(request_id)
            return dict(item) if item else None

    def close(self, request_id: str, status: str, by: str = "", by_name: str = "", reason: str = "") -> dict | None:
        """Close an open request (accepted, declined, withdrawn, gone). None if it is not open any more."""
        if status not in STATUSES[1:]:
            raise ValueError("bad_status")
        with _lock:
            data = self._read()
            item = data.get(request_id)
            if item is None or item["status"] != "open":
                return None
            item.update({"status": status, "answered_by": by, "answered_by_name": by_name, "answered_at": _now(),
                         "answer_reason": clean(reason)})
            self._write(data)
            return dict(item)
