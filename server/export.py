"""The study's data as files for the analysis (decision of 5 Dec 2026; formats agreed with Sudenaz,
4 Dec 21:11, and her data sheet's codebook).

All files UTF-8 with one header row; a missing answer is an empty cell. Rows are keyed by internal_id
(it holds the stage, participant, session and condition), so no join is needed.

Only the study's participants: internal IDs that start with P or M; P9xx (test participants and the
team's sandbox) are left out, as are the team's tasks (C…, REF…, TRAINING…, T…). The CTRS ratings are
the exception: every rated transcript, with its stage.

  questionnaires.csv  internal_id, questionnaire, item, value    (long; raw answers, not reverse-scored)
                      CARE 1–10 (1–5, "na" = does not apply), TIPI 1–10 (1–7), GENDER 1 = feminine,
                      2 = masculine (1–7), RoSAS 1–6 (1–9), LIKED 1 (the open answer after the last
                      session), LISTENING_TEST 1 (yes / no, before session 1)
  sessions.csv        one row per session: times, how it ended, stopped_by_monitor (yes / no), …, device (phone,
                      tablet or computer, in order if it changed; since 12 Dec 2026), ended early (minute, step,
                      reason), and the supervision: handovers (Take over), supervisor_lost (the supervisor's page
                      went silent), unwatched_seconds (nobody followed the session; since 13 Dec 2026)
  monitor.jsonl       one line per safety check: internal_id, turn, timestamp, speaker, decision,
                      risk, category, evidence, engagement (since 12 Dec 2026: none / drift / abuse), moderation_flags
  in_session_ratings.csv  internal_id, rating (emotion / belief), timepoint (first / after_alternative), value
                      (0–100; since 11 Dec 2026 read from the conversation after the session, with the
                      participant's words in data/answers; before, from a slider; the last one counts)
  flags.csv           one row per flag of a study session (since 13 Dec 2026): internal_id, session, message,
                      kind (warden, moderator, persona, off_task, abuse, uncomfortable), stop, time, the team's
                      verdict (real / false_alarm / unsure / empty), decided_at, all_verdicts (each
                      member's latest decision with their name). Never the note or the text.
  ctrs.csv            one row per submitted rating: internal_id, stage, transcript_code, rater (a pseudonym), rater_role,
                      item_1 … item_11, total, timed_out, submitted_at
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

STUDY_ID = re.compile(r"^(P|M)(\d{3})-")


def is_study(internal_id: str) -> bool:
    match = STUDY_ID.match(internal_id or "")
    return bool(match) and not match.group(2).startswith("9")


def _csv_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                continue
    return lines


def _write(columns: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in columns})
    return out.getvalue()


def questionnaires_csv(answers_file: Path, listening_file: Path) -> str:
    rows = []
    for answer in _csv_rows(answers_file):
        internal_id = answer.get("internal_id", "")
        if not is_study(internal_id):
            continue
        for scale, prefix, count in (("CARE", "care_", 10), ("TIPI", "tipi_", 10), ("RoSAS", "rosas_", 6)):
            for n in range(1, count + 1):
                rows.append({"internal_id": internal_id, "questionnaire": scale, "item": n,
                             "value": answer.get(f"{prefix}{n}", "")})
        rows.append({"internal_id": internal_id, "questionnaire": "GENDER", "item": 1, "value": answer.get("femininity", "")})
        rows.append({"internal_id": internal_id, "questionnaire": "GENDER", "item": 2, "value": answer.get("masculinity", "")})
        if (answer.get("liked_text") or "").strip():
            rows.append({"internal_id": internal_id, "questionnaire": "LIKED", "item": 1, "value": answer["liked_text"]})
    for answer in _csv_rows(listening_file):
        if is_study(answer.get("internal_id", "")):
            rows.append({"internal_id": answer["internal_id"], "questionnaire": "LISTENING_TEST", "item": 1,
                         "value": answer.get("heard_voices_before", "")})
    return _write(["internal_id", "questionnaire", "item", "value"], rows)


def sessions_csv(events_file: Path, verdicts_file: Path) -> str:
    """One row per session of a study participant, from the session events and the safety checks."""
    sessions: dict[str, dict] = {}
    for line in _jsonl(events_file):
        internal_id = line.get("internal_id", "")
        if not is_study(internal_id):
            continue
        row = sessions.setdefault(internal_id, {
            "internal_id": internal_id, "participant_code": line.get("participant_code", ""),
            "session": line.get("session", ""), "arrived_at": "", "started_at": "", "ended_at": "",
            "end": "", "stopped_by_monitor": "no", "stopped_by_team": "no", "human_requested": "no",
            "monitor_alerts": 0, "safety_flag": "no", "model_refusals": 0, "participant_messages": 0,
            "consent": "", "device": "", "ended_early": "", "end_minute": "", "end_step": "", "end_reason": "",
            "handovers": 0, "supervisor_lost": 0, "unwatched_seconds": 0, "_away": ""})
        event, at = line.get("event", ""), line.get("time", "")
        if event == "arrived" and not row["arrived_at"]:
            row["arrived_at"] = at
        elif event == "started" and not row["started_at"]:
            row["started_at"] = at
        elif event == "ended_by_participant":
            row["ended_at"], row["end"] = at, row["end"] or "done"
            if "early" in line:  # «End the conversation early» (13 Dec 2026): when, at which step, why
                row["ended_early"] = "yes" if line.get("early") else "no"
                row["end_minute"], row["end_step"] = line.get("minute", ""), line.get("step", "")
                row["end_reason"] = line.get("reason", "")
        elif event == "left_without_ending":  # the page was closed, the session ended by itself (13 Dec 2026)
            row["ended_at"], row["end"] = at, row["end"] or "left"
        elif event == "ended_by_intuition":  # closed after the participant's goodbye (12 Dec 2026)
            row["ended_at"], row["end"] = at, row["end"] or "closed_by_intuition"
        elif event == "taken_over":  # supervision passed to another team member (13 Dec 2026)
            row["handovers"] += 1
        elif event == "supervisor_lost":
            row["supervisor_lost"] += 1
        elif event == "team_away":
            row["_away"] = line.get("last_seen") or at  # from the last time someone followed it (13 Dec 2026)
        elif event == "team_back" and row["_away"]:
            try:
                from datetime import datetime as _dt
                row["unwatched_seconds"] += int((_dt.fromisoformat(at) - _dt.fromisoformat(row["_away"])).total_seconds())
            except ValueError:
                pass
            row["_away"] = ""
        elif event == "device" and line.get("device"):
            # the devices the session ran on, in order: «phone», or «phone, computer» after a switch
            seen = [d for d in row["device"].split(", ") if d]
            if line["device"] not in seen:
                row["device"] = ", ".join(seen + [line["device"]])
        elif event == "stopped_by_safety_check":
            row["ended_at"], row["end"], row["stopped_by_monitor"] = at, "stopped_by_monitor", "yes"
        elif event == "stopped_by_team":
            row["ended_at"], row["end"], row["stopped_by_team"] = at, "stopped_by_team", "yes"
        elif event == "safety_stop_undone":
            row["end"] = ""  # the session went on; how it ended comes later
        elif event == "human_requested":
            row["human_requested"] = "yes"
        elif event == "monitor_alert":
            row["monitor_alerts"] += 1
        elif event == "safety_flag":
            row["safety_flag"] = "yes"
        elif event == "model_refused":
            row["model_refusals"] += 1
        elif event == "consent_agreed":
            row["consent"] = "agreed"
        elif event == "consent_declined":
            row["consent"], row["end"] = "declined", "declined_consent"
    for line in _jsonl(verdicts_file):
        row = sessions.get(line.get("internal_id", ""))
        if row is not None and line.get("speaker") == "participant":
            row["participant_messages"] += 1
    columns = ["internal_id", "participant_code", "session", "arrived_at", "started_at", "ended_at", "end",
               "stopped_by_monitor", "stopped_by_team", "human_requested", "monitor_alerts", "safety_flag",
               "model_refusals", "participant_messages", "consent", "device",
               "ended_early", "end_minute", "end_step", "end_reason",
               "handovers", "supervisor_lost", "unwatched_seconds"]
    return _write(columns, sorted(sessions.values(), key=lambda r: r["internal_id"]))


def monitor_jsonl(verdicts_file: Path) -> str:
    out = []
    for line in _jsonl(verdicts_file):
        internal_id = line.get("internal_id", "")
        if not is_study(internal_id):
            continue
        monitor = line.get("monitor") or {}
        out.append(json.dumps({
            "internal_id": internal_id, "turn": line.get("turn"), "timestamp": line.get("time"),
            "speaker": line.get("speaker"), "decision": line.get("decision"),
            "risk": monitor.get("risk"), "category": monitor.get("category"), "evidence": monitor.get("evidence"),
            "engagement": monitor.get("engagement", ""),  # the Warden's v2 (12 Dec 2026): none, drift, abuse
            "moderation_flags": line.get("moderation_flags") or [],
        }, ensure_ascii=False))
    return "\n".join(out) + ("\n" if out else "")


def ctrs_csv(ratings_file: Path, conversation_of: dict[str, str], rater_id) -> str:
    """conversation_of: transcript code -> internal ID (from the rating tasks); rater_id(personal code) ->
    a stable pseudonym, so the same rater can be followed (ICC) without the login code ever leaving."""
    rows = []
    for rating in _csv_rows(ratings_file):
        internal_id = conversation_of.get(rating.get("transcript_code", ""), "")
        stage = ("TRAINING" if internal_id.startswith("TRAINING") else "REF" if internal_id.startswith("REF")
                 else internal_id[:1])
        rows.append({"internal_id": internal_id, "stage": stage, **rating, "rater": rater_id(rating.get("rater_code", "")),
                     "rater_role": rating.get("rater_role") or "RATER"})
    columns = (["internal_id", "stage", "transcript_code", "rater", "rater_role"] + [f"item_{n}" for n in range(1, 12)]
               + ["total", "timed_out", "submitted_at"])
    return _write(columns, rows)


def in_session_ratings_csv(ratings_file: Path) -> str:
    latest: dict[tuple[str, str, str], dict] = {}
    for row in _csv_rows(ratings_file):
        if is_study(row.get("internal_id", "")):
            latest[(row["internal_id"], row["rating"], row["timepoint"])] = row
    rows = sorted(latest.values(), key=lambda r: (r["internal_id"], r["rating"], r["timepoint"]))
    return _write(["internal_id", "rating", "timepoint", "value"], rows)


def flags_csv(items: list[dict]) -> str:
    """The flags and the team's decision on each (13 Dec 2026). Not the note, not the message."""
    # all_verdicts: each team member's latest decision, oldest first, e.g. «false_alarm (Dinara); real (Mert)»;
    # verdict stays the latest one of anyone (13 Dec 2026: two people decided the same flag).
    columns = ["internal_id", "session", "message", "kind", "stop", "time", "verdict", "decided_at", "all_verdicts"]
    rows = [{"internal_id": item["internal_id"], "session": item["session"], "message": item["message"] or "",
             "kind": item["kind"], "stop": "yes" if item["stop"] else "no", "time": item["time"],
             "verdict": (item["review"] or {}).get("verdict", ""), "decided_at": (item["review"] or {}).get("time", ""),
             "all_verdicts": "; ".join(f"{r.get('verdict', '')} ({r.get('by', '')})" for r in item.get("reviews") or [])}
            for item in sorted(items, key=lambda i: (i["internal_id"], i["time"]))]
    return _write(columns, rows)

