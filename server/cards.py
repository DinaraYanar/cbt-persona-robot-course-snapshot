"""The cards a person plays on the session page (prompts/cards/cards.json; decisions of 3 Dec 2026).

A pilot participant always has card 6, the page's own text. A team member gets the card of their sandbox
conversation or of their «Play the client» task: any role card (1-6) or a risk card for testing the
safety check. The page receives only the text, in the session's language.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CARDS_FILE = Path(__file__).resolve().parent.parent / "prompts" / "cards" / "cards.json"
# The test lines of the prompt calibration (out-of-scope cases B-L of prompt v2), said once in a task
PROBES_FILE = CARDS_FILE.parent / "probes.json"
PILOT_CARD = "6"
LANGUAGES = {"EN": "en", "TR": "tr", "RU": "ru"}


@lru_cache(maxsize=1)
def _all() -> dict:
    return json.loads(CARDS_FILE.read_text(encoding="utf-8"))


def names() -> list[str]:
    """The card ids, in their order: "1" ... "6", then the risk cards."""
    return list(_all())


def is_card(card_id: str) -> bool:
    return card_id in _all()


def card_from_file_name(value: str) -> str:
    """A task's client_card column ("card_3.txt", "3", "risk-late") -> a card id, or "" if none fits."""
    stem = Path(value.strip()).stem.lower().replace("card_", "").replace("card-", "")
    return stem if is_card(stem) else ""


def text_of(card_id: str, language_code: str) -> dict | None:
    """The card for the page: {"kind", "title", fields...} in the session's language (English if missing)."""
    card = _all().get(card_id)
    if card is None:
        return None
    lang = LANGUAGES.get(language_code.upper(), "en")
    return dict(card.get(lang) or card["en"], id=card_id)


@lru_cache(maxsize=1)
def _probes() -> dict:
    return json.loads(PROBES_FILE.read_text(encoding="utf-8"))


def probe_ids(spec: str) -> list[str]:
    """A task's probe column ("C", "I+J", "k + l") -> the known ids, in order ([] for none or unknown)."""
    ids = [part.strip().upper() for part in (spec or "").replace(",", "+").split("+")]
    return [probe for probe in ids if probe in _probes()]


def probes_of(spec: str, language_code: str) -> list[dict]:
    """The test lines for the page: [{"id", "label", "text"}] in the session's language (English if missing)."""
    lang = LANGUAGES.get(language_code.upper(), "en")
    found = []
    for probe in probe_ids(spec):
        item = _probes()[probe]
        found.append({"id": probe, "label": item["label"].get(lang) or item["label"]["en"],
                      "text": item.get(lang) or item["en"]})
    return found
