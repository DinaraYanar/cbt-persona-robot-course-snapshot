"""Personal-code authentication, salted password hashing, and admin user management."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import bcrypt  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - fallback to hashlib.scrypt
    bcrypt = None  # type: ignore[assignment]

# EXPERT (4 Dec 2026): the reference rater (Prof. Batmaz): rates like a RATER, his scores are the reference
VALID_ROLES = ("RATER", "TEAM", "ADMIN", "EXPERT")
DEFAULT_USERS_FILE = Path("data/users.json")
_STORE_LOCK = threading.Lock()


class AuthError(ValueError):
    """Base error for authentication and user-management failures."""


class AuthenticationError(AuthError):
    """Raised when login credentials are invalid or missing."""


class PasswordSetupRequiredError(AuthenticationError):
    """Raised when a user must set or reset their password on first login."""


class AuthorizationError(PermissionError):
    """Raised when a user lacks permission for an administrative action."""


def _normalize_code(personal_code: str) -> str:
    code = (personal_code or "").strip().upper()
    if not code:
        raise AuthError("Personal code must not be empty.")
    return code


def _normalize_role(role: str) -> str:
    normalized = (role or "").strip().upper()
    if normalized not in VALID_ROLES:
        raise AuthError(f"Invalid role '{role}'. Expected one of: {', '.join(VALID_ROLES)}.")
    return normalized


def hash_password(password: str) -> str:
    """Hash a password using bcrypt (if available) or hashlib.scrypt with a 16-byte salt."""
    if not password or not password.strip():
        raise AuthError("Password must not be empty.")

    password_bytes = password.encode("utf-8")
    if bcrypt is not None:
        hashed = bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("utf-8")
        return f"bcrypt${hashed}"

    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password_bytes,
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify a plaintext password against a stored bcrypt$ or scrypt$ hash."""
    if not password or not stored_hash:
        return False

    if stored_hash.startswith("bcrypt$"):
        if bcrypt is None:
            return False
        raw_hash = stored_hash[len("bcrypt$") :].encode("utf-8")
        try:
            return bool(bcrypt.checkpw(password.encode("utf-8"), raw_hash))
        except ValueError:
            return False

    if stored_hash.startswith("scrypt$"):
        parts = stored_hash.split("$")
        if len(parts) != 3:
            return False
        _, salt_hex, dk_hex = parts
        try:
            salt = bytes.fromhex(salt_hex)
            expected_dk = bytes.fromhex(dk_hex)
        except ValueError:
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=16384,
            r=8,
            p=1,
            dklen=len(expected_dk),
        )
        return hmac.compare_digest(derived, expected_dk)

    return False


@dataclass
class User:
    """Registered study user with role and salted password hash."""

    personal_code: str
    role: str
    display_name: str = ""
    password_hash: str | None = None
    must_set_password: bool = True

    def __post_init__(self) -> None:
        self.personal_code = _normalize_code(self.personal_code)
        self.role = _normalize_role(self.role)
        self.display_name = (self.display_name or "").strip()
        if self.password_hash is not None:
            cleaned_hash = self.password_hash.strip()
            self.password_hash = cleaned_hash or None
        self.must_set_password = bool(self.must_set_password)

    def needs_password_setup(self) -> bool:
        """Return True if the user has no password yet or must set a new one."""
        return self.must_set_password or not self.password_hash

    def to_dict(self, include_hash: bool = True) -> dict[str, Any]:
        """Serialize user record to JSON-compatible dictionary."""
        data: dict[str, Any] = {
            "personal_code": self.personal_code,
            "role": self.role,
            "display_name": self.display_name,
            "must_set_password": self.must_set_password,
        }
        if include_hash:
            data["password_hash"] = self.password_hash
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "User":
        """Deserialize a user record from JSON dictionary."""
        raw_hash = data.get("password_hash")
        must_set = data.get("must_set_password")
        if must_set is None:
            must_set = not bool(raw_hash)
        return cls(
            personal_code=str(data.get("personal_code", "")),
            role=str(data.get("role", "")),
            display_name=str(data.get("display_name") or ""),
            password_hash=str(raw_hash) if raw_hash else None,
            must_set_password=bool(must_set),
        )


