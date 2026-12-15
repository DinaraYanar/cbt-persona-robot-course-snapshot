"""Cut the Drive exports of the v2 prompt documents into the files the server reads.

Run from the repository folder after a new export (Google Docs → Download → Markdown, saved as
prompts/v2/export/<name>.md):

    python prompts/v2/cut.py

The exports are the source; nothing is reworded. Markdown escapes (\\<, \\_, \\[ ...) are undone, the
line-break spaces at line ends are dropped, and each block is cut at the documents' own markers:

    export/template.md     → template.txt (between === TEMPLATE START === and === TEMPLATE END ===)
                             languages/TR.txt, EN.txt, RU.txt (the === LANGUAGE: XX === blocks)
    export/personality.md  → personality/EXP.txt, SUP.txt, GUI.txt (inside <personality> … </personality>)
    export/style_cues.md   → style_cues.json (the table: row → {"shared", "EXP", "SUP", "GUI"})
    export/phrase_bank.md  → phrase_bank.json (persona → move → language → [{"n", "text", "session_3"}])
    export/session_summary.md → session_summary_section.txt (the whole document: rules, template,
                             summariser prompt; read by server/summaries.py)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORT = HERE / "export"
PERSONAS = ("EXP", "SUP", "GUI")
LANGUAGES = ("EN", "TR", "RU")

ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+\-.!<>=|~&\"'])")


def clean(text: str) -> str:
    """Undo the Markdown export: escapes, line-break spaces, code backticks around whole lines."""
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip()
        if len(line) > 1 and line.startswith("`") and line.endswith("`"):
            line = line[1:-1]
        lines.append(ESCAPED.sub(r"\1", line))
    return "\n".join(lines)


def between(text: str, start: str, end: str) -> str:
    if start not in text or end not in text.split(start, 1)[1]:
        sys.exit(f"marker not found: {start!r} … {end!r}")
    return text.split(start, 1)[1].split(end, 1)[0].strip("\n")


def table_rows(block: str) -> list[list[str]]:
    rows = []
    for line in block.split("\n"):
        if not line.startswith("|") or set(line) <= set("|:- "):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append([ESCAPED.sub(r"\1", cell).replace("**", "") for cell in cells])
    return rows


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8", newline="\n")
    print("wrote", path.relative_to(HERE))


def cut_template() -> None:
    raw = (EXPORT / "template.md").read_text(encoding="utf-8")
    text = clean(raw)
    write(HERE / "template.txt", between(text, "=== TEMPLATE START ===", "=== TEMPLATE END ==="))
    for code in LANGUAGES:
        block = text.split(f"=== LANGUAGE: {code} ===", 1)
        if len(block) < 2:
            sys.exit(f"no language block for {code}")
        body = re.split(r"\n=== ", block[1], maxsplit=1)[0].strip()
        write(HERE / "languages" / f"{code}.txt", body)


def cut_personality() -> None:
    text = clean((EXPORT / "personality.md").read_text(encoding="utf-8"))
    for code in PERSONAS:
        block = between(text, f"=== PERSONALITY: {code} ", "=== END ===")
        body = between(block, "<personality>", "</personality>").strip()
        write(HERE / "personality" / f"{code}.txt", body)


def cut_style_cues() -> None:
    rows = table_rows((EXPORT / "style_cues.md").read_text(encoding="utf-8"))
    header, rows = rows[0], rows[1:]
    if header[1] != "Shared minimum" or [h.split()[0] for h in header[2:]] != list(PERSONAS):
        sys.exit(f"unexpected style_cues header: {header}")
    table = [{"row": r[0], "shared": r[1], **{code: r[2 + i] for i, code in enumerate(PERSONAS)}} for r in rows]
    write(HERE / "style_cues.json", json.dumps(table, ensure_ascii=False, indent=1))


VARIANT = re.compile(r"\[(\d+)\]\s*")


def cut_phrase_bank() -> None:
    text = (EXPORT / "phrase_bank.md").read_text(encoding="utf-8")
    bank: dict = {}
    sections = re.split(r"^## \*\*(\w+) \(", text, flags=re.M)
    for i in range(1, len(sections), 2):
        persona, block = sections[i], sections[i + 1]
        rows = table_rows(block)
        header, rows = rows[0], rows[1:]
        if header != ["Move", *LANGUAGES]:
            sys.exit(f"unexpected phrase bank header for {persona}: {header}")
        moves = {}
        for row in rows:
            move = {}
            for j, lang in enumerate(LANGUAGES):
                parts = VARIANT.split(row[1 + j])
                variants = []
                for k in range(1, len(parts), 2):
                    body = parts[k + 1].strip()
                    session_3 = body.startswith("(Session 3)")
                    variants.append({"n": int(parts[k]), "text": body.removeprefix("(Session 3)").strip(),
                                     "session_3": session_3})
                if not variants:
                    sys.exit(f"no variants: {persona} / {row[0]} / {lang}")
                move[lang] = variants
            moves[row[0]] = move
        bank[persona] = moves
    if sorted(bank) != sorted(PERSONAS):
        sys.exit(f"phrase bank personas: {sorted(bank)}")
    write(HERE / "phrase_bank.json", json.dumps(bank, ensure_ascii=False, indent=1))


def cut_session_summary() -> None:
    text = clean((EXPORT / "session_summary.md").read_text(encoding="utf-8"))
    for marker in ("=== SUMMARY TEMPLATE ===", "=== SUMMARISER PROMPT", "=== END ==="):
        if marker not in text:
            sys.exit(f"session summary: marker not found: {marker}")
    write(HERE / "session_summary_section.txt", re.sub(r"\n{3,}", "\n\n", text).strip())


if __name__ == "__main__":
    cut_session_summary()
    cut_template()
    cut_personality()
    cut_style_cues()
    cut_phrase_bank()
