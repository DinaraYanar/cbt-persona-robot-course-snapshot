"""The team's sandbox (decisions of 3 Dec 2026): a team member talks with any persona on the real
session page (face, voice, microphone, tracker, safety check, Debug), without a code, without being let
in, without the consent screen and the questionnaire.

A sandbox conversation is a test participant: numbers P950-P999 (P9xx is left out of the analysis),
three sessions with the persona, language, input mode and model the team member chose, and its own
prompt set (v1 or v2). Session 2 and 3 get the real summary of the sandbox's own earlier sessions.
Transcripts and the engine's own logs go to <data>/sandbox/; "Delete" removes all of it.

The list of sandbox conversations is kept in <data>/data/sandbox.json.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

from server.participants import Assignment

FIRST, LAST = 950, 999
CHARACTERS = ("EXP", "SUP", "GUI")
GENDERS = ("F", "M", "X")
LANGUAGES = ("TR", "EN", "RU")
MODES = ("T", "V")
MODELS = ("CL", "GP")
PROMPT_SETS = ("v1", "v2")

_lock = threading.Lock()


class SandboxFull(Exception):
    """All sandbox numbers are in use: delete old sandbox conversations first."""


class SandboxStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        if not self.path.is_file():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def runs(self) -> dict:
        with _lock:
            return self._read()

    def get(self, code: str) -> dict | None:
        return self.runs().get(code)

    def create(self, code_for, *, character: str, gender: str, language: str, mode: str, model: str,
               prompt_set: str, owner_code: str, owner_name: str, card: str = "6") -> tuple[str, dict]:
        """A new sandbox conversation. code_for(number) gives the participant code of "P9xx"."""
        with _lock:
            data = self._read()
            used = {run["number"] for run in data.values() if not run.get("task")}
            number = next((f"P{n}" for n in range(FIRST, LAST + 1) if f"P{n}" not in used), None)
            if number is None:
                raise SandboxFull()
            code = code_for(number)
            rows = [f"{number}-S{session}-B-{language}-{character}-{gender}-{model}-{mode}" for session in (1, 2, 3)]
            run = {"number": number, "rows": rows, "prompt_set": prompt_set, "card": card,
                   "owner_code": owner_code, "owner_name": owner_name,
                   "created": datetime.now().astimezone().isoformat(timespec="seconds")}
            data[code] = run
            self._write(data)
            return code, run

    def task_run(self, owner_code: str, conversation_id: str) -> tuple[str, dict] | None:
        """The conversation of a «Play the client» task, if it was started already."""
        for code, run in self.runs().items():
            if run.get("task") and run["owner_code"] == owner_code and run["rows"] == [conversation_id]:
                return code, run
        return None

    def create_task(self, *, conversation_id: str, card: str, prompt_set: str, owner_code: str,
                    owner_name: str, probe: str = "", mode: str = "") -> tuple[str, dict]:
        """A «Play the client» task (prompt calibration, C001...; decision of 3 Dec 2026) as a sandbox
        conversation of one session with the task's own ID: the session page, the card of the task,
        the safety check and the tracker; no number of P950-P999 is used."""
        with _lock:
            data = self._read()
            code = secrets.token_hex(4).upper()
            while code in data:
                code = secrets.token_hex(4).upper()
            run = {"number": conversation_id.split("-")[0], "rows": [conversation_id], "prompt_set": prompt_set,
                   "card": card, "task": True, "probe": probe, "mode": "V" if mode == "V" else "T",
                   "owner_code": owner_code, "owner_name": owner_name,
                   "created": datetime.now().astimezone().isoformat(timespec="seconds")}
            data[code] = run
            self._write(data)
            return code, run

    def forget(self, code: str) -> None:
        with _lock:
            data = self._read()
            data.pop(code, None)
            self._write(data)

    def assignments(self) -> list[Assignment]:
        """The sandbox sessions as rows of the participants file (the rest of the server treats them alike)."""
        rows = []
        for code, run in self.runs().items():
            for session, internal_id in enumerate(run["rows"], start=1):
                rows.append(Assignment(participant_code=code, session=session, internal_id=internal_id))
        return rows