class UserStore:
    """Thread-safe JSON persistence for users and authentication flows."""

    def __init__(self, users_file: Path | str | None = None) -> None:
        self.users_file = Path(users_file) if users_file is not None else DEFAULT_USERS_FILE

    def _read_users_unlocked(self) -> dict[str, User]:
        if not self.users_file.exists():
            return {}
        raw_text = self.users_file.read_text(encoding="utf-8").strip()
        if not raw_text:
            return {}
        payload = json.loads(raw_text)
        records = payload.get("users", []) if isinstance(payload, dict) else payload
        users: dict[str, User] = {}
        for item in records:
            user = User.from_dict(item)
            users[user.personal_code] = user
        return users

    def _write_users_unlocked(self, users: dict[str, User]) -> Path:
        self.users_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "users": [users[code].to_dict(include_hash=True) for code in sorted(users)],
        }
        self.users_file.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return self.users_file

    def load_users(self) -> dict[str, User]:
        """Load all users keyed by uppercase personal_code."""
        with _STORE_LOCK:
            return self._read_users_unlocked()

    def list_users(self) -> list[User]:
        """Return all registered users sorted by personal_code."""
        users = self.load_users()
        return [users[code] for code in sorted(users)]

    def get_user(self, personal_code: str) -> User | None:
        """Fetch a single user by personal_code, or None if not registered."""
        code = _normalize_code(personal_code)
        with _STORE_LOCK:
            users = self._read_users_unlocked()
            return users.get(code)

    def login(self, personal_code: str, password: str) -> User:
        """Authenticate an existing user with their password."""
        code = _normalize_code(personal_code)
        with _STORE_LOCK:
            users = self._read_users_unlocked()
            user = users.get(code)
            if user is None:
                raise AuthenticationError(f"Unknown personal code: {code}")
            if user.needs_password_setup():
                raise PasswordSetupRequiredError(
                    "First-time login or password reset required. Please create a password."
                )
            if not verify_password(password, user.password_hash):
                raise AuthenticationError("Invalid password.")
            return user

    def set_initial_password(
        self,
        personal_code: str,
        password: str,
        confirm_password: str,
    ) -> User:
        """Set and hash a user's password on first login or after admin reset."""
        code = _normalize_code(personal_code)
        if not password or not password.strip():
            raise AuthError("Password must not be empty.")
        if password != confirm_password:
            raise AuthError("Passwords do not match.")

        with _STORE_LOCK:
            users = self._read_users_unlocked()
            user = users.get(code)
            if user is None:
                raise AuthenticationError(f"Unknown personal code: {code}")
            if not user.needs_password_setup():
                raise AuthError("Password is already set. Contact an ADMIN to reset it.")

            user.password_hash = hash_password(password)
            user.must_set_password = False
            users[code] = user
            self._write_users_unlocked(users)
            return user

    def change_password(
        self,
        personal_code: str,
        current_password: str,
        new_password: str,
        confirm_password: str,
    ) -> User:
        """A user changes their own password: the current one must be right (added 27 Nov 2026)."""
        code = _normalize_code(personal_code)
        if not new_password or not new_password.strip():
            raise AuthError("Password must not be empty.")
        if new_password != confirm_password:
            raise AuthError("Passwords do not match.")

        with _STORE_LOCK:
            users = self._read_users_unlocked()
            user = users.get(code)
            if user is None:
                raise AuthenticationError(f"Unknown personal code: {code}")
            if user.needs_password_setup() or not verify_password(current_password, user.password_hash):
                raise AuthenticationError("Invalid password.")
            user.password_hash = hash_password(new_password)
            users[code] = user
            self._write_users_unlocked(users)
            return user

    def reset_password(self, admin_user: User, target_personal_code: str) -> User:
        """Clear a user's password hash and require password setup on next login (ADMIN only)."""
        if admin_user is None or admin_user.role != "ADMIN":
            raise AuthorizationError("Only ADMIN users can reset passwords.")

        target_code = _normalize_code(target_personal_code)
        with _STORE_LOCK:
            users = self._read_users_unlocked()
            target = users.get(target_code)
            if target is None:
                raise AuthError(f"Target user not found: {target_code}")

            target.password_hash = None
            target.must_set_password = True
            users[target_code] = target
            self._write_users_unlocked(users)
            return target

    def upsert_user(
        self,
        admin_user: User,
        personal_code: str,
        role: str,
        display_name: str = "",
        must_set_password: bool | None = None,
    ) -> User:
        """Create or update a user record (ADMIN only). Never accepts plaintext passwords."""
        if admin_user is None or admin_user.role != "ADMIN":
            raise AuthorizationError("Only ADMIN users can add or update users.")

        code = _normalize_code(personal_code)
        normalized_role = _normalize_role(role)
        cleaned_name = (display_name or "").strip()

        with _STORE_LOCK:
            users = self._read_users_unlocked()
            existing = users.get(code)
            if existing is not None:
                existing.role = normalized_role
                if display_name is not None:
                    existing.display_name = cleaned_name
                if must_set_password is not None:
                    existing.must_set_password = bool(must_set_password)
                    if existing.must_set_password:
                        existing.password_hash = None
                user = existing
            else:
                user = User(
                    personal_code=code,
                    role=normalized_role,
                    display_name=cleaned_name,
                    password_hash=None,
                    must_set_password=True if must_set_password is None else bool(must_set_password),
                )
            users[code] = user
            self._write_users_unlocked(users)
            return user


def load_users(users_file: Path | str | None = None) -> dict[str, User]:
    """Load all users from users_file."""
    return UserStore(users_file).load_users()


def get_user(personal_code: str, users_file: Path | str | None = None) -> User | None:
    """Get a user by personal_code from users_file."""
    return UserStore(users_file).get_user(personal_code)


def login(
    personal_code: str,
    password: str,
    users_file: Path | str | None = None,
) -> User:
    """Authenticate a user against users_file."""
    return UserStore(users_file).login(personal_code, password)


def set_initial_password(
    personal_code: str,
    password: str,
    confirm_password: str,
    users_file: Path | str | None = None,
) -> User:
    """Set and hash a user's initial password in users_file."""
    return UserStore(users_file).set_initial_password(
        personal_code,
        password,
        confirm_password,
    )


def reset_password(
    admin_user: User,
    target_personal_code: str,
    users_file: Path | str | None = None,
) -> User:
    """Reset a target user's password so they must set a new one on next login."""
    return UserStore(users_file).reset_password(admin_user, target_personal_code)


def upsert_user(
    admin_user: User,
    personal_code: str,
    role: str,
    display_name: str = "",
    must_set_password: bool | None = None,
    users_file: Path | str | None = None,
) -> User:
    """Add or update a user in users_file (ADMIN only)."""
    return UserStore(users_file).upsert_user(
        admin_user=admin_user,
        personal_code=personal_code,
        role=role,
        display_name=display_name,
        must_set_password=must_set_password,
    )
