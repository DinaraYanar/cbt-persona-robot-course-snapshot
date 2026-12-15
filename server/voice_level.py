"""Pitch levelling of the persona's voice (decisions of 3 Dec 2026, Dinara 12:37 and 13:00).

The same ElevenLabs voice lands at a different pitch in each language (A: RU 142 Hz, EN 131 Hz,
TR 157 Hz), so every reply and every welcome message goes through one Praat pass before the page
gets it:

    Change gender, 60, 600, <formant ratio>, <new pitch median>, 1.0, 1.0
    → resample to 44.1 kHz → scale peak to 0.89 → MP3

Targets: F 220 Hz ×1.0, M 92 Hz ×0.95, X (androgynous, "A") 156.2 Hz ×1.03. All three voices go through
the same pass, so no voice alone carries a processing trace.
X = «A_toF» since 5 Dec 2026 (Dinara, 4 Dec 21:18: the listening test's most ambiguous variant; settings
reconstructed from the test clips: 156.2 Hz = 142 × 1.10, formants × 1.03). Before: 142 Hz × 1.0.

Settings (environment; defaults are the decided values):
    CBT_VOICE_LEVEL            "on" (default) or "off"
    CBT_VOICE_PITCH_F / _M / _X     target median pitch in Hz
    CBT_VOICE_FORMANT_F / _M / _X   formant shift ratio

If levelling fails, the reply has no sound (text only), like any other voice failure: an unlevelled
voice would be heard at a different pitch than the condition is meant to have.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

DEFAULTS = {"F": (220.0, 1.0), "M": (92.0, 0.95), "X": (156.2, 1.03)}
SAMPLE_RATE = 44100
PEAK = 0.89
MP3_KBPS = 128


def is_on() -> bool:
    return os.environ.get("CBT_VOICE_LEVEL", "on").strip().lower() != "off"


def targets(gender_code: str) -> tuple[float, float]:
    """(median pitch in Hz, formant ratio) for a persona gender (F, M, X; A counts as X)."""
    gender = "X" if gender_code.upper() == "A" else gender_code.upper()
    if gender not in DEFAULTS:
        raise ValueError(f"no voice target for gender {gender_code!r}")
    pitch, formant = DEFAULTS[gender]
    pitch = float(os.environ.get(f"CBT_VOICE_PITCH_{gender}", pitch))
    formant = float(os.environ.get(f"CBT_VOICE_FORMANT_{gender}", formant))
    return pitch, formant


def level(mp3: bytes, gender_code: str) -> bytes:
    """The levelled MP3. Raises on any failure (the caller then gives text only)."""
    import lameenc
    import numpy as np
    import parselmouth
    from parselmouth.praat import call

    pitch, formant = targets(gender_code)
    with tempfile.TemporaryDirectory(prefix="cbt-voice-") as folder:
        source = Path(folder) / "in.mp3"
        source.write_bytes(mp3)
        sound = parselmouth.Sound(str(source))
    if sound.n_channels > 1:
        sound = sound.convert_mono()
    changed = call(sound, "Change gender", 60, 600, formant, pitch, 1.0, 1.0)
    changed = call(changed, "Resample", SAMPLE_RATE, 50)
    call(changed, "Scale peak", PEAK)
    samples = np.clip(changed.values[0], -1.0, 1.0)
    pcm = (samples * 32767).astype("<i2").tobytes()
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(MP3_KBPS)
    encoder.set_in_sample_rate(SAMPLE_RATE)
    encoder.set_channels(1)
    encoder.set_quality(2)
    return bytes(encoder.encode(pcm) + encoder.flush())


def median_pitch(mp3: bytes) -> float:
    """The median pitch of an MP3 in Hz (for checks and tests)."""
    import parselmouth
    from parselmouth.praat import call

    with tempfile.TemporaryDirectory(prefix="cbt-voice-") as folder:
        source = Path(folder) / "in.mp3"
        source.write_bytes(mp3)
        sound = parselmouth.Sound(str(source))
    pitch = call(sound, "To Pitch", 0.0, 60, 600)
    return float(call(pitch, "Get quantile", 0, 0, 0.5, "Hertz"))
