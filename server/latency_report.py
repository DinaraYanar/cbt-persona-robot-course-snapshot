"""The reply latency for the report: how long the participants waited, per model and per language.

"Reply latency" (proposal §7, Stage 1: median <= 2.5 s) is the time a participant waits:
from the message reaching the server to the reply leaving it, the safety check of the reply
included (decision of 27 Nov). The model's own time is shown next to it, for comparing the models.
Only replies that were shown count; the others are counted apart.

Run from the repository folder (the data folder as for the server):
    python -m server.latency_report
"""

from __future__ import annotations

import json
import os
import statistics
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CBT_DATA_DIR", REPO_DIR.parent / "cbt-data"))
TARGET_S = 2.5


def _median(values: list) -> str:
    values = [v for v in values if v is not None]
    return f"{statistics.median(values):5.2f}" if values else "    –"


def report(lines: list[dict]) -> str:
    shown = [line for line in lines if line.get("outcome") == "shown"]
    groups: dict[str, list[dict]] = {"all": shown}
    for line in shown:
        parts = str(line.get("internal_id", "")).split("-")
        language = parts[3] if len(parts) == 8 else "other"
        groups.setdefault(f"model {line.get('model_code') or '?'}", []).append(line)
        groups.setdefault(f"model {line.get('model_code') or '?'}, {language}", []).append(line)

    out = [
        f"Replies shown: {len(shown)} (not shown: {len(lines) - len(shown)}). Seconds, medians.",
        "",
        f"{'':24}{'n':>5}  {'wait':>5}  {'<=2.5 s':>8}  {'model':>5}  {'check':>5}  {'start':>5}",
    ]
    for name, items in groups.items():
        waits = [line["wait_s"] for line in items]
        within = sum(1 for w in waits if w <= TARGET_S)
        share = f"{100 * within / len(waits):5.0f} %" if waits else "    –"
        out.append(
            f"{name:24}{len(items):5}  {_median(waits)}  {share:>8}  {_median([l.get('model_s') for l in items])}"
            f"  {_median([l.get('reply_check_s') for l in items])}  {_median([l.get('start_s') for l in items])}"
        )
    out += [
        "",
        "wait  = what the participant waits (the reply latency of the report)",
        "model = the model writing the reply; check = the safety check of the reply;",
        "start = before the model (the first message of a session builds the prompt)",
    ]
    return "\n".join(out)


def main() -> int:
    path = DATA_DIR / "logs" / "reply_times.jsonl"
    if not path.is_file():
        print(f"No reply times yet ({path}).")
        return 0
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(report(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
