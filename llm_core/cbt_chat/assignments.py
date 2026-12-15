"""Assignment table CSV reader/writer and client card resolver."""

from __future__ import annotations

import csv
import threading
from dataclasses import dataclass
from pathlib import Path

ASSIGNMENT_COLUMNS = [
    "personal_code",
    "task_type",
    "conversation_id",
    "client_card",
    "status",
    # Optional, may be empty (added 27 Nov 2026 for the rater exam):
    # opens_at: the task cannot be opened before this time, e.g. "2026-12-05 14:00" (server's local time)
    # time_limit_minutes: once opened, the task must be finished within this many minutes
    "opens_at",
    "time_limit_minutes",
    # Optional (added 4 Dec 2026 for the prompt calibration): the test lines the team member says once
    # in a «Play the client» task, e.g. "C" or "I+J" (prompts/cards/probes.json)
    "probe",
    # Optional (added 4 Dec 2026): after this time the task cannot be opened; a RATE task that is still
    # open then is submitted with what was scored, like at the end of its time limit
    "closes_at",
    # Optional (added 4 Dec 2026 for the voice check): "V" = a «Play the client» task played by voice
    # (the persona speaks, the team member answers with the microphone); empty = typed
    "mode",
    # Optional (added 5 Dec 2026): a short note for the person, shown on their page, e.g. "Practice set 2"
    # (never anything about the condition: raters are blind)
    "note",
]

DEFAULT_ASSIGNMENTS_FILE = Path("data/assignments.csv")
DEFAULT_CLIENT_CARDS_DIR = Path("data/client_cards")
_CSV_LOCK = threading.Lock()


@dataclass
class AssignmentTask:
    """One row in the rater/team assignment table."""

    personal_code: str
    task_type: str
    conversation_id: str
    client_card: str = ""
    status: str = "pending"
    opens_at: str = ""
    time_limit_minutes: str = ""
    probe: str = ""
    closes_at: str = ""
    mode: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        self.personal_code = (self.personal_code or "").strip().upper()
        self.task_type = (self.task_type or "").strip()
        self.conversation_id = (self.conversation_id or "").strip().upper()
        self.client_card = (self.client_card or "").strip()
        self.status = (self.status or "pending").strip()
        self.opens_at = (self.opens_at or "").strip()
        self.time_limit_minutes = (self.time_limit_minutes or "").strip()
        self.probe = (self.probe or "").strip().upper()
        self.closes_at = (self.closes_at or "").strip()
        self.mode = "V" if (self.mode or "").strip().upper() == "V" else ""
        self.note = " ".join((self.note or "").split())[:200]

    @property
    def is_done(self) -> bool:
        """Return True if this task has been marked done."""
        return self.status.lower() == "done"

    def to_row(self) -> dict[str, str]:
        """Convert to CSV dictionary row."""
        return {
            "personal_code": self.personal_code,
            "task_type": self.task_type,
            "conversation_id": self.conversation_id,
            "client_card": self.client_card,
            "status": self.status,
            "opens_at": self.opens_at,
            "time_limit_minutes": self.time_limit_minutes,
            "probe": self.probe,
            "closes_at": self.closes_at,
            "mode": self.mode,
            "note": self.note,
        }

    @classmethod
    def from_row(cls, row: dict[str, str]) -> "AssignmentTask":
        """Create an AssignmentTask from a CSV DictReader row."""
        return cls(
            personal_code=row.get("personal_code", ""),
            task_type=row.get("task_type", ""),
            conversation_id=row.get("conversation_id", ""),
            client_card=row.get("client_card", ""),
            status=row.get("status", "pending") or "pending",
            # A table without these columns (the old format) still reads: they stay empty.
            opens_at=row.get("opens_at") or "",
            time_limit_minutes=row.get("time_limit_minutes") or "",
            probe=row.get("probe") or "",
            closes_at=row.get("closes_at") or "",
            mode=row.get("mode") or "",
            note=row.get("note") or "",
        )


