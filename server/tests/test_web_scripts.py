"""Tests: every script of the site has balanced brackets and closed strings.

A missing ")" in team.js once stopped the whole Sessions page from loading (no lists, no "Let in"),
and no other test noticed: the server was fine. This rough check reads the files only (no browser).
It skips comments and strings; a regular expression literal with a bracket in it would confuse it.
"""

from __future__ import annotations

import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
PAIRS = {")": "(", "]": "[", "}": "{"}


def first_problem(source: str) -> str | None:
    stack: list[tuple[str, int]] = []
    i, line, n = 0, 1, len(source)
    while i < n:
        c = source[i]
        if c == "\n":
            line += 1
        if source.startswith("//", i):
            end = source.find("\n", i)
            i = end if end != -1 else n
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i)
            line += source[i:end].count("\n")
            i = end + 2
            continue
        if c in "\"'`":
            j = i + 1
            while j < n and source[j] != c:
                if source[j] == "\\":
                    j += 1
                elif source[j] == "\n" and c != "`":
                    return f"a string is not closed on line {line}"
                j += 1
            line += source[i:j].count("\n")
            i = j + 1
            continue
        if c in "([{":
            stack.append((c, line))
        elif c in ")]}":
            if not stack or stack[-1][0] != PAIRS[c]:
                opened = f" (the open one is '{stack[-1][0]}' on line {stack[-1][1]})" if stack else ""
                return f"'{c}' on line {line} does not close anything{opened}"
            stack.pop()
        i += 1
    if stack:
        return f"'{stack[-1][0]}' on line {stack[-1][1]} is never closed"
    return None


class WebScriptTests(unittest.TestCase):
    def test_brackets_and_strings(self) -> None:
        scripts = sorted((WEB / "js").glob("*.js")) + sorted((WEB / "lang").glob("*.js"))
        self.assertTrue(scripts)
        for path in scripts:
            with self.subTest(script=path.name):
                self.assertIsNone(first_problem(path.read_text(encoding="utf-8")))

    def test_the_check_finds_a_missing_bracket(self) -> None:
        self.assertIsNotNone(first_problem('form.addEventListener("submit", function () {\n  go();\n}\n'))

    def test_every_team_page_explains_its_parts(self) -> None:
        """11 Dec 2026: the «i» next to the headings of every team page (js/info.js, data-info)."""
        pages = [p for p in sorted(WEB.glob("*.html")) if "css/team.css" in p.read_text(encoding="utf-8")]
        self.assertGreater(len(pages), 10)
        for path in pages:
            text = path.read_text(encoding="utf-8")
            with self.subTest(page=path.name):
                self.assertIn('src="js/info.js"', text)
                self.assertIn("data-info=", text)


if __name__ == "__main__":
    unittest.main()


class CardSixBySessionTests(unittest.TestCase):
    """5 Dec 2026: the pilot's card 6 has its own texts in sessions 2 and 3, in EN, TR and RU."""

    def test_every_card_field_has_session_2_and_3_texts(self) -> None:
        import re
        from pathlib import Path
        web = Path(__file__).resolve().parents[2] / "web"
        fields = re.findall(r'data-t="card\.([a-z_]+_text)"', (web / "session.html").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(fields), 9)
        for lang in ("en", "tr", "ru"):
            text = (web / "lang" / f"{lang}.js").read_text(encoding="utf-8")
            self.assertIn('"card.situation_since"', text, lang)
            for n in (2, 3):
                for field in fields:
                    with self.subTest(lang=lang, session=n, field=field):
                        self.assertIn(f'"card.s{n}.{field}"', text)
