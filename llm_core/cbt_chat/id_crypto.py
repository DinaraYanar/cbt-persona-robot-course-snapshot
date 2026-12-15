"""HMAC-SHA256 pseudonymization for participant, transcript and login codes, with reverse lookup.

Format (team decision, 27 Nov 2026):
- participant code:          6 characters, no prefix          e.g. R8TZ2P
- external transcript code:  "TS-" + 6 characters             e.g. TS-7KQ4XM
- personal login code:       6 characters, no prefix          e.g. K7M2QP
  (never equal to a participant code or another login code; see make_login_code)

How the 6 characters are made (identical to cbt_codes.py, Sudenaz):
1. key     = the secret string from .env, used as UTF-8 bytes (NOT hex-decoded)
2. message = "<domain>:<value>" in UTF-8; value is stripped and upper-cased
             (login names: lower-cased); domain = participant / transcript / login
3. digest  = HMAC-SHA256(key, message), 32 bytes
4. n       = digest read as one big-endian unsigned integer
5. repeat 6 times: char = ALPHABET[n % 32]; n >>= 5   (first char = lowest 5 bits)
6. ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  (no I, O, 0, 1)

Test vectors (test key only: "TEST-ONLY-KEY-do-not-use-0123456789abcdef"):
  participant P001              -> 37UQU7
  transcript  REF-01-H          -> TS-FNEQVL
  transcript  T001-TR-EXP-F-CL-D -> TS-XEDECL
  transcript  P001-S1-A-TR-SUP-F-CL-T -> TS-GHJW27
  login       sudenaz           -> T4GSVN

The key lives only in the local .env (HMAC_SECRET_KEY=..., also read: CBT_HMAC_KEY=...).
Never in the repository, the shared folder or a chat.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
from pathlib import Path
from typing import Iterable

from dotenv import dotenv_values, load_dotenv

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent
HMAC_PLACEHOLDER_KEY = "your_hmac_secret_key_here"
KEY_ENV_NAMES = ("HMAC_SECRET_KEY", "CBT_HMAC_KEY")   # same key, two accepted names

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6
TRANSCRIPT_PREFIX = "TS-"

# Participant part: stage letter + 3 digits (M main, P pilot, T Stage 1, C calibration),
# or TRAINING / REF (kept so KeybookStore.register works for every ID type).
# Only M/P codes are ever given to people.
PARTICIPANT_PART_PATTERN = re.compile(r"^(?:[TPMC]\d{3}|(?:TRAINING|REF)(?:[-_]?\d+)?)$")

_KEYBOOK_LOCK = threading.Lock()


class MissingHmacSecretError(RuntimeError):
    """Raised when the HMAC key is missing or still set to the placeholder."""


class CodeClashError(ValueError):
    """Raised when two different IDs get the same code.

    A code has 6 characters, so this is rare but possible (about 0.4 % for 3 000 transcripts).
    Without this error the second ID would silently take the place of the first one:
    in the keybook, and in the blind transcript file, which is named by the code.
    """


def load_hmac_secret_key(project_root: Path | None = None) -> str:
    """Load the key strictly on the local host from the environment or .env."""
    root = project_root or DEFAULT_PROJECT_ROOT
    env_path = root / ".env"

    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)

    secret = ""
    for name in KEY_ENV_NAMES:
        secret = os.environ.get(name, "").strip()
        if secret and secret != HMAC_PLACEHOLDER_KEY:
            break
    if (not secret or secret == HMAC_PLACEHOLDER_KEY) and env_path.exists():
        env_values = dotenv_values(env_path)
        for name in KEY_ENV_NAMES:
            file_secret = (env_values.get(name) or "").strip()
            if file_secret and file_secret != HMAC_PLACEHOLDER_KEY:
                secret = file_secret
                break

    if not secret or secret == HMAC_PLACEHOLDER_KEY:
        raise MissingHmacSecretError(
            "HMAC_SECRET_KEY is not configured on the host machine. "
            "Set a strong random secret in the local .env file."
        )
    return secret


def _to_key_bytes(secret_key: str | bytes) -> bytes:
    if isinstance(secret_key, bytes):
        if not secret_key:
            raise ValueError("secret_key must not be empty.")
        return secret_key
    cleaned = (secret_key or "").strip()
    if not cleaned:
        raise ValueError("secret_key must not be empty.")
    return cleaned.encode("utf-8")


def _hmac_code(domain: str, value: str, secret_key: str | bytes, length: int = CODE_LENGTH) -> str:
    """HMAC-SHA256 of "<domain>:<value>", turned into `length` characters of ALPHABET."""
    if length < 1 or length > 51:          # 256 bits / 5 bits per character
        raise ValueError("length must be between 1 and 51 characters.")
    msg = f"{domain}:{value}".encode("utf-8")
    digest = hmac.new(_to_key_bytes(secret_key), msg, hashlib.sha256).digest()
    n = int.from_bytes(digest, "big")
    chars = []
    for _ in range(length):
        chars.append(ALPHABET[n & 31])     # lowest 5 bits -> one character
        n >>= 5
    return "".join(chars)


def make_participant_code(
    participant_part: str,
    secret_key: str | bytes,
    length: int = CODE_LENGTH,
) -> str:
    """Participant part (e.g. P001, M112) -> 6-character participant code, no prefix."""
    normalized = participant_part.strip().upper()
    if not PARTICIPANT_PART_PATTERN.match(normalized):
        raise ValueError(
            f"Invalid participant part '{participant_part}'. "
            "Expected stage + 3 digits (e.g. M112, P001, T023, C003) or TRAINING/REF."
        )
    return _hmac_code("participant", normalized, secret_key, length)


def make_transcript_code(
    internal_id: str,
    secret_key: str | bytes,
    length: int = CODE_LENGTH,
) -> str:
    """Full internal ID -> external transcript code "TS-" + 6 characters."""
    normalized = internal_id.strip().upper()
    if not normalized or "-" not in normalized:
        raise ValueError(f"Invalid internal conversation ID '{internal_id}'.")
    return TRANSCRIPT_PREFIX + _hmac_code("transcript", normalized, secret_key, length)


def all_participant_codes(secret_key: str | bytes) -> set[str]:
    """Every participant code that can ever exist (P001–P999, M001–M999).
    Login codes must never be one of these."""
    return {make_participant_code(f"{s}{n:03d}", secret_key) for s in "PM" for n in range(1, 1000)}


def make_login_code(
    person_id: str,
    secret_key: str | bytes,
    used: set[str] | None = None,
    length: int = CODE_LENGTH,
) -> str:
    """Short person name (e.g. 'sudenaz', 'rater-tr-1') -> personal login code:
    6 characters, no prefix, same format as participant codes (decided 27 Nov).
    `used` = codes already taken (all participant codes + other login codes; default:
    all participant codes). If the first code is taken, "name#1", "name#2", ... are tried,
    so the result stays reproducible from the key."""
    normalized = person_id.strip().lower()
    if not normalized:
        raise ValueError("person_id must not be empty.")
    taken = used if used is not None else all_participant_codes(secret_key)
    for attempt in range(100):
        message = normalized if attempt == 0 else f"{normalized}#{attempt}"
        code = _hmac_code("login", message, secret_key, length)
        if code not in taken:
            return code
    raise ValueError(f"Could not find a free login code for '{person_id}'.")


def make_invitation_code(
    number: int,
    secret_key: str | bytes,
    used: set[str],
    length: int = CODE_LENGTH,
) -> str:
    """The invitation with this running number (1, 2, ...) -> a 6-character code, same format as the others
    (Dinara, 11 Dec 2026: a code first, a row of the study plan at the first booking). Reproducible from the
    key; never one of `used` (participant codes, login codes, earlier invitations): then "n#1", "n#2" ..."""
    for attempt in range(100):
        message = str(number) if attempt == 0 else f"{number}#{attempt}"
        code = _hmac_code("invite", message, secret_key, length)
        if code not in used:
            return code
    raise ValueError(f"Could not find a free invitation code for {number}.")


def _normalize_transcript_code(code: str) -> str:
    target = code.strip().upper()
    return target if target.startswith(TRANSCRIPT_PREFIX) else TRANSCRIPT_PREFIX + target


def reverse_lookup_participant(
    external_code: str,
    candidates: Iterable[str],
    secret_key: str | bytes,
    length: int = CODE_LENGTH,
) -> str | None:
    """Find the participant part (e.g. M112) that matches a participant code."""
    target = external_code.strip().upper()
    for cand in candidates:
        normalized = cand.strip().upper()
        if not PARTICIPANT_PART_PATTERN.match(normalized):
            continue
        computed = make_participant_code(normalized, secret_key, length=length)
        if hmac.compare_digest(computed, target):
            return normalized
    return None


def reverse_lookup_transcript(
    external_code: str,
    candidates: Iterable[str],
    secret_key: str | bytes,
    length: int = CODE_LENGTH,
) -> str | None:
    """Find the full internal ID that matches an external transcript code (with or without TS-)."""
    target = _normalize_transcript_code(external_code)
    for cand in candidates:
        normalized = cand.strip().upper()
        if not normalized or "-" not in normalized:
            continue
        computed = make_transcript_code(normalized, secret_key, length=length)
        if hmac.compare_digest(computed, target):
            return normalized
    return None


class KeybookStore:
    """Local secret-side registry mapping codes back to internal IDs.
    Note: a keybook written with the old format (P-…, EXT-…) is obsolete; delete it and register again."""

    def __init__(self, keybook_path: Path) -> None:
        self.keybook_path = keybook_path

    def _read_unlocked(self) -> dict[str, dict[str, str]]:
        if not self.keybook_path.exists():
            return {"participants": {}, "transcripts": {}}
        data = json.loads(self.keybook_path.read_text(encoding="utf-8"))
        return {
            "participants": dict(data.get("participants", {})),
            "transcripts": dict(data.get("transcripts", {})),
        }

    def register(
        self,
        internal_id: str,
        secret_key: str | bytes,
        participant_code: str | None = None,
    ) -> tuple[str, str]:
        """Compute and persist (participant_code, transcript_code) in the local keybook.

        participant_code: the code this participant already has (the one they log in with).
        When it is given, it is used as it is, so a participant has one code everywhere.
        Without it, a code is computed from the participant part, as before.
        """
        normalized_id = internal_id.strip().upper()
        participant_part = normalized_id.split("-", 1)[0]
        given_code = (participant_code or "").strip().upper()
        p_code = given_code or make_participant_code(participant_part, secret_key)
        t_code = make_transcript_code(normalized_id, secret_key)

        with _KEYBOOK_LOCK:
            data = self._read_unlocked()

            # A code may be registered again for the same ID (every session start does this).
            # The same code for a DIFFERENT ID is a clash: stop, and write nothing.
            transcript_owner = data["transcripts"].get(t_code)
            if transcript_owner is not None and transcript_owner != normalized_id:
                raise CodeClashError(
                    f"Transcript code {t_code} already belongs to {transcript_owner}; "
                    f"{normalized_id} gets the same code. Nothing was written. "
                    "Give one of the two conversations another internal ID."
                )
            participant_owner = data["participants"].get(p_code)
            if participant_owner is not None and participant_owner != participant_part:
                raise CodeClashError(
                    f"Participant code {p_code} already belongs to {participant_owner}; "
                    f"{participant_part} gets the same code. Nothing was written. "
                    "Give one of the two participants another number."
                )

            data["participants"][p_code] = participant_part
            data["transcripts"][t_code] = normalized_id
            self.keybook_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.keybook_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            tmp_path.replace(self.keybook_path)

        return p_code, t_code

    def reverse_lookup(self, external_code: str) -> str | None:
        """Look up an external transcript code (TS-…, prefix optional) or a participant code."""
        target = external_code.strip().upper()
        with _KEYBOOK_LOCK:
            data = self._read_unlocked()
        if target in data["participants"]:
            return data["participants"][target]
        ts = _normalize_transcript_code(target)
        if ts in data["transcripts"]:
            return data["transcripts"][ts]
        return None
