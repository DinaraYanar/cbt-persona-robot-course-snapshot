"""Participants' e-mail addresses, for letters about their sessions only (Dinara, 12 Dec 2026; the consent
says so in EN, TR and RU, and the people registered then were told by letter).

- One file, data/participant_emails.json (participant code -> address and when it was added), readable by
  the server's own user only. Nothing else in the data folder holds these addresses, and no page shows one:
  the team sees only whether an address is on file.
- Used by the server's letters to the participant (reminders come later); never in the data export.
- Deleted: after the participant's last session, when they are withdrawn, and with their data. Each
  removal is written to logs/email_removals.jsonl with the code and the reason, never the address.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
ADDRESS = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def valid(address: str) -> bool:
    return bool(ADDRESS.match(address.strip())) and len(address.strip()) <= 200


class EmailStore:
    def __init__(self, path: Path, removals_log: Path) -> None:
        self.path = path
        self.removals_log = removals_log

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)  # the server's own user only
        except OSError:
            pass
        temporary.replace(self.path)

    def set(self, code: str, address: str, by: str) -> None:
        """ValueError("bad_address") if it does not look like an e-mail address."""
        if not valid(address):
            raise ValueError("bad_address")
        code = code.strip().upper()
        with _lock:
            data = self._read()
            data[code] = {"email": address.strip(), "added_at": _now(), "by": by}
            self._write(data)

    def get(self, code: str) -> str | None:
        """The address, for a letter to the participant. Never for a page."""
        with _lock:
            item = self._read().get(code.strip().upper())
        return item["email"] if item else None

    def on_file(self, code: str) -> dict | None:
        """Whether an address is on file, and since when: what a page may show (never the address)."""
        with _lock:
            item = self._read().get(code.strip().upper())
        return {"added_at": item["added_at"], "by": item.get("by", "")} if item else None

    def codes(self) -> set[str]:
        with _lock:
            return set(self._read())

    def remove(self, code: str, why: str) -> bool:
        """Delete the address; True if there was one. The log keeps the code and the reason only."""
        code = code.strip().upper()
        with _lock:
            data = self._read()
            if code not in data:
                return False
            del data[code]
            self._write(data)
        self.removals_log.parent.mkdir(parents=True, exist_ok=True)
        with self.removals_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": _now(), "participant_code": code, "why": why}) + "\n")
        return True
