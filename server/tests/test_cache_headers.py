"""Tests: what the browser may keep (decision of 4 Dec 2026). No network."""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402


class CacheHeaderTests(unittest.TestCase):
    def test_fonts_are_kept_pages_are_asked_again(self) -> None:
        client = TestClient(main.app)
        font = client.get("/fonts/nunito-sans-latin-400-normal.woff2")
        self.assertEqual(font.status_code, 200)
        self.assertIn("immutable", font.headers["cache-control"])  # no flash of a stand-in font
        page = client.get("/index.html")
        self.assertEqual(page.headers["cache-control"], "no-cache")  # an update is seen at once
        style = client.get("/css/site.css")
        self.assertEqual(style.headers["cache-control"], "no-cache")

    def test_every_page_preloads_the_main_fonts(self) -> None:
        for page in sorted(main.WEB_DIR.glob("*.html")):
            with self.subTest(page=page.name):
                self.assertIn('href="fonts/nunito-sans-latin-400-normal.woff2" as="font"', page.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
