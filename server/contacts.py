"""Participants' names, for the project lead only (Dinara, 13 Dec 2026: «Имена и имейлы будут только у меня,
остальным только будет виден код участника»).

- One file, data/participant_names.json (participant code -> name, when and by whom), readable by the server's
  own user only. The lead types the name on the Participants page; no page but hers shows it (role ADMIN), and it
  is never in the export, a log or a letter.
- Deleted after the participant's last session, with their e-mail address (14 Dec 2026: from then on only the
  participant's own code links them to their data), when they withdraw, and with the participant's data.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
MAX_NAME = 120


class NameStore:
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
        try:
            os.chmod(temporary, 0o600)  # the server's own user only
        except OSError:
            pass
        temporary.replace(self.path)

    def set(self, code: str, name: str, by: str) -> None:
        name = " ".join(name.split())[:MAX_NAME]
        code = code.strip().upper()
        with _lock:
            data = self._read()
            if name:
                data[code] = {"name": name, "added_at": datetime.now().astimezone().isoformat(timespec="seconds"), "by": by}
            else:
                data.pop(code, None)
            self._write(data)

    def get(self, code: str) -> str:
        with _lock:
            return (self._read().get(code.strip().upper()) or {}).get("name", "")

    def all(self) -> dict[str, str]:
        with _lock:
            return {code: item.get("name", "") for code, item in self._read().items()}

    def remove(self, code: str) -> None:
        self.set(code, "", "")
