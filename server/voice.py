"""The persona's voice: ElevenLabs text-to-speech for the persona's replies and the welcome.

Decisions of the project lead (2 Dec 2026):
- the persona's reply sounds by itself, and its text appears at the same moment; a "sound off" button;
- a ▶ on every reply of the persona (and on the welcome) plays it again; replays are not logged;
- only the persona's words have a voice: never the team's messages, the stop message, the page's
  own lines, the consent screen or the questionnaire;
- the welcome is voiced in advance (one file per message, per language and voice), not during a session;
- if the voice fails, the page shows the text only, the sound button hides, the team sees a problem line.
Decision of 2 Dec: ElevenLabs is called only after the reply has
passed the safety check, and the participant's messages are never sent to it.

The audio of a reply is kept in memory for the visit (for ▶), never written to disk.
Since 10 Dec 2026 the call is ElevenLabs' «with timestamps» endpoint (same price, same voice): it also
gives the time of every character, and the page shows the reply word by word as it is spoken.

Settings (environment, or llm_core/.env; none of them is a secret except the key):
    ELEVENLABS_API_KEY                the key (typed into .env by Dinara)
    CBT_VOICE_F, CBT_VOICE_M, CBT_VOICE_X    the voice ID for each persona gender (F, M, X = androgynous);
                                      without them, the voices chosen on 3 Dec (DEFAULT_VOICES)
    CBT_VOICE_F_TR, ...               a different voice for one language, if needed
    CBT_VOICE_MODEL                   default eleven_flash_v2_5 (about 100 ms, Turkish and Russian)
    CBT_VOICE                         "on" (default) or "off": off = the site has no sound at all
    CBT_VOICE_LEVEL, CBT_VOICE_PITCH_*, CBT_VOICE_FORMANT_*   pitch levelling (server/voice_level.py)
Without a key or without a voice ID for the persona, the session simply has no sound.
"""

from __future__ import annotations

import base64
import os
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import requests

from server import voice_level

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "llm_core"))
from cbt_chat.llm_client import sanitize_error_message  # noqa: E402

# CBT_VOICE_URL: only for tests (a stand-in on this machine instead of ElevenLabs)
API_URL = os.environ.get("CBT_VOICE_URL", "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps")
MODEL = os.environ.get("CBT_VOICE_MODEL", "eleven_flash_v2_5")
OUTPUT_FORMAT = "mp3_44100_128"  # ElevenLabs' default; every browser plays it
TIMEOUT = 20.0                   # seconds for one reply
GENDERS = ("F", "M", "X")
LANGUAGES = ("TR", "EN", "RU")
# Models that take language_code (it is "not supported for multilingual_v2 models")
_TAKES_LANGUAGE = ("eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_v3", "eleven_v4", "eleven_v4_turbo")

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="voice")
_env_loaded = False


def _load_env() -> None:
    """Read .env once (as the model client does); the key is never printed or logged."""
    global _env_loaded
    if not _env_loaded:
        from dotenv import load_dotenv

        # The keys live in llm_core/.env (where the model client reads them); a .env in the
        # repository folder is read too, if there is one. Values already set are never replaced.
        for env_path in (REPO_DIR / "llm_core" / ".env", REPO_DIR / ".env"):
            if env_path.exists():
                load_dotenv(dotenv_path=env_path, override=False)
        _env_loaded = True


def api_key() -> str:
    _load_env()
    return os.environ.get("ELEVENLABS_API_KEY", "").strip()


# The voices chosen by the project lead (3 Dec 2026, 12:45): voice IDs in the
# ElevenLabs workspace, not secrets. CBT_VOICE_F / _M / _X (or per language) replace them.
DEFAULT_VOICES = {
    "F": "bhmtoa0jSrf0uMdJ5RwC",  # CBT persona - F
    "M": "O3wl1iyvT69jfdgzKoEl",  # CBT persona - M (M1)
    "X": "se4uMw2VnBixUvPOYnT1",  # CBT persona - A2 (clone, 125 Hz)
}