class AssignmentStore:
    """Thread-safe CSV persistence for assignment tasks."""

    def __init__(self, assignments_file: Path | str | None = None) -> None:
        self.assignments_file = (
            Path(assignments_file)
            if assignments_file is not None
            else DEFAULT_ASSIGNMENTS_FILE
        )

    def _read_unlocked(self) -> list[AssignmentTask]:
        if not self.assignments_file.exists():
            return []
        with self.assignments_file.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            tasks: list[AssignmentTask] = []
            for row in reader:
                if not row:
                    continue
                if not (row.get("personal_code") or "").strip() and not (
                    row.get("conversation_id") or ""
                ).strip():
                    continue
                tasks.append(AssignmentTask.from_row(row))
            return tasks

    def _write_unlocked(self, tasks: list[AssignmentTask]) -> Path:
        self.assignments_file.parent.mkdir(parents=True, exist_ok=True)
        with self.assignments_file.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=ASSIGNMENT_COLUMNS)
            writer.writeheader()
            for task in tasks:
                writer.writerow(task.to_row())
        return self.assignments_file

    def load_assignments(self) -> list[AssignmentTask]:
        """Load all assignment rows from the CSV."""
        with _CSV_LOCK:
            return self._read_unlocked()

    def save_assignments(self, tasks: list[AssignmentTask]) -> Path:
        """Write all assignment rows to the CSV."""
        with _CSV_LOCK:
            return self._write_unlocked(tasks)

    def change(self, change) -> list[AssignmentTask]:
        """Read, change and write the table under one lock (the Tasks tab, 4 Dec 2026):
        change(tasks) gets the current list and returns the new one."""
        with _CSV_LOCK:
            tasks = change(self._read_unlocked())
            self._write_unlocked(tasks)
            return tasks

    def list_tasks_for_user(self, personal_code: str) -> list[AssignmentTask]:
        """Return all assignment rows belonging to personal_code."""
        code = (personal_code or "").strip().upper()
        if not code:
            return []
        return [t for t in self.load_assignments() if t.personal_code == code]

    def get_next_unfinished_task(self, personal_code: str) -> AssignmentTask | None:
        """Return the first row for personal_code where status.lower() != 'done'."""
        for task in self.list_tasks_for_user(personal_code):
            if not task.is_done:
                return task
        return None

    def mark_task_done(self, personal_code: str, conversation_id: str) -> AssignmentTask:
        """Mark the matching task for personal_code and conversation_id as 'done'."""
        code = (personal_code or "").strip().upper()
        conv_id = (conversation_id or "").strip().upper()
        if not code or not conv_id:
            raise ValueError("Both personal_code and conversation_id are required.")

        with _CSV_LOCK:
            tasks = self._read_unlocked()
            updated_task: AssignmentTask | None = None
            for task in tasks:
                if task.personal_code == code and task.conversation_id == conv_id:
                    task.status = "done"
                    updated_task = task
                    break
            if updated_task is None:
                raise ValueError(
                    f"Assignment task not found for user '{code}' and conversation '{conv_id}'."
                )
            self._write_unlocked(tasks)
            return updated_task


def load_assignments(
    assignments_file: Path | str | None = None,
) -> list[AssignmentTask]:
    """Load all assignment tasks from CSV."""
    return AssignmentStore(assignments_file).load_assignments()


def list_tasks_for_user(
    personal_code: str,
    assignments_file: Path | str | None = None,
) -> list[AssignmentTask]:
    """Return all assignment tasks for personal_code."""
    return AssignmentStore(assignments_file).list_tasks_for_user(personal_code)


def get_next_unfinished_task(
    personal_code: str,
    assignments_file: Path | str | None = None,
) -> AssignmentTask | None:
    """Return the first unfinished task for personal_code, or None if all done."""
    return AssignmentStore(assignments_file).get_next_unfinished_task(personal_code)


def mark_task_done(
    personal_code: str,
    conversation_id: str,
    assignments_file: Path | str | None = None,
) -> AssignmentTask:
    """Mark a user's task as 'done' in the assignment CSV."""
    return AssignmentStore(assignments_file).mark_task_done(personal_code, conversation_id)


def resolve_client_card(
    client_card_value: str,
    client_cards_dir: Path | str | None = None,
) -> str:
    """Read client card text from client_cards_dir if it points to an existing file, else return text."""
    raw = (client_card_value or "").strip()
    if not raw:
        return ""

    base_dir = (
        Path(client_cards_dir)
        if client_cards_dir is not None
        else DEFAULT_CLIENT_CARDS_DIR
    )
    if base_dir.exists() and base_dir.is_dir():
        resolved_base = base_dir.resolve()
        candidate = (resolved_base / raw).resolve()
        if resolved_base in candidate.parents and candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()

    return client_card_value
