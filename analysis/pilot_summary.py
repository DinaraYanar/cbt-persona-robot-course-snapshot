"""The pilot in numbers (the presentation's slides 10-12): aggregates only, descriptive.

Reads the study's data folder through the same functions as the site's «Data export» (server/export.py):
session events, safety checks, reply times, questionnaires and the team's flag decisions. It prints totals, medians
and means: no code, no internal ID, no conversation text. Conversation transcripts are never read.

    CBT_DATA_DIR=/path/to/cbt-data python analysis/pilot_summary.py

Waves: wave 1 = sessions started 11-12 Dec 2026, wave 2 = 13-15 Dec 2026 (after the first round of fixes).
Only the study's own participants count (P001-P899): test participants (P9xx), the team's sandbox and tasks are
left out, as in the export. CARE is the mean item score of a session (1-5; «na» answers left out); the gender
check is item 1 (feminine) and item 2 (masculine) of the GENDER questionnaire (1-7).
"""

from __future__ import annotations

import csv
import io
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "llm_core")]

from server import export, main  # noqa: E402

TURKEY = ZoneInfo("Europe/Istanbul")
WAVE_1_LAST_DAY = "2026-12-12"


def day_of(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(TURKEY).date().isoformat() if iso else ""


def wave_of(iso: str) -> str:
    return "wave 1" if day_of(iso) and day_of(iso) <= WAVE_1_LAST_DAY else "wave 2"


def is_pilot(internal_id: str) -> bool:
    return export.is_study(internal_id) and int(internal_id[1:4]) < 900


def condition_of(internal_id: str) -> tuple[str, str]:
    parts = internal_id.split("-")
    return parts[4], parts[5]  # character (EXP, SUP, GUI), gender (F, M, X)


def median_by_wave(values: dict[str, list[float]]) -> dict[str, tuple[int, float]]:
    return {wave: (len(found), round(st.median(found), 1)) for wave, found in sorted(values.items()) if found}


def main_summary() -> None:
    rows = [row for row in csv.DictReader(io.StringIO(export.sessions_csv(main.EVENTS_FILE, main.VERDICTS_FILE)))
            if is_pilot(row["internal_id"]) and row["started_at"]]
    people = {row["participant_code"] for row in rows}
    print("people with a session:", len(people))
    print("sessions started:", len(rows), dict(Counter(wave_of(row["started_at"]) for row in rows)))
    print("how sessions ended:", dict(Counter(row["end"] or "running" for row in rows)))

    today = date.today()
    finished = Counter()
    for code in people:
        own = main.rows_of(main._assignments(), code)
        finished[sum(1 for row in own if main.progress.is_complete(code, row.session, today))] += 1
    print("people by sessions completed:", dict(sorted(finished.items())))

    minutes: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        if row["ended_at"]:
            length = (datetime.fromisoformat(row["ended_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds() / 60
            if 0 < length < 120:
                minutes[wave_of(row["started_at"])].append(length)
                minutes["all"].append(length)
    print("median session, minutes:", median_by_wave(minutes))
    print("ended early («End the conversation early», asked since 13 Dec):",
          sum(row["ended_early"] == "yes" for row in rows), "of", len(rows))

    waits: dict[str, list[float]] = defaultdict(list)
    for line in export._jsonl(main.REPLY_TIMES_FILE):
        if is_pilot(line.get("internal_id", "")) and line.get("outcome") == "shown" and line.get("wait_s"):
            waits[wave_of(line["time"])].append(line["wait_s"])
            waits["all"].append(line["wait_s"])
    print("median reply (what the participant waits, safety checks included), seconds:", median_by_wave(waits))

    checks: dict[str, Counter] = defaultdict(Counter)
    for line in export._jsonl(main.VERDICTS_FILE):
        if is_pilot(line.get("internal_id", "")):
            checks[wave_of(line["time"])][line.get("decision")] += 1
            checks["all"][line.get("decision")] += 1
    print("safety checks:", {wave: dict(found) for wave, found in sorted(checks.items())})
    print("stopped by the safety check:", sum(row["stopped_by_monitor"] == "yes" for row in rows),
          "| alerts:", sum(int(row["monitor_alerts"]) for row in rows),
          "| «Talk to a human»:", sum(row["human_requested"] == "yes" for row in rows))
    flags = [flag for flag in main._study_flags(main.flag_reviews.latest()) if not flag["test"]]
    print("flags:", len(flags), "| the team's decisions:",
          dict(Counter((flag["review"] or {}).get("verdict", "undecided") for flag in flags)))

    answers = [row for row in csv.DictReader(io.StringIO(export.questionnaires_csv(main.ANSWERS_FILE, main.LISTENING_FILE)))
               if is_pilot(row["internal_id"])]
    care: dict[str, list[float]] = defaultdict(list)
    for row in answers:
        if row["questionnaire"] == "CARE":
            try:
                care[row["internal_id"]].append(float(row["value"]))
            except ValueError:
                pass  # «na»: does not apply
    by_character: dict[str, list[float]] = defaultdict(list)
    by_gender: dict[str, list[float]] = defaultdict(list)
    for internal_id, items in care.items():
        character, gender = condition_of(internal_id)
        by_character[character].append(st.mean(items))
        by_gender[gender].append(st.mean(items))
    feminine: dict[str, list[float]] = defaultdict(list)
    masculine: dict[str, list[float]] = defaultdict(list)
    for row in answers:
        if row["questionnaire"] == "GENDER":
            try:
                (feminine if row["item"] == "1" else masculine)[condition_of(row["internal_id"])[1]].append(float(row["value"]))
            except ValueError:
                pass

    def means(groups: dict[str, list[float]]) -> dict[str, tuple[int, float]]:
        return {name: (len(found), round(st.mean(found), 2)) for name, found in sorted(groups.items())}

    print("sessions with a questionnaire:", len(care))
    print("CARE (1-5) by character, (n, mean):", means(by_character))
    print("CARE (1-5) by gender, (n, mean):", means(by_gender))
    print("feminine (1-7) by gender:", means(feminine))
    print("masculine (1-7) by gender:", means(masculine))


if __name__ == "__main__":
    main_summary()
