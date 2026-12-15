"""«I want to take part»: the application form on the Participate page (decisions of 3 Dec 2026).

The form is OFF until the project lead turns it on (CBT_APPLY_OPEN=1), after the ethics committee
has approved the study and the information text is final. While it is off, nothing is collected.

What is kept, and only that: the answers of the form (the fields of the sign-up form in the proposal,
§5.4, and the ones added on 3 Dec), the time, the version of the information text the person read,
and whether they gave consent (both ticks are required). On our own server only (no outside form
service), in data/applications.csv. Only an ADMIN sees it (the «Applications» page). It is used to
write to people about taking part, and it is deleted at the end of the study.

A first screen asks only what to call the person; that name stays in the browser and is sent only
with the whole form, after the two ticks.

From the command line (repository folder; the data folder as for the server):
    python -m server.applications count
    python -m server.applications delete someone@example.com     a person asks to be removed
"""

from __future__ import annotations

import csv
import os
import re
import secrets
import sys
import threading
from datetime import datetime
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CBT_DATA_DIR", REPO_DIR.parent / "cbt-data"))

# The version of the information text shown with the form; change it whenever the text changes,
# so that each application says which text the person read.
INFORMATION_TEXT_VERSION = "draft-2026-12-03"

STUDIES = ("pilot", "main", "either")
LANGUAGES = ("tr", "en", "ru")
GENDERS = ("woman", "man", "non_binary", "self_describe", "prefer_not")
OCCUPATIONS = ("student", "employed", "self_employed", "not_working", "other")
FIELDS = ("psychology", "medicine_health", "engineering_technology", "other")
AI_USE = ("never", "less_than_monthly", "monthly", "weekly", "daily")
CBT_KNOWLEDGE = ("none", "a_little", "some", "a_lot")
MIN_AGE, MAX_AGE = 18, 120
MAX_TEXT = 60  # the name, the country, the gender in the person's own words

COLUMNS = ["id", "time", "study", "email", "name", "language", "country", "age", "gender", "gender_text",
           "occupation", "field", "ai_use", "cbt_knowledge", "pilot_before", "information_text", "consent",
           "contacted_by", "contacted_at"]

EMAIL_SHAPE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
_lock = threading.Lock()


def is_open() -> bool:
    return os.environ.get("CBT_APPLY_OPEN", "0") == "1"


def clean_email(raw: str) -> str | None:
    email = (raw or "").strip().lower()
    if len(email) > 254 or not EMAIL_SHAPE.match(email):
        return None
    return email


def _short(text: str) -> str:
    return " ".join((text or "").split())[:MAX_TEXT]


def check(answers: dict) -> tuple[dict | None, str]:
    """(the clean row, "") or (None, the reason). The reasons are what the page shows."""
    if not answers.get("read_information") or not answers.get("consent"):
        return None, "need_ticks"
    email = clean_email(answers.get("email", ""))
    if email is None:
        return None, "bad_email"
    try:
        age = int(str(answers.get("age", "")).strip())
    except ValueError:
        return None, "bad_age"
    if age < MIN_AGE:
        return None, "under_18"  # nothing is kept: the study is for adults only
    if age > MAX_AGE:
        return None, "bad_age"
    choices = {
        "study": STUDIES, "language": LANGUAGES, "gender": GENDERS, "occupation": OCCUPATIONS,
        "ai_use": AI_USE, "cbt_knowledge": CBT_KNOWLEDGE, "pilot_before": ("yes", "no"),
    }
    row = {}
    for name, allowed in choices.items():
        value = str(answers.get(name, "")).strip()
        if value not in allowed:
            return None, "missing:" + name
        row[name] = value
    field = str(answers.get("field", "")).strip()
    if row["occupation"] == "student":
        if field not in FIELDS:
            return None, "missing:field"
    else:
        field = ""
    country = _short(answers.get("country", ""))
    if not country:
        return None, "missing:country"
    gender_text = _short(answers.get("gender_text", "")) if row["gender"] == "self_describe" else ""
    row.update({
        "email": email, "name": _short(answers.get("name", "")), "country": country, "age": str(age),
        "gender_text": gender_text, "field": field,
    })
    return row, ""


class Applications:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _rows(self) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def _write(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        with temp.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(self.path)

    def add(self, row: dict) -> None:
        """Keep one application. The same email again replaces the earlier one (the newest answers count)."""
        with _lock:
            rows = [r for r in self._rows() if r["email"] != row["email"]]
            rows.append({
                **{column: "" for column in COLUMNS},
                **row,
                "id": secrets.token_hex(4),
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "information_text": INFORMATION_TEXT_VERSION,
                "consent": "yes",
            })
            self._write(rows)

    def all(self) -> list[dict]:
        with _lock:
            return list(reversed(self._rows()))  # newest first

    def mark_contacted(self, application_id: str, by: str, done: bool) -> bool:
        with _lock:
            rows = self._rows()
            for row in rows:
                if row["id"] == application_id:
                    row["contacted_by"] = by if done else ""
                    row["contacted_at"] = datetime.now().astimezone().isoformat(timespec="seconds") if done else ""
                    self._write(rows)
                    return True
        return False

    def delete(self, application_id: str = "", email: str = "") -> bool:
        with _lock:
            rows = self._rows()
            kept = [row for row in rows
                    if not ((application_id and row["id"] == application_id)
                            or (email and row["email"] == email.strip().lower()))]
            if len(kept) == len(rows):
                return False
            self._write(kept)
            return True

    def count(self) -> int:
        with _lock:
            return len(self._rows())


def main(argv: list[str]) -> int:
    store = Applications(DATA_DIR / "data" / "applications.csv")
    if argv[:1] == ["count"]:
        print(f"{store.count()} applications")
        return 0
    if len(argv) == 2 and argv[0] == "delete":
        print("deleted" if store.delete(email=argv[1]) else "not on the list")
        return 0
    print(__doc__.split("From the command line")[1].strip())
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
