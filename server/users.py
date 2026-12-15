"""Team accounts from the command line, until the site has an admin page.

    python -m server.users list
    python -m server.users add sudenaz "Sudenaz Sahan" TEAM
    python -m server.users add rater-tr-1 "Rater TR 1" RATER
    python -m server.users reset K4MN7Q          (the person chooses a new password at the next login)

"add" takes a short name, the name that is shown, and the role.
The personal code is made from the short name and the secret key, with make_login_code
in cbt_chat/id_crypto.py (Sudenaz's function): the same short name and the same key always
give the same code, so the code on the server is the code in Sudenaz's list.
A personal code is never equal to a code a participant can have.
No password is set here: each person chooses their own at the first login.
"""

from __future__ import annotations

import re
import sys

from server.main import ASSIGNMENTS_FILE, user_store  # also makes the engine importable
from server.participants import load_assignments

from cbt_chat.auth import VALID_ROLES, User  # noqa: E402
from cbt_chat.id_crypto import load_hmac_secret_key, make_login_code  # noqa: E402

# A short name: small Latin letters, digits and "-" (sudenaz, rater-tr-1).
# Nothing else, so that it is typed the same way everywhere and gives the same code.
SHORT_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# upsert_user and reset_password ask for an ADMIN who is doing the change.
# From the command line that is the person at this computer.
_OPERATOR = User(personal_code="OPERATOR", role="ADMIN", display_name="command line")


def login_code_for(short_name: str) -> str:
    """The personal code of a short name: made with the secret key, as in Sudenaz's list."""
    return make_login_code(short_name, load_hmac_secret_key())


def add(short_name: str, display_name: str, role: str) -> int:
    short_name = short_name.strip().lower()
    role = role.upper()
    if not SHORT_NAME_PATTERN.match(short_name):
        print('The short name may have only small Latin letters, digits and "-", for example: sudenaz, rater-tr-1')
        return 1
    if role not in VALID_ROLES:
        print(f"Role must be one of: {', '.join(VALID_ROLES)}")
        return 1

    code = login_code_for(short_name)

    # The same short name always gives the same code. If an account has this code already,
    # it is this person (added before), or, very rarely, another short name with the same code.
    # Either way nothing is changed here: a person decides.
    owner = user_store.get_user(code)
    if owner is not None:
        print(f'An account with the code of "{short_name}" exists already: {owner.display_name}, role {owner.role}.')
        print("If this is the same person, there is nothing to do. If it is another person, choose another short name.")
        return 1
    if code in {row.participant_code for row in load_assignments(ASSIGNMENTS_FILE)}:
        print(f'The code of "{short_name}" is already a participant code in the participants file. Choose another short name.')
        return 1

    user = user_store.upsert_user(_OPERATOR, code, role, display_name=display_name)
    print(f"Added: {user.display_name}, role {user.role}")
    print(f"Personal code: {user.personal_code}")
    print("Give this code to the person in a private message. They choose a password at the first login.")
    return 0


def main(arguments: list[str]) -> int:
    if arguments[:1] == ["list"]:
        users = user_store.list_users()
        if not users:
            print("No team accounts yet.")
        for user in users:
            state = "must choose a password" if user.needs_password_setup() else "password set"
            print(f"{user.personal_code}  {user.role:6}  {user.display_name}  ({state})")
        return 0

    if arguments[:1] == ["add"] and len(arguments) == 4:
        return add(arguments[1], arguments[2], arguments[3])

    if arguments[:1] == ["reset"] and len(arguments) == 2:
        user = user_store.reset_password(_OPERATOR, arguments[1])
        print(f"{user.personal_code} ({user.display_name}) must choose a new password at the next login.")
        return 0

    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
