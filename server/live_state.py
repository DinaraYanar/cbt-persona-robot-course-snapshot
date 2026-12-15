"""What the server remembers while it runs, kept on disk so that a restart loses nothing.

The server keeps the live visits (who is waiting, who is talking, the conversation so far),
who of the team is logged in, and the GENERATE tasks in progress in memory. Without this
file a restart (an update, a crash, the host restarting the machine) would log everyone
out and cut every live session.

The file is in the data folder (data/live_state.json), next to the other participant data.
It never holds a browser's cookie itself, only its SHA-256: someone who reads the file
cannot log in as anyone with it.

A model call that was running at the moment of the restart is lost: its reply never came.
The participant's page says the message did not go through, and it can be sent again.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import threading
from pathlib import Path

from cbt_chat.protocol import ConversationConfig, ModelSpec
from cbt_chat.service import SessionState

log = logging.getLogger("cbt.server")


def cookie_key(cookie_value: str) -> str:
    """The name a browser's cookie has in memory and on disk: its SHA-256, never the value."""
    return hashlib.sha256(cookie_value.encode("utf-8")).hexdigest() if cookie_value else ""


def chat_to_dict(chat: SessionState | None) -> dict | None:
    if chat is None:
        return None
    data = dataclasses.asdict(chat)
    for name in ("transcript_path", "backup_path"):
        data[name] = str(data[name]) if data[name] is not None else None
    return data


def chat_from_dict(data: dict | None) -> SessionState | None:
    if data is None:
        return None
    data = known_fields(SessionState, data)
    config = data.pop("config", None)
    if config is not None:
        model = ModelSpec(**known_fields(ModelSpec, config["model"]))
        config = ConversationConfig(**{**known_fields(ConversationConfig, config), "model": model})
    for name in ("transcript_path", "backup_path"):
        data[name] = Path(data[name]) if data.get(name) else None
    return SessionState(config=config, **data)


class LiveStateFile:
    """Writes the server's memory to one JSON file when it changes, and reads it back at start."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._last_written = ""

    def read(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as problem:
            # Not deleted: a team member can look at it. The server starts with nothing.
            log.error("live state %s could not be read (%s); starting with no live sessions", self.path, problem)
            return {}
        self._last_written = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return data

    def write(self, data: dict) -> None:
        """Write the file if anything changed since the last time (atomically: never half a file)."""
        text = json.dumps(data, ensure_ascii=False, sort_keys=True)
        with self._lock:
            if text == self._last_written:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".json.tmp")
            temp.write_text(text, encoding="utf-8")
            temp.replace(self.path)
            self._last_written = text


def known_fields(cls: type, data: dict) -> dict:
    """Only the values the class still has: a file from an older server version still loads."""
    names = {f.name for f in dataclasses.fields(cls)}
    return {key: value for key, value in data.items() if key in names}
