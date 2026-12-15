"""The drawn faces (11 Dec 2026): which persona gets which face, and the files the page draws from.

web/img/faces/ holds the layers of the approved preview v49 (the approved files): manifest.json gives each
layer's file and place. js/face.js draws them; a missing file would leave a hole in the face.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import emotion, main  # noqa: E402

FACES = Path(__file__).resolve().parents[2] / "web" / "img" / "faces"
SPOKEN = ["small", "open", "ee", "oh", "oo", "f"]  # the mouth shapes of the voice


class AvatarTests(unittest.TestCase):
    def test_every_persona_gender_has_its_face(self) -> None:
        self.assertEqual(main.avatar_of("F"), "F")
        self.assertEqual(main.avatar_of("M"), "M")
        self.assertEqual(main.avatar_of("X"), "A")  # the androgynous persona
        self.assertEqual(main.avatar_of(" x "), "A")
        self.assertIsNone(main.avatar_of("NEUTRAL"))  # TRAINING / REF: no persona, no face


class FaceFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads((FACES / "manifest.json").read_text(encoding="utf-8"))

    def test_every_layer_file_is_there(self) -> None:
        for avatar in ("A", "M", "F"):
            for key, layer in self.manifest[avatar]["layers"].items():
                path = FACES / layer["file"]
                self.assertTrue(path.is_file(), f"{avatar} {key}: {layer['file']}")
                self.assertTrue(path.read_bytes().startswith(b"\x89PNG"), layer["file"])

    def test_every_expression_and_mouth_shape_can_be_drawn(self) -> None:
        brows = {"attentive": "neutral"}
        eyes = {"thinking": "thinking"}
        mouths = {"attentive": "neutral", "thinking": "thoughtful"}
        for avatar in ("A", "M", "F"):
            layers = self.manifest[avatar]["layers"]
            for face in emotion.EMOTIONS + (emotion.WAITING,):
                self.assertIn("Brows/" + brows.get(face, face), layers, (avatar, face))
                self.assertIn("Mouth/" + mouths.get(face, face), layers, (avatar, face))
                self.assertIn("Eyes/" + eyes.get(face, "open"), layers, (avatar, face))
            for shape in SPOKEN + ["half", "closed"]:
                key = ("Eyes/" if shape in ("half", "closed") else "Mouth/") + shape
                self.assertIn(key, layers, (avatar, key))
            for part in ("Eyes/iris", "Eyes/mask", "Eyes/no iris", "Eyes/lines", "Eyes/shade"):
                self.assertIn(part, layers, (avatar, part))

    def test_the_settings_dinara_asked_for_are_kept(self) -> None:
        self.assertEqual([self.manifest[k]["turnK"] for k in "AFM"], [1.3, 0.8, 0.8])  # 20% less (13 Dec 2026: the hair does not turn)
        self.assertEqual(self.manifest["F"]["phys"], {"K": 30, "D": 4.6, "g": 0.65})
        self.assertTrue(self.manifest["M"]["no_neutral2_lift"])


if __name__ == "__main__":
    unittest.main()
