"""The notification list: people who found the site and want an email when sign-up opens.

It is OFF until the team turns it on (CBT_SIGNUP_OPEN=1), after the ethics committee has said
yes and the information text (aydınlatma metni) is on the page. Decided 27 Nov 2026.

What is kept, and only that: the email, the language of the email, when, and the version of
the information text the person agreed to. Kept on our own server (no outside form service:
KVKK art. 9), in the data folder: data/signup_list.csv. It is used for one thing, the email
"sign-up is open", and the list is deleted after the main study's recruitment.

From the command line (repository folder; the data folder as for the server):
    python -m server.signups count
    python -m server.signups delete someone@example.com     a person asks to be removed
"""

from __future__ import annotations

import csv
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CBT_DATA_DIR", REPO_DIR.parent / "cbt-data"))
COLUMNS = ["time", "email", "language", "information_text"]
LANGUAGES = ("en", "tr", "ru")
# The version of the information text shown next to the form; change it when the text changes.
INFORMATION_TEXT_VERSION = "placeholder"
# A plain shape check: something@something.something, no spaces, at most 254 characters.
EMAIL_SHAPE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")

_lock = threading.Lock()


def is_open() -> bool:
    return os.environ.get("CBT_SIGNUP_OPEN", "0") == "1"


def clean_email(raw: str) -> str | None:
    email = (raw or "").strip().lower()
    if len(email) > 254 or not EMAIL_SHAPE.match(email):
        return None
    return email


class SignupList:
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

    def add(self, email: str, language: str) -> bool:
        """Add one email. False if it is already on the list (the page does not say so)."""
        with _lock:
            rows = self._rows()
            if any(row["email"] == email for row in rows):
                return False
            rows.append({
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "email": email,
                "language": language if language in LANGUAGES else "en",
                "information_text": INFORMATION_TEXT_VERSION,
            })
            self._write(rows)
            return True

    def delete(self, email: str) -> bool:
        with _lock:
            rows = self._rows()
            kept = [row for row in rows if row["email"] != email.strip().lower()]
            if len(kept) == len(rows):
                return False
            self._write(kept)
            return True

    def count(self) -> int:
        with _lock:
            return len(self._rows())


def main(argv: list[str]) -> int:
    store = SignupList(DATA_DIR / "data" / "signup_list.csv")
    if argv[:1] == ["count"]:
        print(f"{store.count()} on the list")
        return 0
    if len(argv) == 2 and argv[0] == "delete":
        print("deleted" if store.delete(argv[1]) else "not on the list")
        return 0
    print(__doc__.split("From the command line")[1].strip())
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
