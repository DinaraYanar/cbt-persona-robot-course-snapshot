"""Speech to text for voice participants (decisions of 3 Dec 2026: faster-whisper "small" on our own
server; turn-taking: the participant records, the text appears in the input field, they may correct it
and send it).

- Runs on this server only: the recording never goes to another service, and it is never written
  to disk outside a temporary file that is deleted at once. Only the text is kept (as the participant's
  message, if they send it).
- One recording at a time (2 CPU cores); a second one waits for the first.
- The model is loaded once, in the background when the server starts, so the first participant does
  not wait for it.

Settings:
    CBT_STT          "on" (default) or "off"
    CBT_STT_MODEL    default "small" (measured on the server on 3 Dec: 10 s of speech -> 4-6 s)
    CBT_STT_THREADS  default 2
    CBT_STT_FAKE     tests only: every recording is "heard" as this text, no model is loaded
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

MAX_SECONDS = 90          # a recording longer than this is cut (the page stops at 60 s)
MAX_BYTES = 4_000_000     # about 4 MB: far more than 90 s of compressed speech
LANGUAGES = {"TR": "tr", "EN": "en", "RU": "ru"}

_model = None
_model_lock = threading.Lock()   # loading
_work_lock = threading.Lock()    # one transcription at a time
_load_error = ""


def is_on() -> bool:
    return os.environ.get("CBT_STT", "on").strip().lower() != "off"


def _fake() -> str | None:
    return os.environ.get("CBT_STT_FAKE")


def model_name() -> str:
    return os.environ.get("CBT_STT_MODEL", "small").strip() or "small"


def _load():
    global _model, _load_error
    with _model_lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel

                _model = WhisperModel(model_name(), device="cpu", compute_type="int8",
                                      cpu_threads=int(os.environ.get("CBT_STT_THREADS", "2")))
                _load_error = ""
            except Exception as problem:  # noqa: BLE001 - reported to the team, voice input stays off
                _load_error = str(problem)[:300]
                raise
    return _model


def load_in_background() -> None:
    """Start loading the model now, so that the first recording does not wait for it."""
    if not is_on() or _fake() is not None:
        return

    def run() -> None:
        try:
            _load()
        except Exception:  # noqa: BLE001 - the first recording will try again and report the problem
            pass

    threading.Thread(target=run, name="stt-load", daemon=True).start()


@dataclass
class Heard:
    text: str
    audio_seconds: float
    seconds: float


def transcribe(audio: bytes, language_code: str) -> Heard:
    """The words of one recording (webm/opus from the browser, or any format ffmpeg reads). Raises on failure."""
    started = time.monotonic()
    if _fake() is not None:
        return Heard(text=_fake(), audio_seconds=0.0, seconds=0.0)
    from faster_whisper import decode_audio

    model = _load()
    with tempfile.TemporaryDirectory(prefix="cbt-stt-") as folder:
        path = Path(folder) / "recording"
        path.write_bytes(audio)
        samples = decode_audio(str(path))
    samples = samples[: MAX_SECONDS * 16000]
    with _work_lock:
        segments, _info = model.transcribe(samples, language=LANGUAGES.get(language_code.upper()),
                                           beam_size=1, vad_filter=True)
        text = " ".join(segment.text.strip() for segment in segments).strip()
    return Heard(text=text, audio_seconds=len(samples) / 16000, seconds=time.monotonic() - started)