def voice_id_for(gender_code: str, language_code: str) -> str:
    """The voice of a persona: one per gender, or one per gender and language if it is set."""
    _load_env()
    gender, language = gender_code.strip().upper(), language_code.strip().upper()
    return (os.environ.get(f"CBT_VOICE_{gender}_{language}") or os.environ.get(f"CBT_VOICE_{gender}")
            or DEFAULT_VOICES.get(gender, "")).strip()


def is_on() -> bool:
    _load_env()
    return os.environ.get("CBT_VOICE", "on").strip().lower() != "off"


def available(gender_code: str, language_code: str) -> bool:
    """Can this persona speak? (switched on, a key, a voice ID). Says nothing about whether a call works."""
    return is_on() and bool(api_key()) and bool(voice_id_for(gender_code, language_code))


@dataclass
class Speech:
    audio: bytes | None   # MP3; None after a failure
    error: str = ""       # empty when the voice came
    seconds: float = 0.0
    characters: int = 0   # what ElevenLabs charges by
    # When each word of the text begins in the audio, in seconds (words = runs of non-space characters,
    # as the page splits them). None: no timing came; the page then shows the words at its own pace.
    word_starts: list[float] | None = None


def word_starts(alignment: dict | None, text: str) -> list[float] | None:
    """The start of every word of `text` from ElevenLabs' character alignment, or None if they differ.

    The pitch levelling keeps the duration (Praat «Change gender» with duration factor 1.0), so the
    times hold for the levelled audio too."""
    try:
        characters = alignment["characters"]
        starts = alignment["character_start_times_seconds"]
        if "".join(characters) != text or len(characters) != len(starts):
            return None
        found, in_word = [], False
        for character, start in zip(characters, starts):
            if character.isspace():
                in_word = False
            elif not in_word:
                found.append(round(float(start), 3))
                in_word = True
        return found if len(found) == len(text.split()) else None
    except (KeyError, TypeError, ValueError):
        return None


def speak(text: str, voice_id: str, language_code: str, gender_code: str = "") -> Speech:
    """The voice of one text. Never raises: a failure gives Speech(audio=None, error=...).

    gender_code (F, M, X): the persona's voice is levelled to its target pitch (server/voice_level.py).
    Without it (tests, tools), the audio comes as ElevenLabs sent it.
    """
    started = time.monotonic()
    key = ""
    try:
        key = api_key()
        if not key or not voice_id:
            raise RuntimeError("no ElevenLabs key or no voice ID")
        body: dict = {"text": text, "model_id": MODEL}
        if MODEL in _TAKES_LANGUAGE:
            body["language_code"] = language_code.strip().lower()
        response = requests.post(
            API_URL.format(voice_id=voice_id),
            params={"output_format": OUTPUT_FORMAT},
            headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "application/json"},
            json=body,
            timeout=TIMEOUT,
        )
        if response.status_code != 200:
            raise RuntimeError(f"ElevenLabs answered {response.status_code}: {response.text[:200]}")
        answer = response.json()
        audio = base64.b64decode(answer.get("audio_base64") or "")
        if not audio:
            raise RuntimeError("ElevenLabs sent no audio")
        timing = word_starts(answer.get("alignment"), text)
        if gender_code and voice_level.is_on():
            try:
                audio = voice_level.level(audio, gender_code)
            except Exception as problem:  # noqa: BLE001 - an unlevelled voice is not played
                raise RuntimeError(f"pitch levelling failed: {problem}") from problem
        return Speech(audio=audio, seconds=time.monotonic() - started, characters=len(text), word_starts=timing)
    except Exception as problem:  # noqa: BLE001 - any failure means «text only»
        message = sanitize_error_message(str(problem), key) if key else str(problem)
        return Speech(audio=None, error=message[:300], seconds=time.monotonic() - started, characters=len(text))


def speak_later(text: str, voice_id: str, language_code: str, gender_code: str = "") -> Future:
    """Start the voice and return at once; .result() gives the Speech."""
    return _pool.submit(speak, text, voice_id, language_code, gender_code)


# --- The welcome, voiced in advance -------------------------------------------------------------
# One file per welcome message: <data>/voice/welcome/<LANG>-<GENDER>/<text key>.mp3, for example
# TR-F/welcome.2.mp3. The names of the personas are in the texts, so each language and gender has
# its own set. Made once by: python -m server.voice welcome (see the end of this file).


