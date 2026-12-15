"""Mail from the project's own mailbox, contact@cbtpersonarobot.com (decision of 4 Dec 2026).

The mailbox is at Natro (XMail), so the mail stays in Türkiye: nothing goes through Gmail or any
other outside service. The password is typed into llm_core/.env by the project lead:

    CBT_SMTP_PASSWORD=...                       (never printed, never logged)
    CBT_SMTP_USER=contact@cbtpersonarobot.com   (default)
    CBT_SMTP_HOST=mail.kurumsaleposta.com       (default)
    CBT_SMTP_PORT=465                           (default; TLS from the start. Port 587 shows an
                                                expired *.natrohost.com certificate: checked 4 Dec 2026)

The login codes of the Testing Team:

    python -m server.mailer logins <people.csv>          shows who would get what (codes hidden)
    python -m server.mailer logins <people.csv> --send   sends, one letter per person

people.csv: short_name,display_name,email (the short name the account was made with: its code is
made from it with the secret key, as in server/users.py). Only people whose account exists get a letter.
"""

from __future__ import annotations

import csv
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
FROM_NAME = "CBT Persona Robot"
SITE = "https://cbtpersonarobot.com"


def _load_env() -> None:
    from dotenv import load_dotenv

    for env_path in (REPO_DIR / "llm_core" / ".env", REPO_DIR / ".env"):
        if env_path.exists():
            load_dotenv(dotenv_path=env_path, override=False)


def settings() -> dict:
    _load_env()
    return {"host": os.environ.get("CBT_SMTP_HOST", "mail.kurumsaleposta.com"),
            "port": int(os.environ.get("CBT_SMTP_PORT", "465")),
            "user": os.environ.get("CBT_SMTP_USER", "contact@cbtpersonarobot.com"),
            "password": os.environ.get("CBT_SMTP_PASSWORD", "")}


def is_configured() -> bool:
    return bool(settings()["password"])


def send(to: str, subject: str, body: str) -> None:
    """Send one plain-text letter from the project's mailbox. Raises on any failure."""
    conf = settings()
    if not conf["password"]:
        raise RuntimeError("no mailbox password (CBT_SMTP_PASSWORD in llm_core/.env)")
    message = EmailMessage()
    message["From"] = formataddr((FROM_NAME, conf["user"]))
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=conf["user"].split("@")[-1])
    message.set_content(body)
    with _connected(conf) as server:
        server.send_message(message)


def _connected(conf: dict) -> smtplib.SMTP:
    """A logged-in connection to the mailbox; the server's certificate is always checked."""
    context = ssl.create_default_context()
    if conf["port"] == 465:
        server = smtplib.SMTP_SSL(conf["host"], conf["port"], context=context, timeout=30)
    else:
        server = smtplib.SMTP(conf["host"], conf["port"], timeout=30)
        server.starttls(context=context)
    try:
        server.login(conf["user"], conf["password"])
    except Exception:
        server.close()
        raise
    return server


def check() -> str:
    """Log in to the mailbox and out again, sending nothing."""
    with _connected(settings()):
        pass
    return "the mailbox answers and the login works"


# --- The login codes of the Testing Team ------------------------------------------------------

LOGIN_SUBJECT = "Your login for CBT Persona Robot"
LOGIN_BODY = """Dear {first_name},

Your login for the CBT Persona Robot website:

    Website:            {site}/login.html
    Your personal code: {code}

If you log in for the first time, you will choose your own password. Please keep your code and
your password to yourself.

If something does not work, please use «Report a problem» at the bottom of any page of the site.

CBT Persona Robot team
"""


def login_letter(display_name: str, code: str) -> str:
    first_name = display_name.strip().split()[0] if display_name.strip() else "there"
    return LOGIN_BODY.format(first_name=first_name, site=SITE, code=code)


def _logins(people_file: Path, really: bool) -> int:
    from server.users import login_code_for
    from server.main import user_store

    with people_file.open(encoding="utf-8", newline="") as handle:
        people = list(csv.DictReader(handle))
    problems = 0
    for person in people:
        short, name, email = (person.get(k, "").strip() for k in ("short_name", "display_name", "email"))
        code = login_code_for(short.lower())
        account = user_store.get_user(code)
        if account is None or "@" not in email:
            print(f"SKIPPED {name}: " + ("no account for this short name" if account is None else "no email"))
            problems += 1
            continue
        if not really:
            print(f"would send to {name} <{email}> ({account.role}): code ******")
            continue
        try:
            send(email, LOGIN_SUBJECT, login_letter(name, code))
            print(f"sent to {name} <{email}>")
        except Exception as trouble:  # noqa: BLE001 - one failure must not stop the others
            print(f"FAILED {name} <{email}>: {type(trouble).__name__}: {trouble}")
            problems += 1
    if not really:
        print("\n--- the letter (code hidden) ---\nSubject: " + LOGIN_SUBJECT + "\n\n" + login_letter("Name Surname", "******"))
    return 1 if problems else 0


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if arguments[:1] == ["check"]:
        print(check())
        raise SystemExit(0)
    if len(arguments) >= 2 and arguments[0] == "logins":
        raise SystemExit(_logins(Path(arguments[1]), "--send" in arguments))
    print(__doc__)
    raise SystemExit(2)
