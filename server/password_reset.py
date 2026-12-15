"""«Forgot your password?» for the team and the raters (Dinara, 13 Dec 2026: «может привязать их учетные записи к
почте? Будут сбрасывать без меня»).

- Each team member or rater writes their own address on My page → Settings (the lead may write it for anyone). The
  addresses: data/team_emails.json, readable by the server only (server/emails.py, the same store as the
  participants' one, another file); only the lead and the person see an address.
- On the login page, «Forgot your password?»: the person types their address. If it belongs to an account, a letter
  from contact@ brings a link that works once and for 30 minutes; it lets them choose a new password. The page says
  the same thing whatever the address («if this address belongs to an account, a letter is on its way»), so nobody can
  find out whose addresses are on file. At most three letters an hour to one address.
- On the server only a SHA-256 of each link's token is kept (data/password_resets.json). Every reset is written to
  logs/password_resets.jsonl: who and when, never the address or the token.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

LINK_MINUTES = 30
MAX_PER_HOUR = 3
_lock = threading.Lock()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ResetStore:
    def __init__(self, path: Path, log_path: Path) -> None:
        self.path = path
        self.log_path = log_path
        self._asked: dict[str, list[float]] = {}  # address -> times of the letters (this run of the server)

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        now = time.time()
        return {key: item for key, item in data.items() if item["expires"] > now and not item.get("used")}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        try:
            import os
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        temporary.replace(self.path)

    def may_send(self, address: str) -> bool:
        """At most MAX_PER_HOUR letters an hour to one address (counted here, also when nothing is sent)."""
        now = time.time()
        with _lock:
            times = [t for t in self._asked.get(address.lower(), []) if now - t < 3600]
            if len(times) >= MAX_PER_HOUR:
                self._asked[address.lower()] = times
                return False
            times.append(now)
            self._asked[address.lower()] = times
            return True

    def make(self, code: str) -> str:
        """A new link's token for this account; the account's earlier links stop working."""
        token = secrets.token_urlsafe(32)
        with _lock:
            data = {key: item for key, item in self._read().items() if item["code"] != code}
            data[_digest(token)] = {"code": code, "expires": time.time() + LINK_MINUTES * 60}
            self._write(data)
        return token

    def code_of(self, token: str) -> str | None:
        with _lock:
            item = self._read().get(_digest(token))
            return item["code"] if item else None

    def use(self, token: str, who: str) -> str | None:
        """The account of a valid token, which is used up now; None if the link is wrong, used or too old."""
        with _lock:
            data = self._read()
            item = data.pop(_digest(token), None)
            self._write(data)
        if item is None:
            return None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": datetime.now().astimezone().isoformat(timespec="seconds"),
                                     "who": who}) + "\n")
        return item["code"]