def welcome_file(data_dir: Path, language_code: str, gender_code: str, key: str) -> Path:
    if not is_welcome_key(key):
        raise ValueError("not a welcome message")
    folder = f"{language_code.strip().upper()}-{gender_code.strip().upper()}"
    return data_dir / "voice" / "welcome" / folder / f"{key}.mp3"

WELCOME_KEYS = tuple(f"welcome.{n}" for n in range(1, 16)) + ("welcome.after_yes", "welcome.after_no")
# The names of the personas as the page shows them (the same as DISPLAY_NAMES in main.py; a test checks it)
DISPLAY_NAMES = {"Aya": "Айя", "Arman": "Арман", "Nur": "Нур"}


def is_welcome_key(key: str) -> bool:
    return key in WELCOME_KEYS


def welcome_texts(language_code: str) -> dict[str, str]:
    """The welcome messages of one language, from the page's own texts (web/lang/<lang>.js)."""
    import json
    import re

    path = REPO_DIR / "web" / "lang" / f"{language_code.strip().lower()}.js"
    line_pattern = re.compile(r'^\s*"(welcome\.[a-z0-9_]+)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')
    texts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        found = line_pattern.match(line)
        if found and found.group(1) in WELCOME_KEYS:
            texts[found.group(1)] = re.sub(r"<[^>]+>", "", json.loads(f'"{found.group(2)}"'))
    return texts


def persona_name(language_code: str, gender_code: str) -> str:
    import json

    names = json.loads((REPO_DIR / "llm_core" / "protocol_config.json").read_text(encoding="utf-8"))["names"]
    name = names[f"{language_code.upper()}_{gender_code.upper()}"]["name"]
    return DISPLAY_NAMES.get(name, name)


def make_welcome(data_dir: Path, only: str = "", again: bool = False, dry_run: bool = False) -> list[str]:
    """Voice every welcome message for every language and voice that has a voice ID. Returns report lines.

    only: "TR-F" for one set; again: make the files that already exist once more; dry_run: count only.
    """
    report, characters = [], 0
    for language in LANGUAGES:
        texts = welcome_texts(language)
        for gender in GENDERS:
            folder = f"{language}-{gender}"
            if only and only.upper() != folder:
                continue
            voice_id = voice_id_for(gender, language)
            if not voice_id:
                report.append(f"{folder}: no voice ID (CBT_VOICE_{gender}), skipped")
                continue
            name = persona_name(language, gender)
            made = kept = failed = 0
            for key in WELCOME_KEYS:
                text = texts.get(key, "").replace("{name}", name).strip()
                if not text:
                    report.append(f"{folder}: no text for {key}")
                    continue
                target = welcome_file(data_dir, language, gender, key)
                if target.exists() and not again:
                    kept += 1
                    continue
                characters += len(text)
                if dry_run:
                    made += 1
                    continue
                speech = speak(text, voice_id, language, gender)  # levelled like the replies
                if speech.audio is None:
                    failed += 1
                    report.append(f"{folder}: {key} failed: {speech.error}")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(speech.audio)
                made += 1
            report.append(f"{folder} ({name}): {'would make' if dry_run else 'made'} {made}, kept {kept}, failed {failed}")
    report.append(f"characters {'to send' if dry_run else 'sent'}: {characters}")
    return report


if __name__ == "__main__":
    # python -m server.voice welcome [--only TR-F] [--again] [--dry-run]
    import argparse

    parser = argparse.ArgumentParser(description="Voice the welcome messages in advance (ElevenLabs).")
    parser.add_argument("what", choices=["welcome"])
    parser.add_argument("--only", default="", help="one set, for example TR-F")
    parser.add_argument("--again", action="store_true", help="make the files that already exist once more")
    parser.add_argument("--dry-run", action="store_true", help="count the messages and characters, send nothing")
    arguments = parser.parse_args()
    data = Path(os.environ.get("CBT_DATA_DIR", REPO_DIR.parent / "cbt-data"))
    for report_line in make_welcome(data, arguments.only, arguments.again, arguments.dry_run):
        print(report_line)
