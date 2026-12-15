"""Pitch levelling of the persona's voice (server/voice_level.py, decisions of 3 Dec 2026).

A synthetic voice-like sound (a 200 Hz tone with harmonics, as MP3) stands in for ElevenLabs.
"""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import lameenc
import numpy as np

from server import voice, voice_level


def _tone_mp3(hz: float = 200.0, seconds: float = 2.0, rate: int = 44100) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    wave = sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 6))
    wave = 0.5 * wave / np.max(np.abs(wave))
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(128)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(1)
    return bytes(encoder.encode((wave * 32767).astype("<i2").tobytes()) + encoder.flush())


class LevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = _tone_mp3()

    def test_the_decided_targets(self) -> None:
        self.assertEqual(voice_level.targets("F"), (220.0, 1.0))
        self.assertEqual(voice_level.targets("M"), (92.0, 0.95))
        self.assertEqual(voice_level.targets("X"), (156.2, 1.03))   # A_toF (5 Dec)
        self.assertEqual(voice_level.targets("A"), (156.2, 1.03))

    def test_each_voice_lands_on_its_target(self) -> None:
        self.assertAlmostEqual(voice_level.median_pitch(self.raw), 200, delta=4)
        for gender in "FMX":
            target, _ = voice_level.targets(gender)
            out = voice_level.level(self.raw, gender)
            self.assertTrue(out[:3] == b"ID3" or out[0] == 0xFF)  # an MP3
            self.assertAlmostEqual(voice_level.median_pitch(out), target, delta=target * 0.05)

    def test_a_setting_moves_the_target(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_VOICE_PITCH_X": "150"}):
            out = voice_level.level(self.raw, "X")
        self.assertAlmostEqual(voice_level.median_pitch(out), 150, delta=7.5)

    def test_levelling_keeps_the_duration(self) -> None:
        # the word timings from ElevenLabs (10 Dec 2026) must hold for the levelled audio too
        import parselmouth

        def seconds(mp3: bytes) -> float:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "a.mp3"
                path.write_bytes(mp3)
                return parselmouth.Sound(str(path)).duration

        for gender in ("F", "M", "X"):
            self.assertAlmostEqual(seconds(voice_level.level(self.raw, gender)), seconds(self.raw), delta=0.06)

    def test_speak_levels_and_a_failure_means_text_only(self) -> None:
        answer = mock.Mock(status_code=200, text="")
        answer.json.return_value = {"audio_base64": base64.b64encode(self.raw).decode()}
        env = {"ELEVENLABS_API_KEY": "test-key", "CBT_VOICE_LEVEL": "on"}
        with mock.patch.dict(os.environ, env), mock.patch.object(voice.requests, "post", return_value=answer):
            speech = voice.speak("Merhaba.", "voice-x", "TR", "X")
            self.assertIsNotNone(speech.audio)
            self.assertAlmostEqual(voice_level.median_pitch(speech.audio), 156.2, delta=8)
            answer.json.return_value = {"audio_base64": base64.b64encode(b"not a sound").decode()}
            failed = voice.speak("Merhaba.", "voice-x", "TR", "X")
        self.assertIsNone(failed.audio)
        self.assertIn("pitch levelling failed", failed.error)

    def test_off_leaves_the_audio_as_it_came(self) -> None:
        answer = mock.Mock(status_code=200, text="")
        answer.json.return_value = {"audio_base64": base64.b64encode(b"raw-bytes").decode()}
        env = {"ELEVENLABS_API_KEY": "test-key", "CBT_VOICE_LEVEL": "off"}
        with mock.patch.dict(os.environ, env), mock.patch.object(voice.requests, "post", return_value=answer):
            self.assertEqual(voice.speak("Hi.", "voice-f", "EN", "F").audio, b"raw-bytes")


if __name__ == "__main__":
    unittest.main()
