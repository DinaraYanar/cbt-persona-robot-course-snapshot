"""Technical help (Dinara, 12 Dec 2026): a small chat about the site, from a floating button on the participant's
pages («Technical help», next to «Report a problem»). Not for moral support: that is «Talk to a human» in a
session. For now only the project lead answers, on the team's «Support» tab.

One conversation per browser (a cookie). If the person is logged in (their own page or a session), the
conversation knows their participant code; if not, it is anonymous. They may leave an e-mail address so that
the answer reaches them; it is kept only until the first answer is sent, then deleted.

data/support.json: id -> key (the browser's cookie, hashed), code ("" if anonymous), language, email (until
the first answer), messages [{who: "person"|"team", text, at, by}], status ("open": waiting for the team,
"answered", "closed"), started_at, last_at.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
MAX_TEXT = 1000
MAX_MESSAGES = 60  # one conversation; more than this is not a help chat any more


class SupportStore:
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

    def of_key(self, key: str) -> tuple[str, dict] | None:
        """The browser's conversation (the latest that is not closed)."""
        found = [(thread_id, item) for thread_id, item in self._read().items()
                 if item["key"] == key and item["status"] != "closed"]
        return max(found, key=lambda pair: pair[1]["started_at"]) if found else None

    def write(self, key: str, text: str, code: str, language: str, email: str) -> tuple[str, dict]:
        """The person's message: a new conversation or the next message of theirs. ValueError("too_long")."""
        with _lock:
            data = self._read()
            found = [(thread_id, item) for thread_id, item in data.items()
                     if item["key"] == key and item["status"] != "closed"]
            if found:
                thread_id, item = max(found, key=lambda pair: pair[1]["started_at"])
            else:
                thread_id = secrets.token_hex(4)
                item = data[thread_id] = {"key": key, "code": code, "language": language, "email": "",
                                          "messages": [], "status": "open", "started_at": _now(), "last_at": ""}
            if len(item["messages"]) >= MAX_MESSAGES:
                raise ValueError("too_long")
            if code and not item["code"]:
                item["code"] = code  # they logged in meanwhile
            if email:
                item["email"] = email
            item["language"] = language or item["language"]
            item["messages"].append({"who": "person", "text": text, "at": _now()})
            item["status"] = "open"
            item["last_at"] = _now()
            self._write(data)
            return thread_id, dict(item)

    def answer(self, thread_id: str, text: str, by: str) -> dict:
        """The team's answer. Returns the conversation as it was before the answer (with the e-mail, if any:
        the caller sends it once; the address is deleted here). KeyError if there is none."""
        with _lock:
            data = self._read()
            item = data[thread_id]
            before = dict(item)
            item["messages"].append({"who": "team", "text": text, "at": _now(), "by": by})
            item["status"] = "answered"
            item["last_at"] = _now()
            item["email"] = ""
            self._write(data)
            return before

    def close(self, thread_id: str) -> None:
        with _lock:
            data = self._read()
            data[thread_id]["status"] = "closed"
            data[thread_id]["email"] = ""
            self._write(data)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
