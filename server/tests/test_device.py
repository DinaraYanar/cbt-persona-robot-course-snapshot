"""Which device a session runs on (Dinara, 12 Dec 2026: Binura and Matilda on phones; the face is smaller there,
and the face is part of what is measured): phone, tablet or computer, the system and the browser."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from starlette.requests import Request  # noqa: E402

from server import export, main  # noqa: E402

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 Edg/140.0"
ANDROID_TAB = "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"


def _request(agent: str, query: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": query.encode(),
                    "headers": [(b"user-agent", agent.encode())]})


class DeviceTests(unittest.TestCase):
    def test_kinds(self) -> None:
        self.assertEqual(main._device_of(_request(IPHONE, "w=390&touch=1")),
                         {"device": "phone", "system": "iOS", "browser": "Safari", "width": 390})
        self.assertEqual(main._device_of(_request(WINDOWS, "w=1440&touch=0"))["device"], "computer")
        self.assertEqual(main._device_of(_request(WINDOWS, "w=1440"))["browser"], "Edge")
        self.assertEqual(main._device_of(_request(ANDROID_TAB, "w=900&touch=1"))["device"], "tablet")
        self.assertEqual(main._device_of(_request(WINDOWS, "w=500"))["device"], "phone")  # a narrow window

    def test_in_the_export(self) -> None:
        folder = tempfile.mkdtemp()
        events = os.path.join(folder, "events.jsonl")
        base = {"participant_code": "DEVC22", "session": 1, "internal_id": "P080-S1-B-EN-SUP-F-CL-T"}
        with open(events, "w", encoding="utf-8") as handle:
            for line in ({"time": "2026-12-12T10:00:00+00:00", "event": "device", "device": "phone", **base},
                         {"time": "2026-12-12T10:01:00+00:00", "event": "started", **base},
                         {"time": "2026-12-12T10:05:00+00:00", "event": "device", "device": "computer", **base},
                         {"time": "2026-12-12T10:20:00+00:00", "event": "ended_by_intuition", **base}):
                handle.write(json.dumps(line) + "\n")
        from pathlib import Path
        text = export.sessions_csv(Path(events), Path(os.path.join(folder, "none.jsonl")))
        row = text.strip().splitlines()[1]
        self.assertIn("closed_by_intuition", row)
        self.assertIn('"phone, computer"', row)


if __name__ == "__main__":
    unittest.main()
