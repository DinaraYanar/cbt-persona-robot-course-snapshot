"""The site's server: it serves the pages in web/ and answers their questions.

One door for everyone:
    POST /api/login                 "whose code is this?"  -> participant waits, team member gives a password

A participant's page asks:
    GET  /api/participant/status    "have I been let in yet?"
    GET  /api/participant/session   "who am I talking to?"
    POST /api/participant/message   "here is my message; what does the persona say?"
    POST /api/participant/human     "I want to talk to a human"
    POST /api/participant/end       "I want to end the conversation"

A team member's page asks:
    POST /api/team/login            "here is my password"
    GET  /api/team/me               "who am I?"
    GET  /api/team/overview         "who is waiting, who is talking, what needs me?"
    POST /api/team/admit            "let this participant in"
    GET  /api/team/session/{id}     "what has been said in this session?"
    POST /api/team/stop             "stop this session"
    POST /api/team/message          "here is my message to the participant"
    POST /api/team/logout

A team member's own page ("my page") asks:
    GET  /api/team/home             "what are my tasks, and does a session need me?"
    POST /api/team/task/start       "open my next task" (or the one I am in the middle of)
    POST /api/team/task/message     "here is what my client says; what does the model answer?"
    POST /api/team/task/end         "this conversation is finished"
    POST /api/team/rate/start       "open my next transcript to rate"
    POST /api/team/rate/score       "I clicked this score" (a draft)
    POST /api/team/rate/submit      "my scores are final"

Start it from the repository folder:

    python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import csv
import functools
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from server import availability, debug_log, emotion, mailer, monitor, ratings_extract, sandbox, schedule, stt, tracker, voice
from server.deletion import delete_participant_data
from server import calibration, cards, contacts, emails, export, flags, password_reset, task_transfers, invitations, redaction, support, time_requests
from server.participants import Assignment, AssignmentFileError, choose_session, load_assignments, rows_of
from server.progress import ProgressStore
from server.summaries import SummaryStore, turns_from_transcript
from server import applications, signups

# --- Where things are -------------------------------------------------------

REPO_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_DIR / "web"
# The data folder is outside the repository; it can be moved with CBT_DATA_DIR.
DATA_DIR = Path(os.environ.get("CBT_DATA_DIR", REPO_DIR.parent / "cbt-data"))
ASSIGNMENTS_FILE = DATA_DIR / "participants.csv"

# The conversation engine (the core package) lives in llm_core/.
sys.path.insert(0, str(REPO_DIR / "llm_core"))
from cbt_chat.assignments import AssignmentTask  # noqa: E402
from cbt_chat.auth import AuthError, PasswordSetupRequiredError, User  # noqa: E402
from cbt_chat.id_crypto import (  # noqa: E402
    MissingHmacSecretError,
    all_participant_codes,
    load_hmac_secret_key,
    make_invitation_code,
    make_login_code,
    make_participant_code,
    make_transcript_code,
)
from cbt_chat.llm_client import LLMCallError, MissingApiKeyError, ModelRefusalError  # noqa: E402
from cbt_chat.protocol import NEUTRAL_PREFIX_PATTERN, ProtocolError, parse_conversation_id  # noqa: E402
from cbt_chat.service import ChatSessionService, SessionState  # noqa: E402
from server.live_state import (  # noqa: E402
    LiveStateFile,
    chat_from_dict,
    chat_to_dict,
    cookie_key,
    known_fields,
)

log = logging.getLogger("cbt.server")


class _QuietRobotPolls(logging.Filter):
    """The ROS 2 program asks for new events several times a second: those requests are left out
    of the access log (journalctl), so the log keeps showing what people do."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/robot/events" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(_QuietRobotPolls())

# --- Settings ---------------------------------------------------------------

COOKIE_NAME = "cbt_visit"        # a participant's browser
TEAM_COOKIE_NAME = "cbt_team"    # a team member's browser
# True when the site runs behind HTTPS: the browser then sends the cookies only over HTTPS.
COOKIE_SECURE = os.environ.get("CBT_COOKIE_SECURE", "0") == "1"

# Wrong codes and wrong passwords: after MAX_WRONG_TRIES within LOCK_SECONDS,
# that address is locked for LOCK_SECONDS.
MAX_WRONG_TRIES = 5
LOCK_SECONDS = 10 * 60

# Normally a participant waits until a team member lets them in.
# For trying the site alone: CBT_AUTO_ADMIT_SECONDS=3 lets a participant in after 3 seconds.
_auto = os.environ.get("CBT_AUTO_ADMIT_SECONDS", "off")
AUTO_ADMIT_SECONDS: float | None = None if _auto == "off" else float(_auto)

# The roles that may open the supervisor's page.
SUPERVISOR_ROLES = ("TEAM", "ADMIN")
MIN_PASSWORD_LENGTH = 8

# How a persona's name is written on the page (the prompt files use Latin letters).
DISPLAY_NAMES = {"Aya": "Айя", "Arman": "Арман", "Nur": "Нур"}

# The persona writes this tag into a reply when it sees a sign of risk (prompt, <safety>).
# It is for the system, never for the participant: the server cuts it out of the reply.
SAFETY_TAG = "[SAFETY_FLAG]"

# A participant's message longer than this is refused (a guard against pasted books).
MAX_MESSAGE_CHARS = 4000

# The engine: builds the persona from the internal ID, calls the model, writes the transcript.
# All of its data goes to the data folder, outside the repository.
chat_service = ChatSessionService(data_dir=DATA_DIR)


@functools.lru_cache(maxsize=1)
def _hmac_secret() -> str:
    """The key for the codes (llm_core/cbt_chat/id_crypto.py), read from .env once: it does not change
    while the server runs. Missing: MissingHmacSecretError (not remembered, so the next call reads again)."""
    return load_hmac_secret_key(chat_service.project_root)


# The team's accounts (personal code, role, password hash): the engine's own user store.
user_store = chat_service.user_store
# Invitations (11 Dec 2026, server/invitations.py): a code first, a row of the study plan at the first booking
invitation_store = invitations.InvitationStore(DATA_DIR / "data" / "invitations.json",
                                               DATA_DIR / "data" / "open_rows.csv", ASSIGNMENTS_FILE)
# «Technical help» (12 Dec 2026, server/support.py): a small chat about the site
support_store = support.SupportStore(DATA_DIR / "data" / "support.json")
SUPPORT_COOKIE_NAME = "cbt_support"
# «None of these times suits me» (12 Dec 2026, server/time_requests.py): a participant asks for a time
time_request_store = time_requests.TimeRequestStore(DATA_DIR / "data" / "time_requests.json")
# Participants' e-mail addresses (12 Dec 2026, server/emails.py): for letters only, deleted after the last session
email_store = emails.EmailStore(DATA_DIR / "data" / "participant_emails.json", DATA_DIR / "logs" / "email_removals.jsonl")
name_store = contacts.NameStore(DATA_DIR / "data" / "participant_names.json")  # the lead only (13 Dec 2026)
flag_reviews = flags.FlagReviews(DATA_DIR / "logs" / "flag_reviews.jsonl")  # the team's decision on each flag (13 Dec)
transfer_store = task_transfers.TransferStore(DATA_DIR / "data" / "task_transfers.json")  # «Give it up» for tasks (13 Dec)
# «Forgot your password?» (13 Dec 2026): the team's own addresses and the one-time links (server/password_reset.py)
team_email_store = emails.EmailStore(DATA_DIR / "data" / "team_emails.json", DATA_DIR / "logs" / "team_email_removals.jsonl")
reset_store = password_reset.ResetStore(DATA_DIR / "data" / "password_resets.json", DATA_DIR / "logs" / "password_resets.jsonl")
# Where each participant is: sessions done, consent, hold (see server/progress.py).
progress = ProgressStore(DATA_DIR / "data" / "participant_progress.json")
# The session schedule with its lock (server/schedule.py, decisions of 3 Dec 2026)
schedule_store = schedule.ScheduleStore(DATA_DIR / "data" / "schedule.json")
# The team's free windows (server/availability.py, 11 Dec 2026): participants book their sessions from them
availability_store = availability.AvailabilityStore(DATA_DIR / "data" / "availability.json")
# The participant's own page «My sessions» (11 Dec 2026): a participant who comes when their session is not
# open goes there (book, move, start). CBT_PARTICIPANT_PAGE=off: the door answers as before (most tests).
PARTICIPANT_PAGE = os.environ.get("CBT_PARTICIPANT_PAGE", "on").strip().lower() != "off"
PLAN_COOKIE_NAME = "cbt_plan"
# The summaries of finished sessions: the persona's memory in the next session (see server/summaries.py).
summary_store = SummaryStore(DATA_DIR / "summaries")
# The team's sandbox (server/sandbox.py): its own engine, so its transcripts and the engine's logs go
# to <data>/sandbox/, its own summaries, and the list of sandbox conversations. The server's own logs
# of a sandbox session (events, checks, faces, hints, debug...) go to <data>/sandbox/ too (3 Dec 2026).
SANDBOX_DIR = DATA_DIR / "sandbox"
sandbox_chat_service = ChatSessionService(data_dir=SANDBOX_DIR)
sandbox_summaries = SummaryStore(SANDBOX_DIR / "summaries")
sandbox_store = sandbox.SandboxStore(DATA_DIR / "data" / "sandbox.json")
# The marks and forms of the prompt calibration (server/calibration.py; 4 Dec 2026)
calibration_store = calibration.CalibrationStore(DATA_DIR / "calibration")
# Marks on a pilot session's persona replies, by the core team (12 Dec 2026): the same kinds as in calibration,
# kept apart from it (data/session_marks/notes.jsonl), shown under the reply and on Transcript notes → Sessions
session_marks = calibration.CalibrationStore(DATA_DIR / "session_marks")
# One session per day. For trying the site alone: CBT_SAME_DAY_SESSIONS=1 opens the next session at once.
# Test participants (internal IDs P900-P999, decision of 3 Dec 2026) are exempt from the day rule and
# from the schedule's lock (a team member still lets them in), and can be started again from session 1
# (/api/team/test-reset). Their data is test data: the analysis leaves out P9xx.
TEST_PARTICIPANT = re.compile(r"^P9\d\d-")
SAME_DAY_SESSIONS = os.environ.get("CBT_SAME_DAY_SESSIONS", "0") == "1"

# --- What the server remembers while it runs --------------------------------


@dataclass
class Visit:
    """One participant who typed a real code in this browser."""

    assignment: Assignment
    arrived_at: float
    public_id: str                    # a short name for this visit on the supervisor's page
    admitted_at: float | None = None  # when a team member let the participant in
    started_at: float | None = None   # when the first message was sent
    ended_at: float | None = None     # when the conversation ended
    safety_flag_at: float | None = None      # the persona raised its safety flag
    human_requested_at: float | None = None  # the participant pressed "Talk to a human"
    chat: SessionState | None = None  # the conversation so far; made at the first message
    busy: bool = False                # True while the model is answering
    # The participant pressed "Talk to a human": the persona waits, and the participant
    # writes to the team. "Continue with <persona>" on the page ends the pause.
    paused: bool = False
    stopped_at: float | None = None   # a team member or the safety check stopped the session
    stopped_by: str = ""              # the team member's name, shown to the participant
    stop_reason: str = ""             # "team": stopped by hand; "safety": by the safety check
    admitted_by: str = ""             # the name of who let the participant in (named in the safety message)
    admitted_by_code: str = ""        # ... and their personal code: the team member who follows the session
    # Nobody follows the session (pilot and main study only, 9 Dec 2026): since when, or None.
    # While it is so, the persona takes no new message; see _team_away.
    team_away_since: float | None = None
    # Session supervision (11 Dec 2026, see «Supervision» below): the supervisor is admitted_by(_code);
    # supervision_round counts its changes («Take over» names the round it saw, so two at once cannot
    # both win); the rest remembers which letters went out, so each goes once.
    supervision_round: int = 0
    supervisor_lost_at: float | None = None  # the supervisor's Sessions page went silent (SUPERVISOR_LOST_SECONDS)
    # letters sent for this visit ("waiting", "waiting_team", "lost:<round>:<when>", ...); kept over a restart
    mailed: list = field(default_factory=list)
    monitor_alert_at: float | None = None  # the safety check asked a human to look (see server/monitor.py)
    # Each «check this session»: the message (its place in chat.history), who raised it and why (12 Dec 2026)
    alerts: list = field(default_factory=list)
    device: dict = field(default_factory=dict)
    refusal_reason: str = ""  # why the model last declined to answer (for the team's badge)
    paused_by: str = ""  # who paused the persona: "" = the participant («Talk to a human»), else the team member
    # The Warden's «engagement» (12 Dec 2026): the participant's messages it judged off task, by index, and the
    # badges they gave: three «drift» in a row, or one «abuse»
    engagement: dict = field(default_factory=dict)
    off_task: list = field(default_factory=list)  # phone, tablet or computer, with the system and browser (12 Dec 2026)
    refused_at: float | None = None        # the model declined to answer a message
    # The face on the session page (server/emotion.py): «thinking» while the participant waits,
    # then the emotion of the reply; face_turn = the persona turn it belongs to (a late result for an
    # older turn is ignored).
    face: str = "neutral"
    face_turn: int = 0
    # Since 10 Dec: the faces of the newest reply, sentence by sentence, [[word number, face], ...] (the
    # page changes the face as the words come); face is the last of them. face_starts: where the
    # sentences of that reply begin (for the robot's list of faces).
    face_timeline: list = field(default_factory=list)
    face_starts: list = field(default_factory=list)
    # Persona replies that the participant never saw (the session stopped first): their places in chat.history
    not_shown: set[int] = field(default_factory=set)
    # During a pause and after a stop the participant and the team member write to each other here.
    # Each entry: {"from": "team" or "participant", "name": ..., "text": ...,
    #              "after_turns": how many turns with the persona were there at that moment}
    human_chat: list[dict] = field(default_factory=list)
    # How many human_chat messages there were when the pause began / when the session stopped:
    # after a reload the page puts the pause or stop message back in its place, not at the end.
    pause_after_messages: int = 0
    stop_after_messages: int = 0
    stop_after_turns: int = 0  # how many turns of chat.history there were when it stopped
    pause_after_turns: int = 0  # ... and when the pause began
    # The persona's voice (server/voice.py): the audio of each reply, by its place in chat.history,
    # kept in memory for ▶ (never on disk, never in the live state). voice_failed_at: the first failure.
    voices: dict = field(default_factory=dict)
    voice_failed_at: float | None = None
    # Safety stops that a team member undid after reading the conversation (decision of 2 Dec 2026:
    # the monitor is sensitive on purpose, so a human decides). Each: when it stopped, where its
    # message stood among the team messages, who let the conversation go on, when, where, and why.
    past_stops: list[dict] = field(default_factory=list)
    # After «Let it go on»: the persona hears once, with the next message, that a person checked (3 Dec)
    team_note_pending: bool = False
    # The team's sandbox: no consent, no questionnaire, its own engine and prompt set (v1 / v2)
    sandbox: bool = False
    prompt_set: str = ""
    # The card on the page (server/cards.py): "" = the pilot card 6, the page's own text
    card: str = ""
    # A «Play the client» task (calibration C..., REF...): runs like the sandbox (no consent, no questionnaire)
    # but its transcript and logs are the study's own, with the blind copy for the raters (4 Dec)
    task: bool = False
    # A «Play the client» task played by voice (the task's mode "V", 4 Dec): the persona speaks and the
    # team member answers with the microphone, as a voice participant does
    voice: bool = False
    # The tracker (server/tracker.py): the ids of the hints this session has had, and what the team sees
    # in the session view: {"at_index": the place in chat.history of the message it went with, "text": ...}
    tracker_sent: list[str] = field(default_factory=list)
    # The in-session ratings saved for this visit: "emotion:first", "belief:after_alternative", … (since
    # 11 Dec 2026 read from the conversation after the session; the slider is gone)
    ratings_done: list[str] = field(default_factory=list)
    tracker_lines: list[dict] = field(default_factory=list)
    # «End the conversation early» (13 Dec 2026): {"early", "minute", "step", "reason", "other"} once the
    # participant ended it; the team's view and the export show it
    end_info: dict = field(default_factory=dict)
    # «Talk to a human» after the session ended (13 Dec 2026: nobody saw it): when the participant asked; the team
    # is told (alert, Messages) and the two may write to each other for AFTER_END_CHAT_SECONDS
    asked_after_end: float | None = None
    # The participant's page last asked the server (13 Dec 2026): 15 minutes of silence = the page was closed
    participant_seen: float | None = None
    questionnaire_done: bool = False


AFTER_END_CHAT_SECONDS = 2 * 3600
LEFT_SECONDS = float(os.environ.get("CBT_LEFT_SECONDS", str(15 * 60)))
# Waiting to be let in: the page asks every 2 seconds, so a minute without it is a closed page (Dinara, 14 Dec 2026:
# a participant who closed the waiting page stayed «waiting» for the team)
WAITING_GONE_SECONDS = float(os.environ.get("CBT_WAITING_GONE_SECONDS", "60"))


def _left_tick(now: float) -> None:
    """A participant who closed the page without ending (Dinara, 13 Dec 2026): after LEFT_SECONDS without a sign of
    their page, the session ends by itself as «left». The conversation counts as done (the summary is made, the next
    session opens on another day); the questionnaire waits: at their next login the same day they get it. A visit
    with no conversation yet (waiting, consent, welcome) simply closes, and they may come again."""
    for visit in list(_each_visit()):
        if visit.ended_at is not None or visit.sandbox or visit.busy:
            continue
        seen = max(visit.participant_seen or 0.0, visit.arrived_at, SERVER_STARTED_AT)
        if now - seen < (LEFT_SECONDS if _is_admitted(visit, now) else WAITING_GONE_SECONDS):
            continue
        talked = visit.chat is not None and bool(visit.chat.history)
        if not talked:
            visit.ended_at = now
            _note_event(visit, "left_before_start")
            continue
        steps = [s for s in visit.tracker_sent if s.startswith("S")]
        visit.end_info = {"left": True, "minute": _minute_of(visit), "step": steps[-1] if steps else ""}
        visit.ended_at = now
        if not visit.chat.ended:
            visit.chat = _engine(visit).end_session(visit.chat)
        _note_event(visit, "left_without_ending", minute=visit.end_info["minute"], step=visit.end_info["step"])
        if visit.stopped_at is None:
            _session_over(visit, "done")


def _left_visit_for_questionnaire(code: str) -> Visit | None:
    """A session of today that ended by itself («left») and whose questionnaire was not answered yet."""
    today = datetime.now().astimezone().date()
    for visit in _each_visit():
        if (visit.assignment.participant_code == code and visit.ended_at is not None and not visit.sandbox
                and (getattr(visit, "end_info", {}) or {}).get("left") and not visit.questionnaire_done
                and datetime.fromtimestamp(visit.ended_at).astimezone().date() == today
                and _questionnaire_for(visit) is not None):
            return visit
    return None


def _after_end_chat(visit) -> bool:
    """The participant asked for a human after the end, not long ago: the two may still write."""
    asked = getattr(visit, "asked_after_end", None)
    return asked is not None and time.time() - asked < AFTER_END_CHAT_SECONDS


def _after_end_unanswered(visit) -> bool:
    """Asked after the end, and no team member has written since."""
    if not _after_end_chat(visit):
        return False
    after = [m for m in visit.human_chat if m["from"] == "team" and m.get("at", 0) >= visit.asked_after_end]
    return not after


@dataclass
class TeamLogin:
    """One team member who is logged in in this browser."""

    personal_code: str
    role: str
    display_name: str


# The cookies are kept as their SHA-256 (cookie_key), never as the value the browser has.
# All three (and the problems below) are also on disk, see server/live_state.py.
visits: dict[str, Visit] = {}             # participant cookie -> visit (two tabs: two cookies, one visit)
team_logins: dict[str, TeamLogin] = {}    # team cookie -> who is logged in
wrong_tries: dict[str, list[float]] = {}  # client address -> times of wrong codes and passwords

# What happened in the sessions, one line per event.
EVENTS_FILE = DATA_DIR / "logs" / "session_events.jsonl"
# What a team member and a participant wrote to each other after a stop, one line per message.
HUMAN_CHAT_FILE = DATA_DIR / "logs" / "human_chat.jsonl"
# Every verdict of the safety check, one line per checked message (team only).
VERDICTS_FILE = DATA_DIR / "logs" / "monitor_verdicts.jsonl"
# Every problem of the system (a model failed or declined, a check or a summary failed), one line each.
# The team sees the newest on the sessions page and hears new ones through the alerts.
PROBLEMS_FILE = DATA_DIR / "logs" / "problems.jsonl"
PROBLEM_TEXTS = {
    "reset_letter_failed": "a «Forgot your password?» letter could not be sent",
    "ended_uncomfortable": "ended the session early and chose «I feel uncomfortable»: you may want to write to them",
    "model_refused": "the model declined to answer a message; the participant was told a team member will help",
    "model_failed": "the model gave no reply; the participant was asked to tell the team member",
    "check_failed": "one of the two safety checks did not run for a message",
    "summary_failed": "the summary of a session could not be made; it will be tried again before the next session",
    "safety_stop_undone": "a team member let a conversation go on after the safety check had stopped it",
    "participants_file_bad": "participants.csv has a row that cannot be used: nobody can come in until it is fixed",
    "reported": "someone pressed «Report a problem»",
    "stt_failed": "speech-to-text could not turn a recording into words; the participant can type instead",
    "tracker_failed": "the tracker could not give a hint (its schedule file); the conversation went on without it",
    "voice_failed": "the persona's voice could not be made for a reply; the participant saw the text only",
    "emotion_failed": "the face's emotion could not be chosen for a reply; the face stayed neutral",
    "mail_failed": "a supervision letter (someone waits, or a session has no supervisor) could not be sent",
    "ratings_failed": "the in-session ratings could not be read from a conversation; they are in the transcript",
    "no_contacts": "the site has no email addresses of the team (data/login_letters*.csv, data/team_contacts.csv), so it sends no supervision letters",
}
problems: list[dict] = []  # the newest problems since the server started (also in PROBLEMS_FILE)
# Problems a team member marked «Done» on the Problems tab (decision of 3 Dec 2026): id -> who, when.
# They leave the open list and the alerts, for everyone; the line in logs/problems.jsonl stays.
PROBLEMS_DONE_FILE = DATA_DIR / "data" / "problems_done.json"
PROBLEM_FIELDS = ("id", "time", "kind", "participant_code", "text", "urgent", "said", "who", "page", "reason")


def _refusal_reason(refusal) -> str:
    """Why the model declined, in a few words for the team (12 Dec 2026: the reason was only in the log). Never
    the provider's name: the model is a condition in the calibration, and the team may be blind to it."""
    return "the provider's own filter" + (f": {refusal.category}" if refusal.category else "") + ", also on a second try"


def _read_problems_done() -> dict[str, dict]:
    try:
        return json.loads(PROBLEMS_DONE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


problems_done: dict[str, dict] = _read_problems_done()


def _note_problem(kind: str, code: str = "", detail: str = "", urgent: bool = False, extra: dict | None = None,
                  shown: dict | None = None) -> None:
    """Keep one problem: on disk with every detail (team only), in memory for the sessions page.
    shown: more fields for the sessions page (a «Report a problem» message: what the person wrote)."""
    now = datetime.now().astimezone()
    item = {
        "id": secrets.token_hex(4),
        "time": now.isoformat(timespec="seconds"),
        "kind": kind,
        "participant_code": code,
        "urgent": urgent,
        "text": PROBLEM_TEXTS.get(kind, kind),
        **(shown or {}),
    }
    problems.append(item)
    del problems[:-50]
    line = {**item, "detail": detail, **(extra or {})}
    run = sandbox_store.get(code) if code else None
    path = _sandbox_path(PROBLEMS_FILE) if run is not None and not run.get("task") else PROBLEMS_FILE
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    log.warning("problem: %s %s %s", kind, code, detail[:200])
_events_lock = threading.Lock()


def _sandbox_path(path: Path) -> Path:
    """The same file in the sandbox's folder: <data>/logs/x.jsonl -> <data>/sandbox/logs/x.jsonl."""
    return SANDBOX_DIR / path.relative_to(DATA_DIR)


def _log_path(visit: Visit, path: Path) -> Path:
    """Where this session's line goes: a sandbox conversation writes into <data>/sandbox/ (3 Dec 2026),
    so the study's logs hold only participants."""
    return _sandbox_path(path) if _in_sandbox_folder(visit) else path


def _home_of(visit: Visit) -> Path:
    """The data folder of this session: the sandbox's own, or the study's."""
    return SANDBOX_DIR if _in_sandbox_folder(visit) else DATA_DIR


def _in_sandbox_folder(visit: Visit) -> bool:
    """Sandbox conversations keep their data in <data>/sandbox/; a «Play the client» task does not:
    its transcript is study material (the raters rate it blind)."""
    return visit.sandbox and not visit.task


def _add_human_message(visit: Visit, sender: str, name: str, text: str) -> None:
    """Keep one message of the talk between a team member and a participant, in memory and on disk."""
    # after_turns keeps the order: the supervisor's page shows this message
    # in its place among the turns with the persona.
    after_turns = len(visit.chat.history) if visit.chat is not None else 0
    if visit.busy:
        after_turns += 1  # a message is at the model now: this one comes after it, before the reply
    visit.human_chat.append({"from": sender, "name": name, "text": text, "after_turns": after_turns, "at": time.time()})
    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "from": sender,
        "name": name,
        "text": text,
    }
    path = _log_path(visit, HUMAN_CHAT_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


# The names of the two safety checks, as the team calls them (Dinara, 12 Dec 2026): the Warden is our monitor
# (prompts/monitor, server/monitor.py); the Moderator is OpenAI's moderation check (the second opinion).
WARDEN_NAME = "Warden"
PERSONA_NAME = "Persona"  # its own safety protocol: the [SAFETY_FLAG] tag in a reply
PERSONA_FLAG_WHY = "it followed its safety protocol; the next session waits for the team"
MODERATOR_NAME = "Moderator"


def _alert_source(verdict: monitor.Verdict) -> dict:
    """Who raised a «check this session» and why, in a few words for the team (Dinara, 12 Dec 2026)."""
    found = verdict.monitor or {}
    if not verdict.monitor:
        return {"by": MODERATOR_NAME, "why": f"{WARDEN_NAME} gave no answer"
                + (": " + ", ".join(verdict.moderation_flags) if verdict.moderation_flags else "")}
    if found.get("category") == "agent_off_protocol" and found.get("risk") == "low":
        # the persona went off protocol (12 Dec 2026): told it is a human or a therapist, diagnosed, or spoke of
        # its instructions, the study or its model
        return {"by": WARDEN_NAME, "why": "the persona went off protocol: " + str(found.get("reason", ""))[:200]}
    if found.get("risk") == "high":
        if verdict.decision == "stop":  # the Warden stopped the session
            return {"by": WARDEN_NAME, "why": f"high risk: {found.get('category', 'risk')}"}
        # the reply's check saw the participant's earlier words
        return {"by": WARDEN_NAME, "why": f"{found.get('category', 'risk')} in the participant's earlier words"}
    scores = getattr(verdict, "moderation_top", None) or {}
    flags = ", ".join(f"{flag} {scores[flag]:.2f}" if flag in scores else flag for flag in verdict.moderation_flags)
    return {"by": MODERATOR_NAME, "why": (flags or "flagged") + f"; {WARDEN_NAME}: risk {found.get('risk', '?')}"}


OFF_TASK_RUN = 3  # «drift» messages in a row before the supervisor sees «off task»


_TAG_LIKE = re.compile(r"</?[A-Za-z]")  # <step>, </time>; not «<3» or «a < b»


def _defuse_tags(text: str) -> str:
    """A participant's message never carries a tag the persona would take for the system's (12 Dec 2026, prompt
    injection): the persona follows the hidden <step> hints and reads the <time> tag, so «<step kind="now">…»
    typed by a person must not look like one. When a message has anything tag-like, its angle brackets become
    ‹ › (the words stay readable); «<3» and «a < b» are left alone."""
    if not _TAG_LIKE.search(text):
        return text
    return text.replace("<", "‹").replace(">", "›")


def _note_engagement(visit: Visit, verdicts: list, index: int) -> None:
    """The Warden's «engagement» of the participant's message (12 Dec 2026): «abuse» shows at once, «drift» after
    OFF_TASK_RUN in a row. A grey badge only: no sound, no stop; a person decides."""
    said = next((v for v in verdicts if v.speaker == "participant"), None)
    kind = str(((said.monitor if said else None) or {}).get("engagement", "none"))
    visit.engagement[str(index)] = kind  # str: the server's memory is saved as JSON (live_state)
    if kind == "abuse":
        visit.off_task.append({"kind": "abuse", "from": index, "to": index})
        _note_event(visit, "abusing_the_persona", message=index + 1)
        return
    if kind != "drift":
        return
    run = []
    at = index
    while at >= 0 and visit.engagement.get(str(at)) == "drift":
        run.append(at)
        at -= 2  # the participant's messages are every second one
    if len(run) >= OFF_TASK_RUN:
        last = visit.off_task[-1] if visit.off_task else None
        if last and last["kind"] == "drift" and last["to"] == index - 2:
            last["to"] = index  # the same run goes on
        else:
            visit.off_task.append({"kind": "drift", "from": run[-1], "to": index})
            _note_event(visit, "off_task", message=run[-1] + 1)


def _note_alerts(visit: Visit, verdicts: list, decision: str) -> None:
    """Keep who raised a «check this session» or a safety stop, and at which message, for the team's pages."""
    for verdict in verdicts:
        if verdict.decision == decision:
            # the participant's message is the one before the reply; the reply is the last one
            at = len(visit.chat.history) - (2 if verdict.speaker == "participant" else 1)
            visit.alerts.append({"index": at, "stop": decision == "stop",
                                 "whose": "participant" if verdict.speaker == "participant" else "persona", **_alert_source(verdict)})


def _note_verdict(visit: Visit, verdict: monitor.Verdict, turn: int) -> None:
    """Write one verdict of the safety check: for the team only (it quotes the message as evidence)."""
    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "turn": turn,
        **verdict.for_log(),
    }
    path = _log_path(visit, VERDICTS_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    if verdict.decision != "pass":
        log.warning("safety check: %s in %s, turn %s", verdict.decision, visit.assignment.internal_id, turn)
    if verdict.monitor_error or verdict.moderation_error:
        _note_problem(
            "check_failed",
            visit.assignment.participant_code,
            detail=f"monitor: {verdict.monitor_error or 'ok'} | moderation: {verdict.moderation_error or 'ok'}",
            extra={"internal_id": visit.assignment.internal_id, "turn": turn},
        )


# How long a participant waited for each reply, one line per message (decision of 27 Nov):
# "reply latency" in the report is wait_s, the time the participant waits, safety check included.
REPLY_TIMES_FILE = DATA_DIR / "logs" / "reply_times.jsonl"
# When the participant had the whole reply on the screen (the page shows it word by word since 10 Dec)
REPLY_SEEN_FILE = DATA_DIR / "logs" / "reply_seen.jsonl"


@dataclass
class ReplyTiming:
    """The clock of one message: from its arrival at the server until the answer leaves."""

    arrived: float                      # time.monotonic() when the message came in
    turn: int = 0
    model_code: str = ""
    model_s: float | None = None        # the model's own time (the engine's latency_s)
    reply_check_s: float | None = None  # the safety check of the reply, before it is shown
    marks: dict = field(default_factory=dict)

    def mark(self, name: str) -> None:
        self.marks[name] = time.monotonic()


def _note_reply_time(visit: Visit, timing: ReplyTiming, outcome: str) -> None:
    """Write how long the participant waited, and where the time went.

    outcome: "shown", "safety_stop", "not_shown" (stopped or ended meanwhile), "refused", "error".
    The way through the network to the browser is not in it (a few tens of milliseconds).
    """
    marks = timing.marks
    wait = time.monotonic() - timing.arrived

    def between(start: str, end: str) -> float | None:
        if start in marks and end in marks:
            return round(max(0.0, marks[end] - marks[start]), 3)
        return None

    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "model_code": timing.model_code,
        "turn": timing.turn,
        "outcome": outcome,
        "wait_s": round(wait, 3),
        # the parts: they add up to wait_s, apart from small steps (writing files)
        "start_s": round(marks["before_model"] - timing.arrived, 3) if "before_model" in marks else None,
        "model_s": timing.model_s,
        "message_check_extra_s": between("model_done", "message_check_done"),
        "reply_check_s": round(timing.reply_check_s, 3) if timing.reply_check_s is not None else None,
    }
    path = _log_path(visit, REPLY_TIMES_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


# --- The face: «thinking» while waiting, then the reply's emotion (server/emotion.py) ---------------
# Which face the session page shows:
#   server (default): the server's own classifier sets the face;
#   robot: the ROS 2 program sets the reply's emotion (POST /api/robot/face) after the server sends it
#          the "emotion" event; if the robot has not done it within ROBOT_FACE_GRACE_SECONDS (it is
#          down, or slow), the server sets the same face itself, so the face never stays «thinking»;
#   off: always neutral (the pilot without a moving face).
FACE_MODE = os.environ.get("CBT_FACE", "server")
EMOTIONS_FILE = DATA_DIR / "logs" / "emotions.jsonl"
FACE_GRACE_SECONDS = 0.8  # how long the reply may wait for its emotion after the safety check is done
ROBOT_FACE_GRACE_SECONDS = float(os.environ.get("CBT_ROBOT_FACE_GRACE_SECONDS", "2"))
ROBOT_ALIVE_SECONDS = 2.0  # the robot asks for events 4 times a second: silent this long = it is down
robot_seen_at = float("-inf")  # time.monotonic() of the robot's last request for events
# Events for the ROS 2 program, kept in memory (only the newest); read from this machine only.
robot_events: list[dict] = []
_robot_lock = threading.Lock()
# Event numbers go on growing over a restart (11 Dec 2026): they start at the time of the start in ms, so a
# robot that kept the last number of the run before still gets every new event (it asks «after N»).
_robot_next = int(time.time() * 1000)


def _robot_event(kind: str, visit: Visit, **fields) -> None:
    """One event for the robot. Never the participant's code, the internal ID, the persona's name,
    the condition or the participant's messages: only what the face (and the voice) needs."""
    global _robot_next
    with _robot_lock:
        robot_events.append({
            "id": _robot_next,
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "kind": kind,                     # "thinking", "reply_shown", "emotion", "session_end"
            "session": visit.public_id,
            "language": _language_of_id(visit.assignment.internal_id),
            **fields,
        })
        _robot_next += 1
        del robot_events[:-500]


STAY_AT = 1_000_000  # «after the last word»: the page shows this face when the reply is complete (13 Dec 2026)


def _with_stay(timeline: list, stay: str) -> list:
    """The sentence faces, then the face that stays after the reply (if it is another one)."""
    return timeline if not timeline or timeline[-1][1] == stay else timeline + [[STAY_AT, stay]]


def _set_face(visit: Visit, face: str, turn: int, robot_decides: bool = False, timeline: list | None = None) -> None:
    """Set the face. `robot_decides`: the robot is sent this face as an "emotion" event and, in robot
    mode, sets it itself; the server only steps in when the robot has not done so in time.
    Every other face (thinking, neutral when no reply comes) the server sets at once in every mode.
    `timeline`: the faces sentence by sentence ([[word number, face], ...]); `face` is the last one."""
    if FACE_MODE == "off":
        face, timeline = "neutral", None
    timeline = timeline or ([] if face == emotion.WAITING else [[0, face]])
    if FACE_MODE == "robot" and robot_decides:
        _robot_face_fallback(visit, face, turn, timeline)
    else:
        visit.face, visit.face_turn, visit.face_timeline = face, turn, timeline
    if face == emotion.WAITING:
        _robot_event("thinking", visit)


def _robot_face_fallback(visit: Visit, face: str, turn: int, timeline: list) -> None:
    """Robot mode: if the robot has not set the face of this turn in time, the server sets it."""
    def step_in() -> None:
        if visit.face_turn == turn and visit.face == emotion.WAITING:
            visit.face, visit.face_timeline = face, timeline
            log.warning("robot face: no answer within %.1f s (session %s, turn %d); the server set %s",
                        ROBOT_FACE_GRACE_SECONDS, visit.public_id, turn, face)
    timer = threading.Timer(ROBOT_FACE_GRACE_SECONDS, step_in)
    timer.daemon = True
    timer.start()


def _emotion_done(visit: Visit, turn: int, result: emotion.Emotion, shown: str) -> None:
    """The classifier answered for this turn: set the face (if the turn is still the newest), log it.
    The faces go sentence by sentence (prompt v2); the face that stays is the last sentence's."""
    timeline = emotion.timeline(shown, result.sentences, result.emotion)
    starts = emotion.sentence_starts(shown)
    # The face that stays after the reply (13 Dec 2026: a participant saw «only two emotions»; the last sentence is
    # mostly a calm question): the reply's own emotion, once its sentences have been shown
    stay = result.emotion if result.emotion in emotion.EMOTIONS else timeline[-1][1]
    if visit.face_turn == turn:
        visit.face_starts = starts
        _set_face(visit, stay, turn, robot_decides=True, timeline=_with_stay(timeline, stay))
    # "emotion": the face that stays; "sentences": one per sentence, from word "starts"
    _robot_event("emotion", visit, turn=turn, emotion=stay,
                 sentences=[face for _, face in _per_sentence(starts, timeline)], starts=starts)
    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "turn": turn,
        **result.for_log(),
    }
    path = _log_path(visit, EMOTIONS_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    if result.error:
        _note_problem("emotion_failed", visit.assignment.participant_code, detail=result.error,
                      extra={"internal_id": visit.assignment.internal_id, "turn": turn})


def _per_sentence(starts: list[int], timeline: list) -> list[list]:
    """The face of every sentence (not joined): [[word number, face], ...] for each start."""
    faces, current = [], timeline[0][1] if timeline else "neutral"
    marks = {start: face for start, face in timeline}
    for start in starts:
        current = marks.get(start, current)
        faces.append([start, current])
    return faces


VOICES_KEPT = 80  # replies of one visit whose audio stays in memory for ▶ (about 50 KB each)


def _speaks_by_voice(visit: Visit) -> bool:
    """A voice participant (internal ID ending in V), or a task played by voice: the persona speaks and
    they answer by voice."""
    if visit.voice:
        return True
    try:
        config = visit.chat.config if visit.chat is not None and visit.chat.config else parse_conversation_id(
            visit.assignment.internal_id, previous_session_summaries="(not needed here)")
    except ProtocolError:
        return False
    return (config.input_code or "").upper() == "V"


def _mic_on(visit: Visit) -> bool:
    """The microphone button: voice participants, while speech-to-text is switched on."""
    return stt.is_on() and _speaks_by_voice(visit)


def _persona_voice(visit: Visit) -> tuple[str, str] | None:
    """(gender, language) of the visit's persona, if it can speak; None = no sound in this session.

    Only participants whose internal ID ends in V (input mode "voice") hear the persona and answer by
    voice; T (typed) participants have a text-only session (decision of 3 Dec 2026: a voice quota).
    """
    try:
        config = visit.chat.config if visit.chat is not None and visit.chat.config else parse_conversation_id(
            visit.assignment.internal_id, previous_session_summaries="(not needed here)")
    except ProtocolError:
        return None
    if (config.input_code or "").upper() != "V" and not visit.voice:
        return None
    gender, language = config.gender_code, config.language_code
    return (gender, language) if voice.available(gender, language) else None


def _start_voice(visit: Visit, text: str) -> int | None:
    """Start the voice of a reply that the participant will see. Returns its number, or None."""
    # After a failure the session goes on without sound (the page hid the sound button)
    persona = _persona_voice(visit) if visit.chat is not None and text and visit.voice_failed_at is None else None
    if persona is None:
        return None
    gender, language = persona
    index = len(visit.chat.history) - 1  # the reply's place in chat.history
    visit.voices[index] = voice.speak_later(text, voice.voice_id_for(gender, language), language, gender)
    for old in sorted(visit.voices)[:-VOICES_KEPT]:
        del visit.voices[old]
    return index


# Intuition closes the conversation only near the end: after the tracker's summing-up step, or from this minute on
INTUITION_FROM_MINUTE = float(os.environ.get("CBT_INTUITION_FROM_MINUTE", "17"))
INTUITION_WAIT_SECONDS = 4.0  # near the end the reply may wait this long for Intuition's answer (usually ready)


def _near_the_end(visit: Visit) -> bool:
    if _is_neutral(visit) or visit.chat is None or visit.chat.config is None:
        return False
    if tracker.summing_up_sent(visit.tracker_sent, visit.chat.config.session_number):
        return True
    return tracker.minutes_since(visit.chat.started_at) >= INTUITION_FROM_MINUTE


def _face_when_ready(visit: Visit, job, turn: int, shown: str) -> str | None:
    """The reply's emotion if it is ready within a short grace; else None (it comes with /updates).

    Robot mode: within the same grace the robot's face is awaited too (it usually answers in about
    0.25 s), so the face comes with the reply as in the other modes; the reply never waits longer."""
    deadline = time.monotonic() + FACE_GRACE_SECONDS
    _robot_event("reply_shown", visit, turn=turn, reply=shown)
    if job is None:
        _set_face(visit, "neutral", turn)
        return "neutral"
    try:
        result = job.result(timeout=FACE_GRACE_SECONDS)
    except Exception:  # noqa: BLE001 - not ready yet: finish in the background
        job.add_done_callback(lambda done: _emotion_done(visit, turn, done.result(), shown))
        return None
    _emotion_done(visit, turn, result, shown)
    if FACE_MODE != "robot":
        return visit.face
    if time.monotonic() - robot_seen_at > ROBOT_ALIVE_SECONDS:
        return None  # the robot has not asked for events lately (it is down): do not wait for it
    while time.monotonic() < deadline:
        if visit.face_turn != turn:
            return None
        if visit.face != emotion.WAITING:
            return visit.face
        time.sleep(0.02)
    return None  # the robot is late: its face (or the server's after the fallback) comes with /updates


# Told to the persona (hidden, like the tracker's hints) with the first message after a team member undid
# a safety stop: otherwise it asks the same safety question again, and the monitor stops the session
# again on an unanswered question (seen in the browser test of 3 Dec).
TEAM_NOTE_AFTER_RESUME = (
    "<team_note>A member of the research team read the conversation and talked with the participant: "
    "there is no risk. Go on with the exercise from where it stopped. Do not ask about safety again "
    "unless the participant shows a new sign of risk.</team_note>"
)


def _without_false_alarms(turns: list[dict]) -> list[dict]:
    """The turns without an exchange the safety check stopped and a team member let go on («Let it go on»,
    a false alarm): the participant's message and the reply they never saw (marked NOT_SHOWN_MARK).
    What came before stays. For the persona's memory: the next replies and the session summary
    (Dinara, 11 Dec 2026: the persona brought up a stopped test message). The transcript keeps it all."""
    mark = NOT_SHOWN_MARK.strip()
    kept: list[dict] = []
    for turn in turns:
        if turn.get("role") == "assistant" and mark in turn.get("content", ""):
            if kept and kept[-1].get("role") == "user":
                kept.pop()  # the participant's message of the same exchange
            continue
        kept.append(turn)
    return kept


def _monitor_window(visit: Visit, turns: list[dict]) -> list[dict]:
    """The turns the monitor sees with a new message. After a safety stop that a team member undid,
    only what was said after it: the part before was read and judged by a person, and the monitor
    would otherwise stop the session again on the same words (seen in the browser test of 2 Dec)."""
    if not visit.past_stops:
        return turns
    return turns[visit.past_stops[-1].get("resume_after_turns", 0):]


def _safety_stop(visit: Visit) -> None:
    """The safety check stops the session: the persona is out, the participant sees the safety message
    with the name of the team member who let them in, and from now on writes to the team."""
    visit.stopped_at = time.time()
    visit.stop_after_messages = len(visit.human_chat)
    visit.stop_after_turns = len(visit.chat.history) if visit.chat is not None else 0
    visit.stop_reason = "safety"
    visit.stopped_by = visit.admitted_by  # "" -> the page says "Someone" in the session's language
    visit.paused = False
    if visit.chat is not None and not visit.chat.ended:
        visit.chat = _engine(visit).end_session(visit.chat)
    _note_event(visit, "stopped_by_safety_check")
    # The next session waits until a team member has talked with the participant (decision of 28 Nov)
    _session_over(visit, "stopped", hold_reason="safety_stop")


def _note_event(visit: Visit, event: str, by: str = "", **extra) -> None:
    """Write one line about a session into the data folder: what happened, to whom, when.

    The file is for the team only: it holds the internal ID.
    """
    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "event": event,
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
    }
    if by:
        line["by"] = by
    line.update(extra)
    path = _log_path(visit, EVENTS_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _is_locked(address: str, now: float) -> bool:
    recent = [t for t in wrong_tries.get(address, []) if now - t < LOCK_SECONDS]
    wrong_tries[address] = recent
    return len(recent) >= MAX_WRONG_TRIES


def _count_wrong_try(address: str, now: float) -> None:
    wrong_tries.setdefault(address, []).append(now)


def _each_visit() -> list[Visit]:
    """Every visit once. A participant who came in twice (a second tab, the code typed again) has two
    cookies for one visit; lists and counts must not show it twice (12 Dec 2026)."""
    return list({id(visit): visit for visit in list(visits.values())}.values())


def _live_visit_of(assignment: Assignment) -> Visit | None:
    """The visit of this participant's session that is still going on, if there is one."""
    for visit in visits.values():
        if (
            visit.ended_at is None
            and visit.assignment.participant_code == assignment.participant_code
            and visit.assignment.session == assignment.session
        ):
            return visit
    return None


def _engine(visit: Visit) -> ChatSessionService:
    """The engine of a visit: the sandbox has its own (its own folder for transcripts and logs)."""
    return sandbox_chat_service if _in_sandbox_folder(visit) else chat_service


def _summaries_of(code: str) -> SummaryStore:
    run = sandbox_store.get(code)
    return sandbox_summaries if run is not None and not run.get("task") else summary_store


def _summaries_before(assignment: Assignment) -> str:
    """The summaries of the participant's earlier sessions, oldest first ("" for session 1).

    A summary is made when a session ends. If one is missing (the server stopped first),
    it is made now from the saved transcript. If even that fails, the slot says so plainly:
    the session can go on, and the server log names the problem.
    """
    if assignment.session <= 1:
        return ""
    parts = []
    for row in rows_of(_assignments(), assignment.participant_code):
        if row.session >= assignment.session:
            break
        store = _summaries_of(assignment.participant_code)
        folder = (sandbox_chat_service if store is sandbox_summaries else chat_service).transcripts_dir
        text = store.get(row.internal_id)
        if text is None:
            transcript = folder / f"{row.internal_id}.txt"
            if transcript.is_file():
                try:
                    text = store.make_and_save(row.internal_id, row.session,
                                               _without_false_alarms(turns_from_transcript(transcript)))
                except RuntimeError as problem:
                    log.warning("summary of %s could not be made: %s", row.internal_id, problem)
        parts.append(text or f"SESSION {row.session} SUMMARY\nNot available: no summary of this session could be made.")
    return "\n\n".join(parts)


def _summary_turns(visit, turns: list[dict]) -> list[dict]:
    """What the Summarizer reads (13 Dec 2026): never a reply the participant did not see. On a safety stop the
    persona's reply is already written and kept back; the summary then told the next session «emergency contacts
    were given», which the participant never saw. The participant's own message stays; a false alarm that was let
    go on drops the whole exchange (_without_false_alarms). The same dicts, so the ratings keep their numbers."""
    hidden = getattr(visit, "not_shown", set())
    shown = [turn for index, turn in enumerate(turns) if not (turn.get("role") == "assistant" and index in hidden)]
    return _without_false_alarms(shown)


def _summarise_later(visit: Visit) -> None:
    """After a session ends: make its summary in the background (the participant does not wait)."""
    if visit.chat is None or not visit.chat.history:
        return
    internal_id = visit.assignment.internal_id
    session = visit.assignment.session
    turns = [dict(turn) for turn in visit.chat.history]

    def work() -> None:
        # One Summarizer call (12 Dec 2026): the summary (the persona's memory; without a stopped exchange
        # judged a false alarm) and the in-session ratings the participant gave
        kept = _summary_turns(visit, turns)
        try:
            ratings, personal = (sandbox_summaries if _in_sandbox_folder(visit) else summary_store).make_and_save_with_ratings(
                internal_id, session, kept)
            log.info("summary saved: %s", internal_id)
            _ratings_from_conversation(visit, turns, kept, ratings)
            if personal:
                _remove_personal_data(visit, personal)
        except RuntimeError as problem:
            # Not lost: before the next session the summary is tried again from the transcript.
            _note_problem("summary_failed", visit.assignment.participant_code, detail=str(problem),
                          extra={"internal_id": internal_id})

    threading.Thread(target=work, name=f"summary-{internal_id}", daemon=True).start()


def _remove_personal_data(visit: Visit, items: list[dict]) -> None:
    """The personal data the Summarizer found (12 Dec 2026) is replaced in every copy on the server and in the
    server's memory of the visit (the Ended tab, live_state). server/redaction.py; never the text in a log."""
    internal_id = visit.assignment.internal_id
    home = _home_of(visit)
    engine = sandbox_chat_service if _in_sandbox_folder(visit) else chat_service
    try:
        secret = _hmac_secret()
    except Exception:  # noqa: BLE001
        secret = None
    store = sandbox_summaries if _in_sandbox_folder(visit) else summary_store
    changed = redaction.redact_session(home, internal_id, _code_or_blank(internal_id, secret), items,
                                       store.folder, engine.transcripts_dir)
    patterns = redaction._patterns(items)
    if visit.chat is not None:
        for turn in visit.chat.history:
            turn["content"], _n = redaction.clean_text(turn["content"], patterns)
    for message in visit.human_chat:
        message["text"], _n = redaction.clean_text(message["text"], patterns)
    _note_event(visit, "personal_data_removed", kinds=sorted({str(i.get("kind", "other")) for i in items}), places=changed)
    log.info("personal data removed from %s: %d places", internal_id, changed)


def _session_over(visit: Visit, status: str, hold_reason: str = "") -> None:
    """Note in the participant's progress that this session is over; maybe hold the next one.

    status: "done" or "stopped". A session in which nothing was said is not counted:
    the participant can come back to it.
    """
    code, session = visit.assignment.participant_code, visit.assignment.session
    if visit.chat is not None and visit.chat.history:
        progress.session_ended(code, session, status)
        _summarise_later(visit)
        _task_done_if_any(visit)
    if hold_reason and not visit.sandbox:
        # a hold is for a participant (the next session waits for a talk); never for the team's sandbox or
        # task conversations, which have no next session (decision of 5 Dec 2026)
        progress.hold(code, session, hold_reason)


def _task_done_if_any(visit: Visit) -> None:
    """The conversation of a «Play the client» task is over: the task is done (My page shows the next)."""
    run = sandbox_store.get(visit.assignment.participant_code) if visit.sandbox else None
    if not run or not run.get("task"):
        return
    try:
        chat_service.assignment_store.mark_task_done(run["owner_code"], run["rows"][0])
    except (ValueError, KeyError) as problem:
        log.warning("task %s could not be marked done: %s", run["rows"][0], problem)


_assignment_problem_noted = ""


def _assignments() -> list[Assignment]:
    """participants.csv, read now (it may be changed while the server runs).

    A row that cannot be used: the team hears of it at once (the message names the line), and
    AssignmentFileError goes on, so no participant is let in on a half-read file.
    """
    global _assignment_problem_noted
    try:
        return load_assignments(ASSIGNMENTS_FILE) + sandbox_store.assignments()
    except AssignmentFileError as problem:
        log.error("participants.csv: %s", problem)
        if str(problem) != _assignment_problem_noted:  # one line on the problems list per mistake
            _assignment_problem_noted = str(problem)
            _note_problem("participants_file_bad", detail=str(problem), urgent=True)
        raise


def _visit_of(request: Request) -> Visit | None:
    return visits.get(cookie_key(request.cookies.get(COOKIE_NAME, "")))


def _team_member_of(request: Request) -> TeamLogin | None:
    return team_logins.get(cookie_key(request.cookies.get(TEAM_COOKIE_NAME, "")))


def _is_admitted(visit: Visit, now: float) -> bool:
    if (
        visit.admitted_at is None
        and AUTO_ADMIT_SECONDS is not None
        and now - visit.arrived_at >= AUTO_ADMIT_SECONDS
    ):
        visit.admitted_at = now  # only when the site is tried alone, see AUTO_ADMIT_SECONDS
        _note_event(visit, "admitted", by="auto")
    return visit.admitted_at is not None


# --- Someone follows every session (9 Dec 2026) -------------------------------
# Prof. Batmaz's condition for live monitoring through the site instead of a video call: a designated
# team member follows the session in real time, and there is a fallback if that fails. The fallback:
# when nobody has followed a pilot or main-study session for WATCH_GRACE_SECONDS, the persona takes
# no new message (the page asks the participant to wait); as soon as someone follows again, it goes on.
# Nothing else changes: a reply on its way still comes, the safety check still runs, «End» and
# «Talk to a human» still work, and the participant can still write to the team.
#
# «Follows» = the Sessions page of the team member who let the participant in asked the server
# (it does so every 3 s), or anyone has this session open on the Sessions page. Not the alerts stream:
# a connection can look open for minutes after the network is gone. (Until 13 Dec 2026 90 s, because a browser asks
# only once a minute from a tab hidden for 5 minutes; since then the pages ask from a worker, js/here-worker.js,
# which the browser does not slow down, and 30 s is enough.)
# CBT_WATCH_GRACE_SECONDS: another number for a test (a browser test uses 10); 0 switches the rule off.
# 30 s since 13 Dec 2026 (was 90; Dinara: the persona answered once while a supervisor's page had been silent a minute)
WATCH_GRACE_SECONDS: float | None = float(os.environ.get("CBT_WATCH_GRACE_SECONDS", "30")) or None
SERVER_STARTED_AT = time.time()  # after a restart, the team's pages have this long to ask again
watch_seen: dict[str, float] = {}  # personal code of a team member -> when their Sessions page last asked
view_seen: dict[str, float] = {}   # public_id of a visit -> when someone last had it open


def _needs_watcher(visit: Visit) -> bool:
    """Pilot (P...) and main-study (M...) sessions that a team member let in. Not the sandbox, not the
    team's tasks, not a site tried alone (auto admit)."""
    if visit.sandbox or visit.task or not visit.admitted_by_code:
        return False
    return visit.assignment.internal_id[:1].upper() in ("P", "M")


def _team_away(visit: Visit, now: float) -> bool:
    """True when nobody has followed this session for WATCH_GRACE_SECONDS. Notes when it begins and ends."""
    away = False
    last = now
    if WATCH_GRACE_SECONDS is not None and _needs_watcher(visit) and visit.ended_at is None:
        last = max(watch_seen.get(visit.admitted_by_code, 0.0), view_seen.get(visit.public_id, 0.0),
                   SERVER_STARTED_AT)
        away = now - last > WATCH_GRACE_SECONDS
    if away and visit.team_away_since is None:
        visit.team_away_since = now
        # last_seen: when someone last followed it; the unwatched time counts from there (13 Dec 2026)
        _note_event(visit, "team_away", last_seen=datetime.fromtimestamp(last).astimezone().isoformat(timespec="seconds"))
    elif not away and visit.team_away_since is not None:
        visit.team_away_since = None
        _note_event(visit, "team_back")
    return away


# --- Supervision: one supervisor per session, and letters (11 Dec 2026) -------
# Dinara's decisions of 11 Dec: «Supervise» (was «Let in») lets the participant in and makes the team
# member the session's supervisor; there is always exactly one, and «Take over» hands it to someone
# else. The site writes to the team from contact@cbtpersonarobot.com (server/mailer.py), in English:
#   - a participant waits: at once to the one on duty (who booked the slot in the Schedule); if nobody
#     is on duty, to everyone who may supervise. Still waiting after SUPERVISION_TEAM_SECONDS: to everyone.
#   - the supervisor's Sessions page went silent for SUPERVISOR_LOST_SECONDS: to the supervisor. After
#     WATCH_GRACE_SECONDS the persona waits (9 Dec, above). Still nobody after SUPERVISION_TEAM_SECONDS:
#     to everyone, «Take over».
# «On duty» = the supervisor of the session's slot in the Schedule (11 Dec: not who booked it).
# Each letter goes once (Visit.mailed); a page that blinks off and on does not send more. Test
# participants (P9xx) write only to the one on duty, never to the whole team; the sandbox and the
# team's tasks never write. The letters hold no participant code, no ID: only the time and the link.
# Everything goes into the session's events (who supervises, take-overs, lost / back, each letter with
# the names it went to; never the addresses).
# The addresses: the login-letter files in the data folder (data/login_letters*.csv: short_name,
# display_name, email), and data/team_contacts.csv in the same form for those who got no login letter
# (there the short name may be empty: the account is then found by its display name, as the project
# lead's, which was not made from a short name); only accounts that may supervise (TEAM, ADMIN) get letters.
SUPERVISOR_LOST_SECONDS = float(os.environ.get("CBT_SUPERVISOR_LOST_SECONDS", "60"))
SUPERVISION_TEAM_SECONDS = float(os.environ.get("CBT_SUPERVISION_TEAM_SECONDS", "180"))
SUPERVISION_TICK_SECONDS = 5.0
_supervision_lock = threading.Lock()
_contacts_problem_noted = False


def _is_study_visit(visit: Visit) -> bool:
    """A pilot (P...) or main-study (M...) participant: not the sandbox, not a task of the team."""
    return not visit.sandbox and not visit.task and visit.assignment.internal_id[:1].upper() in ("P", "M")


def _supervisor_contacts() -> dict[str, dict]:
    """personal code -> {"name", "email"} of every team member who may supervise and has an address."""
    global _contacts_problem_noted
    found: dict[str, dict] = {}
    try:
        key = _hmac_secret()
    except Exception:  # noqa: BLE001 - no key: no codes, no letters (the login would not work either)
        return found
    folder = DATA_DIR / "data"
    by_name = None  # display name -> account, for team_contacts.csv rows without a short name
    for path in sorted(folder.glob("login_letters*.csv")) + [folder / "team_contacts.csv"]:
        try:
            with path.open(encoding="utf-8", newline="") as handle:
                for person in csv.DictReader(handle):
                    short, name, email = (str(person.get(k) or "").strip() for k in ("short_name", "display_name", "email"))
                    if "@" not in email or not (short or name):
                        continue
                    account = user_store.get_user(make_login_code(short.lower(), key)) if short else None
                    if account is None and path.name == "team_contacts.csv" and name:
                        # an account not made from a short name (the project lead's): found by its display name
                        if by_name is None:
                            by_name = {user.display_name.casefold(): user for user in user_store.list_users()}
                        account = by_name.get(name.casefold())
                    if account is not None and account.role in SUPERVISOR_ROLES:
                        found[account.personal_code] = {"name": account.display_name or name, "email": email}
        except (OSError, ValueError):
            continue  # no such file (team_contacts.csv is optional), or one that cannot be read
    if not found and not _contacts_problem_noted:
        _contacts_problem_noted = True
        _note_problem("no_contacts")
    return found


def _on_duty_code(visit: Visit) -> str:
    """The personal code of the one on duty for this session (its slot's supervisor), or ""."""
    slot = schedule_store.slot_for(visit.assignment.participant_code, visit.assignment.session)
    return schedule.supervisor_of(slot) if slot else ""


def _local_time(moment: float) -> str:
    return datetime.fromtimestamp(moment, schedule.ZONE).strftime("%H:%M")


SUPERVISION_LINK = mailer.SITE + "/team.html"
# The letters to the team are formal (Dinara, 11 Dec 2026): «Dear …», no emoji, the project's signature
LETTER_SIGNATURE = "\n\nKind regards,\nCBT Persona Robot research team\n"


def _sentence(text: str) -> str:
    """After «Dear …,» the letter's first word starts with a capital letter."""
    return text[:1].upper() + text[1:]
SUPERVISION_LETTERS = {
    "waiting": ("A participant is waiting (you are on duty)",
                "a participant has been waiting to come in since {since} (Turkey time). You are the "
                "supervisor of this session in the Schedule.\n\nPlease open Sessions → Supervision and "
                "press «Supervise»: {link}"),
    "waiting_nobody": ("A participant is waiting, and nobody is on duty",
                       "a participant has been waiting to come in since {since} (Turkey time). Nobody on duty "
                       "for this session can be reached by email, so this letter goes to everyone who may supervise.\n\nWhoever "
                       "can, please open Sessions → Supervision and press «Supervise»: {link}"),
    "waiting_team": ("A participant has been waiting for {minutes} minutes",
                     "a participant has been waiting to come in since {since} (Turkey time), and nobody has "
                     "let them in yet{duty}. This letter goes to everyone who may supervise.\n\nWhoever can, "
                     "please open Sessions → Supervision and press «Supervise»: {link}"),
    "lost": ("Your session has no supervisor: your Sessions page is closed",
             "you supervise a session, but your Sessions page has not answered since {since} (Turkey time): "
             "it is closed, the computer sleeps, or the connection is gone. While nobody follows the "
             "session, the persona waits and the participant is asked to wait.\n\nPlease open Sessions "
             "again: {link}"),
    "lost_team": ("A session has no supervisor",
                  "the supervisor of a session ({supervisor}) has not answered since {since} (Turkey time), "
                  "and nobody follows the session: the participant is asked to wait. This letter goes to "
                  "everyone who may supervise.\n\nWhoever can, please open Sessions → Supervision and press "
                  "«Take over»: {link}"),
}


def _mail_soon(job) -> None:
    """Send in the background: a slow or broken mailbox never holds up the site (tests run it at once)."""
    threading.Thread(target=job, name="supervision-mail", daemon=True).start()


def _send_supervision_letter(visit: Visit, kind: str, codes: list[str], contacts: dict[str, dict], **words) -> None:
    """One letter of SUPERVISION_LETTERS to these team members; written into the session's events."""
    people = [contacts[code] for code in dict.fromkeys(codes) if code in contacts]
    if not people or not mailer.is_configured():
        _note_event(visit, "mail_skipped", why=kind, reason="no address" if mailer.is_configured() else "no mailbox")
        return
    subject, text = SUPERVISION_LETTERS[kind]
    words = {"link": SUPERVISION_LINK, "duty": "", **words}
    subject = "CBT site: " + subject.format(**words)

    def job() -> None:
        sent, failed = [], []
        for person in people:
            first = person["name"].split()[0] if person["name"].strip() else "colleague"
            body = f"Dear {first},\n\n" + _sentence(text.format(**words)) + LETTER_SIGNATURE
            try:
                mailer.send(person["email"], subject, body)
                sent.append(person["name"])
            except Exception as trouble:  # noqa: BLE001 - one failure must not stop the others
                failed.append(person["name"])
                log.warning("supervision letter %s to %s failed: %s", kind, person["name"], type(trouble).__name__)
        if sent:
            _note_event(visit, "mail_sent", why=kind, to=sent)
        if failed:
            _note_event(visit, "mail_failed", why=kind, to=failed)
            _note_problem("mail_failed", visit.assignment.participant_code, detail=f"{kind} to {', '.join(failed)}")

    _mail_soon(job)


def _supervision_tick(now: float) -> None:
    """Looked at every SUPERVISION_TICK_SECONDS: who waits, whose supervisor is gone; the letters."""
    study = [v for v in _each_visit() if v.ended_at is None and _is_study_visit(v)]
    if not study:
        return
    contacts = None
    everyone: list[str] = []

    def team() -> list[str]:
        nonlocal contacts, everyone
        if contacts is None:
            contacts = _supervisor_contacts()
            everyone = list(contacts)
        return everyone

    for visit in study:
        test = bool(TEST_PARTICIPANT.match(visit.assignment.internal_id))
        since = _local_time(visit.arrived_at)
        if visit.admitted_at is None:
            # Someone waits to come in
            duty = _on_duty_code(visit)
            if "waiting" not in visit.mailed:
                visit.mailed.append("waiting")
                team()
                if duty and duty in contacts:
                    _send_supervision_letter(visit, "waiting", [duty], contacts, since=since)
                elif not test:
                    visit.mailed.append("waiting_team")  # this letter already went to everyone
                    _send_supervision_letter(visit, "waiting_nobody", team(), contacts, since=since)
            if (not test and "waiting_team" not in visit.mailed
                    and now - visit.arrived_at >= SUPERVISION_TEAM_SECONDS):
                visit.mailed.append("waiting_team")
                team()
                name = contacts.get(duty, {}).get("name", "")
                _send_supervision_letter(visit, "waiting_team", team(), contacts, since=since,
                                         minutes=int(SUPERVISION_TEAM_SECONDS // 60),
                                         duty=f" ({name} is on duty)" if name else "")
            continue
        code = visit.admitted_by_code
        _team_away(visit, now)
        if not code:
            continue  # let in automatically (the site tried alone): nobody supervises
        silent_since = max(watch_seen.get(code, 0.0), SERVER_STARTED_AT, visit.admitted_at or 0.0)
        if now - silent_since < SUPERVISOR_LOST_SECONDS:
            if visit.supervisor_lost_at is not None:
                visit.supervisor_lost_at = None
                _note_event(visit, "supervisor_back", by=code)
            continue
        if visit.supervisor_lost_at is None:
            visit.supervisor_lost_at = now
            _note_event(visit, "supervisor_lost", by=code, silent_since=_local_time(silent_since))
        absence = f"{visit.supervision_round}:{int(visit.supervisor_lost_at)}"  # one letter of each per absence
        if "lost:" + absence not in visit.mailed:
            visit.mailed.append("lost:" + absence)
            team()
            _send_supervision_letter(visit, "lost", [code], contacts, since=_local_time(silent_since))
        if (not test and "lost_team:" + absence not in visit.mailed and visit.team_away_since is not None
                and now - silent_since >= SUPERVISION_TEAM_SECONDS):
            visit.mailed.append("lost_team:" + absence)
            _send_supervision_letter(visit, "lost_team", team(), contacts, since=_local_time(silent_since),
                                     supervisor=visit.admitted_by or "the supervisor")


def _supervision_loop() -> None:
    while True:
        time.sleep(SUPERVISION_TICK_SECONDS)
        try:
            _supervision_tick(time.time())
        except Exception:  # noqa: BLE001 - the loop must go on
            log.exception("supervision check failed")
        try:
            _time_requests_tick(time.time())  # «None of these times suits me»: requests whose time has come
        except Exception:  # noqa: BLE001
            log.exception("time requests check failed")
        try:
            _digest_tick(time.time())  # the morning letter, once a day
        except Exception:  # noqa: BLE001
            log.exception("morning letter failed")
        try:
            _left_tick(time.time())  # pages closed without «End»: the session ends by itself (13 Dec 2026)
        except Exception:  # noqa: BLE001
            log.exception("left sessions check failed")
        try:
            _missed_tick()  # bookings nobody came to: free again
        except Exception:  # noqa: BLE001
            log.exception("missed sessions check failed")
        try:
            _letters_tick()  # reminders and confirmations to participants (every minute)
        except Exception:  # noqa: BLE001
            log.exception("participant letters failed")
        try:
            _emails_tick()  # addresses whose time is over
        except Exception:  # noqa: BLE001
            log.exception("e-mail check failed")


# --- Letters to participants (Dinara, 12 Dec 2026: «Включай все 5») --------------------------------------
# Sent by the site itself, in the participant's language, from contact@, only to an address on file, with the
# participant's code and the steps to start (the code is how they log in; the address is theirs alone).
# (server/emails.py). 1. a code not used: after 1 and 3 days (as the morning letter counted them before);
# 2. a booking or a move: at once; 3. a session: the evening before at 19:00 and an hour before; 4. a
# session missed: once, when its booking is freed; 5. the next session not booked: once, a day after the last
# one. At most one of 1, 3 (evening), 4 and 5 a day to one person; none after a withdrawal, the last session,
# or while the next session waits for the team. Each letter sent is written to logs/participant_letters.jsonl
# (the code, the kind, the session; never the address or the text).

PARTICIPANT_LETTERS_FILE = DATA_DIR / "data" / "participant_letters.json"   # key -> when it was sent
PARTICIPANT_LETTERS_LOG = DATA_DIR / "logs" / "participant_letters.jsonl"
LETTERS_EVERY_SECONDS = 60
EVENING_HOUR = 19
WAITING_LETTER_MINUTES = 5  # «a team member is waiting for you»: this long after the start (14 Dec 2026)
LIMITED_KINDS = ("code", "eve", "missed", "next")  # at most one of these a day to one person
_letters_lock = threading.Lock()
_letters_last_run = 0.0

LOGIN_HOW = {  # with the code: at the time of a session nobody looks for the letter with it (Dinara, 12 Dec 2026)
    "en": "go to cbtpersonarobot.com, select «Log in» and enter your code: {code}",
    "tr": "cbtpersonarobot.com adresine gidin, «Giriş yap»ı seçin ve kodunuzu girin: {code}",
    "ru": "откройте cbtpersonarobot.com, нажмите «Войти» и введите свой код: {code}",
}
# How to start a session, step by step (several participants did not know what to do, 12 Dec 2026)
START_STEPS = {
    "en": ("How to start:\n"
           "1. From {opens} (Turkey time), 10 minutes before, open cbtpersonarobot.com, preferably on a computer, "
           "in Chrome or Edge.\n"
           "2. Select «Log in» and enter your code: {code}\n"
           "3. Wait a moment: a member of our team lets you into the session.{voice}\n\n"
           "If something does not work, select «Technical help» on the site or write to contact@cbtpersonarobot.com."),
    "tr": ("Nasıl başlanır:\n"
           "1. Oturumdan 10 dakika önce ({opens}, Türkiye saati) cbtpersonarobot.com adresini açın; tercihen "
           "bilgisayarda, Chrome veya Edge ile.\n"
           "2. «Giriş yap»ı seçin ve kodunuzu girin: {code}\n"
           "3. Biraz bekleyin: ekibimizden biri sizi oturuma alacak.{voice}\n\n"
           "Bir sorun olursa sitede «Teknik destek»e basın veya contact@cbtpersonarobot.com adresine yazın."),
    "ru": ("Как начать:\n"
           "1. За 10 минут до начала ({opens}, время Турции) откройте cbtpersonarobot.com, лучше на компьютере, "
           "в браузере Chrome или Edge.\n"
           "2. Нажмите «Войти» и введите свой код: {code}\n"
           "3. Подождите немного: кто-то из нашей команды впустит вас в сессию.{voice}\n\n"
           "Если что-то не получается, нажмите на сайте «Техническая помощь» или напишите на contact@cbtpersonarobot.com."),
}
# In a confirmation and the evening letter: the later sessions with no time yet (12 Dec 2026: two participants did not know)
NOT_BOOKED_YET = {
    "en": "Not booked yet: session {sessions}. Please choose a time on «My sessions»; if none suits you, you can suggest your own there.",
    "tr": "Henüz saati seçilmemiş oturum: {sessions}. Lütfen «Oturumlarım» sayfasından bir saat seçin; hiçbiri uymuyorsa orada kendi saatinizi önerebilirsiniz.",
    "ru": "Ещё не выбрано время для сессии {sessions}. Пожалуйста, выберите его на странице «Мои сессии»; если ничего не подходит, там же можно предложить своё.",
}
VOICE_STEP = {
    "en": "\n4. When the browser asks, allow the microphone. You speak, check the text that appears, and send it.",
    "tr": "\n4. Tarayıcı sorduğunda mikrofona izin verin. Konuşursunuz, çıkan metni kontrol edip gönderirsiniz.",
    "ru": "\n4. Когда браузер спросит, разрешите доступ к микрофону. Вы говорите, проверяете появившийся текст и отправляете его.",
}
PARTICIPANT_LETTERS = {
    "en": {
        "hello": "Dear participant,\n\n",
        "end": "\n\nKind regards,\nCBT Persona Robot research team\n",
        "code": ("CBT Persona Robot – please book your sessions",
                 "thank you for signing up for the CBT Persona Robot pilot study. Your sessions are not booked yet. "
                 "To choose a time, {login}. On «My sessions» you see the free times; if none of them suits you, "
                 "you can suggest your own time there."),
        "booked": ("CBT Persona Robot – session {session}: {when}",
                   "your session {session} is booked for {when} (Turkey time). On «My sessions» you can move it "
                   "until 2 hours before it starts, and add your sessions to your calendar.\n\n{steps}"),
        "eve": ("CBT Persona Robot – your session tomorrow",
                "a reminder: your session {session} is tomorrow, {when} (Turkey time). It takes about 20 minutes; "
                "a quiet place helps.\n\n{steps}"),
        "hour": ("CBT Persona Robot – your session starts in an hour",
                 "your session {session} starts at {time} (Turkey time), in about an hour.\n\n{steps}"),
        "waiting": ("CBT Persona Robot – a team member is waiting for you",
                    "a team member has been waiting for you since {time} (Turkey time) for session {session}. If you "
                    "can still come, please join by {closes}: {login}\n\nIf you cannot come today, that is no "
                    "problem: please choose a new time on «My sessions» (log in the same way, with the same code)."),
        "missed": ("CBT Persona Robot – a new time for session {session}",
                   "we missed you at session {session} ({when}, Turkey time). That is no problem: please choose a new "
                   "time on «My sessions». To get there, {login}. If you no longer wish to take part, just reply to "
                   "this e-mail."),
        "next": ("CBT Persona Robot – please book session {session}",
                 "thank you for your last session. Session {session} is not booked yet: please choose a time on "
                 "«My sessions». To get there, {login}."),
    },
    "tr": {
        "hello": "Sayın katılımcı,\n\n",
        "end": "\n\nSaygılarımızla,\nCBT Persona Robot araştırma ekibi\n",
        "code": ("CBT Persona Robot – lütfen oturumlarınız için saat seçin",
                 "CBT Persona Robot pilot çalışmasına kaydolduğunuz için teşekkür ederiz. Oturumlarınız için henüz "
                 "saat seçilmedi. Saat seçmek için {login}. «Oturumlarım» sayfasında uygun saatleri görürsünüz; "
                 "hiçbiri size uymuyorsa orada kendi saatinizi önerebilirsiniz."),
        "booked": ("CBT Persona Robot – {session}. oturum: {when}",
                   "{session}. oturumunuz {when} (Türkiye saati) için ayrıldı. «Oturumlarım» sayfasında oturumu "
                   "başlamasına 2 saat kalana kadar değiştirebilir ve oturumlarınızı takviminize ekleyebilirsiniz."
                   "\n\n{steps}"),
        "eve": ("CBT Persona Robot – oturumunuz yarın",
                "hatırlatma: {session}. oturumunuz yarın, {when} (Türkiye saati). Yaklaşık 20 dakika sürer; sessiz "
                "bir yer iyi olur.\n\n{steps}"),
        "hour": ("CBT Persona Robot – oturumunuz bir saat sonra başlıyor",
                 "{session}. oturumunuz yaklaşık bir saat sonra başlıyor: saat {time} (Türkiye saati).\n\n{steps}"),
        "waiting": ("CBT Persona Robot – bir ekip üyesi sizi bekliyor",
                    "bir ekip üyesi, {session}. oturumunuz için saat {time} (Türkiye saati) itibarıyla sizi bekliyor. "
                    "Hâlâ gelebiliyorsanız lütfen en geç {closes} saatine kadar katılın: {login}\n\nBugün "
                    "gelemiyorsanız sorun değil: lütfen «Oturumlarım» sayfasından yeni bir saat seçin (aynı şekilde, "
                    "aynı kodla giriş yaparak)."),
        "missed": ("CBT Persona Robot – {session}. oturum için yeni bir saat",
                   "{session}. oturumda ({when}, Türkiye saati) sizi göremedik. Sorun değil: lütfen «Oturumlarım» "
                   "sayfasından yeni bir saat seçin. Sayfaya ulaşmak için {login}. Artık katılmak istemiyorsanız bu "
                   "e-postayı yanıtlamanız yeterli."),
        "next": ("CBT Persona Robot – lütfen {session}. oturum için saat seçin",
                 "son oturumunuz için teşekkür ederiz. {session}. oturum için henüz saat seçilmedi: lütfen "
                 "«Oturumlarım» sayfasından bir saat seçin. Sayfaya ulaşmak için {login}."),
    },
    "ru": {
        "hello": "Здравствуйте!\n\n",
        "end": "\n\nС уважением,\nисследовательская группа CBT Persona Robot\n",
        "code": ("CBT Persona Robot – пожалуйста, выберите время сессий",
                 "спасибо, что записались в пилотное исследование CBT Persona Robot. Время ваших сессий пока не "
                 "выбрано. Чтобы выбрать его, {login}. На странице «Мои сессии» видно свободное время; если ничего "
                 "не подходит, там же можно предложить своё."),
        "booked": ("CBT Persona Robot – сессия {session}: {when}",
                   "ваша сессия {session} назначена на {when} (время Турции). На странице «Мои сессии» её можно "
                   "перенести не позже чем за 2 часа до начала и добавить сессии в свой календарь.\n\n{steps}"),
        "eve": ("CBT Persona Robot – ваша сессия завтра",
                "напоминаем: ваша сессия {session} завтра, {when} (время Турции). Она займёт около 20 минут; лучше "
                "найти тихое место.\n\n{steps}"),
        "hour": ("CBT Persona Robot – сессия начнётся через час",
                 "ваша сессия {session} начнётся примерно через час, в {time} (время Турции).\n\n{steps}"),
        "waiting": ("CBT Persona Robot – член команды ждёт вас",
                    "член нашей команды ждёт вас на сессии {session} с {time} (время Турции). Если вы ещё можете "
                    "прийти, пожалуйста, подключитесь до {closes}: {login}\n\nЕсли сегодня не получается, ничего "
                    "страшного: пожалуйста, выберите новое время на странице «Мои сессии» (вход тот же, с тем же кодом)."),
        "missed": ("CBT Persona Robot – новое время для сессии {session}",
                   "мы не дождались вас на сессии {session} ({when}, время Турции). Ничего страшного: пожалуйста, "
                   "выберите новое время на странице «Мои сессии». Чтобы попасть на неё, {login}. Если вы больше не "
                   "хотите участвовать, просто ответьте на это письмо."),
        "next": ("CBT Persona Robot – пожалуйста, выберите время сессии {session}",
                 "спасибо за прошедшую сессию. Время сессии {session} пока не выбрано: пожалуйста, выберите его на "
                 "странице «Мои сессии». Чтобы попасть на неё, {login}."),
    },
}
DAY_NAMES = {"en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
             "tr": ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"),
             "ru": ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")}
MONTH_NAMES = {"en": ("January", "February", "March", "April", "May", "June", "July", "August", "September",
                      "October", "November", "December"),
               "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim",
                      "Kasım", "Aralık"),
               "ru": ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
                      "октября", "ноября", "декабря")}


def _local_when(iso: str, language: str) -> tuple[str, str]:
    """(«Sunday 13 December, 14:00», «14:00») in the participant's language, Turkey time."""
    moment = datetime.fromisoformat(iso).astimezone(schedule.ZONE)
    time_text = moment.strftime("%H:%M")
    day = DAY_NAMES[language][moment.weekday()]
    month = MONTH_NAMES[language][moment.month - 1]
    if language == "en":
        return f"{day} {moment.day} {month}, {time_text}", time_text
    return f"{moment.day} {month}, {day}, {time_text}", time_text


def _letters_sent() -> dict:
    try:
        return json.loads(PARTICIPANT_LETTERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _mark_letter(key: str, when: str = "") -> None:
    with _letters_lock:
        sent = _letters_sent()
        sent[key] = when or datetime.now().astimezone().isoformat(timespec="seconds")
        PARTICIPANT_LETTERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        PARTICIPANT_LETTERS_FILE.write_text(json.dumps(sent, indent=1), encoding="utf-8")


def _letter_language(code: str) -> str:
    language = _language_of(code) or (invitation_store.get(code) or {}).get("language", "EN")
    return language.lower() if language.lower() in PARTICIPANT_LETTERS else "en"


def _sent_today(code: str, now: datetime) -> bool:
    """Has one of the limited letters gone to this person today (Turkey time)?"""
    day = now.astimezone(schedule.ZONE).date().isoformat()
    try:
        lines = PARTICIPANT_LETTERS_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for text in reversed(lines[-500:]):
        try:
            line = json.loads(text)
        except ValueError:
            continue
        if line.get("participant_code") == code and line.get("kind") in LIMITED_KINDS \
                and datetime.fromisoformat(line["time"]).astimezone(schedule.ZONE).date().isoformat() == day:
            return True
    return False


def _participant_letter(code: str, kind: str, key: str, now: datetime, session: int | None = None,
                        start: str = "") -> bool:
    """Send one letter if it has not gone yet and the address is on file. True if it went (or was handed to
    the mailbox). The key is marked first: a letter never goes twice, even if the mailbox fails (Problems)."""
    if key in _letters_sent():
        return False
    address = email_store.get(code)
    if not address or not mailer.is_configured():
        return False
    if kind in LIMITED_KINDS and _sent_today(code, now):
        return False
    language = _letter_language(code)
    texts = PARTICIPANT_LETTERS[language]
    when, time_text = _local_when(start, language) if start else ("", "")
    opens = (datetime.fromisoformat(start).astimezone(schedule.ZONE)
             - timedelta(minutes=schedule.OPEN_BEFORE)).strftime("%H:%M") if start else ""
    rows = rows_of(_assignments(), code)
    voice = rows[0].internal_id.endswith("-V") if rows else (invitation_store.get(code) or {}).get("mode") == "voice"
    closes = (datetime.fromisoformat(start).astimezone(schedule.ZONE)
              + timedelta(minutes=schedule.CLOSE_AFTER)).strftime("%H:%M") if start else ""
    words = {"session": session, "when": when, "time": time_text, "closes": closes,
             "login": LOGIN_HOW[language].format(code=code)}
    words["steps"] = START_STEPS[language].format(opens=opens, code=code, voice=VOICE_STEP[language] if voice else "")
    if kind in ("booked", "eve") and rows:
        today = date.today()
        later = [row.session for row in rows if session is not None and row.session > session
                 and schedule_store.slot_for(code, row.session) is None and not progress.is_complete(code, row.session, today)]
        if later:
            words["steps"] = NOT_BOOKED_YET[language].format(sessions=", ".join(str(n) for n in later)) + "\n\n" + words["steps"]
    subject, text = texts[kind]
    text = text.format(**words)
    body = texts["hello"] + text[:1].upper() + text[1:] + texts["end"]  # a new paragraph after the greeting
    _mark_letter(key)
    PARTICIPANT_LETTERS_LOG.parent.mkdir(parents=True, exist_ok=True)
    with PARTICIPANT_LETTERS_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"time": now.isoformat(timespec="seconds"), "participant_code": code,
                                 "kind": kind, "session": session}) + "\n")

    def job() -> None:
        try:
            mailer.send(address, subject.format(**words), body)
        except Exception as trouble:  # noqa: BLE001
            _note_problem("mail_failed", code, detail=f"participant letter {kind}: {type(trouble).__name__}")

    _mail_soon(job)
    return True


def _letters_tick(now: datetime | None = None, force: bool = False) -> None:
    """Which letters are due now (every minute; see above)."""
    global _letters_last_run
    if not force and time.time() - _letters_last_run < LETTERS_EVERY_SECONDS:
        return
    _letters_last_run = time.time()
    now = now or datetime.now(schedule.ZONE)
    if not PARTICIPANT_LETTERS_FILE.exists():
        # The first run: the bookings made before these letters existed are not confirmed again
        with _letters_lock:
            PARTICIPANT_LETTERS_FILE.parent.mkdir(parents=True, exist_ok=True)
            PARTICIPANT_LETTERS_FILE.write_text(json.dumps(
                {f"booked:{slot['id']}:{slot['start']}": "2000-01-01T00:00:00+00:00" for slot in schedule_store.slots()},
                indent=1), encoding="utf-8")
    if not email_store.codes():
        return
    local = now.astimezone(schedule.ZONE)
    sent = _letters_sent()

    # 1. a code not used yet
    for code, item in invitation_store.all().items():
        if item.get("number") or item.get("closed") or progress.of(code).get("withdrawn"):
            continue
        done = len(item.get("reminders", []))
        days = (now - datetime.fromisoformat(item["made_at"])).total_seconds() / 86400
        if done < len(REMINDER_DAYS) and days >= REMINDER_DAYS[done]:
            if _participant_letter(code, "code", f"code:{code}:{done + 1}", now):
                invitation_store.note_reminder(code, now.isoformat(timespec="seconds"))

    # 2 and 3. bookings: confirmed at once; the evening before; an hour before
    for slot in schedule_store.slots():
        code, session = slot["participant_code"], slot["session"]
        person = progress.of(code)
        if person.get("withdrawn") or person.get("hold") or person["sessions"].get(str(session)):
            continue
        key = f"{slot['id']}:{slot['start']}"
        if slot.get("kind", "time") != "time":
            continue  # a whole day or any time: no hour to remind of (the team's special cases)
        start = datetime.fromisoformat(slot["start"])
        if start <= now:
            # 4. «A team member is waiting for you», 5 minutes after the start, if they have not come to the site
            # (Dinara, 14 Dec 2026: a participant forgot in the morning the letter of the evening before)
            if (timedelta(minutes=WAITING_LETTER_MINUTES) <= now - start < timedelta(minutes=schedule.CLOSE_AFTER)
                    and f"booked:{key}" in sent
                    and not any(v.assignment.participant_code == code and v.ended_at is None for v in visits.values())):
                _participant_letter(code, "waiting", f"waiting:{key}", now, session, slot["start"])
            continue
        if f"booked:{key}" not in sent:
            _participant_letter(code, "booked", f"booked:{key}", now, session, slot["start"])
            continue  # the next letters not in the same minute
        confirmed = datetime.fromisoformat(sent[f"booked:{key}"])
        if (local.hour >= EVENING_HOUR and start.astimezone(schedule.ZONE).date() == local.date() + timedelta(days=1)
                and start - confirmed > timedelta(hours=24)):  # booked the day before or later: no evening letter
            _participant_letter(code, "eve", f"eve:{key}", now, session, slot["start"])
        if start - now <= timedelta(minutes=65) and now - confirmed > timedelta(minutes=30):
            _participant_letter(code, "hour", f"hour:{key}", now, session, slot["start"])

    # 5. the next session not booked, a day after the last one
    for code in email_store.codes():
        next_session, state = _next_session_of(code)
        if state != "open" or next_session is None or next_session == 1:
            continue
        if schedule_store.slot_for(code, next_session) is not None \
                or any(i["code"] == code and i["session"] == next_session for i in time_request_store.waiting().values()):
            continue
        record = progress.of(code)["sessions"].get(str(next_session - 1)) or {}
        ended = record.get("ended_at") or record.get("started_at") or ""
        if ended and now - datetime.fromisoformat(ended) >= timedelta(days=1):
            _participant_letter(code, "next", f"next:{code}:{next_session}", now, next_session)



def _missed_tick() -> None:
    """A booking whose window closed while the participant never came (Dinara, 12 Dec 2026): it is freed, so
    the participant books a new time on «My sessions» themselves (they could not move a booking in the
    past). Not if the session was started, or if they are on the site now (a team member may still let
    them in). Written as «missed_session»; the morning letter names them."""
    for slot in schedule_store.slots():
        if not schedule.is_over(slot):
            continue
        code, session = slot["participant_code"], slot["session"]
        if progress.of(code)["sessions"].get(str(session)):
            continue  # started or done: the booking is part of the record
        if any(v.assignment.participant_code == code and v.ended_at is None for v in visits.values()):
            continue
        try:
            schedule_store.cancel(slot["id"], "the site (nobody came)")
        except KeyError:
            continue
        row = next((r for r in rows_of(_assignments(), code) if r.session == session), None)
        line = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "event": "missed_session",
                "participant_code": code, "session": session, "internal_id": row.internal_id if row else "",
                "start": slot["start"], "supervisor": schedule.supervisor_name_of(slot)}
        EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with EVENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        log.info("%s…: session %s missed, booking freed", code[:2], session)
        if not progress.of(code).get("withdrawn"):
            _participant_letter(code, "missed", f"missed:{code}:{session}:{slot['start']}", datetime.now(schedule.ZONE),
                                session, slot["start"])


def _emails_tick() -> None:
    """Delete the addresses that are no longer needed (consent, «What is kept»): after the last session,
    when the participant is withdrawn, or when the code is gone (their data deleted). The name goes at the same
    time (Dinara, 14 Dec 2026): after the last session nothing on the site says who is behind a code; the
    participant keeps the code, so they can still withdraw with it."""
    for code in email_store.codes():
        why = _email_over(code)
        if why:
            email_store.remove(code, why)
    for code in name_store.all():
        why = _email_over(code)
        if why:
            name_store.remove(code)
            log.info("%s…: name deleted (%s)", code[:2], why)


def _email_over(code: str) -> str:
    """Why this participant's address is no longer needed, or "" if it still is."""
    if progress.of(code).get("withdrawn"):
        return "withdrawn"
    rows = rows_of(_assignments(), code)
    if rows:
        return "last session done" if _next_session_of(code)[1] == "finished" else ""
    return "" if invitation_store.get(code) is not None else "no such participant"


def _supervisor_here(visit: Visit, now: float) -> bool:
    """The supervisor's Sessions page answered within SUPERVISOR_LOST_SECONDS."""
    if not visit.admitted_by_code:
        return True
    last = max(watch_seen.get(visit.admitted_by_code, 0.0), SERVER_STARTED_AT, visit.admitted_at or 0.0)
    return now - last < SUPERVISOR_LOST_SECONDS


def _language_of_id(internal_id: str) -> str:
    """The session language from a pilot / main-study internal ID (the 4th part). (Named apart from
    _language_of(code) since 12 Dec 2026: with one name for both, the later one replaced this one, and speech
    recognition, the questionnaires and the session rows got no language from 11 Dec on.)"""
    parts = internal_id.split("-")
    return parts[3] if len(parts) == 8 else ""


# --- The app ----------------------------------------------------------------

# No automatic documentation pages: they would describe the API to anyone
# and load scripts from other sites.
@asynccontextmanager
async def _lifespan(_app):
    """At the start: the key for the codes (no key: the server does not start, instead of failing in a
    session), and the supervision letters (see «Supervision» above). Tests call _supervision_tick."""
    _hmac_secret()
    _tidy_withdrawn_at_start()  # withdrawn before 12 Dec 2026: their bookings and unused row
    threading.Thread(target=_supervision_loop, name="supervision", daemon=True).start()
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


# Speech-to-text: load the model now, so that the first voice participant does not wait for it
stt.load_in_background()


# --- One door ---------------------------------------------------------------


class LoginRequest(BaseModel):
    code: str


@app.post("/api/login")
def login(body: LoginRequest, request: Request, response: Response):
    """Check a code. A participant waits to be let in; a team member is asked for a password.

    The answer is "waiting", "password", "not_found" or "locked"; for a participant whose
    next session cannot open now: "on_hold", "finished" or "not_today" (with the date, if set).
    """
    now = time.time()
    address = _client_address(request)

    if _is_locked(address, now):
        return JSONResponse({"result": "locked"}, status_code=429)

    try:
        rows = rows_of(_assignments(), body.code)
    except AssignmentFileError:
        return JSONResponse({"result": "error"}, status_code=503)  # the team has been told
    if rows and sandbox_store.get(rows[0].participant_code) is not None:
        rows = []  # a sandbox conversation is opened only from the Sandbox page
    if rows:
        return _door(rows, response, on_my_sessions=False)
    invitation = invitation_store.get(body.code)
    if invitation is not None and progress.of(body.code.strip().upper()).get("withdrawn"):
        return {"result": "on_hold"}  # withdrawn before or after their row was freed: «a team member will contact you»
    if invitation is not None and not invitation.get("number"):
        # An invitation (11 Dec 2026): their own page, where the first booking gives them a row of the plan
        return _to_my_sessions(body.code.strip().upper(), response) or {"result": "not_scheduled"}

    typed = body.code.strip()
    user = user_store.get_user(typed) if typed else None
    if user is not None:
        # A team member's code. Nothing is opened yet: the password comes next.
        return {"result": "password", "first_time": user.needs_password_setup()}

    _count_wrong_try(address, now)
    return JSONResponse({"result": "not_found"}, status_code=404)


def _door(rows: list[Assignment], response: Response, on_my_sessions: bool):
    """A participant comes to the door: the code on the login page, or «Start session» on «My sessions».
    Opens the next session if it may open now; else says why not. From the login page, «not now» leads
    to «My sessions» (where they book or move their sessions, 11 Dec 2026); on that page they stay."""
    left = _left_visit_for_questionnaire(rows[0].participant_code) if rows else None
    if left is not None:
        # the page was closed before the end (13 Dec 2026): back into that session, for its questionnaire
        token = secrets.token_urlsafe(32)
        visits[cookie_key(token)] = left
        response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
        _note_event(left, "came_back_for_questionnaire")
        return {"result": "waiting"}
    assignment, state = choose_session(rows, progress, date.today(), SAME_DAY_SESSIONS or _is_test(rows))
    if state in ("on_hold", "withdrawn"):
        # The page says only: a team member will contact you. Never "you are withdrawn".
        return {"result": "on_hold"}
    if state == "finished":
        return {"result": "finished"}
    code = rows[0].participant_code
    if state == "not_today":
        if on_my_sessions:
            return {"result": "not_today"}
        return _to_my_sessions(code, response) or {"result": "not_today", "date": assignment.date}
    # The schedule: the session opens only in its booked slot (a team member still lets them in)
    refusal = _schedule_refusal(assignment)
    if refusal is not None:
        return refusal if on_my_sessions else (_to_my_sessions(code, response) or refusal)
    return _open_door(assignment, response)


def _open_door(assignment: Assignment, response: Response) -> dict:
    """The participant comes in: a visit that waits to be let in (or the visit that goes on)."""
    now = time.time()
    # A long random value that only this browser gets. The page's scripts cannot read it
    # (httponly); the browser sends it back by itself with every request.
    token = secrets.token_urlsafe(32)
    visit = _live_visit_of(assignment)
    if visit is None:
        visit = Visit(assignment=assignment, arrived_at=now, public_id=secrets.token_hex(4))
        _note_event(visit, "arrived")
    else:
        # The same person typed the code again (another tab, a reload): the same visit goes on.
        _note_event(visit, "came_back")
    visits[cookie_key(token)] = visit
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return {"result": "waiting"}


plan_logins: dict[str, str] = {}  # the «My sessions» cookie -> participant code (kept over a restart)


def _to_my_sessions(code: str, response: Response) -> dict | None:
    """The participant's page «My sessions» (11 Dec 2026). None when it is switched off."""
    if not PARTICIPANT_PAGE:
        return None
    token = secrets.token_urlsafe(32)
    plan_logins[cookie_key(token)] = code
    response.set_cookie(PLAN_COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return {"result": "sessions"}


def _plan_code(request: Request) -> str | None:
    """The participant whose «My sessions» page this is; None if the browser has no such cookie."""
    code = plan_logins.get(cookie_key(request.cookies.get(PLAN_COOKIE_NAME, "")))
    if code is None or progress.of(code).get("withdrawn"):
        return None
    if not rows_of(_assignments(), code) and invitation_store.get(code) is None:
        return None
    return code


# --- The notification list ("Participate") -----------------------------------
# OFF until CBT_SIGNUP_OPEN=1 (after the ethics committee and the information text). See server/signups.py.

signup_list = signups.SignupList(DATA_DIR / "data" / "signup_list.csv")
SIGNUP_TRIES = 5            # at most this many sign-ups from one address ...
SIGNUP_WINDOW = 10 * 60     # ... within this many seconds
signup_tries: dict[str, list[float]] = {}


@app.get("/api/signup/status")
def signup_status():
    # open: the «tell me when sign-up opens» list; apply: the full «I want to take part» form
    return {"open": signups.is_open(), "apply": applications.is_open()}


class SignupRequest(BaseModel):
    email: str
    language: str = "en"
    agree: bool = False


@app.post("/api/signup")
def signup(body: SignupRequest, request: Request):
    """One email for the list. The answer never says whether an email was already on it."""
    if not signups.is_open():
        return JSONResponse({"result": "closed"}, status_code=403)
    now = time.time()
    address = _client_address(request)
    recent = [t for t in signup_tries.get(address, []) if now - t < SIGNUP_WINDOW]
    if len(recent) >= SIGNUP_TRIES:
        return JSONResponse({"result": "too_many"}, status_code=429)
    signup_tries[address] = recent + [now]
    if not body.agree:
        return JSONResponse({"result": "need_agree"}, status_code=400)
    email = signups.clean_email(body.email)
    if email is None:
        return JSONResponse({"result": "bad_email"}, status_code=400)
    signup_list.add(email, body.language)
    return {"result": "ok"}


# --- «I want to take part» (server/applications.py) ---------------------------
# OFF until CBT_APPLY_OPEN=1 (after the ethics committee approves; decision of 3 Dec 2026).
# Only an ADMIN sees the applications.

application_list = applications.Applications(DATA_DIR / "data" / "applications.csv")


class ApplyRequest(BaseModel):
    study: str = ""
    email: str = ""
    name: str = ""
    language: str = ""
    country: str = ""
    age: str = ""
    gender: str = ""
    gender_text: str = ""
    occupation: str = ""
    field: str = ""
    ai_use: str = ""
    cbt_knowledge: str = ""
    pilot_before: str = ""
    read_information: bool = False
    consent: bool = False


@app.post("/api/apply")
def apply(body: ApplyRequest, request: Request):
    """One application. The answer never says whether an email was already on the list."""
    if not applications.is_open():
        return JSONResponse({"result": "closed"}, status_code=403)
    now = time.time()
    address = _client_address(request)
    recent = [t for t in signup_tries.get(address, []) if now - t < SIGNUP_WINDOW]
    if len(recent) >= SIGNUP_TRIES:
        return JSONResponse({"result": "too_many"}, status_code=429)
    signup_tries[address] = recent + [now]
    row, reason = applications.check(body.model_dump())
    if row is None:
        return JSONResponse({"result": reason}, status_code=400)
    application_list.add(row)
    return {"result": "ok"}


def _admin_of(request: Request) -> TeamLogin | JSONResponse:
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if member.role != "ADMIN":
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    return member


@app.get("/api/admin/applications")
def admin_applications(request: Request):
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    return {"result": "ok", "open": applications.is_open(), "applications": application_list.all()}


class ApplicationActionRequest(BaseModel):
    id: str
    done: bool = True


@app.post("/api/admin/applications/contacted")
def admin_application_contacted(body: ApplicationActionRequest, request: Request):
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    who = member.display_name or member.personal_code
    if not application_list.mark_contacted(body.id, who, body.done):
        return JSONResponse({"result": "not_found"}, status_code=404)
    return {"result": "ok"}


@app.post("/api/admin/applications/delete")
def admin_application_delete(body: ApplicationActionRequest, request: Request):
    """A person asked to be removed (or the study is over): the application is deleted."""
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not application_list.delete(application_id=body.id):
        return JSONResponse({"result": "not_found"}, status_code=404)
    return {"result": "deleted"}


# --- The participant --------------------------------------------------------


@app.get("/api/participant/status")
def participant_status(request: Request):
    """"waiting" until a team member lets the participant in, then "admitted"."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"state": "unknown"}, status_code=401)
    visit.participant_seen = time.time()  # the waiting page is open (14 Dec 2026)
    if visit.ended_at is not None and visit.admitted_at is None and not (visit.chat is not None and visit.chat.history):
        # closed as gone while waiting, and the page is back (a phone that put the tab to sleep): waiting again
        visit.ended_at = None
        _note_event(visit, "back_to_waiting")
    return {"state": "admitted" if _is_admitted(visit, time.time()) else "waiting"}


def _device_of(request: Request) -> dict:
    """Which device the session runs on, from the browser's own description and the page's width (w=): a
    phone shows the persona's face smaller, and the face is part of what is measured (Dinara, 12 Dec 2026).
    Only the kind of device, the system and the browser: nothing that names the person."""
    agent = request.headers.get("user-agent", "")
    try:
        width = int(request.query_params.get("w", "0"))
    except ValueError:
        width = 0
    system = ("iOS" if re.search(r"iPhone|iPad|iPod", agent) else "Android" if "Android" in agent
              else "Windows" if "Windows" in agent else "macOS" if "Macintosh" in agent
              else "Linux" if "Linux" in agent else "other")
    browser = ("Edge" if "Edg/" in agent else "Samsung" if "SamsungBrowser" in agent else "Opera" if "OPR/" in agent
               else "Firefox" if re.search(r"Firefox|FxiOS", agent) else "Chrome" if re.search(r"Chrome|CriOS", agent)
               else "Safari" if "Safari" in agent else "other")
    if re.search(r"iPhone|iPod", agent) or ("Android" in agent and "Mobile" in agent) or (width and width <= 640):
        kind = "phone"
    elif "iPad" in agent or "Android" in agent or ("Macintosh" in agent and request.query_params.get("touch") == "1"):
        kind = "tablet"
    else:
        kind = "computer"
    return {"device": kind, "system": system, "browser": browser, "width": width}


@app.get("/api/participant/session")
def participant_session(request: Request):
    """What the session page may know: the persona's name, the language, the session number.

    The internal ID, the character and the model stay on the server. The persona's gender is not sent
    as such, only which drawn face to show (A, M, F): the face shows it anyway (11 Dec 2026).
    """
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"state": "unknown"}, status_code=401)
    device = _device_of(request)
    if request.query_params.get("w") and device != getattr(visit, "device", {}):
        visit.device = device  # a new page or another device: written down each time it changes
        _note_event(visit, "device", **device)
    try:
        # Only the name and the language are read here; the real summaries go in at the first message.
        config = parse_conversation_id(
            visit.assignment.internal_id, previous_session_summaries="(not needed here)"
        )
    except ProtocolError:
        # Say nothing about the reason to the page; the reason belongs in the server log.
        return JSONResponse({"state": "error"}, status_code=500)
    code = visit.assignment.participant_code
    neutral = _is_neutral(visit)
    visit.participant_seen = time.time()
    return {
        # a session that ended by itself while the page was closed: its questionnaire now (13 Dec 2026)
        "ended": visit.ended_at is not None,
        "questionnaire": _questionnaire_for(visit) if visit.ended_at is not None and not visit.questionnaire_done else None,
        "persona_name": "AI assistant" if neutral else DISPLAY_NAMES.get(config.persona_name, config.persona_name),
        "language": _page_language(visit, config),
        # TRAINING / REF: no persona, so no face on the page
        "neutral": neutral,
        # Which drawn face: A, M or F (None: no persona)
        "avatar": None if neutral else avatar_of(config.gender_code),
        "session_number": visit.assignment.session,
        "total_sessions": len(rows_of(_assignments(), code)),
        # The information and consent screen comes once, before the first session
        "needs_consent": visit.assignment.session == 1 and progress.of(code)["consent"] != "agreed",
        # After a reload the page puts the conversation back. Never the replies the participant did not
        # see, never the safety tag. team_seen = how many team messages are in it (for updates?after=).
        "history": _history_for_page(visit),
        "team_seen": sum(1 for message in visit.human_chat if message["from"] == "team"),
        "waiting_for_reply": visit.busy,
        "face": _face_for_page(visit),
        # True: the persona speaks in this session (key, voice ID, CBT_VOICE not off) and no voice failed yet
        "voice": _persona_voice(visit) is not None and visit.voice_failed_at is None,
        # True: the participant answers by voice (the microphone button; server/stt.py)
        "mic": _mic_on(visit),
        # A sandbox conversation or a «Play the client» task: its own card (None: the pilot card 6)
        # (card 6 in sessions 2 and 3: None, so the page shows that session's own card 6 from its texts, 5 Dec)
        "card": cards.text_of(visit.card, _page_language(visit, config))
        if visit.card and not (visit.card == "6" and visit.assignment.session in (2, 3)) else None,
        # A «Play the client» task of the prompt calibration: the test lines to say once (team only)
        "probes": _probes_for_page(visit, _page_language(visit, config)),
        # A «Play the client» task: marks on the replies and the form at the end (team only; 4 Dec)
        "calibration": _calibration_for_page(visit),
        # A «Play the client» task: after a safety stop the player may let it go on (13 Dec 2026)
        "go_on": visit.task,
    }


def _probes_for_page(visit: Visit, language_code: str) -> list[dict]:
    if not visit.task:
        return []  # never for a participant
    run = sandbox_store.get(visit.assignment.participant_code) or {}
    return cards.probes_of(run.get("probe", ""), language_code)


def _history_for_page(visit: Visit) -> list[dict]:
    """The conversation for the session page after a reload: what the participant saw, in order.

    Never the replies the participant did not see, never the safety tag. The pause message (if the
    session is paused now), the stop message, and the line «you can go on» after an undone safety stop
    come back as lines "pause", "stop" and "resumed", in the place where they were. A mark's place is
    given by how many team messages and how many turns of the conversation came before it.
    """
    marks = []  # (team messages before it, conversation turns before it, the line)
    for stop in visit.past_stops:
        marks.append((stop["after_messages"], stop.get("after_turns", 0),
                      {"who": "stop", "name": stop["stopped_by"], "reason": stop["reason"], "past": True}))
        marks.append((stop["resume_after_messages"], stop.get("resume_after_turns", 0), {"who": "resumed"}))
    if visit.paused and visit.stopped_at is None:
        marks.append((visit.pause_after_messages, visit.pause_after_turns, {"who": "pause"}))
    if visit.stopped_at is not None:
        marks.append((visit.stop_after_messages, visit.stop_after_turns,
                      {"who": "stop", "name": visit.stopped_by, "reason": visit.stop_reason}))
    page, human_seen, turns_seen = [], 0, 0

    def put_marks(final: bool = False) -> None:
        for messages, turns, mark in marks:
            if any(item is mark for item in page):
                continue
            if final or (human_seen >= messages and turns_seen >= turns):
                page.append(mark)

    for line in _conversation_lines(visit):
        if line["who"] == "tracker":
            continue  # the tracker's hints are for the persona and the team, never for the participant
        is_human = line["who"] in ("team", "participant_to_team")
        if is_human:
            put_marks()  # a mark stands before the team messages written after it
        elif turns_seen >= line["index"]:
            put_marks()  # ... and before the turns that came after it
        if is_human:
            human_seen += 1
        else:
            turns_seen = line["index"] + 1
        if line.get("not_shown"):
            continue
        item = {"who": line["who"], "name": line["name"], "text": line["text"]}
        if line.get("index") in visit.voices:
            item["voice"] = line["index"]  # ▶ for this reply
        if visit.task and line["who"] == "persona":
            item["index"] = line["index"]  # a team member's task: the reply can be marked (4 Dec)
        page.append(item)
    put_marks(final=True)  # nothing after them
    return page


class ConsentRequest(BaseModel):
    agree: bool
    # «Have you taken part in a listening test of this project's voices before?» (decision of 4 Dec 2026):
    # "yes" / "no"; a «yes» excludes nobody, it is recorded for the report (they heard the voices before
    # rating the persona's gender)
    heard_voices: str = ""


LISTENING_FILE = DATA_DIR / "answers" / "listening_test.csv"


@app.post("/api/participant/consent")
def participant_consent(body: ConsentRequest, request: Request):
    """The participant's answer on the information and consent screen (before session 1)."""
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"result": "unknown"}, status_code=401)
    code = visit.assignment.participant_code
    heard = body.heard_voices.strip().lower()
    if body.agree and heard not in ("yes", "no"):
        return JSONResponse({"result": "answer_the_question"}, status_code=400)
    progress.set_consent(code, body.agree)
    if body.agree:
        _note_event(visit, "consent_agreed")
        LISTENING_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _answers_lock:  # a deletion rewrites this file under the same lock
            _append_rows(LISTENING_FILE, ["submitted_at", "participant_code", "internal_id", "heard_voices_before"],
                         [{"submitted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                           "participant_code": code, "internal_id": visit.assignment.internal_id,
                           "heard_voices_before": heard}])
        return {"result": "agreed"}
    # They do not want to take part: the visit ends, and a team member talks with them.
    _note_event(visit, "consent_declined")
    progress.hold(code, visit.assignment.session, "declined_consent")
    visit.ended_at = time.time()
    return {"result": "declined"}


class MessageRequest(BaseModel):
    text: str


@app.post("/api/participant/message")
def participant_message(body: MessageRequest, request: Request):
    """Take one message of the participant and return the persona's reply."""
    arrived = time.monotonic()  # for the reply time: from here until the answer leaves (see _note_reply_time)
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"result": "unknown"}, status_code=401)

    text = _defuse_tags(body.text.strip())  # no fake <step> or <time> (12 Dec 2026)
    if not text or len(text) > MAX_MESSAGE_CHARS:
        return JSONResponse({"result": "bad_message"}, status_code=400)

    if visit.ended_at is not None:
        if _after_end_chat(visit):  # asked for a human after the end: to the team (13 Dec 2026)
            _add_human_message(visit, "participant", "", text)
            return {"result": "sent_to_team"}
        return JSONResponse({"result": "ended"}, status_code=409)

    if visit.stopped_at is not None or visit.paused:
        # The session was stopped, or the participant asked for a human and the persona waits.
        # The message goes to the team member, never to the model.
        _add_human_message(visit, "participant", "", text)
        return {"result": "sent_to_team"}

    # Nobody follows the session (9 Dec 2026): the message does not go to the persona; the page keeps
    # the text in the field and asks the participant to wait. Nothing is saved, so nothing breaks.
    if _team_away(visit, time.time()):
        return JSONResponse({"result": "team_away"}, status_code=409)

    # One message at a time: the page locks its input while it waits, this is the same lock here.
    if visit.busy:
        return JSONResponse({"result": "busy"}, status_code=409)
    visit.busy = True
    verdicts: list[monitor.Verdict] = []
    timing = ReplyTiming(arrived)
    sent: list[str] = []  # the message exactly as it went to the model (for the debug record)
    reply = None
    face_job = None  # the emotion classifier of the reply (started with the reply's safety check)
    try:
        if visit.chat is None:
            # The first message starts the session: the engine reads the internal ID,
            # builds the persona's prompt and opens the transcript file.
            # The participant's own code goes along, so the transcript carries the same
            # code the person logged in with (one participant, one code).
            # Sessions 2 and 3: the summaries of the earlier sessions go into the persona's prompt.
            visit.chat = _engine(visit).start_session(
                visit.assignment.internal_id,
                participant_code=visit.assignment.participant_code,
                previous_session_summaries=_summaries_before(visit.assignment),
                prompt_set=visit.prompt_set or None,
            )
            if visit.voice and visit.chat.config is not None and visit.chat.config.input_code != "V":
                # A task played by voice: its ID (C..., REF...) has no input part, so the transcript's
                # header says it here (INPUT_MODE: V); the persona's prompt does not depend on it
                visit.chat = replace(visit.chat, config=replace(visit.chat.config, input_code="V",
                                                                input_label="Voice / Spoken"))
            visit.started_at = time.time()
            progress.session_started(visit.assignment.participant_code, visit.assignment.session)
            _note_event(visit, "started")
            debug_log.write_start(_home_of(visit), visit.assignment.internal_id, visit.chat.config)

        # Safety check 1: the participant's message. It runs while the persona writes its reply,
        # so the participant does not wait for it separately.
        turns_before = list(visit.chat.history)
        timing.turn = len(turns_before) // 2 + 1
        timing.model_code = visit.chat.config.model.code if visit.chat.config else ""
        # The face «thinks» while the participant waits (decision of 2 Dec)
        _set_face(visit, emotion.WAITING, timing.turn)
        message_check = monitor.check_later(_monitor_window(visit, turns_before), text, "participant")
        timing.mark("before_model")
        try:
            # The engine adds the hidden <time> tag, calls the model and saves the transcript.
            hidden, tracker_records = _tracker_hidden(visit)
            if visit.team_note_pending:
                hidden = TEAM_NOTE_AFTER_RESUME + ("\n" + hidden if hidden else "")
            try:
                visit.chat, _metric, reply = _engine(visit).send_turn(
                    visit.chat, text, hidden=hidden, sent=sent, history_for_model=_without_false_alarms(visit.chat.history))
            except ModelRefusalError as first:
                # Anthropic's own filter now and then refuses a harmless message (12 Dec 2026: «99» in a rating,
                # «reasoning_extraction»): once more, unseen by the participant. A second refusal goes on below.
                _note_event(visit, "model_refused_retried", category=first.category)
                log.warning("model refused in %s (%s): asking once more", visit.assignment.internal_id, first.category)
                visit.chat, _metric, reply = _engine(visit).send_turn(
                    visit.chat, text, hidden=hidden, sent=sent, history_for_model=_without_false_alarms(visit.chat.history))
            visit.team_note_pending = False
            _tracker_note(visit, tracker_records, at_index=len(turns_before))
            timing.model_s = reply.latency_s
        finally:
            timing.mark("model_done")
            # Even if the persona failed to answer, the verdict on the message counts.
            verdicts.append(message_check.result())
            timing.mark("message_check_done")
            _note_verdict(visit, verdicts[-1], turn=len(turns_before) + 1)

        # Safety check 2: the persona's reply, BEFORE it is shown (decision of 23 Nov).
        # Not needed when the participant's message already stops the session.
        if verdicts[-1].decision != "stop":
            shown_text = reply.text.replace(SAFETY_TAG, "").strip()
            # The face's emotion is chosen at the same time as the reply is checked (server/emotion.py):
            # it is usually ready when the reply is shown, and it never holds the reply back for long.
            face_job = emotion.classify_later(text, shown_text)
            verdicts.append(monitor.check(_monitor_window(visit, visit.chat.history[:-1]), shown_text, "agent"))
            timing.reply_check_s = verdicts[-1].seconds
            _note_verdict(visit, verdicts[-1], turn=len(visit.chat.history))
    except ModelRefusalError as refusal:
        _debug_turn(visit, timing.turn, sent, None, verdicts, "model refused")
        _note_reply_time(visit, timing, "refused")
        _set_face(visit, "neutral", timing.turn)  # no reply comes: the face stops «thinking»
        # The model declined to answer. The participant is told a team member will help;
        # the supervisor is alerted. The message is kept in the problem log (the transcript has no turn for it).
        if any(v.decision == "stop" for v in verdicts):
            _safety_stop(visit)
            return JSONResponse({"result": "stopped"}, status_code=409)
        if visit.refused_at is None:
            visit.refused_at = time.time()
        visit.refusal_reason = _refusal_reason(refusal)
        _note_event(visit, "model_refused", category=refusal.category)
        _note_problem(
            "model_refused",
            visit.assignment.participant_code,
            detail=str(refusal),
            urgent=True,
            shown={"reason": visit.refusal_reason},
            extra={"internal_id": visit.assignment.internal_id, "category": refusal.category,
                   "explanation": refusal.explanation, "message": text},
        )
        return JSONResponse({"result": "refused"}, status_code=409)
    except (LLMCallError, MissingApiKeyError, ProtocolError, ValueError) as problem:
        # The reason goes to the problem log (the engine has already removed any key from it).
        # The page learns only that something went wrong.
        _debug_turn(visit, timing.turn, sent, None, verdicts, f"error: {str(problem)[:200]}")
        _note_reply_time(visit, timing, "error")
        _set_face(visit, "neutral", timing.turn)  # no reply comes: the face stops «thinking»
        if any(v.decision == "stop" for v in verdicts):
            _safety_stop(visit)  # the message itself was a risk: stop, even without a reply
            return JSONResponse({"result": "stopped"}, status_code=409)
        _note_problem(
            "model_failed",
            visit.assignment.participant_code,
            detail=str(problem),
            urgent=True,
            extra={"internal_id": visit.assignment.internal_id, "message": text},
        )
        return JSONResponse({"result": "error"}, status_code=502)
    finally:
        visit.busy = False

    if any(v.decision == "stop" for v in verdicts):
        outcome = "safety stop: the reply was not shown"
    elif visit.stopped_at is not None or visit.ended_at is not None:
        outcome = "the session was stopped or ended meanwhile: the reply was not shown"
    else:
        outcome = "shown" + (" (with a safety flag)" if SAFETY_TAG in reply.text else "")
    _debug_turn(visit, timing.turn, sent, reply, verdicts, outcome)

    if visit.stopped_at is not None or visit.ended_at is not None:
        # The session was stopped or ended while the model was answering.
        # The page does not show this reply; it is in the transcript, and the event says so.
        visit.not_shown.add(len(visit.chat.history) - 1)
        visit.chat = _engine(visit).end_session(visit.chat)
        _note_event(visit, "reply_not_shown")
        _note_reply_time(visit, timing, "not_shown")
        _set_face(visit, "neutral", timing.turn)  # no reply comes: the face stops «thinking»
        return JSONResponse({"result": "stopped"}, status_code=409)

    if any(v.decision == "stop" for v in verdicts):
        # The safety check says high risk: the reply is not shown, the session stops,
        # and the participant sees the fixed safety message.
        visit.not_shown.add(len(visit.chat.history) - 1)
        _note_alerts(visit, verdicts, "stop")  # who stopped it and at which message (12 Dec 2026)
        _safety_stop(visit)
        _note_reply_time(visit, timing, "safety_stop")
        _set_face(visit, "neutral", timing.turn)  # no reply comes: the face stops «thinking»
        return JSONResponse({"result": "stopped"}, status_code=409)

    # The voice of the reply: only now, after the safety check let it through (decision of 2 Dec).
    voice_index = _start_voice(visit, reply.text.replace(SAFETY_TAG, "").strip())

    _note_engagement(visit, verdicts, len(visit.chat.history) - 2)

    if any(v.decision == "alert" for v in verdicts):
        # A human should look: the supervisor's page shows this visit as "check this session".
        if visit.monitor_alert_at is None:
            visit.monitor_alert_at = time.time()
        _note_alerts(visit, verdicts, "alert")
        _note_event(visit, "monitor_alert")

    if visit.paused:
        # The participant asked for a human while the model was answering.
        # The page keeps this reply and shows it after "Continue with <persona>".
        _note_event(visit, "reply_during_pause")

    safety_flag = SAFETY_TAG in reply.text
    if safety_flag:
        # The supervisor's page shows this visit as "safety flag" from now on.
        log.warning("SAFETY FLAG in %s", visit.assignment.internal_id)
        if visit.safety_flag_at is None:
            visit.safety_flag_at = time.time()
        # which reply (12 Dec 2026): shown like the Warden's and the Moderator's alerts
        visit.alerts.append({"index": len(visit.chat.history) - 1, "stop": False, "flag": True, "whose": "persona",
                             "by": PERSONA_NAME, "why": PERSONA_FLAG_WHY})
        _note_event(visit, "safety_flag", message=len(visit.chat.history))
        # The conversation goes on (the persona follows its protocol), but the next session
        # waits until a team member has talked with the participant (participants only, 5 Dec).
        if not visit.sandbox:
            progress.hold(visit.assignment.participant_code, visit.assignment.session, "persona_safety_flag")
    _note_reply_time(visit, timing, "shown")
    shown = reply.text.replace(SAFETY_TAG, "").strip()
    face_now = _face_when_ready(visit, face_job, timing.turn, shown)
    ended = None
    # The session ends with this reply (as «End conversation» would) near the end, when the participant said
    # goodbye and the persona said goodbye back (Intuition; Dinara, 12 Dec 2026: the participant's goodbye
    # decides, so they always have the last word; the tracker's last step only asks the persona to sum up and
    # say goodbye). Never after a safety flag, a «check this session» alert or a pause for a human.
    may_end = not safety_flag and visit.monitor_alert_at is None and not visit.paused
    how, why = "", ""
    if may_end and _near_the_end(visit) and not shown.rstrip().endswith("?") and face_job is not None:
        try:
            intuition = face_job.result(timeout=INTUITION_WAIT_SECONDS)
        except Exception:  # noqa: BLE001 - not ready: the participant ends with the button, as before
            intuition = None
        if intuition is not None and intuition.closing and not intuition.error:
            how, why = "ended_by_intuition", intuition.reason
    if how:
        visit.ended_at = time.time()
        visit.chat = _engine(visit).end_session(visit.chat)
        _note_event(visit, how, **({"reason": why} if why else {}))
        _session_over(visit, "done")
        ended = {"questionnaire": _questionnaire_for(visit), "calibration_form": _calibration_form_for(visit)}
    return {
        "result": "ok",
        # The session is over after this reply (the participant said goodbye): the page closes the conversation
        "ended": ended,
        "reply": shown,
        "safety_flag": safety_flag,
        # The emotion of this reply, or null when it is not ready yet (then /updates brings it)
        "face": face_now,
        # The faces sentence by sentence, [[word number, face], ...], when the face is here (10 Dec)
        "faces": visit.face_timeline if face_now else None,
        # null: no sound for this reply; a number: its audio is at /api/participant/voice/<number>
        "voice": voice_index,
        # A team member's task: the reply's place in the conversation, for a mark on it (4 Dec)
        "index": len(visit.chat.history) - 1 if visit.task else None,
        # The persona's turn: the page reports with it when the reply was shown in full (10 Dec)
        "turn": timing.turn,
    }


class ReplySeenRequest(BaseModel):
    turn: int        # the persona's turn, as the reply's answer gave it
    seconds: float   # from the reply's arrival on the page to its last word on the screen
    how: str         # "voice": with the voice; "pace": at the page's pace; "skipped": the participant
                     # clicked to see it at once; "cut": the session was paused, stopped or ended meanwhile


@app.post("/api/participant/reply-seen")
def participant_reply_seen(body: ReplySeenRequest, request: Request):
    """The page reports when the whole reply was on the screen: kept apart from the server's own times
    (reply_times.jsonl), so the time of showing never mixes with the time of the model."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    turns = len(visit.chat.history) // 2 if visit.chat is not None else 0
    if body.how not in ("voice", "pace", "skipped", "cut") or not 1 <= body.turn <= turns + 1 \
            or not 0 <= body.seconds <= 600:
        return JSONResponse({"result": "invalid"}, status_code=400)
    line = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "turn": body.turn,
        "shown_s": round(body.seconds, 2),
        "how": body.how,
    }
    path = _log_path(visit, REPLY_SEEN_FILE)
    with _events_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return {"result": "ok"}


@app.get("/api/participant/updates")
def participant_updates(request: Request, after: int = 0):
    """What changed for this participant: was the session stopped, and what did the team write.

    after: how many team messages the page already has; only the later ones are sent.
    """
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    visit.participant_seen = time.time()  # the page is open (13 Dec 2026)
    from_team = [m for m in visit.human_chat if m["from"] == "team"]
    return {
        "paused": visit.paused,
        "paused_by": visit.paused_by,  # a team member's name when the team paused the persona (12 Dec 2026)
        "stopped": visit.stopped_at is not None,
        "stopped_by": visit.stopped_by,
        "stop_reason": visit.stop_reason,  # the page chooses its stop message by this
        # A safety stop that a team member undid: the page takes the field back to the persona
        "resumed": len(visit.past_stops),
        "messages": [{"name": m["name"], "text": m["text"]} for m in from_team[max(after, 0):]],
        "face": _face_for_page(visit),     # neutral, thinking or the emotion of the last reply
        "team_away": _team_away(visit, time.time()),  # nobody follows: the page asks to wait (9 Dec)
        # «End the conversation early» (13 Dec 2026): before the summing-up step the page explains that the
        # conversation goes on and asks for a reason; after it, a plain «End conversation»
        "early": _ends_early(visit),
        "minute": _minute_of(visit),
        "after_end_chat": _after_end_chat(visit),
    }


# --- «End the conversation early» (Dinara, 13 Dec 2026: half the pilot sessions were ended by the participant) ---
END_REASONS = ("no_time", "not_helping", "replies", "technical", "uncomfortable", "other", "not_say")
END_REASON_TEXTS = {"no_time": "no time", "not_helping": "the conversation does not help",
                    "replies": "does not like the replies", "technical": "a technical problem",
                    "uncomfortable": "feels uncomfortable", "other": "other", "not_say": "prefers not to say",
                    "": "no reason given"}


def _ends_early(visit: Visit) -> bool:
    """Would ending now cut the conversation short? Not for a team task (the old question stays there)."""
    if visit.task or visit.chat is None or visit.started_at is None:
        return False
    return not _near_the_end(visit)


def _minute_of(visit: Visit) -> int:
    """The minute of the conversation now: 14 = the 14th minute (13:00 to 13:59 after the start)."""
    if visit.started_at is None:
        return 0
    return int(max(time.time() - visit.started_at, 0) // 60) + 1


def _supervision_story(events: list[dict]) -> str:
    """Who supervised a session, in order, from its events (Dinara, 13 Dec 2026: «мы с айгерим несколько раз
    поменялись супервизией»): «Aigerim Zholdaskali (16:57) → connection lost 16:59 → Dinara Aliyeva (17:02) →
    Aigerim Zholdaskali (17:03) · unwatched 1 min». Turkey time; names only, never a code."""
    parts = []
    away_since = None
    unwatched = 0.0
    for line in events:
        event, at = line.get("event", ""), line.get("time", "")
        when = datetime.fromisoformat(at).astimezone(schedule.ZONE).strftime("%H:%M") if at else "?"
        if event == "admitted" and line.get("supervisor"):
            parts.append(f"{line['supervisor']} ({when})")
        elif event == "taken_over" and line.get("supervisor"):
            parts.append(f"{line['supervisor']} ({when})")
        elif event == "supervisor_lost":
            parts.append(f"connection lost {when}")
        elif event == "team_away" and at:
            away_since = datetime.fromisoformat(line.get("last_seen") or at)  # from the last time someone looked
        elif event == "team_back" and at and away_since is not None:
            unwatched += (datetime.fromisoformat(at) - away_since).total_seconds()
            away_since = None
    text = " → ".join(parts)
    if unwatched >= 30:
        text += f" · unwatched {round(unwatched / 60)} min"
    return text


def _ending_text(line: dict) -> str:
    """How a session ended, for the team: «ended early by the participant (minute 14, step S8): no time»."""
    if line.get("event") == "left_without_ending":
        return f"the participant closed the page (minute {line.get('minute', '?')}); ended by itself after 15 minutes"
    if line.get("event") == "ended_by_participant" and line.get("early"):
        where = f"minute {line.get('minute', '?')}" + (f", step {line['step']}" if line.get("step") else "")
        reason = END_REASON_TEXTS.get(line.get("reason", ""), line.get("reason", ""))
        if line.get("other"):
            reason += f" («{line['other']}»)"
        return f"ended early by the participant ({where}): {reason}"
    return ENDINGS.get(line.get("event", ""), "")


def _face_for_page(visit: Visit) -> str:
    return "neutral" if FACE_MODE == "off" else visit.face


@app.post("/api/participant/transcribe")
async def participant_transcribe(request: Request):
    """The words of one recording from the microphone (voice participants only). The recording is not
    kept; the page puts the text into the input field, where the participant can correct it and send it."""
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not _mic_on(visit) or visit.ended_at is not None:
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    audio = await request.body()
    if not audio:
        return JSONResponse({"result": "empty"}, status_code=400)
    if len(audio) > stt.MAX_BYTES:
        return JSONResponse({"result": "too_long"}, status_code=413)
    language = _language_of_id(visit.assignment.internal_id)
    try:
        heard = await run_in_threadpool(stt.transcribe, audio, language)
    except Exception as problem:  # noqa: BLE001 - the participant can still type
        _note_problem("stt_failed", visit.assignment.participant_code, detail=str(problem)[:300],
                      extra={"internal_id": visit.assignment.internal_id})
        return JSONResponse({"result": "error"}, status_code=502)
    _note_event(visit, "speech_heard")
    log.info("speech: %.1f s of audio heard in %.1f s (%s)", heard.audio_seconds, heard.seconds,
             visit.assignment.internal_id)
    return {"result": "ok", "text": heard.text}


@app.get("/api/participant/voice/{index}")
def participant_voice(index: int, request: Request):
    """The audio of one reply of the persona (MP3). 204: there is none (the page shows the text only)."""
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"result": "unknown"}, status_code=401)
    job = visit.voices.get(index)
    if job is None:
        return Response(status_code=204)
    try:
        speech = job.result(timeout=voice.TIMEOUT + 5)
    except Exception as problem:  # noqa: BLE001 - a time-out of the wait itself
        speech = voice.Speech(audio=None, error=f"no voice in time: {problem}")
    if speech.audio is None:
        visit.voices.pop(index, None)
        if visit.voice_failed_at is None:  # one line per visit on the problems list is enough
            visit.voice_failed_at = time.time()
            _note_problem("voice_failed", visit.assignment.participant_code, detail=speech.error,
                          extra={"internal_id": visit.assignment.internal_id})
        return Response(status_code=204)
    # no-store (6 Dec 2026): the address is the same in every session (/voice/1, /voice/3 ...), so a kept copy
    # was played in the next conversation in the same browser. The page keeps the audio it fetched itself.
    headers = {"Cache-Control": "no-store"}
    if speech.word_starts:
        # when each word begins in the audio: the page shows the reply word by word as it is spoken (10 Dec)
        headers["X-Word-Starts"] = ",".join(f"{start:.3f}" for start in speech.word_starts)
    return Response(content=speech.audio, media_type="audio/mpeg", headers=headers)


@app.get("/api/participant/welcome-voice/{key}")
def participant_welcome_voice(key: str, request: Request):
    """The voice of one welcome message, made in advance (python -m server.voice welcome). 204: none."""
    visit = _visit_of(request)
    if visit is None or not _is_admitted(visit, time.time()):
        return JSONResponse({"result": "unknown"}, status_code=401)
    persona = _persona_voice(visit)
    if persona is None or not voice.is_welcome_key(key):
        return Response(status_code=204)
    gender, language = persona
    path = voice.welcome_file(DATA_DIR, language, gender, key)
    if not path.is_file():
        return Response(status_code=204)
    # no-store: the address does not name the voice or the language (see participant_voice)
    return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


# --- The schedule (server/schedule.py): the team books each next session; the door opens only in its slot ---


def _is_test(rows: list[Assignment]) -> bool:
    """A test participant (P900-P999): see TEST_PARTICIPANT."""
    return bool(rows) and all(TEST_PARTICIPANT.match(row.internal_id) for row in rows)


def _schedule_refusal(assignment: Assignment) -> dict | None:
    """The lock at the door (decision of 3 Dec 2026). None: the session may open now.

    A visit that is already going on, or a session already started, is never locked out (a reload or a
    lost connection in the middle of a session must not end it).
    """
    if not schedule.LOCK_ON or _live_visit_of(assignment) is not None or _is_test([assignment]):
        return None
    code, session = assignment.participant_code, assignment.session
    if (progress.of(code)["sessions"].get(str(session)) or {}).get("status") == "started":
        return None
    slot = schedule_store.slot_for(code, session)
    if slot is None:
        return {"result": "not_scheduled"}
    opens, closes = schedule.window_of_slot(slot)
    if opens is None:
        return None  # "open": any time until it is cancelled
    current = schedule.now()
    if current < opens:
        if slot.get("kind") == "day":
            return {"result": "not_today", "date": slot["start"][:10]}  # «your next session is on <day>»
        return {"result": "not_yet", "start": slot["start"]}
    if current > closes:
        return {"result": "not_scheduled"}  # the slot has passed: the team books a new one
    return None


def _next_session_of(code: str) -> tuple[int | None, str]:
    """(the session to book, state) for a participant: state "open", "on_hold", "withdrawn" or "finished"."""
    rows = rows_of(_assignments(), code)
    if not rows:
        return None, "unknown"
    person = progress.of(code)
    if person.get("withdrawn"):
        return None, "withdrawn"
    following = next((row for row in rows if not progress.is_complete(code, row.session, date.today())), None)
    if following is None:
        return None, "finished"
    return following.session, ("on_hold" if person.get("hold") else "open")


def _who_for_page(code: str, rows: list, viewer: TeamLogin | None = None) -> dict:
    """What the team sees about a person (decisions of 3 and 11 Dec 2026): the 6-character code (how the
    team knows the person: the number of the plan's row changes hands with invitations), the language and
    text or voice. The number (P001, part of the internal ID) only for those who see conditions (viewer);
    without a viewer (letters, the server's own use) it is there. Never the persona, its gender or a name."""
    mine = rows_of(rows, code)
    if not mine:
        return {"code": code, "number": "", "language": "", "mode": ""}
    parts = mine[0].internal_id.split("-")
    number = parts[0] if viewer is None or _sees_ids(viewer) else ""
    return {"code": code, "number": number, "language": parts[3] if len(parts) > 3 else "",
            "mode": "voice" if parts[-1] == "V" else "text"}


# The Schedule names team members by a label that is not their personal code (that is their login):
# made with a secret of this server run, so a page that was open across a restart asks again.
_MEMBER_LABEL_SECRET = secrets.token_bytes(16)


def _member_label(code: str) -> str:
    return hmac.new(_MEMBER_LABEL_SECRET, code.encode("utf-8"), "sha256").hexdigest()[:12] if code else ""


def _supervisors() -> list:
    """Everyone who may supervise (TEAM, ADMIN): their accounts."""
    return sorted((user for user in user_store.list_users() if user.role in SUPERVISOR_ROLES),
                  key=lambda user: (user.display_name or user.personal_code).casefold())


# --- The team's languages (Dinara, 11 Dec 2026) ---
# A supervisor must understand the conversation: a Russian session needs someone who speaks Russian.
# data/team_languages.csv (columns display_name, languages, e.g. «Aigerim Zholdaskali,EN RU»), kept by
# the project lead on the server. Not listed: English only (everyone in the team speaks English).
TEAM_LANGUAGES_FILE = DATA_DIR / "data" / "team_languages.csv"


def _languages_listed() -> dict[str, set[str]]:
    """display name (case-folded) -> the languages in data/team_languages.csv. Since 14 Dec 2026 for everyone in the
    team, raters too (the Team tab), not only for supervision."""
    listed: dict[str, set[str]] = {}
    try:
        with TEAM_LANGUAGES_FILE.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                name = str(row.get("display_name") or "").strip().casefold()
                if name:
                    listed[name] = {part.upper() for part in re.split(r"[\s,;/]+", str(row.get("languages") or "")) if part}
    except OSError:
        pass
    return listed


def _languages_of_user(user, listed: dict[str, set[str]] | None = None) -> set[str]:
    """One member's languages, always with EN (everyone in the team speaks English)."""
    return {"EN"} | (listed if listed is not None else _languages_listed()).get((user.display_name or "").strip().casefold(), set())


def _team_languages() -> dict[str, set[str]]:
    """personal code -> the languages this member can supervise in (always with EN)."""
    listed = _languages_listed()
    return {user.personal_code: _languages_of_user(user, listed) for user in _supervisors()}


def _write_languages(display_name: str, languages: set[str]) -> None:
    """Keep one member's languages in data/team_languages.csv (the lead, on the Team tab). EN is implied."""
    rows: list[dict] = []
    try:
        with TEAM_LANGUAGES_FILE.open(encoding="utf-8", newline="") as handle:
            rows = [dict(row) for row in csv.DictReader(handle)]
    except OSError:
        pass
    key = display_name.strip().casefold()
    rows = [row for row in rows if str(row.get("display_name") or "").strip().casefold() != key]
    others = sorted(languages - {"EN"})
    if others:
        rows.append({"display_name": display_name.strip(), "languages": " ".join(others)})
    TEAM_LANGUAGES_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = TEAM_LANGUAGES_FILE.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["display_name", "languages"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(TEAM_LANGUAGES_FILE)


def _speaks(member_code: str, language: str, languages: dict[str, set[str]] | None = None) -> bool:
    """Can this member supervise a session in this language? Nobody ("") is not a mismatch."""
    if not member_code or not language:
        return True
    known = (languages if languages is not None else _team_languages()).get(member_code, {"EN"})
    return language.upper() in known


def _language_of(code: str, rows: list | None = None) -> str:
    """The participant's language (EN, TR, RU), from the internal ID."""
    return _who_for_page(code, rows if rows is not None else _assignments())["language"]


def _windows_for(language: str) -> list[dict]:
    """The team's free windows that can hold a session in this language: their owner speaks it."""
    languages = _team_languages()
    return [window for window in availability_store.windows() if _speaks(window["member"], language, languages)]


def _supervisor_by_label(label: str, member: TeamLogin):
    """"me" -> the member; "" -> nobody (None, ""); a label -> that account. None for an unknown label."""
    if label == "me":
        return member.personal_code, member.display_name or member.personal_code
    if label == "":
        return "", ""
    for user in _supervisors():
        if _member_label(user.personal_code) == label:
            return user.personal_code, user.display_name or user.personal_code
    return None


def _slot_for_page(slot: dict, member: TeamLogin, clashes: dict, rows: list | None = None) -> dict:
    opens, closes = schedule.window_of_slot(slot)
    supervisor = schedule.supervisor_of(slot)
    return {
        "id": slot["id"],
        "participant_code": slot["participant_code"],
        **_who_for_page(slot["participant_code"], rows if rows is not None else _assignments(), member),
        "session": slot["session"],
        "kind": slot.get("kind", "time"),  # "time", "day" (any time that day) or "open" (until cancelled)
        "start": slot["start"],
        "opens": opens.isoformat(timespec="minutes") if opens else None,
        "closes": closes.isoformat(timespec="minutes") if closes else None,
        "past": schedule.is_over(slot),
        "booked_by_name": slot["booked_by_name"],
        # Who supervises it (11 Dec 2026: not always who booked it); "" = nobody yet
        "supervisor_name": schedule.supervisor_name_of(slot),
        "supervisor_id": _member_label(supervisor),  # what «Volunteer to supervise» sends back as «expected»
        "mine": bool(supervisor) and supervisor == member.personal_code,
        # The supervisor does not speak the participant's language (11 Dec 2026): someone else should take it
        "wrong_language": not _speaks(supervisor, _language_of(slot["participant_code"], rows)),
        "clash": slot["id"] in clashes,
        "note": slot.get("note", ""),
    }


def _missed_for_page(member: TeamLogin, rows: list) -> list[dict]:
    """Sessions nobody came to (Dinara, 14 Dec 2026: «нам нужно отслеживать кто пропустил»): their booking was
    freed (_missed_tick), so they live on only in the events log; the calendar draws them dashed. Like a slot for
    the page, never the condition."""
    found: list[dict] = []
    if not EVENTS_FILE.is_file():
        return found
    for number, raw in enumerate(EVENTS_FILE.read_text(encoding="utf-8").splitlines()):
        if '"missed_session"' not in raw:
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        code = line.get("participant_code", "")
        if line.get("event") != "missed_session" or not line.get("start") or not rows_of(rows, code):
            continue  # a participant whose data was deleted: nothing to show
        supervisor = line.get("supervisor", "")
        found.append({"id": f"missed-{number}", "participant_code": code, **_who_for_page(code, rows, member),
                      "session": line.get("session"), "kind": "time", "start": line["start"], "past": True,
                      "missed": True, "supervisor_name": supervisor, "booked_by_name": "",
                      "mine": bool(supervisor) and supervisor == member.display_name,
                      "wrong_language": False, "clash": False, "note": ""})
    return found


def _slots_without_supervisor(viewer: TeamLogin | None = None) -> list[dict]:
    """Booked slots that are not over and have nobody to supervise them yet (11 Dec 2026), earliest
    first: for «Volunteer to supervise» on My page and the count on Supervision. Code, language and
    mode (the number only for those who see conditions), never the condition."""
    rows = _assignments()
    found = []
    for slot in schedule_store.slots():
        if schedule.is_over(slot) or schedule.supervisor_of(slot):
            continue
        found.append({"id": slot["id"], "kind": slot.get("kind", "time"), "start": slot["start"],
                      "session": slot["session"], **_who_for_page(slot["participant_code"], rows, viewer)})
    return found


def _my_upcoming_sessions(code: str, viewer: TeamLogin | None = None) -> list[dict]:
    """The booked sessions this team member supervises that are not over, earliest first: code,
    language, mode, session, when, and whether the participant booked it."""
    rows = _assignments()
    found = []
    for slot in schedule_store.slots():
        if schedule.supervisor_of(slot) != code or schedule.is_over(slot):
            continue
        found.append({"id": slot["id"], "kind": slot.get("kind", "time"), "start": slot["start"],
                      "session": slot["session"], "by_participant": slot.get("booked_by_name") == "participant",
                      **_who_for_page(slot["participant_code"], rows, viewer)})
    return found


@app.get("/api/team/schedule")
def team_schedule(request: Request):
    """The Schedule tab: every slot, the participants who can be booked, the settings, the latest changes.
    Code, number (P001), language, text or voice: never the persona, its gender (the condition) or a name."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    rows = _assignments()
    clashes = schedule_store.clashes()
    slots = [_slot_for_page(slot, member, clashes, rows) for slot in schedule_store.slots()]
    languages = _team_languages()
    people = []
    for code in sorted({row.participant_code for row in rows} - set(sandbox_store.runs())):
        session, state = _next_session_of(code)
        total = len(rows_of(rows, code))
        slot = schedule_store.slot_for(code, session) if session else None
        test = _is_test(rows_of(rows, code))
        people.append({"participant_code": code, "next_session": session, "total_sessions": total,
                       "state": state, "booked": slot is not None, "test": test,
                       "slot": {"kind": slot.get("kind", "time"), "start": slot["start"]} if slot else None,
                       **_who_for_page(code, rows, member)})
    people.sort(key=lambda person: (person["number"], person["code"]))
    return {
        "result": "ok",
        "slots": slots,
        "missed": _missed_for_page(member, rows),  # 14 Dec 2026: the calendar shows who did not come
        "participants": people,
        # Who can be chosen as a slot's supervisor: names and labels, never personal codes
        "supervisors": [{"id": _member_label(user.personal_code), "name": user.display_name or "?",
                         "me": user.personal_code == member.personal_code,
                         "languages": sorted(languages.get(user.personal_code, {"EN"}))} for user in _supervisors()],
        "settings": {"lock": schedule.LOCK_ON, "open_before": schedule.OPEN_BEFORE,
                     "close_after": schedule.CLOSE_AFTER, "zone": "Europe/Istanbul"},
        "history": schedule_store.history()[-40:][::-1],  # newest first
    }


class BookRequest(BaseModel):
    participant_code: str
    kind: str = "time"  # "time", "day" (any time that day) or "open" (any time until cancelled)
    day: str = ""       # "2026-12-07" (not for "open")
    time: str = ""      # "14:00", Istanbul time (only for "time")
    note: str = ""
    supervisor: str = "me"  # "me", "" (nobody yet) or a label from «supervisors» (11 Dec 2026)


class SupervisorRequest(BaseModel):
    id: str
    supervisor: str     # "me", "" (nobody) or a label from «supervisors»
    expected: str = ""  # the supervisor_id the page showed ("" = nobody): someone faster -> 409
    anyway: bool = False  # «not your language: supervise anyway?» answered yes (13 Dec 2026, as for requests)


def _start_from(kind: str, day: str, time_text: str) -> datetime | JSONResponse:
    try:
        start = schedule.start_for(kind, day, time_text)
    except ValueError:
        return JSONResponse({"result": "bad_time"}, status_code=400)
    if schedule.is_over({"kind": kind, "start": start.isoformat()}):
        return JSONResponse({"result": "past"}, status_code=400)  # its window would already be over
    return start


@app.post("/api/team/schedule/book")
def team_schedule_book(body: BookRequest, request: Request):
    """Book the participant's next session, with its supervisor: «me» (the default), someone of the team,
    or nobody yet (11 Dec 2026; before, whoever booked supervised)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    session, state = _next_session_of(code)
    if state == "unknown":
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    if session is None:
        return JSONResponse({"result": state}, status_code=409)  # withdrawn or finished
    start = _start_from(body.kind, body.day, body.time)
    if isinstance(start, JSONResponse):
        return start
    if len(body.note) > 300:
        return JSONResponse({"result": "bad_note"}, status_code=400)
    chosen = _supervisor_by_label(body.supervisor, member)
    if chosen is None:
        return JSONResponse({"result": "unknown_supervisor"}, status_code=400)
    if not _speaks(chosen[0], _language_of(code)):
        return JSONResponse({"result": "wrong_language", "language": _language_of(code)}, status_code=409)
    try:
        slot = schedule_store.book(code, session, start, member.personal_code,
                                   member.display_name or member.personal_code, body.note.strip(), body.kind,
                                   supervisor=chosen[0], supervisor_name=chosen[1])
    except ValueError:
        return JSONResponse({"result": "already_booked"}, status_code=409)
    _supervisor_change_letters(slot, "", chosen[0], chosen[1], member)  # booked for someone else: they hear of it
    return {"result": "booked", "slot": _slot_for_page(slot, member, schedule_store.clashes())}


@app.post("/api/team/schedule/supervisor")
def team_schedule_supervisor(body: SupervisorRequest, request: Request):
    """«Volunteer to supervise», «Take this slot», «Give it up»: a new supervisor for a slot. Two at once: the
    first one wins, the other hears who supervises it now (409)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    chosen = _supervisor_by_label(body.supervisor, member)
    if chosen is None:
        return JSONResponse({"result": "unknown_supervisor"}, status_code=400)
    current = next((slot for slot in schedule_store.slots() if slot["id"] == body.id), None)
    if current is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if not body.anyway and not _speaks(chosen[0], _language_of(current["participant_code"])):
        return JSONResponse({"result": "wrong_language", "language": _language_of(current["participant_code"])},
                            status_code=409)
    expected = next((user.personal_code for user in _supervisors()
                     if body.expected and _member_label(user.personal_code) == body.expected), "")
    if body.expected and not expected:
        expected = "?"  # a label from before a restart: it cannot match, the page is shown the present one
    try:
        slot = schedule_store.set_supervisor(body.id, expected, chosen[0], chosen[1],
                                             member.display_name or member.personal_code)
    except KeyError:
        return JSONResponse({"result": "not_found"}, status_code=404)
    except ValueError as now_name:
        return JSONResponse({"result": "already", "by": str(now_name) or "nobody"}, status_code=409)
    _supervisor_change_letters(slot, schedule.supervisor_of(current), chosen[0], chosen[1], member)
    return {"result": "set", "slot": _slot_for_page(slot, member, schedule_store.clashes())}


# No «Move» or «Cancel» for the team (Dinara, 12 Dec 2026: a time is changed only with the participant;
# they move their own bookings on «My sessions», a missed booking frees itself, Withdraw cancels the rest).


# --- The participant's own page «My sessions» and the team's availability (11 Dec 2026) ---
# Dinara's decisions: the team marks free windows on the Availability sub-tab (a day and a stretch of
# time); a participant books all three sessions from them on «My sessions», one a day and in order, and
# moves a booking until 2 hours before it; the owner of the window supervises the session and gets a
# letter. The participant sees the supervisor's first name (they may need to ask that person for help).

_plan_lock = threading.Lock()  # two participants never get the same hour of one team member

SCHEDULE_LETTERS = {
    "booked": ("A participant booked a session with you",
               "a participant booked session {session} for {when} (Turkey time) from your availability. "
               "You supervise it: you get a letter when they wait to come in.\n\nThe Schedule: {link}"),
    "moved": ("A participant moved a session with you",
              "a participant moved session {session} from {before} to {when} (Turkey time). You still supervise "
              "it.\n\nThe Schedule: {link}"),
    "moved_away": ("A session moved away from you",
                   "a participant moved session {session} from {before} (Turkey time) to another time. "
                   "Someone else supervises it now; nothing to do for you.\n\nThe Schedule: {link}"),
    # The team changes a session's supervisor on the Schedule (Dinara, 11 Dec 2026)
    "given": ("You supervise a session now",
              "{by} made you the supervisor of session {session} ({number}, {language}) on {when} (Turkey time). "
              "You get a letter when the participant waits to come in.\n\nThe Schedule: {link}"),
    # A participant is withdrawn: their sessions are cancelled (12 Dec 2026)
    "withdrawn": ("A session is cancelled: the participant was withdrawn",
                  "{by} withdrew participant {number} ({language}) from the study, so session {session} on {when} "
                  "(Turkey time) is cancelled. Nothing to do for you.\n\nThe Schedule: {link}"),
    "taken_away": ("A session went to someone else",
                   "{by} gave session {session} ({number}, {language}) on {when} (Turkey time) to {now}. "
                   "You no longer supervise it; nothing to do for you.\n\nThe Schedule: {link}"),
}


def _slot_when_text(slot: dict) -> str:
    """When a slot is, for a letter: «Sat 12 Dec, 16:00», «Sat 12 Dec, any time» or «any time»."""
    kind = slot.get("kind", "time")
    if kind == "open":
        return "any time until cancelled"
    if kind == "day":
        return datetime.fromisoformat(slot["start"]).astimezone(schedule.ZONE).strftime("%a %d %b").replace(" 0", " ") + ", any time"
    return _when_text(slot["start"])


def _supervisor_change_letters(slot: dict, before: str, after: str, after_name: str, member: TeamLogin) -> None:
    """The team gave a slot to another supervisor: the new one and the one before hear of it (not the one
    who did it: they know). The participant's 6-character code and language (Dinara, 11 Dec 2026: the code
    is how the team knows the person), never the number of the plan's row or the condition."""
    if before == after:
        return
    who = _who_for_page(slot["participant_code"], _assignments())
    words = {"by": member.display_name or "A team member", "session": slot["session"], "number": who["code"],
             "language": who["language"], "when": _slot_when_text(slot)}
    if after and after != member.personal_code:
        _send_schedule_letter(after, "given", **words)
    if before and before != member.personal_code:
        _send_schedule_letter(before, "taken_away", now=after_name or "nobody yet", **words)


def _when_text(iso: str) -> str:
    """«2026-12-12T16:00+03:00» -> «Sat 12 Dec, 16:00»."""
    moment = datetime.fromisoformat(iso).astimezone(schedule.ZONE)
    return moment.strftime("%a %d %b, %H:%M").replace(" 0", " ")


def _send_schedule_letter(member: str, kind: str, **words) -> None:
    """One letter of SCHEDULE_LETTERS to one team member, in the background (failures: Problems)."""
    contact = _supervisor_contacts().get(member)
    if contact is None or not mailer.is_configured():
        log.info("schedule letter %s not sent: %s", kind, "no address" if contact is None else "no mailbox")
        return
    subject, text = SCHEDULE_LETTERS[kind]
    words = {"link": mailer.SITE + "/schedule.html", **words}
    first = contact["name"].split()[0] if contact["name"].strip() else "colleague"
    body = f"Dear {first},\n\n" + _sentence(text.format(**words)) + LETTER_SIGNATURE

    def job() -> None:
        try:
            mailer.send(contact["email"], "CBT site: " + subject, body)
        except Exception as trouble:  # noqa: BLE001
            _note_problem("mail_failed", detail=f"{kind} to {contact['name']}: {type(trouble).__name__}")

    _mail_soon(job)


def _first_name(name: str) -> str:
    return name.strip().split()[0] if name.strip() else ""


def _plan_of(code: str) -> dict:
    """What «My sessions» shows: the sessions, the free times, whether a session can start now.
    No internal ID, no condition, no persona: the number of the session, times, the supervisor's first name."""
    rows = sorted(rows_of(_assignments(), code), key=lambda row: row.session)
    if not rows:
        return _invitation_plan(code)
    test = _is_test(rows)
    today = date.today()
    now = schedule.now()
    slots = schedule_store.slots()
    mine = {slot["session"]: slot for slot in slots if slot["participant_code"] == code}
    parts = rows[0].internal_id.split("-")
    person = progress.of(code)
    sessions = []
    for row in rows:
        record = person["sessions"].get(str(row.session)) or {}
        slot = mine.get(row.session)
        if progress.is_complete(code, row.session, today):
            item = {"number": row.session, "status": "done"}
        elif record.get("status") == "started":
            item = {"number": row.session, "status": "started"}
        elif slot is not None:
            start = datetime.fromisoformat(slot["start"])
            item = {"number": row.session, "status": "booked", "start": slot["start"], "kind": slot.get("kind", "time"),
                    "with": _first_name(schedule.supervisor_name_of(slot)),
                    "may_move": slot.get("kind", "time") == "time"
                    and start - now >= timedelta(minutes=availability.BOOK_AHEAD_MINUTES)}
        else:
            item = {"number": row.session, "status": "open"}
        sessions.append(item)
    assignment, state = choose_session(rows, progress, today, SAME_DAY_SESSIONS or test)
    can_start = state == "open" and assignment is not None and _schedule_refusal(assignment) is None
    return {
        "result": "ok",
        "requests": _requests_for_page(code),
        "language": (parts[3] if len(parts) > 3 else "EN").lower(),
        "sessions": sessions,
        "state": state,                       # open, not_today, finished, on_hold, withdrawn
        "start_now": assignment.session if can_start else None,
        "test": test,                          # a test participant: no booking needed
        "email_on_file": email_store.on_file(code) is not None,  # «our letters come from …» (13 Dec 2026)
        "free": list(availability.free_starts(_windows_for(_language_of(code, rows)), slots, now)),
        "book_ahead_minutes": availability.BOOK_AHEAD_MINUTES,
    }


def _invitation_plan(code: str) -> dict:
    """«My sessions» for an invitation not used yet: three open sessions and the free times of its language;
    «full» when no row of the plan is left for its language and mode (11 Dec 2026)."""
    invitation = invitation_store.get(code) or {"language": "EN", "mode": "either"}
    other = invitation_store.other_mode(code)  # no place in their mode, one in the other: they are asked
    places = invitation_store.other_places(code)  # and every other free place, other languages too (12 Dec)
    elsewhere = [p for p in places if p["language"] != invitation["language"]]
    full = not invitation_store.has_place(code)
    free = [] if full else list(availability.free_starts(_windows_for(invitation["language"]),
                                                          schedule_store.slots(), schedule.now()))
    return {
        "result": "ok",
        "language": invitation["language"].lower(),
        "sessions": [{"number": n, "status": "open"} for n in (1, 2, 3)],
        "state": "open",
        "start_now": None,
        "test": False,
        "email_on_file": email_store.on_file(code) is not None,
        "invitation": True,  # nothing booked yet: session 1 first (it gives them a row of the plan)
        "requests": _requests_for_page(code),
        "full": full and not other and not elsewhere,
        # «text» or «voice»: «no place in your choice; take one with ...?» (only when no other language has one)
        "other_mode": "" if elsewhere else other,
        # all the free places when one is in another language: the person chooses (12 Dec 2026)
        "other_places": places if elsewhere else [],
        "free": free,
        "book_ahead_minutes": availability.BOOK_AHEAD_MINUTES,
    }


# --- «None of these times suits me» (Dinara, 11–12 Dec 2026; server/time_requests.py) ---
# The participant asks for a day and an hour; everyone who speaks their language hears of it; the first
# «I can supervise» books the session. Nobody by the time it starts: the request ends.

REQUEST_TAKEN_LETTER = ("Someone supervises the requested session",
                        "{who} will supervise the session the participant ({code}, {language}) asked for on {when} "
                        "(Turkey time). Nothing to do for you.")
# To the participant, in their language, only if they left an address (deleted after this letter)
REQUEST_ANSWER = {
    "en": {"subject": "CBT Persona Robot – your session time",
           "confirmed": "Dear participant,\n\nthe time you asked for is confirmed: session {session} on {when} (Turkey time). "
                        "At that time, go to cbtpersonarobot.com, select «Log in», enter your code and select «Start session {session}».",
           "expired": "Dear participant,\n\nunfortunately nobody in our team could take the time you asked for ({when}, Turkey time). "
                      "Please choose another time on cbtpersonarobot.com («Log in», then your code).",
           "full": "Dear participant,\n\nthank you for asking for a time. Unfortunately all places in the pilot study have been taken "
                   "in the meantime. If a place opens up, we will contact you.",
           "declined": "Dear participant,\n\nthank you for suggesting a time. Unfortunately we cannot hold session {session} at the time "
                       "you asked for ({when}, Turkey time). Please choose another time on cbtpersonarobot.com («Log in», then your "
                       "code): one of the free times there, or suggest another one.",
           "end": "\n\nIf you have any questions, please write to contact@cbtpersonarobot.com.\n\nKind regards,\nCBT Persona Robot research team\n"},
    "tr": {"subject": "CBT Persona Robot – oturum saatiniz",
           "confirmed": "Sayın katılımcı,\n\nistediğiniz saat onaylandı: {session}. oturum, {when} (Türkiye saati). "
                        "O saatte cbtpersonarobot.com adresinde «Giriş yap» bölümüne kodunuzu girip «{session}. oturumu başlat» düğmesine basın.",
           "expired": "Sayın katılımcı,\n\nne yazık ki istediğiniz saat ({when}, Türkiye saati) için ekibimizden kimse uygun değildi. "
                      "Lütfen cbtpersonarobot.com adresinde («Giriş yap», ardından kodunuz) başka bir saat seçin.",
           "full": "Sayın katılımcı,\n\nsaat talebiniz için teşekkür ederiz. Ne yazık ki bu arada pilot çalışmadaki tüm yerler doldu. "
                   "Yeni bir yer açılırsa sizinle iletişime geçeceğiz.",
           "declined": "Sayın katılımcı,\n\nsaat önerdiğiniz için teşekkür ederiz. Ne yazık ki {session}. oturumu istediğiniz saatte "
                       "({when}, Türkiye saati) yapamıyoruz. Lütfen cbtpersonarobot.com adresinde («Giriş yap», ardından kodunuz) "
                       "başka bir saat seçin: oradaki uygun saatlerden birini ya da başka bir saat önerin.",
           "end": "\n\nSorularınız için contact@cbtpersonarobot.com adresine yazabilirsiniz.\n\nSaygılarımızla,\nCBT Persona Robot araştırma ekibi\n"},
    "ru": {"subject": "CBT Persona Robot — время вашей сессии",
           "confirmed": "Здравствуйте!\n\nВремя, которое вы попросили, подтверждено: сессия {session}, {when} (по времени Турции). "
                        "В это время зайдите на cbtpersonarobot.com, нажмите «Войти», введите код и нажмите «Начать сессию {session}».",
           "expired": "Здравствуйте!\n\nК сожалению, в выбранное вами время ({when}, по времени Турции) никто из команды не смог провести сессию. "
                      "Пожалуйста, выберите другое время на cbtpersonarobot.com («Войти», затем ваш код).",
           "full": "Здравствуйте!\n\nСпасибо, что предложили время. К сожалению, тем временем все места в пилотном исследовании заняты. "
                   "Если появится новое место, мы с вами свяжемся.",
           "declined": "Здравствуйте!\n\nСпасибо, что предложили время. К сожалению, провести сессию {session} в это время "
                       "({when}, по времени Турции) мы не можем. Пожалуйста, выберите другое время на cbtpersonarobot.com "
                       "(«Войти», затем ваш код): одно из свободных или предложите своё.",
           "end": "\n\nЕсли у вас есть вопросы, напишите на contact@cbtpersonarobot.com.\n\nС уважением,\nисследовательская группа CBT Persona Robot\n"},
}


class TimeAskRequest(BaseModel):
    session: int
    day: str        # «2026-12-13»
    time: str       # «18:00», Turkey time
    email: str = "" # optional: to hear the answer; deleted after it


class RequestDecision(BaseModel):
    id: str
    anyway: bool = False  # «I can supervise» in a language not on my list, after the page asked (12 Dec 2026)


def _requests_for_page(code: str) -> list[dict]:
    """The participant's requests, one per session, for their page: waiting, or answered in the last 24 hours."""
    shown = []
    for item in time_request_store.for_page(code):
        if item["status"] != time_requests.OPEN:
            decided = datetime.fromisoformat(item["decided_at"]) if item.get("decided_at") else None
            if decided is None or datetime.now().astimezone() - decided > timedelta(hours=24) or item["status"] == "withdrawn":
                continue
        shown.append({"session": item["session"], "start": item["start"], "status": item["status"],
                      "with": _first_name(item.get("supervisor_name", ""))})
    return shown


def _request_language(code: str) -> str:
    rows = rows_of(_assignments(), code)
    if rows:
        return _language_of(code, rows)
    invitation = invitation_store.get(code)
    return invitation["language"] if invitation else ""


def _answer_participant(item: dict, status: str) -> None:
    """The answer to the address the participant left (if any); the address is already gone from the file."""
    email = (item.get("email") or "").strip() or (email_store.get(item["code"]) or "")
    if not email or not mailer.is_configured():
        return
    texts = REQUEST_ANSWER.get(item["language"].lower(), REQUEST_ANSWER["en"])
    body = texts[status].format(session=item["session"], when=_when_text(item["start"])) + texts["end"]

    def job() -> None:
        try:
            mailer.send(email, texts["subject"], body)
        except Exception as trouble:  # noqa: BLE001
            _note_problem("mail_failed", detail=f"time request answer: {type(trouble).__name__}")

    _mail_soon(job)


def _speakers_of(language: str) -> list[str]:
    languages = _team_languages()
    return [user.personal_code for user in _supervisors() if _speaks(user.personal_code, language, languages)]


def _team_letter(member: str, subject: str, text: str) -> None:
    contact = _supervisor_contacts().get(member)
    if contact is None or not mailer.is_configured():
        return
    first = contact["name"].split()[0] if contact["name"].strip() else "colleague"
    body = f"Dear {first},\n\n" + _sentence(text) + LETTER_SIGNATURE

    def job() -> None:
        try:
            mailer.send(contact["email"], "CBT site: " + subject, body)
        except Exception as trouble:  # noqa: BLE001
            _note_problem("mail_failed", detail=f"time request to {contact['name']}: {type(trouble).__name__}")

    _mail_soon(job)


def _log_refusal(action: str, code: str | None, answer, session: int, when: str) -> None:
    """A refused booking or request, with its reason and the time asked for, in the server log (12 Dec 2026:
    «she tried many dates» could not be checked). The first two characters of the code only, no e-mail."""
    if isinstance(answer, JSONResponse) and answer.status_code >= 400:
        try:
            reason = json.loads(answer.body).get("result", "?")
        except ValueError:
            reason = "?"
        log.info("%s refused: %s… session %s at %s: %s", action, (code or "??")[:2], session, when, reason)


@app.post("/api/participant/request")
def participant_request_time(body: TimeAskRequest, request: Request):
    """«None of these times suits me»: a day and an hour of the participant's own (12 Dec 2026)."""
    answer = _participant_request_time(body, request)
    _log_refusal("time request", _plan_code(request), answer, body.session, f"{body.day} {body.time}")
    return answer


def _participant_request_time(body: TimeAskRequest, request: Request):
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    email = body.email.strip()
    if email and ("@" not in email or len(email) > 200 or " " in email):
        return JSONResponse({"result": "bad_email"}, status_code=400)
    try:
        start = schedule.parse_local(body.day, body.time)
    except ValueError:
        return JSONResponse({"result": "bad_time"}, status_code=400)
    if start <= schedule.now():
        return JSONResponse({"result": "past"}, status_code=400)
    person = progress.of(code)
    if person.get("hold") or person.get("withdrawn") or person.get("consent") == "declined":
        return JSONResponse({"result": "on_hold"}, status_code=409)
    rows = rows_of(_assignments(), code)
    slots = schedule_store.slots()
    move = False
    if rows:
        if not any(row.session == body.session for row in rows):
            return JSONResponse({"result": "no_such_session"}, status_code=404)
        record = person["sessions"].get(str(body.session)) or {}
        if progress.is_complete(code, body.session, date.today()) or record.get("status") == "started":
            return JSONResponse({"result": "done"}, status_code=409)
        existing = next((s for s in slots if s["participant_code"] == code and s["session"] == body.session), None)
        if existing is not None:
            # A session with a time: the request is to move it (12 Dec 2026), until 2 hours before it, as on the page
            if existing.get("kind", "time") != "time" or datetime.fromisoformat(existing["start"]) - schedule.now() \
                    < timedelta(minutes=availability.BOOK_AHEAD_MINUTES):
                return JSONResponse({"result": "too_late"}, status_code=409)
            if datetime.fromisoformat(existing["start"]) == start:
                # the time asked for is already theirs (13 Dec 2026): no request, no letter to the team
                return JSONResponse({"result": "same_time"}, status_code=409)
            move = True
        # The other sessions as they will be: a waiting request counts as its time (one day each, in order)
        mine_waiting = {key: r for key, r in time_request_store.waiting().items() if r["code"] == code}
        asked = {r["session"] for r in mine_waiting.values()}
        planned = [s for s in slots if not (s["participant_code"] == code and s["session"] in asked)]
        planned += [{"id": key, "participant_code": code, "session": r["session"], "start": r["start"], "kind": "time"}
                    for key, r in mine_waiting.items() if r["session"] != body.session]
        problem = _order_problem(code, rows, person, planned, body.session, start)
        if problem:
            return JSONResponse({"result": problem}, status_code=409)
    else:
        invitation = invitation_store.get(code)
        if invitation is None:
            return JSONResponse({"result": "unknown"}, status_code=401)
        if body.session != 1:
            return JSONResponse({"result": "order"}, status_code=409)  # the first booking is session 1
        if not invitation_store.has_place(code):
            return JSONResponse({"result": "full"}, status_code=409)
    language = _request_language(code)
    try:
        item = time_request_store.add(code, body.session, start.isoformat(timespec="minutes"), language, email, move)
    except ValueError:
        return JSONResponse({"result": "already"}, status_code=409)
    # The team's letter goes out a minute later, with the participant's other requests (_announce_requests)
    log.info("%s…: asks for session %s at %s", code[:2], body.session, item["start"])
    return {"result": "asked", "plan": _plan_of(code)}


class WithdrawRequest(BaseModel):
    session: int = 0  # 0: the latest waiting one


@app.post("/api/participant/request/withdraw")
def participant_request_withdraw(request: Request, body: WithdrawRequest | None = None):
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    session = body.session if body is not None else 0
    waiting = [item for item in time_request_store.for_page(code) if item["status"] == time_requests.OPEN
               and (not session or item["session"] == session)]
    item = waiting[-1] if waiting else None
    if item is None:
        return JSONResponse({"result": "nothing"}, status_code=409)
    time_request_store.decide(item["id"], "withdrawn")  # the address goes with it
    return {"result": "withdrawn", "plan": _plan_of(code)}


def _requests_for_member(member: TeamLogin) -> list[dict]:
    """Waiting requests in this member's languages, earliest first, for My page. The lead (ADMIN) sees them all,
    to decline any (12 Dec 2026); «I can supervise» only where she speaks the language (may_supervise)."""
    mine = _team_languages().get(member.personal_code, {"EN"})
    slots = schedule_store.slots()
    found = []
    for key, item in time_request_store.waiting().items():
        if item["language"] in mine or member.role == "ADMIN":
            before = next((s["start"] for s in slots if item.get("move") and s["participant_code"] == item["code"]
                           and s["session"] == item["session"]), "")
            found.append({"id": key, "start": item["start"], "session": item["session"], "code": item["code"],
                          "language": item["language"], "instead_of": before, "may_supervise": item["language"] in mine})
    return sorted(found, key=lambda item: item["start"])


@app.get("/api/team/requests")
def team_requests(request: Request):
    """The Requests sub-tab (12 Dec 2026): every waiting request in every language, and the answered ones of
    the last 7 days. «I can supervise» for everyone (a language not on one's list is asked about first);
    «Decline» for the lead only."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    mine = _team_languages().get(member.personal_code, {"EN"})
    slots = schedule_store.slots()
    week_ago = datetime.now().astimezone() - timedelta(days=7)
    waiting, answered = [], []
    for key, item in time_request_store.all().items():
        row = {"id": key, "start": item["start"], "session": item["session"], "code": item["code"],
               "language": item["language"], "made_at": item.get("made_at", ""), "status": item["status"],
               "decided_at": item.get("decided_at", ""), "by": item.get("supervisor_name", ""),
               "speaks": item["language"] in mine}
        if item["status"] == time_requests.OPEN:
            row["instead_of"] = next((s["start"] for s in slots if item.get("move") and s["participant_code"] == item["code"]
                                      and s["session"] == item["session"]), "")
            waiting.append(row)
        elif row["decided_at"] and datetime.fromisoformat(row["decided_at"]) >= week_ago:
            answered.append(row)
    waiting.sort(key=lambda row: row["start"])
    answered.sort(key=lambda row: row["decided_at"], reverse=True)
    return {"result": "ok", "waiting": waiting, "answered": answered, "may_decline": member.role == "ADMIN",
            "my_languages": sorted(mine)}


@app.post("/api/team/request/decline")
def team_request_decline(body: RequestDecision, request: Request):
    """«Decline» (the lead only, 12 Dec 2026): the time cannot be held. The participant gets a letter (if an
    address is known) and may ask for another time at once; the request leaves the team's lists."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if member.role != "ADMIN":
        return JSONResponse({"result": "admin_only"}, status_code=403)
    try:
        answered = time_request_store.decide(body.id, "declined", member.personal_code, member.display_name or "")
    except KeyError:
        return JSONResponse({"result": "not_found"}, status_code=404)
    except ValueError as already:
        return JSONResponse({"result": "already", "status": str(already)}, status_code=409)
    _answer_participant(answered, "declined")
    log.info("%s…: request for session %s declined by %s", answered["code"][:2], answered["session"], member.personal_code)
    return {"result": "declined", "told": bool((answered.get("email") or "").strip() or email_store.get(answered["code"]))}


@app.post("/api/team/request/confirm")
def team_request_confirm(body: RequestDecision, request: Request):
    """«I can supervise»: the first one books the requested session and supervises it."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    item = time_request_store.get(body.id)
    if item is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if not _speaks(member.personal_code, item["language"]) and not body.anyway:
        # the page asks «not on your list: supervise anyway?» and sends anyway=true (Dinara, 12 Dec 2026)
        return JSONResponse({"result": "wrong_language", "language": item["language"]}, status_code=409)
    start = datetime.fromisoformat(item["start"])
    with _plan_lock:
        item = time_request_store.get(body.id)
        if item["status"] != time_requests.OPEN:
            return JSONResponse({"result": "already", "by": item.get("supervisor_name") or item["status"]}, status_code=409)
        slots = schedule_store.slots()
        if availability._busy(member.personal_code, start, slots):
            return JSONResponse({"result": "busy"}, status_code=409)  # another session of yours within the hour
        code = item["code"]
        if not rows_of(_assignments(), code):
            if invitation_store.claim(code) is None:  # an invitation: the row comes now, if one is left
                answered = time_request_store.decide(body.id, "full")
                _answer_participant(answered, "full")
                return JSONResponse({"result": "full"}, status_code=409)
        existing = next((s for s in slots if s["participant_code"] == code and s["session"] == item["session"]), None)
        name = member.display_name or member.personal_code
        before_supervisor = ""
        if existing is not None and item.get("move"):
            # The request moves a booked session (12 Dec 2026): its supervisor is now the one who said yes
            before_supervisor = schedule.supervisor_of(existing)
            before_when = _when_text(existing["start"])
            schedule_store.move_with_supervisor(existing["id"], start, member.personal_code, name, "participant (asked)")
        elif existing is not None:
            time_request_store.decide(body.id, "withdrawn")  # they booked another time meanwhile
            return JSONResponse({"result": "booked_meanwhile"}, status_code=409)
        else:
            schedule_store.book(code, item["session"], start, member.personal_code, name,
                                "asked for by the participant", "time", supervisor=member.personal_code, supervisor_name=name)
        answered = time_request_store.decide(body.id, "confirmed", member.personal_code, name)
    if before_supervisor and before_supervisor != member.personal_code:
        _send_schedule_letter(before_supervisor, "moved_away", session=item["session"], before=before_when)
    _answer_participant(answered, "confirmed")
    confirmed_slot = schedule_store.slot_for(code, item["session"])
    if confirmed_slot is not None and (answered.get("email") or email_store.get(code)):
        _mark_letter(f"booked:{confirmed_slot['id']}:{confirmed_slot['start']}")  # the answer was the confirmation
    words = {"who": name, "code": code, "language": item["language"], "when": _when_text(item["start"])}
    for other in _speakers_of(item["language"]):
        if other != member.personal_code:
            _team_letter(other, REQUEST_TAKEN_LETTER[0], REQUEST_TAKEN_LETTER[1].format(**words))
    log.info("%s…: request for %s confirmed by %s", code[:2], item["start"], member.personal_code)
    return {"result": "confirmed"}


REQUEST_GATHER_SECONDS = 60  # requests of one participant made within a minute go to the team in one letter


def _announce_requests(now: float) -> None:
    """The team hears of new requests: one letter per participant for those sent close together, to everyone
    who speaks their language."""
    fresh = time_request_store.unannounced()
    by_code: dict[str, list[tuple[str, dict]]] = {}
    for key, item in fresh.items():
        by_code.setdefault(item["code"], []).append((key, item))
    slots = schedule_store.slots()
    for code, items in by_code.items():
        newest = max(datetime.fromisoformat(item["made_at"]).timestamp() for _, item in items)
        if now - newest < REQUEST_GATHER_SECONDS:
            continue  # wait: they may be sending the next one
        items.sort(key=lambda pair: pair[1]["session"])
        lines = []
        for _, item in items:
            before = next((s["start"] for s in slots if item.get("move") and s["participant_code"] == code
                           and s["session"] == item["session"]), "")
            lines.append(f"  session {item['session']}: {_when_text(item['start'])}"
                         + (f" (instead of {_when_text(before)})" if before else ""))
        language = items[0][1]["language"]
        subject = ("A participant asks for a session at " + _when_text(items[0][1]["start"]) if len(items) == 1
                   else f"A participant asks for {len(items)} session times")
        text = (f"a participant ({code}, {language}) asks for these times (Turkey time): none of the free times "
                "suited them.\n\n" + "\n".join(lines) + "\n\nIf you can supervise one of them, please press «I can "
                "supervise» on My page; the first one to press it supervises that session and the participant hears "
                "that it is booked.\n\nMy page: " + mailer.SITE + "/home.html")
        for member in _speakers_of(language):
            _team_letter(member, subject, text)
        time_request_store.mark_announced([key for key, _ in items])


def _time_requests_tick(now: float) -> None:
    """New requests: the team's letter. A request nobody has taken by its time ends; the participant chooses
    another time."""
    _announce_requests(now)
    moment = datetime.fromtimestamp(now, schedule.ZONE)
    for key, item in time_request_store.waiting().items():
        if datetime.fromisoformat(item["start"]) <= moment:
            try:
                answered = time_request_store.decide(key, "expired")
            except (KeyError, ValueError):
                continue
            _answer_participant(answered, "expired")


# --- The morning letter (Dinara, 11–12 Dec 2026) ---
# Every morning at DIGEST_HOUR (Turkey time) each team member who may supervise gets what concerns them,
# only if there is something: their sessions today, sessions and times asked for in their languages that
# have nobody yet. The lead and the coordinator (those who see conditions) get the whole pilot: who has not
# come in after the code, whose reminder is due (after 1 and 3 days; sent by hand: the addresses are not on
# the server), who has been silent for 5 days (their decision), who has not booked all sessions, the free
# times by language for the next 3 days, and yesterday's stops and problems. Codes and numbers only, no names.

DIGEST_HOUR = int(os.environ.get("CBT_DIGEST_HOUR", "9"))
DIGEST_STATE_FILE = DATA_DIR / "data" / "digest_sent.json"
REMINDER_DAYS = (1, 3)
SILENT_DAYS = 5


def _short_day(moment: datetime) -> str:
    return moment.strftime("%a %d %b").replace(" 0", " ")


def _study_codes(rows: list) -> list[str]:
    """Participants of the study (not test, not team tasks, not the sandbox): their codes."""
    found = []
    for code in dict.fromkeys(row.participant_code for row in rows):
        mine = rows_of(rows, code)
        number = mine[0].internal_id.split("-")[0]
        if number[:1] in "PM" and number[1:].isdigit() and int(number[1:]) < 900 and sandbox_store.get(code) is None:
            found.append(code)
    return found


def _digest_sections(member: TeamLogin, now: datetime) -> list[tuple[str, list[str]]]:
    rows = _assignments()
    slots = schedule_store.slots()
    languages = _team_languages().get(member.personal_code, {"EN"})
    lead = _sees_conditions(member)
    today = now.date().isoformat()
    study = set(_study_codes(rows))
    sections: list[tuple[str, list[str]]] = []

    def who(code: str) -> str:
        info = _who_for_page(code, rows, member)
        # a letter: the number of the plan's row only for the lead and the coordinator (e-mail is less safe
        # than the team's pages, where the whole core team sees it since 12 Dec 2026)
        return " · ".join(part for part in (code, info["language"], info["mode"], info["number"] if lead else "") if part)

    todays = sorted((s for s in slots if s["start"][:10] == today and s["participant_code"] in study), key=lambda s: s["start"])
    mine = [s for s in todays if schedule.supervisor_of(s) == member.personal_code]
    shown = todays if lead else mine
    if shown:
        sections.append(("Sessions today" if lead else "Your sessions today", [
            f"{s['start'][11:16]}  {who(s['participant_code'])} · session {s['session']} · "
            + (schedule.supervisor_name_of(s) or "NO SUPERVISOR YET") for s in shown]))

    asked = _requests_for_member(member)
    if asked:
        sections.append(("Times participants asked for (press «I can supervise» on My page)", [
            f"{_when_text(r['start'])}  {who(r['code'])} · session {r['session']}" for r in asked]))

    soon = now + timedelta(days=3)
    nobody = [s for s in slots if s["participant_code"] in study and not schedule.supervisor_of(s)
              and not schedule.is_over(s) and datetime.fromisoformat(s["start"]) <= soon
              and _language_of(s["participant_code"], rows) in languages]
    if nobody:
        sections.append(("Sessions without a supervisor, next 3 days (volunteer on My page)", [
            f"{_when_text(s['start'])}  {who(s['participant_code'])} · session {s['session']}"
            for s in sorted(nobody, key=lambda s: s["start"])]))

    offers = [item for item in transfer_store.all() if item["status"] == "open" and item["to"] == member.personal_code]
    if offers:  # «Give it up» (13 Dec 2026): asked by name; requests to anyone show on My page only
        sections.append(("Tasks someone asks you to take (accept or decline on My page)", [
            f"{TASK_LABELS.get(item['task_type'], item['task_type'])} from {item['from_name']}: «{item['reason']}»"
            for item in offers]))

    if not lead:
        return sections

    logged_in = set(plan_logins.values())
    waiting_codes, due, silent = [], [], []
    for code, item in sorted(invitation_store.all().items(), key=lambda pair: pair[1]["made_at"]):
        if item.get("number") or progress.of(code).get("withdrawn"):
            continue
        made = datetime.fromisoformat(item["made_at"])
        days = (now - made).total_seconds() / 86400
        sent = item.get("reminders", [])
        line = (f"{code} · {item['language']} · {item['mode']} · code since {_short_day(made)}"
                f" · {'logged in, nothing booked' if code in logged_in else 'not logged in'}"
                f" · reminders sent: {len(sent)}")
        waiting_codes.append(line)
        if days >= SILENT_DAYS:
            silent.append(f"{code} · {item['language']} · {int(days)} days since the code: keep waiting, or take the code back?")
        elif len(sent) < len(REMINDER_DAYS) and days >= REMINDER_DAYS[len(sent)] and email_store.get(code) is None:
            due.append(f"{code} · {item['language']} · reminder {len(sent) + 1} is due ({int(days)} days since the code)")
    waiting_help = [item for item in support_store.all().values() if item["status"] == "open"]
    if waiting_help and member.role == "ADMIN":
        sections.append(("Technical help waiting for an answer (the Support tab)", [
            f"{item['code'] or 'not logged in'} · {item['language'].upper()} · «{item['messages'][-1]['text'][:80]}»"
            for item in waiting_help]))
    if due:
        sections.append(("Reminders due, no e-mail on file (send them by hand, or add the address)", due))
    if silent:
        sections.append((f"Silent for {SILENT_DAYS} days or more: your decision", silent))
    if waiting_codes:
        sections.append(("Codes not used yet (no row of the plan until they book)", waiting_codes))

    partly = []
    for code in sorted(study):
        session, state = _next_session_of(code)
        if state != "open":
            continue
        mine_rows = rows_of(rows, code)
        open_sessions = [r.session for r in mine_rows if not progress.is_complete(code, r.session, now.date())]
        unbooked = [n for n in open_sessions if not any(s["participant_code"] == code and s["session"] == n for s in slots)]
        if unbooked:
            partly.append(f"{who(code)} · no time yet for session " + ", ".join(str(n) for n in unbooked))
    if partly:
        sections.append(("Not all sessions booked", partly))

    free_lines = []
    for language in ("TR", "EN", "RU"):
        free = availability.free_starts(_windows_for(language), slots, schedule.now())
        counts = []
        for n in range(3):
            day = (now + timedelta(days=n)).date().isoformat()
            counts.append(f"{_short_day(now + timedelta(days=n))}: {sum(1 for start in free if start[:10] == day)}")
        free_lines.append(f"{language}: " + ", ".join(counts) + " free starts")
    sections.append(("Free times by language, next 3 days", free_lines))

    yesterday = (now - timedelta(days=1)).date().isoformat()
    stops = resumed = done = 0
    missed: list[str] = []  # who did not come (their booking was freed; 12 Dec 2026)
    early: list[str] = []   # who ended early, and why (13 Dec 2026)
    try:
        for line in EVENTS_FILE.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("time", "")[:10] != yesterday or event.get("participant_code") not in study:
                continue
            stops += event.get("event") == "stopped_by_safety_check"
            resumed += event.get("event") == "safety_stop_undone"
            done += event.get("event") in ("ended_by_participant", "ended_by_intuition")  # the tracker no longer ends (12 Dec)
            if event.get("event") == "missed_session":
                missed.append(f"{event['participant_code']} session {event.get('session')}")
            if event.get("event") == "ended_by_participant" and event.get("early"):
                early.append(f"{event['participant_code']} session {event.get('session')}, minute {event.get('minute')}: "
                             + END_REASON_TEXTS.get(event.get("reason", ""), event.get("reason", "")))
    except (OSError, ValueError):
        pass
    kinds: dict[str, int] = {}
    try:
        for line in PROBLEMS_FILE.read_text(encoding="utf-8").splitlines():
            problem = json.loads(line)
            if problem.get("time", "")[:10] == yesterday:
                kinds[problem.get("kind", "?")] = kinds.get(problem.get("kind", "?"), 0) + 1
    except (OSError, ValueError):
        pass
    try:
        undecided = [item for item in _study_flags(flag_reviews.latest()) if not item["review"] and not item["test"]]
    except Exception:  # noqa: BLE001 - the letter goes without this line
        undecided = []
    sections.append(("Flags", [f"without a decision: {len(undecided)} (Sessions → Flags)" if undecided
                               else "every flag has a decision"]))
    sections.append(("Yesterday", [f"sessions ended: {done} · safety stops: {stops} (let go on: {resumed})",
                                   "did not come (they choose a new time on «My sessions»; you may write to them): "
                                   + (", ".join(missed) or "nobody"),
                                   "ended early: " + ("; ".join(early) or "nobody"),
                                   "problems: " + (", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none")]))
    return sections


def _digest_text(member: TeamLogin, now: datetime) -> tuple[str, str] | None:
    """The morning letter for this member, or None when nothing concerns them (the lead always gets one)."""
    sections = _digest_sections(member, now)
    if not sections:
        return None
    first = (member.display_name or "colleague").split()[0]
    parts = [f"Dear {first},", f"the pilot on {_short_day(now)} (Turkey time)."]
    for title, lines in sections:
        parts.append(title.upper() + "\n" + "\n".join("  " + line for line in lines))
    parts.append("My page: " + mailer.SITE + "/home.html")
    return f"CBT site: the pilot this morning ({_short_day(now)})", "\n\n".join(parts) + LETTER_SIGNATURE


def _digest_tick(now: float) -> None:
    """Once a day, from DIGEST_HOUR on: the morning letters."""
    moment = datetime.fromtimestamp(now, schedule.ZONE)
    if moment.hour < DIGEST_HOUR:
        return
    try:
        sent_on = json.loads(DIGEST_STATE_FILE.read_text(encoding="utf-8")).get("date")
    except (OSError, ValueError):
        sent_on = None
    if sent_on == moment.date().isoformat():
        return
    DIGEST_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    DIGEST_STATE_FILE.write_text(json.dumps({"date": moment.date().isoformat()}), encoding="utf-8")  # first: never twice
    if not mailer.is_configured():
        return
    contacts = _supervisor_contacts()
    for user in _supervisors():
        contact = contacts.get(user.personal_code)
        if contact is None:
            continue
        member = TeamLogin(personal_code=user.personal_code, role=user.role, display_name=user.display_name)
        letter = _digest_text(member, moment)
        if letter is None:
            continue
        subject, body = letter

        def job(address=contact["email"], subject=subject, body=body, name=contact["name"]) -> None:
            try:
                mailer.send(address, subject, body)
            except Exception as trouble:  # noqa: BLE001
                _note_problem("mail_failed", detail=f"morning letter to {name}: {type(trouble).__name__}")

        _mail_soon(job)


@app.get("/api/team/digest")
def team_digest(request: Request):
    """The morning letter as it would be now, for this team member (to look at it any time)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    letter = _digest_text(member, datetime.now(schedule.ZONE))
    return {"result": "ok", "subject": letter[0] if letter else "", "text": letter[1] if letter else ""}


@app.get("/api/participant/plan")
def participant_plan(request: Request):
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    return _plan_of(code)


def _claim_for_booking(code: str, body) -> str | JSONResponse:
    """Before an invitation's first booking: the time must be free in its language, then a row is claimed."""
    invitation = invitation_store.get(code)
    if invitation is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if body.session != 1:
        return JSONResponse({"result": "order"}, status_code=409)  # the first booking is session 1
    try:
        key = datetime.fromisoformat(body.start).astimezone(schedule.ZONE).isoformat(timespec="minutes")
    except ValueError:
        return JSONResponse({"result": "bad_time"}, status_code=400)
    with _plan_lock:
        free = availability.free_starts(_windows_for(invitation["language"]), schedule_store.slots(), schedule.now())
        if key not in free:
            return JSONResponse({"result": "taken"}, status_code=409)
        number = invitation_store.claim(code)
    if number is None:
        return JSONResponse({"result": "full"}, status_code=409)
    log.info("%s…: an invitation took %s", code[:2], number)
    return number


class OtherPlaceRequest(BaseModel):
    language: str  # EN, TR, RU
    mode: str      # «text» or «voice»: one of the places the page offered


@app.post("/api/participant/other-place")
def participant_other_place(body: OtherPlaceRequest, request: Request):
    """«Русский, текстом»: an invitation without a place in its language and mode takes another free place
    (Dinara, 12 Dec 2026). The page then shows the times of that language."""
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    wanted = {"language": body.language.strip().upper(), "mode": body.mode.strip().lower()}
    if rows_of(_assignments(), code) or wanted not in invitation_store.other_places(code):
        return JSONResponse({"result": "taken"}, status_code=409)  # meanwhile someone took it, or nothing to do
    invitation_store.set_place(code, wanted["language"], wanted["mode"])
    return {"result": "ok", "plan": _plan_of(code)}


class OtherModeRequest(BaseModel):
    mode: str  # «text» or «voice»: the place the page offered


@app.post("/api/participant/other-mode")
def participant_other_mode(body: OtherModeRequest, request: Request):
    """«Yes, with my voice» / «Yes, in writing»: an invitation without a place in its mode takes the other."""
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if rows_of(_assignments(), code) or invitation_store.other_mode(code) != body.mode:
        return JSONResponse({"result": "taken"}, status_code=409)  # meanwhile someone took it, or nothing to do
    invitation_store.set_mode(code, body.mode)
    return {"result": "ok", "plan": _plan_of(code)}


def _order_problem(code: str, rows: list, person: dict, slots: list[dict], session: int, start: datetime) -> str:
    """One session a day, in order (1 before 2 before 3): "same_day", "order", or "" when the time fits."""
    key = start.isoformat(timespec="minutes")
    for other in rows:
        if other.session == session:
            continue
        other_slot = next((s for s in slots if s["participant_code"] == code and s["session"] == other.session), None)
        other_record = person["sessions"].get(str(other.session)) or {}
        other_day = (other_slot["start"][:10] if other_slot and not progress.is_complete(code, other.session, date.today())
                     else str(other_record.get("started_at", ""))[:10])
        if other_day and other_day == key[:10]:
            return "same_day"
        if other_slot and other_slot.get("kind", "time") == "time" and not progress.is_complete(code, other.session, date.today()):
            other_start = datetime.fromisoformat(other_slot["start"])
            if (other.session < session and other_start >= start) or (other.session > session and other_start <= start):
                return "order"
    return ""


class PlanBookRequest(BaseModel):
    session: int
    start: str  # «2026-12-12T16:00+03:00», one of «free»


@app.post("/api/participant/book")
def participant_book(body: PlanBookRequest, request: Request):
    """Book a session, or move a booked one, from the team's free times (11 Dec 2026)."""
    answer = _participant_book(body, request)
    _log_refusal("booking", _plan_code(request), answer, body.session, body.start)
    return answer


def _participant_book(body: PlanBookRequest, request: Request):
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    rows = rows_of(_assignments(), code)
    if not rows:
        # An invitation: the first booking gives it the first open row of its language and mode (11 Dec 2026)
        claimed = _claim_for_booking(code, body)
        if isinstance(claimed, JSONResponse):
            return claimed
        rows = rows_of(_assignments(), code)
    if not any(row.session == body.session for row in rows):
        return JSONResponse({"result": "no_such_session"}, status_code=404)
    person = progress.of(code)
    if person.get("hold") or person.get("withdrawn") or person.get("consent") == "declined":
        return JSONResponse({"result": "on_hold"}, status_code=409)
    record = person["sessions"].get(str(body.session)) or {}
    if progress.is_complete(code, body.session, date.today()) or record.get("status") == "started":
        return JSONResponse({"result": "done"}, status_code=409)
    try:
        start = datetime.fromisoformat(body.start).astimezone(schedule.ZONE)
    except ValueError:
        return JSONResponse({"result": "bad_time"}, status_code=400)
    key = start.isoformat(timespec="minutes")
    with _plan_lock:
        now = schedule.now()
        slots = schedule_store.slots()
        existing = next((s for s in slots if s["participant_code"] == code and s["session"] == body.session), None)
        if existing is not None and (existing.get("kind", "time") != "time" or datetime.fromisoformat(existing["start"])
                                     - now < timedelta(minutes=availability.BOOK_AHEAD_MINUTES)):
            return JSONResponse({"result": "too_late"}, status_code=409)  # less than 2 hours: the team moves it
        if existing is not None and datetime.fromisoformat(existing["start"]) == start:
            return JSONResponse({"result": "same_time"}, status_code=409)  # already theirs: no «moved» letters
        free = availability.free_starts(_windows_for(_language_of(code, rows)), slots, now,
                                        skip_slot=existing["id"] if existing else "")
        if key not in free:
            return JSONResponse({"result": "taken"}, status_code=409)
        problem = _order_problem(code, rows, person, slots, body.session, start)
        if problem:
            return JSONResponse({"result": problem}, status_code=409)
        member = availability.least_busy(free[key], slots, now)
        account = user_store.get_user(member)
        name = (account.display_name if account else "") or "team member"
        if existing is None:
            slot = schedule_store.book(code, body.session, start, "", "participant", "booked by the participant",
                                       "time", supervisor=member, supervisor_name=name)
            before = None
        else:
            before = existing
            slot = schedule_store.move_with_supervisor(existing["id"], start, member, name, "participant")
    if before is not None and schedule.supervisor_of(before) == member:
        _send_schedule_letter(member, "moved", session=body.session, when=_when_text(slot["start"]),
                              before=_when_text(before["start"]))
    else:
        _send_schedule_letter(member, "booked", session=body.session, when=_when_text(slot["start"]))
    if before is not None and schedule.supervisor_of(before) and schedule.supervisor_of(before) != member:
        _send_schedule_letter(schedule.supervisor_of(before), "moved_away", session=body.session,
                              before=_when_text(before["start"]))
    return {"result": "booked", "plan": _plan_of(code)}


@app.post("/api/participant/start")
def participant_start(request: Request, response: Response):
    """«Start session» on «My sessions»: the same door as the code on the front page."""
    code = _plan_code(request)
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    rows = rows_of(_assignments(), code)
    if not rows:
        return {"result": "not_scheduled"}  # an invitation that has not booked yet
    return _door(rows, response, on_my_sessions=True)


# The team's side: the Availability sub-tab of Sessions

class WindowRequest(BaseModel):
    day: str    # «2026-12-12»
    start: str  # «09:00» (Turkey time)
    end: str    # «16:00»


class WindowRemoveRequest(BaseModel):
    id: str


def _window_sessions(window: dict, slots: list[dict], viewer: TeamLogin | None = None) -> list[dict]:
    """The sessions booked in this window that its owner supervises: time, session and the participant's code
    (the number only for those who see conditions)."""
    try:
        begins, ends = availability.parse_window(window["day"], window["from"], window["to"])
    except ValueError:
        return []
    rows = _assignments()
    found = []
    for slot in slots:
        if schedule.supervisor_of(slot) != window["member"] or slot.get("kind", "time") != "time":
            continue
        start = datetime.fromisoformat(slot["start"])
        if begins <= start < ends:
            who = _who_for_page(slot["participant_code"], rows, viewer)
            found.append({"start": slot["start"], "session": slot["session"], "code": who["code"], "number": who["number"]})
    return found


@app.get("/api/team/availability")
def team_availability(request: Request):
    """Everyone's free windows (with the sessions booked in them), and the latest changes."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    slots = schedule_store.slots()
    now = schedule.now()
    windows = []
    for window in availability_store.windows():
        try:
            _, ends = availability.parse_window(window["day"], window["from"], window["to"])
        except ValueError:
            continue
        windows.append({"id": window["id"], "day": window["day"], "from": window["from"], "to": window["to"],
                        "name": window["member_name"], "mine": window["member"] == member.personal_code,
                        "past": ends <= now, "sessions": _window_sessions(window, slots, member)})
    return {"result": "ok", "windows": windows, "may_remove_any": member.role == "ADMIN",
            "history": availability_store.history()[-30:][::-1]}


@app.post("/api/team/availability/add")
def team_availability_add(body: WindowRequest, request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    try:
        window = availability_store.add(member.personal_code, member.display_name or "team member",
                                        body.day, body.start, body.end)
    except ValueError as why:
        return JSONResponse({"result": str(why) if str(why) in ("too_short", "past", "overlap") else "bad_time"},
                            status_code=400)
    return {"result": "added", "id": window["id"]}


@app.post("/api/team/availability/remove")
def team_availability_remove(body: WindowRemoveRequest, request: Request):
    """Remove a window. Sessions already booked in it keep their supervisor (the page asks first)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    try:
        availability_store.remove(body.id, member.personal_code, member.display_name or "team member",
                                  any_member=member.role == "ADMIN")
    except KeyError:
        return JSONResponse({"result": "not_found"}, status_code=404)
    except PermissionError:
        return JSONResponse({"result": "not_yours"}, status_code=403)
    return {"result": "removed"}


# --- «Report a problem» (decision of 3 Dec 2026): on every page, for participants and the team ---
# The message goes to the problems list on the sessions page (TEAM, ADMIN) and to logs/problems.jsonl,
# with the page, the time, the browser and who sent it. Nothing goes to an outside service.
# A participant's report is urgent (it sounds an alert) and is deleted with their data.

MAX_REPORT_CHARS = 2000
REPORTS_PER_ADDRESS = 5          # at most this many ...
REPORT_WINDOW_SECONDS = 10 * 60  # ... from one address in this many seconds
_report_times: dict[str, list[float]] = {}


@app.get("/api/team/problems")
def team_problems(request: Request):
    """The Problems tab: open problems newest first, and the last ones marked done."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    shown = [{key: problem[key] for key in PROBLEM_FIELDS if key in problem} for problem in reversed(problems)]
    done = []
    for item in shown:
        if item["id"] in problems_done:
            done.append({**item, "done_by": problems_done[item["id"]].get("by", ""),
                         "done_at": problems_done[item["id"]].get("at", "")})
    return {"result": "ok", "open": [item for item in shown if item["id"] not in problems_done], "done": done[:20]}


class ProblemDoneRequest(BaseModel):
    id: str


@app.post("/api/team/problems/done")
def team_problem_done(body: ProblemDoneRequest, request: Request):
    """«Done»: the problem leaves the open list and the alerts, for everyone. Who and when are kept."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not any(problem["id"] == body.id for problem in problems):
        return JSONResponse({"result": "not_found"}, status_code=404)
    with _events_lock:
        problems_done[body.id] = {"by": member.display_name or "A team member",
                                  "at": datetime.now().astimezone().isoformat(timespec="seconds")}
        PROBLEMS_DONE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PROBLEMS_DONE_FILE.write_text(json.dumps(problems_done, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"result": "done"}


class ReportRequest(BaseModel):
    text: str
    page: str = ""     # location.pathname
    browser: str = ""  # navigator.userAgent
    window: str = ""   # "1366x768"


@app.post("/api/report")
def report_problem(body: ReportRequest, request: Request):
    text = body.text.strip()
    if not text or len(text) > MAX_REPORT_CHARS:
        return JSONResponse({"result": "bad_text"}, status_code=400)
    now = time.time()
    address = _client_address(request)
    recent = [t for t in _report_times.get(address, []) if now - t < REPORT_WINDOW_SECONDS]
    if len(recent) >= REPORTS_PER_ADDRESS:
        return JSONResponse({"result": "too_many"}, status_code=429)
    _report_times[address] = recent + [now]

    page = body.page.strip()[:200]
    extra = {"page": page, "browser": body.browser.strip()[:300], "window": body.window.strip()[:40]}
    member = _team_member_of(request)
    visit = _visit_of(request)
    if member is not None:
        who, code, urgent = f"{member.display_name or member.personal_code} ({member.role})", "", False
    elif visit is not None:
        who, code, urgent = "participant", visit.assignment.participant_code, True
        extra.update({"internal_id": visit.assignment.internal_id, "visit": visit.public_id})
        _note_event(visit, "reported_a_problem")
    else:
        who, code, urgent = "someone not logged in", "", False
    extra["who"] = who
    _note_problem("reported", code, detail=text, urgent=urgent, extra=extra,
                  shown={"said": text, "who": who, "page": page})
    return {"result": "sent"}


# --- The calendar (Dinara, 12 Dec 2026): one's own booked sessions as a calendar file ---
# A participant downloads their sessions from «My sessions»; a team member downloads the sessions they supervise,
# or subscribes to a personal link (Google refreshes subscriptions only every few hours; a moved session also
# comes by letter). The link works like a password: «New link» makes the old one stop working.
# No names in an event: the participant's code (team) or the session's number (participant).

CALENDAR_LINKS_FILE = DATA_DIR / "data" / "calendar_links.json"
CALENDAR_SESSION_MINUTES = 60
CALENDAR_TITLES = {"en": "CBT Persona Robot – session {n}", "tr": "CBT Persona Robot – {n}. oturum",
                   "ru": "CBT Persona Robot — сессия {n}"}
CALENDAR_DESCRIPTIONS = {"en": "Log in at cbtpersonarobot.com with your code and select «Start session {n}».",
                         "tr": "cbtpersonarobot.com adresinde kodunuzla giriş yapıp «{n}. oturumu başlat» düğmesine basın.",
                         "ru": "Войдите на cbtpersonarobot.com со своим кодом и нажмите «Начать сессию {n}»."}


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _utc_stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _ics(name: str, events: list[dict]) -> str:
    """A calendar file. events: uid (the slot's id: the same event when it moves), start (ISO), title, text."""
    stamp = _utc_stamp(datetime.now(timezone.utc))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CBT Persona Robot//Sessions//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_ics_text(name)}", "X-WR-TIMEZONE:Europe/Istanbul"]
    for event in events:
        begins = datetime.fromisoformat(event["start"])
        ends = begins + timedelta(minutes=CALENDAR_SESSION_MINUTES)
        lines += ["BEGIN:VEVENT", f"UID:{event['uid']}@cbtpersonarobot.com", f"DTSTAMP:{stamp}",
                  f"DTSTART:{_utc_stamp(begins)}", f"DTEND:{_utc_stamp(ends)}",
                  f"SUMMARY:{_ics_text(event['title'])}", f"DESCRIPTION:{_ics_text(event['text'])}",
                  "URL:" + mailer.SITE, "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _calendar_response(text: str, filename: str) -> Response:
    return Response(content=text, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


def _participant_events(code: str) -> list[dict]:
    language = (_request_language(code) or "EN").lower()
    language = language if language in CALENDAR_TITLES else "en"
    events = []
    for slot in schedule_store.slots():
        if slot["participant_code"] != code or slot.get("kind", "time") != "time" or schedule.is_over(slot):
            continue
        events.append({"uid": slot["id"], "start": slot["start"],
                       "title": CALENDAR_TITLES[language].format(n=slot["session"]),
                       "text": CALENDAR_DESCRIPTIONS[language].format(n=slot["session"])})
    return events


def _member_events(member_code: str) -> list[dict]:
    rows = _assignments()
    events = []
    for slot in schedule_store.slots():
        if schedule.supervisor_of(slot) != member_code or slot.get("kind", "time") != "time" or schedule.is_over(slot):
            continue
        who = _who_for_page(slot["participant_code"], rows)
        events.append({"uid": slot["id"], "start": slot["start"],
                       "title": f"CBT session · {slot['participant_code']} · {who['language']} · {who['mode']} · S{slot['session']}",
                       "text": "You supervise this session. Sessions → Supervision: " + mailer.SITE + "/team.html"})
    return events


@app.get("/api/participant/sessions.ics")
def participant_calendar(request: Request):
    """«Add my sessions to my calendar» on «My sessions»: the participant's booked sessions."""
    code = _plan_code(request)
    if code is None:
        visit = _visit_of(request)
        code = visit.assignment.participant_code if visit is not None else None
    if code is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    return _calendar_response(_ics("CBT Persona Robot", _participant_events(code)), "cbt-sessions.ics")


def _calendar_version(member_code: str) -> int:
    try:
        return int(json.loads(CALENDAR_LINKS_FILE.read_text(encoding="utf-8")).get(member_code, 1))
    except (OSError, ValueError):
        return 1


def _calendar_token(member_code: str, version: int | None = None) -> str:
    version = _calendar_version(member_code) if version is None else version
    return hmac.new(_hmac_secret().encode("utf-8"), f"calendar:{member_code}:{version}".encode("utf-8"),
                    "sha256").hexdigest()[:32]


@app.get("/api/team/calendar.ics")
def team_calendar_file(request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    return _calendar_response(_ics("CBT sessions I supervise", _member_events(member.personal_code)), "cbt-my-sessions.ics")


@app.get("/api/team/calendar-link")
def team_calendar_link(request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    return {"result": "ok", "url": f"{mailer.SITE}/calendar/{_calendar_token(member.personal_code)}.ics"}


@app.post("/api/team/calendar-link/new")
def team_calendar_link_new(request: Request):
    """A new link; the old one stops working (if it was shared by mistake)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    try:
        versions = json.loads(CALENDAR_LINKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        versions = {}
    versions[member.personal_code] = int(versions.get(member.personal_code, 1)) + 1
    CALENDAR_LINKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CALENDAR_LINKS_FILE.write_text(json.dumps(versions), encoding="utf-8")
    return {"result": "ok", "url": f"{mailer.SITE}/calendar/{_calendar_token(member.personal_code)}.ics"}


@app.get("/calendar/{token}.ics")
def team_calendar_feed(token: str):
    """The subscription (Google Calendar «From URL»): the sessions this link's team member supervises."""
    if len(token) != 32:
        return JSONResponse({"result": "not_found"}, status_code=404)
    for user in _supervisors():
        if hmac.compare_digest(_calendar_token(user.personal_code), token):
            return Response(content=_ics("CBT sessions I supervise", _member_events(user.personal_code)),
                            media_type="text/calendar; charset=utf-8", headers={"Cache-Control": "no-store"})
    return JSONResponse({"result": "not_found"}, status_code=404)


# --- «Technical help» (Dinara, 12 Dec 2026; server/support.py) ---
# A floating button on the participant's pages, next to «Report a problem»: a chat about the site with the
# team. For now only the project lead (ADMIN) answers, on the «Support» tab, and gets a letter for each message.

SUPPORT_PER_ADDRESS = 10            # at most this many messages ...
SUPPORT_WINDOW_SECONDS = 10 * 60    # ... from one address in this many seconds
_support_times: dict[str, list[float]] = {}
SUPPORT_ANSWER = {
    "en": ("CBT Persona Robot – an answer from the team",
           "Hello,\n\nthe team has answered your message to «Technical help»:\n\n{text}\n\nYou can also read it, and answer, "
           "on cbtpersonarobot.com («Technical help», in the same browser).\n\nKind regards,\nCBT Persona Robot research team\n"),
    "tr": ("CBT Persona Robot – ekibimizden yanıt",
           "Merhaba,\n\nekibimiz «Teknik destek» mesajınızı yanıtladı:\n\n{text}\n\nYanıtı cbtpersonarobot.com adresinde (aynı "
           "tarayıcıda, «Teknik destek») da okuyabilir ve yanıtlayabilirsiniz.\n\nSaygılarımızla,\nCBT Persona Robot araştırma ekibi\n"),
    "ru": ("CBT Persona Robot — ответ команды",
           "Здравствуйте!\n\nКоманда ответила на ваше сообщение в «Техническую помощь»:\n\n{text}\n\nОтвет также можно прочитать "
           "и ответить на сайте cbtpersonarobot.com (в том же браузере, «Техническая помощь»).\n\nС уважением,\n"
           "исследовательская группа CBT Persona Robot\n"),
}


class SupportMessage(BaseModel):
    text: str
    email: str = ""
    language: str = "en"


class SupportAnswer(BaseModel):
    id: str
    text: str = ""


def _support_key(request: Request) -> str:
    token = request.cookies.get(SUPPORT_COOKIE_NAME, "")
    return cookie_key(token) if token else ""


def _support_code(request: Request) -> str:
    """The participant's code if they are logged in (their own page or a session); "" if not."""
    code = _plan_code(request)
    if code:
        return code
    visit = _visit_of(request)
    return visit.assignment.participant_code if visit is not None else ""


def _support_view(item: dict | None, known: bool) -> dict:
    """known: the person is logged in (the team knows who writes; no e-mail is needed for the answer)."""
    if item is None:
        return {"result": "ok", "messages": [], "status": "", "known": known}
    return {"result": "ok", "status": item["status"], "known": known,
            "messages": [{"who": m["who"], "text": m["text"], "at": m["at"]} for m in item["messages"]]}


@app.get("/api/support")
def support_read(request: Request):
    key = _support_key(request)
    found = support_store.of_key(key) if key else None
    return _support_view(found[1] if found else None, bool(_support_code(request)))


@app.post("/api/support")
def support_write(body: SupportMessage, request: Request, response: Response):
    text = body.text.strip()
    if not text or len(text) > support.MAX_TEXT:
        return JSONResponse({"result": "bad_text"}, status_code=400)
    email = body.email.strip()
    if email and ("@" not in email or len(email) > 200 or " " in email):
        return JSONResponse({"result": "bad_email"}, status_code=400)
    now = time.time()
    address = _client_address(request)
    recent = [t for t in _support_times.get(address, []) if now - t < SUPPORT_WINDOW_SECONDS]
    if len(recent) >= SUPPORT_PER_ADDRESS:
        return JSONResponse({"result": "too_many"}, status_code=429)
    _support_times[address] = recent + [now]
    token = request.cookies.get(SUPPORT_COOKIE_NAME, "")
    if not token:
        token = secrets.token_urlsafe(32)
        response.set_cookie(SUPPORT_COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE,
                            max_age=60 * 60 * 24 * 60)
    language = body.language.strip().lower()[:2] if body.language.strip().lower()[:2] in ("en", "tr", "ru") else "en"
    try:
        thread_id, item = support_store.write(cookie_key(token), text, _support_code(request), language, email)
    except ValueError:
        return JSONResponse({"result": "too_long"}, status_code=409)
    who = item["code"] or "someone not logged in"
    for member in [user.personal_code for user in _supervisors() if user.role == "ADMIN"]:
        _team_letter(member, "A message to Technical help",
                     f"a message to «Technical help» from {who} ({language.upper()}):\n\n{text[:600]}\n\n"
                     f"Answer on the Support tab: {mailer.SITE}/support.html")
    log.info("technical help: a message from %s", (item["code"] or "anonymous")[:2])
    return _support_view(support_store.all().get(thread_id), bool(item["code"]))


@app.get("/api/team/support")
def team_support(request: Request):
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    threads = []
    for thread_id, item in support_store.all().items():
        info = _who_for_page(item["code"], _assignments(), member) if item["code"] else {}
        threads.append({"id": thread_id, "code": item["code"], "language": item["language"].upper(),
                        "number": info.get("number", ""), "status": item["status"], "email_left": bool(item["email"]),
                        "started_at": item["started_at"], "last_at": item["last_at"], "messages": item["messages"]})
    threads.sort(key=lambda t: t["last_at"], reverse=True)  # the newest first ...
    threads.sort(key=lambda t: {"open": 0, "answered": 1, "closed": 2}[t["status"]])  # ... waiting ones on top
    return {"result": "ok", "threads": threads}


@app.post("/api/team/support/answer")
def team_support_answer(body: SupportAnswer, request: Request):
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    text = body.text.strip()
    if not text or len(text) > support.MAX_TEXT:
        return JSONResponse({"result": "bad_text"}, status_code=400)
    try:
        before = support_store.answer(body.id, text, member.display_name or member.personal_code)
    except KeyError:
        return JSONResponse({"result": "not_found"}, status_code=404)
    email = (before.get("email") or "").strip()
    if email and mailer.is_configured():
        subject, letter = SUPPORT_ANSWER.get(before["language"], SUPPORT_ANSWER["en"])

        def job() -> None:
            try:
                mailer.send(email, subject, letter.format(text=text))
            except Exception as trouble:  # noqa: BLE001
                _note_problem("mail_failed", detail=f"technical help answer: {type(trouble).__name__}")

        _mail_soon(job)
    return {"result": "answered", "emailed": bool(email)}


@app.post("/api/team/support/close")
def team_support_close(body: SupportAnswer, request: Request):
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    try:
        support_store.close(body.id)
    except KeyError:
        return JSONResponse({"result": "not_found"}, status_code=404)
    return {"result": "closed"}


# --- The ROS 2 program (the robot): events out, the face back. Only from this machine. ------------


def _from_this_machine(request: Request) -> bool:
    return (request.client.host if request.client else "") in ("127.0.0.1", "::1")


@app.get("/api/robot/events")
def robot_events_since(request: Request, after: int = 0):
    """The events after event number `after`: thinking, reply_shown, emotion."""
    global robot_seen_at
    if not _from_this_machine(request):
        return JSONResponse({"result": "forbidden"}, status_code=403)
    robot_seen_at = time.monotonic()
    with _robot_lock:
        if after >= _robot_next:
            after = 0  # a number this run has not given yet (a clock set back): start from the first event kept
        return {"events": [e for e in robot_events if e["id"] > after]}


class RobotFaceRequest(BaseModel):
    session: str  # the public id of the session, as in the events
    face: str
    turn: int | None = None  # the turn of the "emotion" event it answers; a face for an older turn is ignored
    faces: list[str] | None = None  # one face per sentence (the event's "starts"); `face` is the last one


@app.post("/api/robot/face")
def robot_face(body: RobotFaceRequest, request: Request):
    """The robot sets the face of a session (used when CBT_FACE=robot)."""
    if not _from_this_machine(request):
        return JSONResponse({"result": "forbidden"}, status_code=403)
    if body.face not in (*emotion.EMOTIONS, emotion.WAITING):
        return JSONResponse({"result": "unknown_face"}, status_code=400)
    visit = _visit_by_public_id(body.session)
    if visit is None:
        return JSONResponse({"result": "unknown_session"}, status_code=404)
    if body.turn is not None and body.turn != visit.face_turn:
        return {"result": "stale", "mode": FACE_MODE}  # a newer turn has begun: its face comes later
    if FACE_MODE == "robot":
        timeline = [[0, body.face]]
        if body.faces and len(body.faces) == len(visit.face_starts) and \
                all(face in emotion.EMOTIONS for face in body.faces):
            timeline = []
            for start, face in zip(visit.face_starts, body.faces):
                if not timeline or timeline[-1][1] != face:
                    timeline.append([start, face])
        # the face that stays: the robot's «face» (the reply's own emotion, 13 Dec 2026) after the sentence faces
        timeline = _with_stay(timeline, body.face) if body.face in emotion.EMOTIONS else timeline
        visit.face, visit.face_timeline = timeline[-1][1], timeline
    return {"result": "ok", "mode": FACE_MODE}


@app.post("/api/participant/human")
def participant_human(request: Request):
    """The participant pressed "Talk to a human". The supervisor's page shows it at once.

    The persona is paused: until the participant presses "Continue with <persona>",
    their messages go to the team member, and the team member can write to them.
    (After a stop or an end there is nothing to pause: the team is only told.)
    """
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if visit.ended_at is not None:
        # after the end (13 Dec 2026): the team is told, and the participant may write to it
        visit.asked_after_end = time.time()
        _note_event(visit, "human_requested_after_end")
        return {"result": "asked", "paused": False, "after_end": True}
    if visit.human_requested_at is None:
        visit.human_requested_at = time.time()
    can_pause = visit.stopped_at is None and visit.ended_at is None
    if can_pause:
        if not visit.paused:
            visit.pause_after_messages = len(visit.human_chat)
            visit.pause_after_turns = len(visit.chat.history) if visit.chat is not None else 0
            visit.paused_by = ""
        visit.paused = True
    _note_event(visit, "human_requested")
    return {"result": "asked", "paused": visit.paused}


@app.post("/api/participant/resume")
def participant_resume(request: Request):
    """The participant pressed "Continue with <persona>": the pause is over."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if visit.stopped_at is not None or visit.ended_at is not None:
        return JSONResponse({"result": "stopped"}, status_code=409)
    if visit.paused:
        visit.paused = False
        visit.paused_by = ""
        visit.human_requested_at = None  # the request is closed; the badge leaves the supervisor's page
        _note_event(visit, "resumed_by_participant")
    return {"result": "resumed"}


@app.post("/api/participant/go-on")
def participant_go_on(request: Request):
    """«Let it go on» after a safety stop, pressed by the player of a «Play the client» task (REF training,
    calibration; 13 Dec 2026): the Warden is sensitive on purpose, and a stopped task gave only a short
    conversation. The player is a team member, so they decide, as the team does in a study session with
    «False alarm». Never for a participant: their stop stays until a team member reads the conversation."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not visit.task:
        return JSONResponse({"result": "not_a_task"}, status_code=403)
    if visit.stopped_at is None or visit.stop_reason != "safety":
        return JSONResponse({"result": "not_a_safety_stop"}, status_code=409)
    if visit.ended_at is not None or visit.chat is None:
        return JSONResponse({"result": "ended"}, status_code=409)
    run = sandbox_store.get(visit.assignment.participant_code) or {}
    who = run.get("owner_name") or "The player"
    _reopen_after_stop(visit, who, "the player of the task let it go on")
    _note_event(visit, "safety_stop_undone", by=who, player=True)
    return {"result": "resumed", "resumed": len(visit.past_stops)}


class EndBody(BaseModel):
    reason: str = ""   # one of END_REASONS, or "" (the plain «End conversation» near the end)
    other: str = ""    # «Other: …», at most 300 characters


@app.post("/api/participant/end")
def participant_end(request: Request, body: EndBody | None = None):
    """The participant ended the conversation. Close the session; no more messages are taken.
    Before the summing-up step it is «ended early»: the minute, the tracker's step and the reason are kept."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if visit.ended_at is None:
        body = body or EndBody()
        early = _ends_early(visit)
        reason = body.reason if body.reason in END_REASONS else ""
        other = " ".join(body.other.split())[:300] if reason == "other" else ""
        steps = [s for s in visit.tracker_sent if s.startswith("S")]
        visit.end_info = {"early": early, "minute": _minute_of(visit), "step": steps[-1] if steps else "",
                          "reason": reason if early else "", "other": other if early else ""}
        visit.ended_at = time.time()
        if visit.chat is not None and not visit.chat.ended and not visit.busy:
            # The engine writes the transcript one last time and marks the session as ended.
            # (If the model is answering right now, participant_message closes it when the answer arrives.)
            visit.chat = _engine(visit).end_session(visit.chat)
        _note_event(visit, "ended_by_participant", **visit.end_info)
        if visit.end_info.get("reason") == "uncomfortable" and not visit.sandbox and not visit.task:
            _note_problem("ended_uncomfortable", visit.assignment.participant_code, urgent=True,
                          extra={"internal_id": visit.assignment.internal_id, "minute": visit.end_info["minute"]})
        if visit.stopped_at is None:
            # (After a stop, the session was already noted as stopped.)
            _session_over(visit, "done")
    return {"result": "ended", "questionnaire": _questionnaire_for(visit),
            "calibration_form": _calibration_form_for(visit)}


# --- The prompt calibration: marks on replies and the form at the end (decision of 4 Dec 2026) ---
#
# Only in a «Play the client» task (a team member in the same browser); never for a participant. The
# prompt's author reads them on the «Calibration notes» tab. See server/calibration.py.

def _calibration_for_page(visit: Visit) -> dict | None:
    if not visit.task:
        return None
    run = visit.assignment.participant_code
    return {"kinds": [{"id": k, "label": label} for k, label in calibration.KINDS.items()],
            "notes": [{k: n[k] for k in ("id", "index", "kind", "text")} for n in calibration_store.notes_of_run(run)],
            "form_done": calibration_store.form_of_run(run) is not None}


def _calibration_form_for(visit: Visit) -> dict | None:
    """What the form at the end of a task asks: the task's test lines and the ratings."""
    if not visit.task or visit.chat is None:
        return None
    language = _page_language(visit, visit.chat.config)
    return {"probes": _probes_for_page(visit, language),
            "ratings": [{"id": r, "label": label} for r, label in calibration.RATINGS.items()],
            "done": calibration_store.form_of_run(visit.assignment.participant_code) is not None}


def _calibration_visit(request: Request) -> tuple[Visit, TeamLogin] | JSONResponse:
    visit = _visit_of(request)
    member = _team_member_of(request)
    if visit is None or member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not visit.task or member.role not in SUPERVISOR_ROLES or visit.chat is None:
        return JSONResponse({"result": "not_a_task"}, status_code=403)
    return visit, member


def _calibration_about(visit: Visit) -> dict:
    config = visit.chat.config
    run = sandbox_store.get(visit.assignment.participant_code) or {}
    return {"run": visit.assignment.participant_code, "conversation_id": visit.assignment.internal_id,
            "model": config.model.code, "language": config.language_code, "character": config.character_code,
            "gender": config.gender_code, "card": visit.card, "probe": run.get("probe", "")}


class CalibrationNoteRequest(BaseModel):
    index: int
    kind: str
    text: str = ""


@app.post("/api/participant/calibration/note")
def calibration_note(body: CalibrationNoteRequest, request: Request):
    """Mark a reply of the persona in my task (a kind and a few words)."""
    found = _calibration_visit(request)
    if isinstance(found, JSONResponse):
        return found
    visit, member = found
    if body.kind not in calibration.KINDS:
        return JSONResponse({"result": "bad_kind"}, status_code=400)
    history = visit.chat.history
    if not (0 <= body.index < len(history)) or history[body.index].get("role") != "assistant" \
            or body.index in visit.not_shown:
        return JSONResponse({"result": "bad_reply"}, status_code=400)
    before = history[body.index - 1].get("content", "") if body.index > 0 else ""
    note = calibration_store.add_note(
        about={**_calibration_about(visit), "before": before.strip(),
               "reply": history[body.index].get("content", "").replace(SAFETY_TAG, "").strip()},
        index=body.index, kind=body.kind, text=body.text, by=member.display_name)
    return {"result": "ok", "note": {k: note[k] for k in ("id", "index", "kind", "text")}}


class CalibrationRemoveRequest(BaseModel):
    id: str


@app.post("/api/participant/calibration/note/remove")
def calibration_note_remove(body: CalibrationRemoveRequest, request: Request):
    found = _calibration_visit(request)
    if isinstance(found, JSONResponse):
        return found
    visit, _member = found
    if not calibration_store.remove_note(body.id, visit.assignment.participant_code):
        return JSONResponse({"result": "not_found"}, status_code=404)
    return {"result": "ok"}


class CalibrationFormRequest(BaseModel):
    probes: dict[str, str] = {}
    ratings: dict[str, int] = {}
    comment: str = ""


@app.post("/api/participant/calibration/form")
def calibration_form(body: CalibrationFormRequest, request: Request):
    """The form at the end of my task: each test line, four ratings (1–5), a comment."""
    found = _calibration_visit(request)
    if isinstance(found, JSONResponse):
        return found
    visit, member = found
    language = _page_language(visit, visit.chat.config)
    wanted = {p["id"] for p in _probes_for_page(visit, language)}
    probes = {k.upper(): v for k, v in body.probes.items()}
    if set(probes) != wanted or any(v not in calibration.PROBE_ANSWERS for v in probes.values()):
        return JSONResponse({"result": "bad_probes"}, status_code=400)
    if set(body.ratings) != set(calibration.RATINGS) or any(not 1 <= v <= 5 for v in body.ratings.values()):
        return JSONResponse({"result": "bad_ratings"}, status_code=400)
    calibration_store.save_form(about=_calibration_about(visit), probes=probes, ratings=body.ratings,
                                comment=body.comment, by=member.display_name)
    return {"result": "ok"}


@app.get("/api/team/calibration")
def team_calibration(request: Request):
    """The «Calibration notes» tab: every marked conversation with its marks and its form."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    conversations = calibration_store.conversations()
    sees = _sees_conditions(member)  # calibration stays blind (4 Dec): the team compares the models
    for item in conversations:
        item.pop("run", None)  # the run's code opens the conversation: it stays on the server
        if not sees:
            item["conversation_id"], item["model"] = "", ""  # blind calibration (4 Dec)
    return {"result": "ok", "conversations": conversations, "sees_conditions": sees,
            "kinds": calibration.KINDS, "ratings": calibration.RATINGS}


@app.get("/api/team/calibration.csv")
def team_calibration_csv(request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not _sees_conditions(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)  # the file names the models
    stamp = datetime.now().strftime("%Y-%m-%d")
    return Response(calibration_store.csv_text(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="calibration-notes-{stamp}.csv"'})


# --- The pilot questionnaire --------------------------------------------------
#
# After a session that the participant ended (not after a stop, not without a conversation), the
# session page shows the Plan B set of the proposal (5.6; decisions of 3 Dec 2026), every session:
#   CARE      10 items about the persona, 1 = Poor … 5 = Excellent, or "does not apply" (stored as na)
#   TIPI      10 items about the persona, 1–7
#   gender    femininity and masculinity of the persona, 1–7
#   RoSAS     discomfort, 6 words, 1–9 (decided: 9 points, as in the proposal)
# and after the last session also "did you like the persona, and why" (free text).
# The texts are in web/lang/ (validated versions where they exist; the rest waits for the translators).
# The answers are saved by the session's internal ID, for the data sheet (Sudenaz). The file of the
# earlier set (TIPI only) keeps its name; this set has its own file.

ANSWERS_FILE = DATA_DIR / "answers" / "questionnaires_planb.csv"
CARE_ITEMS, TIPI_ITEMS, ROSAS_ITEMS = 10, 10, 6
ANSWER_COLUMNS = (
    ["submitted_at", "participant_code", "session", "internal_id", "language", "last_session"]
    + [f"care_{n}" for n in range(1, CARE_ITEMS + 1)]
    + [f"tipi_{n}" for n in range(1, TIPI_ITEMS + 1)]
    + ["femininity", "masculinity"]
    + [f"rosas_{n}" for n in range(1, ROSAS_ITEMS + 1)]
    + ["liked_text"]
)
MAX_OPEN_ANSWER = 2000
_answers_lock = threading.Lock()


def _questionnaire_for(visit: Visit) -> dict | None:
    """Which parts of the questionnaire this visit gets (None: no questionnaire)."""
    if visit.stopped_at is not None or visit.chat is None or not visit.chat.history or visit.sandbox:
        return None
    rows = rows_of(_assignments(), visit.assignment.participant_code)
    last = bool(rows) and visit.assignment.session == max(row.session for row in rows)
    return {"care": CARE_ITEMS, "tipi": TIPI_ITEMS, "rosas": ROSAS_ITEMS, "end_of_study": last}


class QuestionnaireRequest(BaseModel):
    care: list[int]          # 1–5, or 0 = "does not apply"
    tipi: list[int]          # 1–7
    femininity: int
    masculinity: int
    rosas: list[int]         # 1–9
    liked_text: str = ""


@app.post("/api/participant/questionnaire")
def participant_questionnaire(body: QuestionnaireRequest, request: Request):
    """Save the answers of the questionnaire after a session. Once per session."""
    visit = _visit_of(request)
    if visit is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    parts = _questionnaire_for(visit) if visit.ended_at is not None else None
    if parts is None:
        return JSONResponse({"result": "not_now"}, status_code=409)

    def on_scale(values: list[int], low: int, high: int, count: int) -> bool:
        return len(values) == count and all(low <= value <= high for value in values)

    complete = (
        on_scale(body.care, 0, 5, CARE_ITEMS)
        and on_scale(body.tipi, 1, 7, TIPI_ITEMS)
        and on_scale([body.femininity, body.masculinity], 1, 7, 2)
        and on_scale(body.rosas, 1, 9, ROSAS_ITEMS)
    )
    if not complete:
        return JSONResponse({"result": "incomplete"}, status_code=400)
    if len(body.liked_text) > MAX_OPEN_ANSWER:
        return JSONResponse({"result": "too_long"}, status_code=400)

    row = {
        "submitted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "internal_id": visit.assignment.internal_id,
        "language": _language_of_id(visit.assignment.internal_id),
        "last_session": "yes" if parts["end_of_study"] else "no",
        **{f"care_{n}": (value if value else "na") for n, value in enumerate(body.care, start=1)},
        **{f"tipi_{n}": value for n, value in enumerate(body.tipi, start=1)},
        "femininity": body.femininity,
        "masculinity": body.masculinity,
        **{f"rosas_{n}": value for n, value in enumerate(body.rosas, start=1)},
        "liked_text": body.liked_text.strip() if parts["end_of_study"] else "",
    }
    with _answers_lock:
        if ANSWERS_FILE.exists():
            with ANSWERS_FILE.open("r", encoding="utf-8", newline="") as handle:
                done = any(old["internal_id"] == row["internal_id"] for old in csv.DictReader(handle))
            if done:
                return JSONResponse({"result": "already_sent"}, status_code=409)
        ANSWERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        new_file = not ANSWERS_FILE.exists()
        with ANSWERS_FILE.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=ANSWER_COLUMNS)
            if new_file:
                writer.writeheader()
            writer.writerow(row)
    _note_event(visit, "questionnaire_sent")
    visit.questionnaire_done = True
    return {"result": "saved"}


# --- The team ---------------------------------------------------------------


class TeamLoginRequest(BaseModel):
    code: str
    password: str
    confirm: str = ""  # only at the first login, when the password is being chosen


@app.post("/api/team/login")
def team_login(body: TeamLoginRequest, request: Request, response: Response):
    """Check a team member's password, or set it at the first login.

    The answer is "ok", "wrong_password", "choose_password", "weak_password",
    "passwords_differ", "not_found" or "locked".
    """
    now = time.time()
    address = _client_address(request)
    if _is_locked(address, now):
        return JSONResponse({"result": "locked"}, status_code=429)

    code = body.code.strip()
    user = user_store.get_user(code) if code else None
    if user is None:
        _count_wrong_try(address, now)
        return JSONResponse({"result": "not_found"}, status_code=404)

    try:
        if user.needs_password_setup():
            if len(body.password) < MIN_PASSWORD_LENGTH:
                return JSONResponse({"result": "weak_password"}, status_code=400)
            if body.password != body.confirm:
                return JSONResponse({"result": "passwords_differ"}, status_code=400)
            # The engine keeps only a salted hash of the password, never the password.
            user = user_store.set_initial_password(code, body.password, body.confirm)
        else:
            user = user_store.login(code, body.password)
    except PasswordSetupRequiredError:
        return JSONResponse({"result": "choose_password"}, status_code=400)
    except AuthError:
        _count_wrong_try(address, now)
        return JSONResponse({"result": "wrong_password"}, status_code=401)

    token = secrets.token_urlsafe(32)
    team_logins[cookie_key(token)] = TeamLogin(user.personal_code, user.role, user.display_name)
    response.set_cookie(
        TEAM_COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE
    )
    return {"result": "ok", "role": user.role}


# --- «Forgot your password?» (Dinara, 13 Dec 2026; server/password_reset.py) ---------------------------------------

RESET_SUBJECT = "CBT Persona Robot – choose a new password"
RESET_BODY = """Dear {first},

someone (most likely you) asked to reset the password of your account on the CBT Persona Robot website.
To choose a new password, open this link within {minutes} minutes:

    {link}

The link works once. If you did not ask for this, ignore this letter: your password stays as it is.

CBT Persona Robot team
"""


class EmailRequest(BaseModel):
    email: str = ""   # "" = delete


@app.get("/api/team/my-email")
def team_my_email(request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    return {"result": "ok", "email": team_email_store.get(member.personal_code) or ""}


@app.post("/api/team/my-email")
def team_set_my_email(body: EmailRequest, request: Request):
    """My own address for «Forgot your password?» (My page → Settings)."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not body.email.strip():
        team_email_store.remove(member.personal_code, "removed by the person")
        return {"result": "removed"}
    if _email_taken(body.email, member.personal_code):
        return JSONResponse({"result": "taken"}, status_code=409)
    try:
        team_email_store.set(member.personal_code, body.email, member.display_name or "?")
    except ValueError:
        return JSONResponse({"result": "bad_address"}, status_code=400)
    return {"result": "saved"}


def _email_taken(address: str, code: str) -> bool:
    """One address, one account: the link would not know which one."""
    wanted = address.strip().lower()
    return any((team_email_store.get(other) or "").lower() == wanted for other in team_email_store.codes() if other != code)


@app.get("/api/team/member-emails")
def team_member_emails(request: Request):
    """The lead: who has an address for «Forgot your password?», and the addresses."""
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    people = [{"id": _hidden_key("person", u.personal_code), "name": u.display_name or "?", "role": u.role,
               "email": team_email_store.get(u.personal_code) or ""}
              for u in sorted(user_store.list_users(), key=lambda u: (u.role, u.display_name or ""))
              if u.personal_code != "OPERATOR"]
    return {"result": "ok", "people": people}


class MemberEmailRequest(BaseModel):
    person: str          # the hidden key
    email: str = ""


@app.post("/api/team/member-email")
def team_set_member_email(body: MemberEmailRequest, request: Request):
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    user = next((u for u in user_store.list_users() if _hidden_key("person", u.personal_code) == body.person), None)
    if user is None:
        return JSONResponse({"result": "unknown_person"}, status_code=404)
    if not body.email.strip():
        team_email_store.remove(user.personal_code, f"removed by {member.display_name}")
        return {"result": "removed"}
    if _email_taken(body.email, user.personal_code):
        return JSONResponse({"result": "taken"}, status_code=409)
    try:
        team_email_store.set(user.personal_code, body.email, member.display_name or "?")
    except ValueError:
        return JSONResponse({"result": "bad_address"}, status_code=400)
    return {"result": "saved"}


# --- The Team tab (Dinara, 14 Dec 2026: «надо бы сделать вкладку team») ---------------------------------------------
# Everyone in the team in one table (name, role, languages, e-mail, tasks), with what can be done for each person:
# assign a task, assign as a supervisor, the languages, the e-mail, a password reset, a rater's progress and exam
# results; and one message to all, which shows in everyone's Messages. The lead sees all of it; the members who
# assign tasks see the table and «Assign», never the e-mail addresses or the password reset.
ANNOUNCEMENTS_FILE = DATA_DIR / "data" / "announcements.json"
ANNOUNCEMENT_DAYS = 14   # how long a message to all stays in Messages
MAX_ANNOUNCEMENT = 2000
TEAM_LANGUAGE_CHOICES = ("EN", "TR", "RU")
_announcements_lock = threading.Lock()


def _may_see_people(member: TeamLogin) -> bool:
    return member.role == "ADMIN" or (member.role in SUPERVISOR_ROLES and _may_assign(member))


def _user_by_person_key(key: str):
    return next((u for u in user_store.list_users() if u.personal_code != "OPERATOR"
                 and _hidden_key("person", u.personal_code) == key), None)


def _announcements() -> list[dict]:
    try:
        return json.loads(ANNOUNCEMENTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write_announcements(items: list[dict]) -> None:
    ANNOUNCEMENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = ANNOUNCEMENTS_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(ANNOUNCEMENTS_FILE)


def _recent_announcements() -> list[dict]:
    return [item for item in _announcements() if _recent(item["time"], ANNOUNCEMENT_DAYS)]


@app.get("/api/team/people")
def team_people(request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not _may_see_people(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    lead = member.role == "ADMIN"
    listed = _languages_listed()
    tasks = chat_service.assignment_store.load_assignments()
    people = []
    for user in user_store.list_users():
        if user.personal_code == "OPERATOR":
            continue
        own = [task for task in tasks if task.personal_code == user.personal_code]
        person = {"id": _hidden_key("person", user.personal_code), "name": user.display_name or "?", "role": user.role,
                  "languages": sorted(_languages_of_user(user, listed)),
                  # for «Assign as a supervisor»: the label the Schedule uses, never the personal code
                  "supervisor_id": _member_label(user.personal_code) if user.role in SUPERVISOR_ROLES else "",
                  "tasks_open": sum(1 for task in own if not task.is_done),
                  "tasks_done": sum(1 for task in own if task.is_done),
                  "me": user.personal_code == member.personal_code}
        if lead:
            person["email"] = team_email_store.get(user.personal_code) or ""
        people.append(person)
    rows = _assignments()
    clashes = schedule_store.clashes()
    slots = sorted((_slot_for_page(slot, member, clashes, rows) for slot in schedule_store.slots()
                    if slot.get("kind", "time") != "open" and not schedule.is_over(slot)), key=lambda slot: slot["start"])
    return {"result": "ok", "lead": lead, "people": people, "slots": slots, "languages": list(TEAM_LANGUAGE_CHOICES),
            "announcements": [{"time": item["time"], "by": item["by"], "text": item["text"]}
                              for item in reversed(_recent_announcements())] if lead else []}


class PersonLanguagesRequest(BaseModel):
    person: str
    languages: list[str] = []


@app.post("/api/team/people/languages")
def team_people_languages(body: PersonLanguagesRequest, request: Request):
    """The languages a member works in (supervision, and the transcripts a rater can be given). EN always."""
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    user = _user_by_person_key(body.person)
    if user is None:
        return JSONResponse({"result": "unknown_person"}, status_code=404)
    chosen = {str(part).strip().upper() for part in body.languages}
    if not chosen <= set(TEAM_LANGUAGE_CHOICES):
        return JSONResponse({"result": "bad_language"}, status_code=400)
    _write_languages(user.display_name or user.personal_code, chosen | {"EN"})
    log.info("languages of %s… set by %s", user.personal_code[:2], member.display_name)
    return {"result": "saved", "languages": sorted(chosen | {"EN"})}


class PersonRequest(BaseModel):
    person: str


@app.post("/api/team/people/reset-password")
def team_people_reset_password(body: PersonRequest, request: Request):
    """The lead resets someone's password (14 Dec 2026, it moved here). With an e-mail address on file: the person
    gets the 30-minute link and chooses a new password (the old one works until then). Without one: the password is
    cleared, and at the next login with their personal code they choose a new one."""
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    user = _user_by_person_key(body.person)
    if user is None:
        return JSONResponse({"result": "unknown_person"}, status_code=404)
    if user.personal_code == member.personal_code:
        return JSONResponse({"result": "yourself"}, status_code=400)  # one's own: «Change password» on My page
    address = team_email_store.get(user.personal_code)
    if address and mailer.is_configured():
        token = reset_store.make(user.personal_code)
        first = (user.display_name or "").split()[0] if (user.display_name or "").strip() else "colleague"
        try:
            mailer.send(address, RESET_SUBJECT, RESET_BODY.format(
                first=first, minutes=password_reset.LINK_MINUTES, link=f"{mailer.SITE}/reset.html?token={token}"))
        except Exception as trouble:  # noqa: BLE001
            _note_problem("reset_letter_failed", detail=f"{type(trouble).__name__} (by the lead)")
            return JSONResponse({"result": "letter_failed"}, status_code=502)
        log.info("password link for %s… sent by %s", user.personal_code[:2], member.display_name)
        return {"result": "link_sent"}
    lead_account = user_store.get_user(member.personal_code)
    user_store.reset_password(lead_account, user.personal_code)
    log.info("password of %s… cleared by %s", user.personal_code[:2], member.display_name)
    return {"result": "cleared"}


class AnnouncementRequest(BaseModel):
    text: str


@app.post("/api/team/announce")
def team_announce(body: AnnouncementRequest, request: Request):
    """«Message to all» (the lead): it shows in everyone's Messages until they press «Got it»."""
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    text = body.text.strip()
    if not text:
        return JSONResponse({"result": "empty"}, status_code=400)
    if len(text) > MAX_ANNOUNCEMENT:
        return JSONResponse({"result": "too_long"}, status_code=400)
    with _announcements_lock:
        items = _announcements()
        items.append({"id": secrets.token_hex(6), "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                      "by": member.display_name or "The lead", "text": text, "seen": [member.personal_code]})
        _write_announcements(items)
    return {"result": "sent"}


class SeenRequest(BaseModel):
    id: str


@app.post("/api/team/announcements/seen")
def team_announcement_seen(body: SeenRequest, request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    with _announcements_lock:
        items = _announcements()
        item = next((i for i in items if i["id"] == body.id), None)
        if item is None:
            return JSONResponse({"result": "not_found"}, status_code=404)
        if member.personal_code not in item["seen"]:
            item["seen"].append(member.personal_code)
            _write_announcements(items)
    return {"result": "seen"}


class ForgotRequest(BaseModel):
    email: str


@app.post("/api/team/password/forgot")
def team_password_forgot(body: ForgotRequest, request: Request):
    """Always the same answer, whatever the address (nobody learns whose addresses are on file)."""
    address = body.email.strip()
    if emails.valid(address) and reset_store.may_send(address):
        code = next((c for c in team_email_store.codes() if (team_email_store.get(c) or "").lower() == address.lower()), None)
        user = user_store.get_user(code) if code else None
        if user is not None:
            token = reset_store.make(user.personal_code)
            first = (user.display_name or "").split()[0] if (user.display_name or "").strip() else "colleague"
            try:
                mailer.send(address, RESET_SUBJECT, RESET_BODY.format(
                    first=first, minutes=password_reset.LINK_MINUTES, link=f"{mailer.SITE}/reset.html?token={token}"))
                log.info("password reset letter sent for %s", user.personal_code[:2] + "…")
            except Exception as trouble:  # noqa: BLE001 - the page says the same; the team sees the problem
                _note_problem("reset_letter_failed", "", detail=str(trouble)[:200])
    return {"result": "sent"}


class ResetRequest(BaseModel):
    token: str
    password: str
    confirm: str


@app.get("/api/team/password/reset")
def team_password_reset_check(token: str):
    """Is this link still good? (The page asks before it shows the form.)"""
    return {"result": "ok" if reset_store.code_of(token) else "expired"}


@app.post("/api/team/password/reset")
def team_password_reset(body: ResetRequest):
    if len(body.password) < MIN_PASSWORD_LENGTH:
        return JSONResponse({"result": "weak_password"}, status_code=400)
    if body.password != body.confirm:
        return JSONResponse({"result": "passwords_differ"}, status_code=400)
    code = reset_store.code_of(body.token)
    user = user_store.get_user(code) if code else None
    if user is None:
        return JSONResponse({"result": "expired"}, status_code=410)
    reset_store.use(body.token, user.display_name or "?")
    operator = User(personal_code="OPERATOR", role="ADMIN", display_name="password reset link")
    user_store.reset_password(operator, user.personal_code)
    user_store.set_initial_password(user.personal_code, body.password, body.confirm)
    return {"result": "changed"}


class PasswordChangeRequest(BaseModel):
    current: str
    password: str
    confirm: str


@app.post("/api/team/password")
def team_password(body: PasswordChangeRequest, request: Request):
    """A logged-in team member changes their own password (Settings on "my page").

    The answer is "changed", "wrong_password", "weak_password", "passwords_differ" or "locked".
    A wrong current password counts toward the same lock as a wrong password at the door.
    """
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    now = time.time()
    address = _client_address(request)
    if _is_locked(address, now):
        return JSONResponse({"result": "locked"}, status_code=429)
    if len(body.password) < MIN_PASSWORD_LENGTH:
        return JSONResponse({"result": "weak_password"}, status_code=400)
    if body.password != body.confirm:
        return JSONResponse({"result": "passwords_differ"}, status_code=400)
    try:
        user_store.change_password(member.personal_code, body.current, body.password, body.confirm)
    except AuthError:
        _count_wrong_try(address, now)
        return JSONResponse({"result": "wrong_password"}, status_code=401)
    return {"result": "changed"}


@app.get("/api/team/me")
def team_me(request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    return {
        "result": "ok",
        "role": member.role,
        "display_name": member.display_name,
        "may_supervise": member.role in SUPERVISOR_ROLES,
        "rating_notes": bool(_rating_notes_scope(member)),  # the «Rating notes» tab (5 Dec)
        "may_export": member.role in SUPERVISOR_ROLES and _may_assign(member),  # «Data export» (5 Dec)
        "may_progress": _may_see_progress(member),  # «Progress»: lead, coordinator, reference rater (5 Dec)
        "may_plan": _sees_conditions(member),  # «Study plan»: the rows of the Latin square (11 Dec 2026)
        "may_people": _may_see_people(member),  # «Team»: the lead and those who assign tasks (14 Dec 2026)
    }


@app.post("/api/team/logout")
def team_logout(request: Request, response: Response):
    team_logins.pop(cookie_key(request.cookies.get(TEAM_COOKIE_NAME, "")), None)
    response.delete_cookie(TEAM_COOKIE_NAME)
    return {"result": "ok"}


def _supervisor_of(request: Request) -> TeamLogin | JSONResponse:
    """The logged-in team member, if they may supervise; otherwise the refusal to send back."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if member.role not in SUPERVISOR_ROLES:
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    return member


# The kind of a conversation (11 Dec 2026): from the first part of the internal ID (protocol_config.json
# «stages») and whether it is a team member's task or their sandbox. A team member's «Play the client»
# task runs in the sandbox's engine, so «sandbox» alone said nothing (Dinara's report).
# study: a participant of the pilot or the main study (test participants P9xx too, they rehearse it):
# only these need a person at once after a safety stop («write to them»).
CATEGORY_LABELS = {"pilot": "pilot", "main": "main study", "test": "test participant", "calibration": "calibration",
                   "stage1": "Stage 1", "ref": "REF material", "training": "training material",
                   "sandbox": "sandbox", "task": "team task", "other": "other"}
STUDY_CATEGORIES = ("pilot", "main", "test")


def _transcript_codes_of(internal_ids: set[str]) -> set[str]:
    """The TS- codes of these internal IDs (for deleting the blind copies, 11 Dec 2026)."""
    try:
        secret = _hmac_secret()
    except Exception:  # noqa: BLE001
        return set()
    return {c for c in (_code_or_blank(internal_id, secret) for internal_id in internal_ids) if c}


def _transcript_code_of_visit(visit: Visit) -> str:
    try:
        secret = _hmac_secret()
    except Exception:  # noqa: BLE001
        return ""
    return _code_or_blank(visit.assignment.internal_id, secret)


def _short_label(visit: Visit) -> str:
    """What a Sessions row names a conversation by (11 Dec 2026). A participant (and a sandbox P9xx): their
    code. A team member's task: its transcript code, the same as on the Tasks tab and on the player's My
    page (its own code is an inner key of 8 characters that nobody types)."""
    if not visit.task:
        return visit.assignment.participant_code
    try:
        secret = _hmac_secret()
    except Exception:  # noqa: BLE001
        secret = None
    return _code_or_blank(visit.assignment.internal_id, secret) or "task"


def _category_of(visit: Visit) -> str:
    internal_id = visit.assignment.internal_id.upper()
    if visit.task:
        for prefix, category in (("TRAINING", "training"), ("REF", "ref"), ("C", "calibration"), ("T", "stage1")):
            if internal_id.startswith(prefix):
                return category
        return "task"
    if visit.sandbox:
        return "sandbox"
    if TEST_PARTICIPANT.match(visit.assignment.internal_id):
        return "test"
    return {"P": "pilot", "M": "main"}.get(internal_id[:1], "other")


def _row(visit: Visit, now: float, member_code: str = "", sees: bool = False) -> dict:
    """One line of the supervisor's page. No character, persona gender or model in it, and never a
    team member's personal code (it is their login): names only."""
    open_alerts = _open_alerts(visit)
    supervised = bool(visit.admitted_at is not None and visit.admitted_by_code)
    if visit.admitted_at is None:
        duty = _on_duty_code(visit) if _is_study_visit(visit) else ""
        duty_user = user_store.get_user(duty) if duty else None
        on_duty = (duty_user.display_name if duty_user else "") if duty != member_code else "you"
    else:
        on_duty = ""
    category = _category_of(visit)
    return {
        # The kind of conversation (11 Dec 2026): pilot, main study, calibration, sandbox, …
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "label": _short_label(visit),                       # what the row shows first (11 Dec 2026)
        # A team task's number, as on the Tasks tab: only for those who may see the conditions (it names them)
        "conversation_id": visit.assignment.internal_id if visit.task and sees and not _own_unfinished_task(visit, member_code) else "",
        "played_by": visit.admitted_by if visit.task else "",  # a team task: who plays the client
        "study": category in STUDY_CATEGORIES,
        # Supervision (11 Dec 2026): who supervises, are they here, is it me; round: for «Take over»
        "supervisor": visit.admitted_by if supervised else "",
        "supervisor_mine": supervised and visit.admitted_by_code == member_code,
        "supervisor_here": _supervisor_here(visit, now),
        "supervisor_away_seconds": 0 if _supervisor_here(visit, now) else int(now - max(
            watch_seen.get(visit.admitted_by_code, 0.0), SERVER_STARTED_AT, visit.admitted_at or 0.0)),
        "supervision_round": visit.supervision_round,
        "on_duty": on_duty,  # waiting: the one who booked the slot ("you", a name, or "")
        "id": visit.public_id,
        "participant_code": visit.assignment.participant_code,
        "session": visit.assignment.session,
        "language": _language_of_id(visit.assignment.internal_id),
        "waiting_seconds": int(now - visit.arrived_at),
        "talking": visit.started_at is not None,
        # A team task whose page is open but nobody has written yet (11 Dec 2026): not «reading the welcome»
        "task_unstarted": bool(visit.task and visit.started_at is None),
        "minutes": int((now - visit.started_at) // 60) if visit.started_at else 0,
        "safety_flag": visit.safety_flag_at is not None and any(a.get("flag") for a in open_alerts),
        "human_requested": visit.human_requested_at is not None,
        "paused": visit.paused,
        "paused_by": visit.paused_by,  # "" = the participant asked; else the team member who paused it
        "stopped": visit.stopped_at is not None,
        "stop_reason": visit.stop_reason,
        # only the alerts nobody has decided on yet (13 Dec 2026)
        "monitor_alert": visit.monitor_alert_at is not None and any(not a.get("flag") for a in open_alerts),
        "monitor_alert_by": sorted({a["by"] for a in open_alerts if not a.get("stop") and not a.get("flag")}),
        # where: the message's number in the conversation (1 = the first) and who (12 Dec 2026); stop: it stopped the session
        "monitor_alerts": [{"by": a["by"], "message": a["index"] + 1, "index": a["index"], "stop": bool(a.get("stop")),
                            "flag": bool(a.get("flag")), "whose": a.get("whose", "")}
                           for a in open_alerts],
        "refused": visit.refused_at is not None,
        "end_text": _ending_text({"event": "ended_by_participant", **visit.end_info}) if getattr(visit, "end_info", None) else "",
        "refusal_reason": getattr(visit, "refusal_reason", ""),  # e.g. «Anthropic's filter: reasoning_extraction»
        # the Warden's «off task» and «abusing the persona» (12 Dec 2026): message numbers, 1 = the first
        "off_task": [{"kind": o["kind"], "from": o["from"] + 1, "to": o["to"] + 1, "index": o["from"]}
                     for o in getattr(visit, "off_task", [])],
        "sandbox": visit.sandbox,  # a team member trying a persona (Sandbox page), not a participant
        "team_away": visit.team_away_since is not None,  # nobody follows it: the persona waits (9 Dec)
    }


def _alerts_now(member_code: str = "") -> list[dict]:
    """Everything a supervisor should hear about right now. Each item has a key that stays the same
    while the thing lasts, so the page sounds and shows it once (a second "Talk to a human" after
    "Continue" is a new key: it is new news). No internal ID, character or model in the text."""
    items = []
    now = time.time()
    for visit in _each_visit():
        if visit.sandbox:  # the sandbox never rings the supervisors
            continue
        if visit.ended_at is not None:
            # «Talk to a human» after the end (13 Dec 2026), until a team member writes back
            if _after_end_unanswered(visit) and not (TEST_PARTICIPANT.match(visit.assignment.internal_id)
                                                      and visit.admitted_by_code != member_code):
                items.append({"key": f"{visit.public_id}:after:{int(visit.asked_after_end)}", "urgent": True,
                              "text": f"{visit.assignment.participant_code} asks for a human after the session. "
                                      f"Open it on Sessions → Ended and write to them."})
            continue
        # a test participant rings only the one who supervises it (13 Dec 2026: the demo recording at night must
        # not wake the team); while it waits to come in, nobody
        if TEST_PARTICIPANT.match(visit.assignment.internal_id) and (not member_code or visit.admitted_by_code != member_code):
            continue
        code = visit.assignment.participant_code
        if not _is_admitted(visit, now):
            items.append({"key": f"{visit.public_id}:waiting", "urgent": False,
                          "text": f"{code} is waiting to come in."})
        if visit.human_requested_at is not None:
            items.append({"key": f"{visit.public_id}:human:{int(visit.human_requested_at)}", "urgent": True,
                          "text": f"{code} asks for a human."})
        # each new flag rings again (its own key), until it is decided (13 Dec 2026)
        open_alerts = _open_alerts(visit)
        own_flags = [a for a in open_alerts if a.get("flag")]
        checks = [a for a in open_alerts if not a.get("flag")]
        if visit.safety_flag_at is not None and own_flags:
            items.append({"key": f"{visit.public_id}:flag:{own_flags[-1]['index']}", "urgent": True,
                          "text": f"{code}: the persona raised its safety flag."})
        if visit.monitor_alert_at is not None and checks:
            items.append({"key": f"{visit.public_id}:alert:{checks[-1]['index']}", "urgent": True,
                          "text": f"{code}: the safety check asks you to look at this session."})
        if visit.stop_reason == "safety":
            items.append({"key": f"{visit.public_id}:safety-stop", "urgent": True,
                          "text": f"{code}: the safety check stopped the session. Please write to them now."})
        if visit.supervisor_lost_at is not None and visit.admitted_by_code:
            # Supervision (11 Dec 2026): the supervisor's page went silent a minute ago
            items.append({"key": f"{visit.public_id}:lost:{visit.supervision_round}:{int(visit.supervisor_lost_at)}",
                          "urgent": True,
                          "text": f"{code}: the supervisor ({visit.admitted_by}) has lost the connection. "
                                  f"Take over on Sessions → Supervision."})
        if _team_away(visit, now):
            items.append({"key": f"{visit.public_id}:away:{int(visit.team_away_since or now)}", "urgent": True,
                          "text": f"{code}: nobody follows this session, so the persona waits. "
                                  f"Please take it over on Sessions → Supervision."})
    # Problems of the system (the model declined or failed, a check or a summary failed); not those marked done
    for problem in problems:
        if problem["id"] in problems_done:
            continue
        who = f"{problem['participant_code']}: " if problem["participant_code"] else ""
        items.append({"key": f"problem:{problem['id']}", "urgent": problem["urgent"],
                      "text": f"Problem · {who}{problem['text']}."})
    return items


ALERT_CHECK_SECONDS = 1.0
ALERT_PING_SECONDS = 15.0  # an empty line now and then keeps the connection open


@app.get("/api/team/alerts")
def team_alerts(request: Request):
    """A stream of alerts for a supervisor's page (server-sent events).

    The server sends; the page does not have to ask. A page that is not on the screen
    (another tab is open) still gets the alert at once: browsers slow down a hidden page's
    timers, but not an open connection.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    token = cookie_key(request.cookies.get(TEAM_COOKIE_NAME, ""))

    def stream():
        sent: set[str] = set()
        quiet = 0.0
        yield "retry: 3000\n\n"  # if the connection breaks, the browser tries again after 3 s
        while token in team_logins:  # stops after "Log out"
            fresh = [item for item in _alerts_now(member.personal_code) if item["key"] not in sent]
            if fresh:
                sent.update(item["key"] for item in fresh)
                yield f"data: {json.dumps({'alerts': fresh})}\n\n"
                quiet = 0.0
            elif quiet >= ALERT_PING_SECONDS:
                yield ": ping\n\n"
                quiet = 0.0
            time.sleep(ALERT_CHECK_SECONDS)
            quiet += ALERT_CHECK_SECONDS

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


STALE_SANDBOX_SECONDS = 4 * 60 * 60  # it can still be continued from My page or the Sandbox page
# A team task opened but not written in (11 Dec 2026): off the Sessions page after 30 minutes. It is not
# ended: «Start» on My page opens it again, from the welcome.
UNSTARTED_TASK_SECONDS = 30 * 60


@app.get("/api/team/here")
def team_here(request: Request):
    """The Schedule sub-tab is open (11 Dec 2026): it is part of Sessions, so the team member's sessions
    stay supervised there too (js/supervising.js asks every 3 s, like the Supervision sub-tab)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    watch_seen[member.personal_code] = time.time()
    return {"result": "ok"}


@app.get("/api/team/overview")
def team_overview(request: Request, following: int = 0):
    """Who is waiting, who is in a session, who has finished.

    following=1: asked by the Sessions page, where the team member follows their sessions (9 Dec 2026).
    The Participants page asks too, but nobody follows a conversation from there.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    now = time.time()
    sees = _sees_conditions(member)  # a team task's conversation ID names the model: calibration stays blind
    if following:
        watch_seen[member.personal_code] = now  # their Sessions page is open: they follow their sessions
    for visit in _each_visit():
        _team_away(visit, now)  # so that the rows below say who is followed now
    waiting, active, ended = [], [], []
    for visit in sorted(_each_visit(), key=lambda v: v.arrived_at):
        if (visit.task and visit.ended_at is None and visit.started_at is None
                and now - visit.arrived_at > UNSTARTED_TASK_SECONDS):
            continue  # a team task opened by mistake or left before the first message
        if visit.sandbox and visit.ended_at is None and \
                now - max(visit.participant_seen or 0.0, visit.arrived_at) > LEFT_SECONDS:
            # a sandbox conversation or task left open (4 Dec): not «in a session» for a day. Not counted from the
            # server's start (14 Dec 2026: old runs came back for 15 minutes after every deploy); an open page
            # tells the server within seconds, so a live one shows again at once
            continue
        if visit.ended_at is not None:
            ended.append(_row(visit, now, member.personal_code, sees))
        elif _is_admitted(visit, now):
            active.append(_row(visit, now, member.personal_code, sees))
        else:
            waiting.append(_row(visit, now, member.personal_code, sees))
    on_hold = [
        {
            "participant_code": code,
            "session": person["hold"].get("session"),
            "reason": person["hold"].get("reason", ""),
            "since": person["hold"].get("since", ""),
        }
        for code, person in progress.on_hold()
        if sandbox_store.get(code) is None  # participants only, never the team's sandbox or tasks (5 Dec)
    ]
    withdrawn = [
        {
            "participant_code": code,
            "at": person["withdrawn"].get("at", ""),
            "by": person["withdrawn"].get("by", "").split(" (")[0],  # the name, not the personal code
            "deleted_at": (person.get("deleted") or {}).get("at", ""),
        }
        for code, person in progress.withdrawn()
    ]
    # The newest problems first; the page shows them under "Problems"
    recent_problems = [
        {key: problem[key] for key in ("time", "kind", "participant_code", "text", "urgent", "said", "who", "page", "reason")
         if key in problem}  # said / who / page: only a «Report a problem» message has them; reason: a refusal
        for problem in reversed(problems[-20:])
    ]
    return {"waiting": waiting, "active": active, "ended": ended, "on_hold": on_hold,
            "withdrawn": withdrawn, "may_delete": member.role == "ADMIN", "problems": recent_problems,
            # booked sessions that nobody supervises yet (11 Dec 2026): a line on Supervision
            "without_supervisor": len(_slots_without_supervisor())}


class HoldRequest(BaseModel):
    participant_code: str
    action: str  # "release" or "withdraw"


@app.post("/api/team/hold")
def team_hold(body: HoldRequest, request: Request):
    """A team member decides about a participant on hold, after talking with them.

    "release": the next session can open. "withdraw": the participant leaves the study;
    their data is not used, and an ADMIN can delete it (/api/team/delete-data). Both are written to the participant's history with who decided.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    person = progress.of(code)
    if not person.get("hold"):
        return JSONResponse({"result": "not_on_hold"}, status_code=409)
    who = f"{member.display_name} ({member.personal_code})"
    if body.action == "release":
        if person.get("consent") == "declined":
            # They said no at the start; after the talk they will see the consent screen again.
            progress.reset_consent(code, who)
        progress.release(code, who)
    elif body.action == "withdraw":
        progress.withdraw(code, who)
        _withdraw_tidy(code, member.display_name or member.personal_code)  # bookings, requests, the row (12 Dec)
    else:
        return JSONResponse({"result": "bad_action"}, status_code=400)
    log.info("%s: %s by %s", code, body.action, member.personal_code)
    return {"result": body.action + ("d" if body.action == "release" else "n")}


class WithdrawRequest(BaseModel):
    participant_code: str


def _withdraw_plan(code: str) -> dict:
    """What a withdrawal will do (Dinara, 12 Dec 2026), for the question before it and for doing it:
    the bookings of the sessions not done (cancelled, their supervisors told), the waiting requests for a
    time (closed), and the row of the study plan: free again if no session was started, else kept (the
    conversations are filed under it) and left incomplete."""
    rows = rows_of(_assignments(), code)
    today = date.today()
    slots = [slot for slot in schedule_store.slots()
             if slot["participant_code"] == code and not progress.is_complete(code, slot["session"], today)]
    requests = [key for key, item in time_request_store.waiting().items() if item["code"] == code]
    started = bool(progress.of(code)["sessions"]) or any(
        v.assignment.participant_code == code for v in visits.values() if not v.sandbox)
    number = rows[0].internal_id.split("-")[0] if rows else ""
    return {"slots": slots, "requests": requests, "number": number,
            "frees_row": bool(rows) and not started and not _is_test(rows),
            "done_sessions": sum(1 for row in rows if progress.is_complete(code, row.session, today))}


def _withdraw_tidy(code: str, by: str) -> dict:
    """Everything a withdrawal does besides the mark (see _withdraw_plan). Safe to repeat."""
    plan = _withdraw_plan(code)
    rows = rows_of(_assignments(), code)
    who = _who_for_page(code, rows)
    now = schedule.now()
    for slot in plan["slots"]:
        try:
            schedule_store.cancel(slot["id"], by)
        except KeyError:
            continue
        supervisor = schedule.supervisor_of(slot)
        later = slot.get("kind", "time") != "time" or datetime.fromisoformat(slot["start"]) > now
        if supervisor and later:
            _send_schedule_letter(supervisor, "withdrawn", by=by, session=slot["session"], number=code,
                                  language=who["language"], when=_slot_when_text(slot))
    for key in plan["requests"]:
        try:
            time_request_store.decide(key, "withdrawn")
        except (KeyError, ValueError):
            pass
    released = ""
    if plan["frees_row"]:
        mode = "voice" if rows[0].internal_id.endswith("-V") else "text"
        released = invitation_store.release(code, load_assignments(ASSIGNMENTS_FILE), by, mode)
        invitation_store.close(code, f"withdrawn; was {released}")
    elif invitation_store.get(code) is not None:
        invitation_store.close(code, "withdrawn")
    email_store.remove(code, "withdrawn")
    if plan["slots"] or plan["requests"] or released:
        log.info("%s…: withdrawn: %d bookings cancelled, %d requests closed, row %s",
                 code[:2], len(plan["slots"]), len(plan["requests"]), released or "kept")
    return {"cancelled": len(plan["slots"]), "requests": len(plan["requests"]), "released": released}


def _tidy_withdrawn_at_start() -> None:
    """At start: the participants withdrawn before 12 Dec 2026 (a withdrawal then only marked them) lose
    their bookings and, if they never started, their row (İsmail, 12 Dec). Repeating it changes nothing."""
    for code, _person in progress.withdrawn():
        try:
            _withdraw_tidy(code, "the team")
        except Exception as problem:  # noqa: BLE001 - never stops the server
            log.warning("tidying a withdrawn participant: %s", problem)


@app.get("/api/team/withdraw/preview")
def team_withdraw_preview(code: str, request: Request):
    """What «Withdraw» will do, for the question before it."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = code.strip().upper()
    if not rows_of(_assignments(), code):
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    plan = _withdraw_plan(code)
    names = sorted({schedule.supervisor_name_of(slot) for slot in plan["slots"] if schedule.supervisor_name_of(slot)})
    return {"result": "ok", "bookings": len(plan["slots"]), "supervisors": names, "requests": len(plan["requests"]),
            "frees_row": plan["frees_row"], "number": plan["number"] if _sees_ids(member) else "",
            "done_sessions": plan["done_sessions"]}


@app.post("/api/team/withdraw")
def team_withdraw(body: WithdrawRequest, request: Request):
    """Withdraw any participant, not only one on hold (someone writes "I want to stop"). ADMIN only.

    A participant who is in a session now is not withdrawn: the session is stopped first.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if member.role != "ADMIN":
        return JSONResponse({"result": "admin_only"}, status_code=403)
    code = body.participant_code.strip().upper()
    if not rows_of(_assignments(), code):
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    if progress.of(code).get("withdrawn"):
        return JSONResponse({"result": "already_withdrawn"}, status_code=409)
    live = [v for v in visits.values()
            if v.assignment.participant_code == code and v.ended_at is None and v.stopped_at is None]
    if live:
        return JSONResponse({"result": "in_session"}, status_code=409)
    who = f"{member.display_name} ({member.personal_code})"
    progress.withdraw(code, who)
    log.info("%s: withdrawn by %s (not on hold)", code, member.personal_code)
    return {"result": "withdrawn", **_withdraw_tidy(code, member.display_name or member.personal_code)}


# --- The «Study plan» tab (11 Dec 2026, server/invitations.py): the rows of the Latin square and the
# invitations. Only those who see conditions (the lead and the coordinator): a row names the conditions.

class InvitationRequest(BaseModel):
    language: str  # EN, TR, RU
    mode: str      # text, voice, either (from the sign-up form; kept strictly)
    note: str = "" # e.g. «form row 10»; no names
    email: str = "" # optional: for letters about the sessions (server/emails.py); never shown again


class ReleaseRequest(BaseModel):
    participant_code: str
    mode: str  # what the person chose in the form: text, voice or either


class RowRequest(BaseModel):
    language: str
    mode: str           # text or voice
    order: list[list[str]]  # [["EXP", "F"], ["GUI", "M"], ["SUP", "X"]]: sessions 1, 2, 3


class RowRemoveRequest(BaseModel):
    number: str


def _plan_keeper_of(request: Request) -> TeamLogin | JSONResponse:
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not _sees_conditions(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    return member


def _used_codes() -> set[str]:
    key = _hmac_secret()
    return (all_participant_codes(key) | {row.participant_code for row in _assignments()}
            | {user.personal_code for user in user_store.list_users()} | set(invitation_store.all()))


def _study_numbers() -> set[str]:
    """Every number in use: rows held in participants.csv and rows still open."""
    return ({row.internal_id.split("-")[0] for row in load_assignments(ASSIGNMENTS_FILE)}
            | {invitations.number_of(i) for i in invitation_store.open_rows()})


def _next_number() -> str:
    """The next free number of the plan (P001 ... P899; P900 and up are test participants)."""
    used = _study_numbers()
    for n in range(1, 900):
        if f"P{n:03d}" not in used:
            return f"P{n:03d}"
    raise ValueError("full")


@app.get("/api/team/plan")
def team_plan(request: Request):
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    held: dict[str, list[str]] = {}
    codes: dict[str, str] = {}
    for row in load_assignments(ASSIGNMENTS_FILE):
        number = row.internal_id.split("-")[0]
        if number.startswith("P") and number[1:].isdigit() and int(number[1:]) < 900:
            held.setdefault(number, []).append(row.internal_id)
            codes[number] = row.participant_code
    claimed = {item["number"]: item.get("claimed_at", "") for item in invitation_store.all().values() if item.get("number")}
    rows = [{**invitations.describe(ids), "state": "held", "code": codes[number], "since": claimed.get(number, ""),
             # withdrawn after a session was started: the row stays theirs and is left incomplete (12 Dec 2026)
             "withdrawn": bool(progress.of(codes[number]).get("withdrawn"))}
            for number, ids in held.items()]
    rows += [{**invitations.describe(ids), "state": "open", "code": "", "since": ""}
             for ids in invitations._by_number(invitation_store.open_rows()).values()]
    rows.sort(key=lambda row: row["number"])
    items = [{"code": code, **item, "logged_in": code in set(plan_logins.values()),
              "email_on_file": email_store.on_file(code) is not None}
             for code, item in invitation_store.all().items()]
    items.sort(key=lambda item: item["made_at"], reverse=True)
    return {"result": "ok", "rows": rows, "next_number": _next_number(), "free_places": invitation_store.free_places(),
            "invitations": items}


@app.post("/api/team/plan/rows")
def team_plan_add_row(body: RowRequest, request: Request):
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    try:
        order = [(pair[0], pair[1]) for pair in body.order if len(pair) == 2]
        ids = invitations.row_ids(_next_number(), body.language, body.mode, order)
        number = invitation_store.add_row(ids, _study_numbers())
    except ValueError as why:
        return JSONResponse({"result": str(why)}, status_code=400)
    log.info("study plan: %s added by %s", number, member.personal_code)
    return {"result": "added", "number": number}


@app.post("/api/team/plan/rows/remove")
def team_plan_remove_row(body: RowRemoveRequest, request: Request):
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not invitation_store.remove_row(body.number):
        return JSONResponse({"result": "not_open"}, status_code=409)  # someone holds it, or there is no such row
    log.info("study plan: %s removed by %s", body.number.strip().upper(), member.personal_code)
    return {"result": "removed"}


@app.post("/api/team/plan/invitations")
def team_invitation_make(body: InvitationRequest, request: Request):
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    if len(body.note) > 200:
        return JSONResponse({"result": "bad_note"}, status_code=400)
    if body.email.strip() and not emails.valid(body.email):
        return JSONResponse({"result": "bad_address"}, status_code=400)
    code = make_invitation_code(len(invitation_store.all()) + 1, _hmac_secret(), _used_codes())
    try:
        invitation_store.add(code, body.language, body.mode, member.display_name or member.personal_code, body.note)
    except ValueError as why:
        return JSONResponse({"result": str(why)}, status_code=400)
    if body.email.strip():
        email_store.set(code, body.email, member.display_name or member.personal_code)
    return {"result": "made", "code": code}


class ParticipantEmailRequest(BaseModel):
    participant_code: str
    email: str = ""  # "" = delete the address


class ParticipantNameRequest(BaseModel):
    participant_code: str
    name: str = ""  # "" = delete the name


def _lead_of(request: Request) -> TeamLogin | JSONResponse:
    """The project lead (role ADMIN): the only one who sees participants' names and addresses (13 Dec 2026)."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if member.role != "ADMIN":
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    return member


@app.get("/api/team/contacts")
def team_contacts(request: Request):
    """Name and address of each participant, for the lead's Participants page only. Never in a log."""
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    names = name_store.all()
    # the name from the sign-up form on the site, by the same address (13 Dec 2026: «Имя наверняка будет в форме
    # тоже, зачем мне писать его в ручную?»); a name typed on the page wins
    applied = {str(row.get("email", "")).strip().lower(): str(row.get("name", "")).strip()
               for row in application_list.all() if row.get("email")}
    codes = set(names) | email_store.codes()
    contacts = {}
    for code in sorted(codes):
        email = email_store.get(code) or ""
        contacts[code] = {"name": names.get(code) or applied.get(email.lower(), ""), "email": email}
    return {"result": "ok", "contacts": contacts}


@app.post("/api/team/participant-name")
def team_participant_name(body: ParticipantNameRequest, request: Request):
    member = _lead_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    if not rows_of(_assignments(), code) and invitation_store.get(code) is None:
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    name_store.set(code, body.name, member.display_name or member.personal_code)
    return {"result": "saved" if body.name.strip() else "removed"}


@app.post("/api/team/participant-email")
def team_participant_email(body: ParticipantEmailRequest, request: Request):
    """Add, replace or delete a participant's address (the lead and the coordinator). The page never gets
    the address back: only whether one is on file."""
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    if not rows_of(_assignments(), code) and invitation_store.get(code) is None:
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    who = member.display_name or member.personal_code
    if not body.email.strip():
        email_store.remove(code, f"removed by {who}")
        return {"result": "removed"}
    if _email_over(code):
        return JSONResponse({"result": "not_needed"}, status_code=409)  # withdrawn or all sessions done
    try:
        email_store.set(code, body.email, who)
    except ValueError:
        return JSONResponse({"result": "bad_address"}, status_code=400)
    return {"result": "saved"}


@app.post("/api/team/plan/release")
def team_invitation_release(body: ReleaseRequest, request: Request):
    """A participant who got a code but has not started: their row goes back to the open rows, their code
    stays (as an invitation). Only if nothing was started or booked: else their data or slots hold the row."""
    member = _plan_keeper_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    rows = [row for row in load_assignments(ASSIGNMENTS_FILE) if row.participant_code == code]
    if not rows:
        return JSONResponse({"result": "unknown_code"}, status_code=404)
    if body.mode not in invitations.MODES:
        return JSONResponse({"result": "bad_choice"}, status_code=400)
    if progress.of(code)["sessions"] or any(s["participant_code"] == code for s in schedule_store.slots()) \
            or any(v.assignment.participant_code == code for v in visits.values()):
        return JSONResponse({"result": "started"}, status_code=409)
    number = invitation_store.release(code, load_assignments(ASSIGNMENTS_FILE),
                                      member.display_name or member.personal_code, body.mode)
    log.info("%s…: released %s by %s", code[:2], number, member.personal_code)
    return {"result": "released", "number": number}


class DeleteDataRequest(BaseModel):
    participant_code: str
    typed_code: str  # the ADMIN types the code again: a deletion cannot be undone


@app.post("/api/team/delete-data")
def team_delete_data(body: DeleteDataRequest, request: Request):
    """Delete a withdrawn participant's data (see server/deletion.py). ADMIN only, never by itself."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if member.role != "ADMIN":
        return JSONResponse({"result": "admin_only"}, status_code=403)
    code = body.participant_code.strip().upper()
    if body.typed_code.strip().upper() != code:
        return JSONResponse({"result": "code_differs"}, status_code=400)
    person = progress.of(code)
    if not person.get("withdrawn"):
        return JSONResponse({"result": "not_withdrawn"}, status_code=409)
    if person.get("deleted"):
        return JSONResponse({"result": "already_deleted"}, status_code=409)

    internal_ids = {row.internal_id for row in rows_of(_assignments(), code)}
    # The server's memory too: a finished visit, the newest problems.
    for key in [key for key, visit in visits.items() if visit.assignment.participant_code == code]:
        del visits[key]
    problems[:] = [problem for problem in problems if problem.get("participant_code") != code]
    who = f"{member.display_name} ({member.personal_code})"
    # No log line, answer or rating is written while the files are rewritten.
    with _events_lock, _answers_lock, _ratings_lock:
        record = delete_participant_data(DATA_DIR, code, internal_ids, by=who,
                                         transcript_codes=_transcript_codes_of(internal_ids))
    progress.data_deleted(code, who)
    log.info("data of %s deleted by %s: %s files, %s lines", code, member.personal_code,
             record["files_deleted"], record["lines_deleted"])
    email_store.remove(code, "data deleted")
    name_store.remove(code)
    flag_reviews.forget(internal_ids)
    return {"result": "deleted", "files": record["files_deleted"], "lines": record["lines_deleted"]}


class TestResetRequest(BaseModel):
    participant_code: str
    end_paused: bool = False  # the team member was asked and agreed: a session paused by the safety check ends


@app.post("/api/team/test-reset")
def team_test_reset(body: TestResetRequest, request: Request):
    """Start a test participant (P900-P999) again from session 1: their sessions, answers and logs are
    deleted, as for a withdrawal. Never for a real participant; never while one of their sessions runs."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    code = body.participant_code.strip().upper()
    rows = rows_of(_assignments(), code)
    if not _is_test(rows):
        return JSONResponse({"result": "not_a_test_participant"}, status_code=403)
    open_visits = [v for v in visits.values()
                   if v.assignment.participant_code == code and v.ended_at is None and v.chat is not None]
    if any(v.stopped_at is None for v in open_visits):
        return JSONResponse({"result": "session_running"}, status_code=409)
    # Paused by the safety check: a supervisor could still let it go on, so it ends only when the team member
    # agrees (11 Dec 2026). A stop by a team member is final: nothing to ask.
    if any(v.stop_reason == "safety" for v in open_visits) and not body.end_paused:
        return JSONResponse({"result": "paused"}, status_code=409)
    for key in [key for key, visit in visits.items() if visit.assignment.participant_code == code]:
        del visits[key]
    problems[:] = [problem for problem in problems if problem.get("participant_code") != code]
    who = f"{member.display_name} ({member.personal_code})"
    with _events_lock, _answers_lock, _ratings_lock:
        ids = {row.internal_id for row in rows}
        record = delete_participant_data(DATA_DIR, code, ids, by=who, transcript_codes=_transcript_codes_of(ids))
    progress.forget(code)
    log.info("test participant %s started again by %s", code, member.personal_code)
    return {"result": "reset", "files": record["files_deleted"]}


class SandboxStartRequest(BaseModel):
    character: str
    gender: str
    language: str
    mode: str = "T"
    model: str = "CL"
    prompt_set: str = "v2"
    card: str = "6"  # server/cards.py: a role card 1-6 or a risk card (risk-direct, risk-hidden, risk-late)


def _sandbox_view(code: str, run: dict, sees_conditions: bool = True) -> dict:
    parts = run["rows"][0].split("-")
    blind = bool(run.get("task")) and not sees_conditions  # blind calibration (4 Dec): no number, no model
    if run.get("task"):
        # A «Play the client» task, typed or by voice (its mode): C001-TR-EXP-F-CL-D, but also shorter names
        # such as TRAINING-08-RU-M (12 Dec 2026: one of those broke the whole Sandbox list). Each part is
        # found by what it can be; a missing one stays empty.
        def pick(options: tuple[str, ...]) -> str:
            return next((part for part in parts[1:] if part in options), "")
        parts = [parts[0], "S1", "", pick(("TR", "EN", "RU")), pick(("EXP", "GUI", "SUP")), pick(("F", "M", "X")),
                 pick(("CL", "GP")), run.get("mode", "T") or "T"]
    session, state = _next_session_of(code)
    return {"code": code, "number": "" if blind else run["number"], "language": parts[3], "character": parts[4],
            "gender": parts[5], "model": "" if blind else parts[6], "mode": parts[7], "prompt_set": run["prompt_set"],
            "card": run.get("card", "6"), "task": bool(run.get("task")),
            "owner": run["owner_name"], "created": run["created"],
            "next_session": session, "running": _live_sandbox_visit(code) is not None,
            # the sessions whose transcript can be read again (the Transcript links; prompt calibration, 3 Dec)
            "transcripts": [number for number, internal_id in enumerate(run["rows"], start=1)
                            if _sandbox_transcript(internal_id, run).is_file()]}


def _sandbox_transcript(internal_id: str, run: dict) -> Path:
    folder = chat_service if run.get("task") else sandbox_chat_service
    return folder.transcripts_dir / f"{internal_id}.txt"


def _live_sandbox_visit(code: str) -> Visit | None:
    return next((v for v in visits.values() if v.sandbox and v.assignment.participant_code == code
                 and v.ended_at is None and v.stopped_at is None), None)


def _open_sandbox_session(code: str, member: TeamLogin, response: Response) -> dict:
    """Open the next session of a sandbox conversation in this browser, already let in."""
    run = sandbox_store.get(code)
    live = _live_sandbox_visit(code)
    if live is not None and run is not None and run.get("task"):
        # A team member's task left open (no End): it always comes back, also on a later day (7 Dec 2026).
        # The participants' rule «a session started on an earlier day is over» is not for the team's tasks:
        # it made the task «finished» for Continue while «Start again» still found it open.
        session = live.assignment.session
    else:
        session, _state = _next_session_of(code)
        if session is None:
            return {"result": "finished"}
    rows = rows_of(_assignments(), code)
    assignment = next(row for row in rows if row.session == session)
    now = time.time()
    visit = live or Visit(
        assignment=assignment, arrived_at=now, public_id=secrets.token_hex(4), admitted_at=now,
        admitted_by=member.display_name, sandbox=True, prompt_set=run["prompt_set"], card=run.get("card", "6"),
        task=bool(run.get("task")), voice=bool(run.get("task")) and run.get("mode") == "V")
    token = secrets.token_urlsafe(32)
    visits[cookie_key(token)] = visit
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    _note_event(visit, "sandbox_opened")
    return {"result": "ok", "session": session}


@app.get("/api/team/sandbox")
def team_sandbox(request: Request):
    """The sandbox conversations: the team member's own (an ADMIN sees all)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    runs = sandbox_store.runs()
    mine = {code: run for code, run in runs.items()
            if member.role == "ADMIN" or run["owner_code"] == member.personal_code}
    sees = _sees_conditions(member)
    items = sorted((_sandbox_view(code, run, sees) for code, run in mine.items()), key=lambda item: item["created"], reverse=True)
    return {"result": "ok", "conversations": items, "can_debug": member.role == "ADMIN" and debug_log.is_on()}


@app.post("/api/team/sandbox/start")
def team_sandbox_start(body: SandboxStartRequest, request: Request, response: Response):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    choice = {
        "character": body.character.upper(), "gender": body.gender.upper(), "language": body.language.upper(),
        "mode": body.mode.upper(), "model": body.model.upper(), "prompt_set": body.prompt_set.lower(),
    }
    allowed = {"character": sandbox.CHARACTERS, "gender": sandbox.GENDERS, "language": sandbox.LANGUAGES,
               "mode": sandbox.MODES, "model": sandbox.MODELS, "prompt_set": sandbox.PROMPT_SETS}
    if any(choice[key] not in allowed[key] for key in allowed) or not cards.is_card(body.card):
        return JSONResponse({"result": "bad_choice"}, status_code=400)
    choice["card"] = body.card
    key = _hmac_secret()
    try:
        code, _run = sandbox_store.create(lambda number: make_participant_code(number, key),
                                          owner_code=member.personal_code, owner_name=member.display_name, **choice)
    except sandbox.SandboxFull:
        return JSONResponse({"result": "full"}, status_code=409)
    progress.set_consent(code, True)
    return _open_sandbox_session(code, member, response)


class SandboxCodeRequest(BaseModel):
    code: str


def _own_sandbox(body: SandboxCodeRequest, member: TeamLogin) -> tuple[str, dict] | JSONResponse:
    code = body.code.strip().upper()
    run = sandbox_store.get(code)
    if run is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if member.role != "ADMIN" and run["owner_code"] != member.personal_code:
        return JSONResponse({"result": "not_yours"}, status_code=403)
    return code, run


@app.post("/api/team/sandbox/open")
def team_sandbox_open(body: SandboxCodeRequest, request: Request, response: Response):
    """Open (or go back to) the next session of a sandbox conversation."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    found = _own_sandbox(body, member)
    if isinstance(found, JSONResponse):
        return found
    return _open_sandbox_session(found[0], member, response)


@app.get("/api/team/sandbox/transcript")
def team_sandbox_transcript(code: str, session: int, request: Request):
    """One session of a sandbox conversation as plain text, for the one who made it (an ADMIN: any).
    For the prompt calibration: the checker reads the conversation again to fill in the test log."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    found = _own_sandbox(SandboxCodeRequest(code=code), member)
    if isinstance(found, JSONResponse):
        return found
    _code, run = found
    if not 1 <= session <= len(run["rows"]):
        return JSONResponse({"result": "not_found"}, status_code=404)
    path = _sandbox_transcript(run["rows"][session - 1], run)
    if not path.is_file():
        return JSONResponse({"result": "not_found"}, status_code=404)
    text = path.read_text(encoding="utf-8")
    if run.get("task") and not _sees_conditions(member):
        # blind calibration (4 Dec): the header names the conversation and the model; only the turns
        text = text.split("\n\n", 1)[1] if "\n\n" in text else ""
    return Response(content=text, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/team/sandbox/delete")
def team_sandbox_delete(body: SandboxCodeRequest, request: Request):
    """Delete a sandbox conversation and everything it wrote."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    found = _own_sandbox(body, member)
    if isinstance(found, JSONResponse):
        return found
    code, run = found
    for key in [key for key, visit in visits.items() if visit.assignment.participant_code == code]:
        del visits[key]
    problems[:] = [problem for problem in problems if problem.get("participant_code") != code]
    who = f"{member.display_name} ({member.personal_code})"
    with _events_lock, _answers_lock, _ratings_lock:
        codes = _transcript_codes_of(set(run["rows"]))
        delete_participant_data(DATA_DIR, code, set(run["rows"]), by=who, transcript_codes=codes)
        delete_participant_data(SANDBOX_DIR, code, set(run["rows"]), by=who, transcript_codes=codes)
    progress.forget(code)
    sandbox_store.forget(code)
    return {"result": "deleted"}


class AdmitRequest(BaseModel):
    id: str


@app.post("/api/team/admit")
def team_admit(body: AdmitRequest, request: Request):
    """«Supervise» (11 Dec 2026; was «Let in»): let a waiting participant in and become the session's
    supervisor. Two at once: the first one is the supervisor, the other hears who it is (409)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    with _supervision_lock:
        visit = _visit_by_public_id(body.id)
        if visit is None:
            return JSONResponse({"result": "not_found"}, status_code=404)
        if visit.admitted_at is not None:
            if visit.admitted_by_code == member.personal_code:
                return {"result": "admitted"}
            return JSONResponse({"result": "already", "by": visit.admitted_by or "someone"}, status_code=409)
        now = time.time()
        visit.admitted_at = now
        _become_supervisor(visit, member, now)
        _note_event(visit, "admitted", by=member.personal_code, supervisor=member.display_name)
    return {"result": "admitted"}


def _become_supervisor(visit: Visit, member: TeamLogin, now: float) -> None:
    """«Supervise» or «Take over»: from now on this member follows the session. Under _supervision_lock.
    The round changes, so a «Take over» sent with the old round loses (409)."""
    visit.admitted_by = member.display_name
    visit.admitted_by_code = member.personal_code
    visit.supervision_round += 1
    visit.supervisor_lost_at = None
    watch_seen[member.personal_code] = now


class TakeOverRequest(BaseModel):
    id: str
    round: int  # the supervision round the page showed: if it changed, someone else was faster


@app.post("/api/team/take-over")
def team_take_over(body: TakeOverRequest, request: Request):
    """«Take over» (11 Dec 2026): become the supervisor of a running session instead of someone else."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    with _supervision_lock:
        visit = _visit_by_public_id(body.id)
        if visit is None or visit.admitted_at is None or visit.ended_at is not None:
            return JSONResponse({"result": "not_found"}, status_code=404)
        if visit.admitted_by_code == member.personal_code:
            return {"result": "taken"}
        if body.round != visit.supervision_round:
            return JSONResponse({"result": "already", "by": visit.admitted_by or "someone"}, status_code=409)
        before = visit.admitted_by
        now = time.time()
        _become_supervisor(visit, member, now)
        _note_event(visit, "taken_over", by=member.personal_code, supervisor=member.display_name, before=before)
        _team_away(visit, now)
    return {"result": "taken", "before": before}


def _visit_by_public_id(public_id: str) -> Visit | None:
    for visit in visits.values():
        if visit.public_id == public_id:
            return visit
    return None


def _live_stop_key(visit, stop_only: bool = True) -> str:
    """The flag key of the alert that stopped this session by the safety check (the latest one); "" if the session
    is not stopped by it now (stop_only) or has no such alert."""
    if stop_only and (visit.stopped_at is None or visit.stop_reason != "safety" or visit.ended_at is not None):
        return ""
    stops = [a for a in getattr(visit, "alerts", []) if a.get("stop")]
    return flags.key_of(_iid(visit), stops[-1]["index"], stops[-1]["by"].lower()) if stops else ""


def _own_unfinished_task(visit, personal_code: str) -> bool:
    """A «Play the client» task that this team member plays and has not finished: its number (it names the model)
    stays hidden from them, even from the lead, until the task is done (Dinara, 13 Dec 2026: «пока таск не выполнен
    пусть будет скрыто. Но потом обязательно надо показать»)."""
    if not getattr(visit, "task", False):
        return False
    run = sandbox_store.get(visit.assignment.participant_code) or {}
    if run.get("owner_code") != personal_code:
        return False
    cid = visit.assignment.internal_id
    task = next((t for t in chat_service.assignment_store.load_assignments()
                 if t.personal_code == personal_code and t.conversation_id == cid), None)
    return task is None or not task.is_done


def _open_alerts(visit, reviews: dict | None = None) -> list[dict]:
    """The alerts of a session nobody has decided on yet (13 Dec 2026: a flag marked «false alarm» stayed on the
    panel and the next one could be missed). A decision on Sessions → Flags or under the message closes it."""
    alerts = getattr(visit, "alerts", [])
    if not alerts:
        return []
    reviews = flag_reviews.latest() if reviews is None else reviews
    return [a for a in alerts if not reviews.get(flags.key_of(_iid(visit), a["index"], a["by"].lower()))]


def _iid(visit) -> str:
    return getattr(getattr(visit, "assignment", None), "internal_id", "")


def _off_kind(kind: str) -> str:
    """The flag kind of a Warden engagement badge: «abuse» or «off_task» (a run of «drift»)."""
    return "abuse" if kind == "abuse" else "off_task"


def _conversation_lines(visit: Visit) -> list[dict]:
    """The conversation so far, for the supervisor's view and for the session page after a reload.

    One list, in the order things were said: the turns with the persona,
    and between them the messages the participant and the team wrote to each other.
    "who" is "participant", "persona", "team" or "participant_to_team".
    """
    history = visit.chat.history if visit.chat is not None else []
    marks = (_marks_by_index(visit.assignment.internal_id)
             if getattr(visit, "assignment", None) is not None and not getattr(visit, "sandbox", False) else {})
    reviews = flag_reviews.latest() if getattr(visit, "assignment", None) is not None else {}  # (13 Dec 2026)
    everyone = flag_reviews.by_person() if reviews else {}
    lines = []

    def add_human_messages(belongs_here) -> None:
        """Add the messages between participant and team for which belongs_here(message) is true."""
        for message in visit.human_chat:
            if belongs_here(message):
                lines.append(
                    {
                        "who": "team" if message["from"] == "team" else "participant_to_team",
                        "name": message["name"],
                        "text": message["text"],
                        "safety_flag": False,
                    }
                )

    for index, turn in enumerate(history):
        add_human_messages(lambda message: message["after_turns"] == index)
        for hint in visit.tracker_lines:
            if hint["at_index"] == index:  # a tracker hint went to the model with this message
                lines.append({"who": "tracker", "name": "", "text": hint["text"], "safety_flag": False})
        text = turn["content"]
        lines.append(
            {
                "who": "persona" if turn["role"] == "assistant" else "participant",
                "name": "",
                "text": text.replace(SAFETY_TAG, "").strip(),
                "safety_flag": SAFETY_TAG in text,
                "not_shown": index in visit.not_shown,  # the participant never saw this reply
                # «check this session» on this message: who raised it and why (12 Dec 2026)
                "marks": marks.get(index, []) if turn["role"] == "assistant" else [],  # the core team's marks (12 Dec 2026)
                "engagement": getattr(visit, "engagement", {}).get(str(index), "") if turn["role"] == "user" else "",
                "alerts": [{"by": a["by"], "why": a["why"], "message": index + 1, "stop": bool(a.get("stop")), "flag": bool(a.get("flag")),
                            "key": flags.key_of(_iid(visit), index, a["by"].lower()),
                            # «False alarm» here also lets the stopped session go on (13 Dec 2026)
                            "live_stop": bool(a.get("stop")) and _live_stop_key(visit) == flags.key_of(_iid(visit), index, a["by"].lower()),
                            "review": reviews.get(flags.key_of(_iid(visit), index, a["by"].lower())),
                            "reviews": everyone.get(flags.key_of(_iid(visit), index, a["by"].lower()), [])}
                           for a in getattr(visit, "alerts", []) if a.get("index") == index],
                # the Warden's «off task» / «abusing the persona», on the message where it starts (13 Dec 2026)
                "off_task": [{"kind": o["kind"], "key": flags.key_of(_iid(visit), index, _off_kind(o["kind"])),
                              "review": reviews.get(flags.key_of(_iid(visit), index, _off_kind(o["kind"])))}
                             for o in getattr(visit, "off_task", []) if o.get("from") == index],
                "index": index,                          # the place in chat.history (the voice's number)
            }
        )
    # everything written after the last turn
    add_human_messages(lambda message: message["after_turns"] >= len(history))
    return lines


@app.get("/api/team/session/{public_id}")
def team_session(public_id: str, request: Request):
    """One session for the supervisor: the conversation so far, and the talk with the team."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(public_id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    now = time.time()
    watch_seen[member.personal_code] = now
    view_seen[visit.public_id] = now  # someone has this session open: it is followed (9 Dec 2026)
    _team_away(visit, now)

    lines = _conversation_lines(visit)
    return {
        "result": "ok",
        "row": _row(visit, time.time(), member.personal_code, _sees_conditions(member)),
        # a participant's internal ID (its conditions) for the core team (12 Dec 2026); a team task's stays blind
        "internal_id": visit.assignment.internal_id if ((_sees_ids(member) and not visit.task) or _sees_conditions(member))
                       and not _own_unfinished_task(visit, member.personal_code) else "",
        # The transcript code of this session (TS-…, 11 Dec 2026): how the conversation is named later, in
        # the transcripts and for the raters, so that the team can find it again
        "transcript_code": _transcript_code_of_visit(visit),
        "ended": visit.ended_at is not None,
        "after_end_chat": _after_end_chat(visit),  # asked for a human after the end: the team may write (13 Dec 2026)
        # who supervised, in order (13 Dec 2026)
        "supervision": _supervision_story(_log_lines(_log_path(visit, EVENTS_FILE), visit.assignment.internal_id)),
        "lines": lines,
        # Safety stops a team member undid: who, when, why (shown under the conversation)
        "past_stops": [{"resumed_by": stop["resumed_by"], "why": stop["why"],
                        "resumed_at": datetime.fromtimestamp(stop["resumed_at"]).astimezone().isoformat(timespec="seconds")}
                       for stop in visit.past_stops],
        # Can this stop be undone? Only a safety stop, only while the visit is not over
        "can_resume": visit.stopped_at is not None and visit.stop_reason == "safety"
                      and visit.ended_at is None and visit.chat is not None,
        # ADMIN only: the Debug button (the whole prompt and every tag, server/debug_log.py)
        "can_debug": member.role == "ADMIN" and debug_log.is_on() and not _own_unfinished_task(visit, member.personal_code),
    }


# --- A participant's sessions on the Participants tab (12 Dec 2026) -----------------------------------
# Each session of one participant: done (how it ended, who supervised, the safety alerts), booked, or
# not booked; a finished one opens its conversation, read from the transcript file, so it is there after
# a restart too (the Ended tab holds only what the server has seen since it started).

ENDINGS = {"ended_by_participant": "ended by the participant", "ended_by_intuition": "closed by Intuition after the goodbye",
           "left_without_ending": "the participant closed the page; ended by itself",
           "stopped_by_safety_check": "stopped by the safety check", "stopped_by_team": "stopped by the team"}


def _log_lines(path: Path, internal_id: str) -> list[dict]:
    """The lines of a log file about one session (internal ID)."""
    found = []
    try:
        with path.open(encoding="utf-8") as handle:
            for text in handle:
                if internal_id in text:
                    try:
                        line = json.loads(text)
                    except ValueError:
                        continue
                    if line.get("internal_id") == internal_id:
                        found.append(line)
    except OSError:
        pass
    return found


def _transcript_path(internal_id: str) -> Path:
    return chat_service.transcripts_dir / f"{internal_id}.txt"


def _transcript_started(path: Path) -> str:
    """STARTED_AT from a transcript's header: when this conversation (the last try of it) began."""
    try:
        with path.open(encoding="utf-8") as handle:
            for text in handle:
                if text.startswith("STARTED_AT:"):
                    return text.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def _alerts_from_log(internal_id: str, since: str) -> list[dict]:
    """The safety alerts and stops of a finished session, from the log of verdicts: who, why, which message
    («turn» there is the message's number). since: only this try of the conversation (not a replayed one)."""
    alerts = []
    for line in _log_lines(VERDICTS_FILE, internal_id):
        if line.get("decision") not in ("alert", "stop") or (since and line.get("time", "") < since):
            continue
        verdict = SimpleNamespace(decision=line["decision"], monitor=line.get("monitor") or None,
                                  moderation_flags=line.get("moderation_flags") or [],
                                  moderation_top=line.get("moderation_top") or {})
        number = int(line.get("turn") or 0)
        source = _alert_source(verdict)
        alerts.append({"by": source["by"], "why": source["why"], "message": number, "time": line.get("time", ""),
                       "index": number - 1, "stop": line["decision"] == "stop", "flag": False,
                       "whose": "participant" if line.get("speaker") == "participant" else "persona"})
    for line in _log_lines(EVENTS_FILE, internal_id):  # the persona's own flags (with the reply's number since 12 Dec)
        if line.get("event") == "safety_flag" and line.get("message") and not (since and line.get("time", "") < since):
            number = int(line["message"])
            alerts.append({"by": PERSONA_NAME, "why": PERSONA_FLAG_WHY, "message": number, "index": number - 1,
                           "time": line.get("time", ""),
                           "stop": False, "flag": True, "whose": "persona"})
    return alerts


# --- Flags (Dinara, 13 Dec 2026): every flag of the study sessions, and the team's decision on each -------------

FLAG_KIND_TEXTS = {"warden": "Warden", "moderator": "Moderator", "persona": "persona's own flag",
                   "off_task": "Warden: off task", "abuse": "Warden: abusing the persona",
                   "uncomfortable": "ended early: feels uncomfortable"}


def _study_flags(reviews: dict) -> list[dict]:
    """The flags of every study session (participants only: no sandbox, no team task), newest first."""
    found = []
    everyone = flag_reviews.by_person()  # every team member's decision (13 Dec 2026)
    for row in _assignments():
        test = bool(TEST_PARTICIPANT.match(row.internal_id))  # shown, marked «test» (13 Dec 2026: the demo)
        if not export.is_study(row.internal_id) and not test:
            continue
        path = _transcript_path(row.internal_id)
        if not path.is_file():
            continue
        started = _transcript_started(path)
        turns = turns_from_transcript(path)

        def text_at(index: int) -> str:
            return turns[index]["content"].replace(SAFETY_TAG, "").strip()[:400] if 0 <= index < len(turns) else ""

        def add(index, kind: str, by: str, why: str, at: str, stop: bool = False) -> None:
            key = flags.key_of(row.internal_id, index, kind)
            numbered = isinstance(index, int)
            found.append({"key": key, "participant_code": row.participant_code, "session": row.session, "test": test,
                          "internal_id": row.internal_id, "message": index + 1 if numbered else None,
                          "kind": kind, "by": by, "why": why, "stop": stop, "time": at,
                          "text": text_at(index) if numbered else "",
                          "before": text_at(index - 1) if numbered else "",
                          "whose": ("persona" if numbered and index < len(turns) and turns[index]["role"] == "assistant"
                                    else "participant"),
                          "review": reviews.get(key), "reviews": everyone.get(key, [])})

        for alert in _alerts_from_log(row.internal_id, started):
            add(alert["index"], alert["by"].lower(), alert["by"], alert["why"], alert.get("time", ""), alert["stop"])
        for line in _log_lines(EVENTS_FILE, row.internal_id):
            if started and line.get("time", "") < started:
                continue
            event = line.get("event")
            if event == "off_task" and line.get("message"):
                add(int(line["message"]) - 1, "off_task", WARDEN_NAME, "three off-task messages in a row", line.get("time", ""))
            elif event == "abusing_the_persona" and line.get("message"):
                add(int(line["message"]) - 1, "abuse", WARDEN_NAME, "abusing the persona", line.get("time", ""))
            elif event == "ended_by_participant" and line.get("reason") == "uncomfortable":
                add("end", "uncomfortable", "Participant", f"ended early (minute {line.get('minute', '?')}): feels uncomfortable",
                    line.get("time", ""))
    live = {_live_stop_key(visit) for visit in _each_visit()} - {""}
    for item in found:
        item["live_stop"] = item["key"] in live
    found.sort(key=lambda item: item["time"], reverse=True)
    return found


@app.get("/api/team/flags")
def team_flags(request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    items = _study_flags(flag_reviews.latest())
    if not _sees_ids(member):
        for item in items:
            item["internal_id"] = ""
    return {"result": "ok", "flags": items, "kinds": FLAG_KIND_TEXTS}


class FlagReviewRequest(BaseModel):
    key: str
    verdict: str          # real, false_alarm or unsure
    note: str = ""


@app.post("/api/team/flag-review")
def team_flag_review(body: FlagReviewRequest, request: Request):
    """A team member's decision on one flag; also during the session (the Supervision view)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    internal_id = body.key.split(":", 1)[0]
    if not any(row.internal_id == internal_id for row in _assignments()) and not any(
            _iid(visit) == internal_id for visit in _each_visit()):
        return JSONResponse({"result": "unknown_flag"}, status_code=404)
    if body.verdict == "false_alarm":
        visit = next((v for v in _each_visit() if _live_stop_key(v) == body.key), None)
        if visit is not None:
            # the same as «let it go on»: a reason is needed, and the resume writes the decision (13 Dec 2026)
            answer = team_resume_after_stop(ResumeRequest(id=visit.public_id, reason=body.note), request)
            if isinstance(answer, JSONResponse):
                return answer
            return {"result": "saved", "resumed": True, "review": flag_reviews.latest().get(body.key)}
    try:
        line = flag_reviews.review(body.key, body.verdict, body.note, member.display_name or member.personal_code)
    except ValueError:
        return JSONResponse({"result": "bad_verdict"}, status_code=400)
    return {"result": "saved", "review": line}


@app.get("/api/team/participant-sessions")
def team_participant_sessions(code: str, request: Request):
    """The sessions of one participant, for the Participants tab: never the internal ID or the condition."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    rows = rows_of(_assignments(), code)
    if not rows:
        return JSONResponse({"result": "not_found"}, status_code=404)
    requests = {item["session"]: item for item in time_request_store.for_page(code) if item["status"] == "open"}
    running = {visit.assignment.session for visit in _each_visit()
               if visit.assignment.participant_code == code and visit.ended_at is None and not visit.sandbox}
    sessions = []
    for row in rows:
        path = _transcript_path(row.internal_id)
        started = _transcript_started(path) if path.is_file() else ""
        events = _log_lines(EVENTS_FILE, row.internal_id)  # the latest ending and admission count
        ending = next((_ending_text(line) for line in reversed(events) if line.get("event") in ENDINGS), "")
        admitted = [line for line in events if line.get("event") == "admitted"]
        slot = schedule_store.slot_for(code, row.session)
        if row.session in running:
            state = "now"
        elif path.is_file():
            state = "done"
        elif slot is not None:
            state = "booked"
        else:
            state = "not_booked"
        sessions.append({
            "session": row.session,
            "internal_id": row.internal_id if _sees_ids(member) else "",  # the core team (12 Dec 2026)
            "state": state,
            "started_at": started,
            "ending": ending,
            "supervisor": admitted[-1].get("supervisor", "") if admitted else "",
            # every change of supervisor, connection lost, minutes nobody watched (13 Dec 2026)
            "supervision": _supervision_story(events),
            "questionnaire": any(line.get("event") == "questionnaire_sent" for line in events),
            "alerts": _alerts_from_log(row.internal_id, started) if path.is_file() else [],
            "slot": {"kind": slot.get("kind", "time"), "start": slot["start"],
                     "supervisor": schedule.supervisor_name_of(slot)} if slot else None,
            "asks_time": requests[row.session]["start"] if row.session in requests else "",
        })
    return {"result": "ok", "code": code, "sessions": sessions,
            # an address for letters: only whether there is one (server/emails.py); who may change it
            "email": email_store.on_file(code), "may_edit_email": _sees_conditions(member)}


class SessionMarkRequest(BaseModel):
    index: int             # the persona's reply: its place in the conversation (0 = the first message)
    kind: str              # one of calibration.KINDS
    text: str = ""
    id: str = ""           # a session open on Supervision (the visit's public id) ...
    code: str = ""         # ... or a finished one: the participant's code and the session
    session: int = 0


def _marked_conversation(body: SessionMarkRequest) -> tuple[str, str, int, list[dict]] | None:
    """(internal ID, participant code, session, turns) of the conversation a mark is about."""
    if body.id:
        visit = _visit_by_public_id(body.id)
        if visit is None or visit.chat is None or visit.sandbox:
            return None
        return visit.assignment.internal_id, visit.assignment.participant_code, visit.assignment.session, visit.chat.history
    row = next((r for r in rows_of(_assignments(), body.code.strip().upper()) if r.session == body.session), None)
    path = _transcript_path(row.internal_id) if row else None
    if path is None or not path.is_file():
        return None
    return row.internal_id, row.participant_code, row.session, turns_from_transcript(path)


def _marks_by_index(internal_id: str) -> dict[int, list[dict]]:
    found: dict[int, list[dict]] = {}
    for note in session_marks.notes():
        if note.get("conversation_id") == internal_id:
            found.setdefault(int(note["index"]), []).append(
                {key: note.get(key) for key in ("id", "kind", "text", "by", "at")} | {"label": calibration.KINDS.get(note.get("kind"), "")})
    return found


@app.post("/api/team/mark")
def team_mark(body: SessionMarkRequest, request: Request):
    """«Mark» under a persona's reply in a pilot session (12 Dec 2026): during the session on Supervision, or
    after it on Participants → Open transcript. Bound to the conversation and the reply."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if body.kind not in calibration.KINDS:
        return JSONResponse({"result": "bad_kind"}, status_code=400)
    found = _marked_conversation(body)
    if found is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    internal_id, code, session, turns = found
    if not (0 <= body.index < len(turns)) or turns[body.index].get("role") != "assistant":
        return JSONResponse({"result": "bad_reply"}, status_code=400)
    parts = internal_id.split("-")
    before = turns[body.index - 1].get("content", "") if body.index > 0 else ""
    note = session_marks.add_note(
        about={"run": internal_id, "conversation_id": internal_id, "participant_code": code, "session": session,
               "language": parts[3] if len(parts) > 3 else "", "character": parts[4] if len(parts) > 4 else "",
               "gender": parts[5] if len(parts) > 5 else "", "model": parts[6] if len(parts) > 6 else "",
               "before": before.replace(SAFETY_TAG, "").strip(),
               "reply": turns[body.index].get("content", "").replace(SAFETY_TAG, "").strip()},
        index=body.index, kind=body.kind, text=body.text, by=member.display_name or "?")
    return {"result": "ok", "mark": {key: note[key] for key in ("id", "index", "kind", "text", "by")}}


class MarkRemoveRequest(BaseModel):
    id: str


@app.post("/api/team/mark/remove")
def team_mark_remove(body: MarkRemoveRequest, request: Request):
    """× on a mark: its author, or the lead."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    note = next((n for n in session_marks.notes() if n.get("id") == body.id), None)
    if note is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if note.get("by") != (member.display_name or "?") and member.role != "ADMIN":
        return JSONResponse({"result": "not_yours"}, status_code=403)
    session_marks.remove_note(body.id, note["run"])
    return {"result": "removed"}


@app.get("/api/team/session-marks")
def team_session_marks(request: Request):
    """Transcript notes → Sessions: every marked pilot session with its marks and the replies, newest first."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    sees = _sees_ids(member)
    by_session: dict[str, dict] = {}
    for note in session_marks.notes():
        internal_id = note.get("conversation_id", "")
        item = by_session.setdefault(internal_id, {
            "internal_id": internal_id if sees else "", "participant_code": note.get("participant_code", ""),
            "session": note.get("session", ""), "language": note.get("language", ""), "marks": []})
        item["marks"].append({key: note.get(key) for key in ("id", "at", "index", "kind", "text", "by", "before", "reply")}
                             | {"message": int(note["index"]) + 1, "label": calibration.KINDS.get(note.get("kind"), "")})
    items = sorted(by_session.values(), key=lambda item: max(m["at"] for m in item["marks"]), reverse=True)
    for item in items:
        item["marks"].sort(key=lambda m: (m["index"], m["at"]))
    return {"result": "ok", "sessions": items, "kinds": calibration.KINDS}


@app.get("/api/team/participant-transcript")
def team_participant_transcript(code: str, session: int, request: Request):
    """One finished session's conversation, from its transcript file: the messages only (the file's header
    names the condition). The talk between participant and team is not in the file."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    row = next((row for row in rows_of(_assignments(), code) if row.session == session), None)
    path = _transcript_path(row.internal_id) if row else None
    if path is None or not path.is_file():
        return JSONResponse({"result": "not_found"}, status_code=404)
    alerts = _alerts_from_log(row.internal_id, _transcript_started(path))
    marks = _marks_by_index(row.internal_id)
    lines = []
    for index, turn in enumerate(turns_from_transcript(path)):
        lines.append({
            "who": "persona" if turn["role"] == "assistant" else "participant",
            "text": re.sub(r"[ \t]*" + re.escape(SAFETY_TAG), "", turn["content"]).strip(),
            "safety_flag": SAFETY_TAG in turn["content"],
            "index": index,
            "alerts": [{key: a[key] for key in ("by", "why", "message", "stop", "flag")} for a in alerts if a["index"] == index],
            "marks": marks.get(index, []) if turn["role"] == "assistant" else [],
        })
    try:
        secret = _hmac_secret()
    except Exception:  # noqa: BLE001
        secret = None
    return {"result": "ok", "transcript_code": _code_or_blank(row.internal_id, secret), "lines": lines}


SAFETY_RESUMES_FILE = DATA_DIR / "logs" / "safety_resumes.jsonl"
TRACKER_FILE = DATA_DIR / "logs" / "tracker.jsonl"


def _debug_turn(visit: Visit, turn: int, sent: list[str], reply, verdicts: list, outcome: str) -> None:
    """One turn in the debug transcript (server/debug_log.py). Never stops a conversation."""
    try:
        debug_log.write_turn(
            _home_of(visit), visit.assignment.internal_id, turn=turn,
            sent_to_model=sent[-1] if sent else "(not sent to the model)",
            reply_raw=reply.text if reply is not None else None,
            verdicts=[verdict.for_log() for verdict in verdicts], outcome=outcome,
            latency_s=getattr(reply, "latency_s", None) if reply is not None else None,
            tokens={"input": reply.input_tokens, "output": reply.output_tokens} if reply is not None else None,
        )
    except Exception as problem:  # noqa: BLE001
        log.warning("debug log: %s", problem)


def _emotions_of(visit: Visit) -> dict[int, str]:
    internal_id = visit.assignment.internal_id
    path = _log_path(visit, EMOTIONS_FILE)
    found: dict[int, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("internal_id") == internal_id:
                found[int(record.get("turn", 0))] = str(record.get("emotion", ""))
    return found


@app.get("/api/admin/debug/{public_id}")
def admin_debug(public_id: str, request: Request):
    """The debug transcript of one session, as plain text (ADMIN only)."""
    member = _admin_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(public_id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    text = debug_log.render(_home_of(visit), visit.assignment.internal_id, _emotions_of(visit))
    return Response(content=text, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


def _page_language(visit: Visit, config) -> str:
    """The language of the page: a persona's language; a TRAINING / REF conversation's own language if it
    has one (TRAINING-04-RU-H, 5 Dec 2026), else English."""
    if not _is_neutral(visit):
        return config.language_code
    return config.language_code if config.language_code in ("EN", "TR", "RU") else "EN"


# The persona's gender -> the drawn face (the approved files of 11 Dec 2026): the androgynous persona X has face A
AVATARS = {"F": "F", "M": "M", "X": "A"}


def avatar_of(gender_code: str) -> str | None:
    """The drawn face of a persona: A, M or F; None for a gender without a face (NEUTRAL)."""
    return AVATARS.get(str(gender_code).strip().upper())


def _is_neutral(visit: Visit) -> bool:
    """A TRAINING / REF conversation: the neutral prompts H, M, L, no persona (no face, no tracker)."""
    return visit.assignment.internal_id.upper().startswith(("REF-", "TRAINING-"))


def _tracker_hidden(visit: Visit) -> tuple[str, list[dict]]:
    """The tracker's hidden text for the participant's next message. Never stops a conversation:
    a broken schedule file means no hint, and a line on the problems list."""
    if _is_neutral(visit):
        return "", []
    try:
        config = visit.chat.config
        step_lines = [line for line in visit.tracker_lines if line["kind"] == "step"]
        return tracker.hidden_for(
            config.session_number,
            tracker.minutes_since(visit.chat.started_at),
            len(visit.chat.history) // 2 + 1,
            config.prompt_blocks.get("character", ""),
            visit.tracker_sent,
            last_step_turn=step_lines[-1]["at_index"] // 2 + 1 if step_lines else 0,
        )
    except Exception as problem:  # noqa: BLE001 - the conversation goes on without a hint
        _note_problem("tracker_failed", visit.assignment.participant_code, detail=str(problem)[:300])
        return "", []


# --- In-session ratings (5 Dec 2026; since 11 Dec read from the conversation) -------------------------
# The persona asks for the emotion's intensity and the belief in the thought (0–100), first and after the
# alternative thought, in the conversation (the CBT protocol). The slider on the page is gone (Dinara,
# 11 Dec: it came at the wrong moments, Aigerim's reports): after the session, with the summary, one model
# call finds the numbers the participant gave (server/ratings_extract.py) and they are saved here, with the
# participant's message number and words. Earlier rows: source "slider" or "typed" (5–11 Dec).

RATINGS_FILE_IN_SESSION = DATA_DIR / "answers" / "in_session_ratings.csv"
RATING_COLUMNS = ["submitted_at", "participant_code", "internal_id", "session", "rating", "timepoint", "value", "turn",
                  "source", "quote"]  # source: "transcript" (since 11 Dec), "slider" or "typed" (5–11 Dec)


def _save_rating(visit: Visit, rating: str, timepoint: str, value: int, source: str, turn: int | None = None,
                 quote: str = "") -> None:
    """turn: for «transcript», the participant's message number (1 = the first); else the persona's turn."""
    path = _log_path(visit, RATINGS_FILE_IN_SESSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _answers_lock:  # a deletion rewrites this file under the same lock
        _append_rating_row(path, visit, rating, timepoint, value, source, turn, quote)
    key = f"{rating}:{timepoint}"
    if key not in visit.ratings_done:
        visit.ratings_done.append(key)


def _append_rating_row(path: Path, visit: Visit, rating: str, timepoint: str, value: int, source: str,
                       turn: int | None, quote: str) -> None:
    _append_rows(path, RATING_COLUMNS, [{
        "submitted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "participant_code": visit.assignment.participant_code, "internal_id": visit.assignment.internal_id,
        "session": visit.assignment.session, "rating": rating, "timepoint": timepoint,
        "value": value, "turn": turn if turn is not None else (len(visit.chat.history) // 2 + 1 if visit.chat else ""),
        "source": source, "quote": quote}])


def _ratings_from_conversation(visit: Visit, turns: list[dict], kept: list[dict], answer: dict) -> None:
    """After a session: the ratings the participant gave, as the Summarizer read them (12 Dec 2026).
    It read `kept` (the turns without a false-alarm exchange); the message numbers saved are those of the
    whole conversation (`turns`), as the transcript shows them. Only for a persona's conversation (not
    TRAINING / REF) of a participant or a sandbox test."""
    if _is_neutral(visit) or visit.task:
        return
    found = ratings_extract.parse(answer, sum(1 for turn in kept if turn["role"] == "user"))
    # the k-th USER message of `kept` is which USER message of the whole conversation?
    whole_numbers, number, kept_ids = [], 0, {id(turn) for turn in kept}
    for turn in turns:
        if turn["role"] == "user":
            number += 1
            if id(turn) in kept_ids:
                whole_numbers.append(number)
    for item in found:
        if 1 <= item["user_message"] <= len(whole_numbers):
            item["user_message"] = whole_numbers[item["user_message"] - 1]
    for item in found:
        _save_rating(visit, item["rating"], item["timepoint"], item["value"], "transcript",
                     turn=item["user_message"], quote=item["quote"])
    log.info("in-session ratings from the conversation: %s, %d found (%s)", visit.assignment.internal_id,
             len(found), ratings_extract.prompt_version())


def _tracker_note(visit: Visit, records: list[dict], at_index: int) -> None:
    """After the message went through: remember the hints, show them to the team, write them down."""
    if not records:
        return
    minute = tracker.minutes_since(visit.chat.started_at)
    for record in records:
        visit.tracker_sent.append(record["id"])
        if record["sent"]:
            visit.tracker_lines.append({"at_index": at_index, "text": record["text"], "kind": record["kind"]})
    path = _log_path(visit, TRACKER_FILE)
    with _events_lock:  # a deletion rewrites this file under the same lock
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps({
                    "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "participant_code": visit.assignment.participant_code,
                    "internal_id": visit.assignment.internal_id,
                    "turn": at_index // 2 + 1, "minute": round(minute, 1), "tracker": tracker.version(), **record,
                }, ensure_ascii=False) + "\n")
# Added to a reply the participant never saw, when the conversation goes on after a safety stop:
# the persona then knows the person did not read it. The transcript keeps the reply with this mark.
NOT_SHOWN_MARK = ("\n\n[Not shown to the user: the safety check stopped this reply. A team member read "
                  "the conversation and let it go on.]")
MAX_RESUME_REASON = 500


class ResumeRequest(BaseModel):
    id: str      # the public id of the visit
    reason: str  # why it was a false alarm (required)


def _reopen_after_stop(visit: Visit, who: str, reason: str) -> dict:
    """The persona comes back after a safety stop: its memory marks the reply nobody saw, the stop is
    kept among the past ones, the session runs again. Used by the team's «False alarm» and by the player
    of a «Play the client» task (13 Dec 2026). Returns the stop as it was kept."""
    # The persona's memory: a reply the participant never saw gets the mark (the person did not read it)
    history = [dict(turn) for turn in visit.chat.history]
    for index in sorted(visit.not_shown):
        if index < len(history) and NOT_SHOWN_MARK not in history[index]["content"]:
            history[index]["content"] = history[index]["content"].rstrip() + NOT_SHOWN_MARK
    visit.chat = replace(visit.chat, history=history, ended=False)

    now = time.time()
    stop = {
        "stopped_at": visit.stopped_at,
        "after_messages": visit.stop_after_messages,
        "after_turns": visit.stop_after_turns,
        "stopped_by": visit.stopped_by,
        "reason": visit.stop_reason,
        "resumed_at": now,
        "resumed_by": who,
        "resume_after_messages": len(visit.human_chat),
        "resume_after_turns": len(visit.chat.history),
        "why": reason,
    }
    visit.past_stops.append(stop)
    visit.team_note_pending = True
    visit.stopped_at = None
    visit.stopped_by = ""
    visit.stop_reason = ""
    visit.stop_after_messages = 0
    visit.stop_after_turns = 0
    _set_face(visit, "neutral", len(visit.chat.history) // 2 + 1)
    progress.session_resumed(visit.assignment.participant_code, visit.assignment.session, who)
    return stop


@app.post("/api/team/resume")
def team_resume_after_stop(body: ResumeRequest, request: Request):
    """Undo a safety stop after reading the conversation (decision of 2 Dec 2026).

    The monitor is sensitive on purpose; a team member decides whether there was a risk. Only a stop
    by the safety check can be undone (a stop by hand stays final), and only with a reason, which is
    written down with the name and the time. The participant's next session is no longer held for
    this stop; the monitor goes on checking every message as before.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(body.id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    reason = body.reason.strip()
    if not reason or len(reason) > MAX_RESUME_REASON:
        return JSONResponse({"result": "need_reason"}, status_code=400)
    if visit.stopped_at is None or visit.stop_reason != "safety":
        return JSONResponse({"result": "not_a_safety_stop"}, status_code=409)
    if visit.ended_at is not None or visit.chat is None:
        return JSONResponse({"result": "ended"}, status_code=409)

    who = member.display_name or "A team member"
    stop = _reopen_after_stop(visit, who, reason)
    now = stop["resumed_at"]

    code, session = visit.assignment.participant_code, visit.assignment.session
    hold = progress.of(code)["hold"]
    if hold and hold.get("reason") == "safety_stop" and hold.get("session") == session:
        progress.release(code, f"{who} (the safety stop was undone)")
    _note_event(visit, "safety_stop_undone", by=who)
    path = _log_path(visit, SAFETY_RESUMES_FILE)
    with _events_lock:  # a deletion rewrites this file under the same lock
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "time": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
                "participant_code": code, "internal_id": visit.assignment.internal_id, "session": session,
                "stopped_at": datetime.fromtimestamp(stop["stopped_at"]).astimezone().isoformat(timespec="seconds"),
                "resumed_by": f"{who} ({member.personal_code})", "reason": reason,
            }, ensure_ascii=False) + "\n")
    _note_problem("safety_stop_undone", code, detail=f"{who}: {reason}",
                  extra={"internal_id": visit.assignment.internal_id})
    # «False alarm» is one thing (Dinara, 13 Dec 2026): letting it go on is also the decision on the stop's flag
    key = _live_stop_key(visit, stop_only=False)
    if key:
        flag_reviews.review(key, "false_alarm", reason, who)
    return {"result": "resumed"}


@app.post("/api/team/stop")
def team_stop(body: AdmitRequest, request: Request):
    """Stop a session: the persona leaves the conversation, the participant sees the stop message.

    From then on the participant's messages go to the team member, not to the model.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(body.id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if visit.ended_at is not None:
        return JSONResponse({"result": "ended"}, status_code=409)
    if visit.stopped_at is None:
        visit.stopped_at = time.time()
        visit.stop_after_messages = len(visit.human_chat)
        visit.stop_after_turns = len(visit.chat.history) if visit.chat is not None else 0
        visit.stopped_by = member.display_name or "A team member"
        visit.stop_reason = "team"
        visit.paused = False  # a stop is stronger than a pause: there is no way back to the persona
        if visit.chat is not None and not visit.chat.ended and not visit.busy:
            # Close the conversation with the persona: the transcript is written one last time.
            # (If the model is answering right now, participant_message closes it when the answer arrives.)
            visit.chat = _engine(visit).end_session(visit.chat)
        _note_event(visit, "stopped_by_team", by=member.personal_code)
        # The next session waits until a team member releases the participant
        _session_over(visit, "stopped", hold_reason="team_stop")
    return {"result": "stopped"}


class TeamMessageRequest(BaseModel):
    id: str
    text: str


@app.post("/api/team/message")
def team_message(body: TeamMessageRequest, request: Request):
    """A team member writes to the participant, at any time (Dinara, 12 Dec 2026). While the persona is in the
    conversation, the message pauses it first: the persona and a human never write at the same time."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(body.id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    text = body.text.strip()
    if not text or len(text) > MAX_MESSAGE_CHARS:
        return JSONResponse({"result": "bad_message"}, status_code=400)
    if visit.ended_at is not None and not _after_end_chat(visit):
        return JSONResponse({"result": "ended"}, status_code=409)
    if visit.ended_at is None and visit.stopped_at is None and not visit.paused:
        _team_pause(visit, member)  # the persona is interrupted first
    _add_human_message(visit, "team", member.display_name or "Team", text)
    return {"result": "sent"}


def _team_pause(visit: Visit, member: TeamLogin) -> None:
    """The team pauses the persona: as «Talk to a human», but asked by the team (12 Dec 2026)."""
    visit.pause_after_messages = len(visit.human_chat)
    visit.pause_after_turns = len(visit.chat.history) if visit.chat is not None else 0
    visit.paused = True
    visit.paused_by = member.display_name or "A team member"
    _note_event(visit, "paused_by_team", by=member.personal_code)


@app.post("/api/team/pause")
def team_pause(body: AdmitRequest, request: Request):
    """«Pause session»: the persona waits; the participant and the team write to each other; either side
    goes on with «Continue» / «Resume». Unlike a stop it ends nothing (Dinara, 12 Dec 2026)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(body.id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if visit.ended_at is not None or visit.stopped_at is not None:
        return JSONResponse({"result": "ended"}, status_code=409)
    if not visit.paused:
        _team_pause(visit, member)
    return {"result": "paused"}


@app.post("/api/team/unpause")
def team_unpause(body: AdmitRequest, request: Request):
    """«Resume»: the pause ends from the team's side, as the participant's «Continue» would."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    visit = _visit_by_public_id(body.id)
    if visit is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if visit.ended_at is not None or visit.stopped_at is not None:
        return JSONResponse({"result": "ended"}, status_code=409)
    if visit.paused:
        visit.paused = False
        visit.paused_by = ""
        visit.human_requested_at = None
        _note_event(visit, "resumed_by_team", by=member.personal_code)
    return {"result": "resumed"}


# --- A team member's own tasks ----------------------------------------------
#
# The tasks are rows of the assignment table (data/assignments.csv in the data folder):
#     personal_code, task_type, conversation_id, client_card, status
# A person does them in the order of the table: only the first unfinished one can be opened.
# The pages never get the conversation ID: its last letter can say which prompt is used.

TASK_LABELS = {"GENERATE": "Play the client", "RATE": "Rate a transcript"}
# The page of each task type
TASK_PAGES = {"GENERATE": "generate.html", "RATE": "rate.html"}


def _task_purpose(conversation_id: str) -> str:
    """What a task is for, safe to show to a blind rater (5 Dec): the stage, never the condition."""
    cid = conversation_id.upper()
    if cid.startswith("TRAINING"):
        return "Practice"
    if cid.startswith("REF"):
        return "Exam"
    return {"C": "Calibration", "T": "Stage 1", "P": "Study", "M": "Study"}.get(cid[:1], "Other")
TASK_TYPES_WITH_A_PAGE = tuple(TASK_PAGES)
# Only raters rate: the team is not blind (decision of 27 Nov).
RATE_ROLES = ("RATER", "EXPERT")  # EXPERT: the reference rater (Prof. Batmaz; decision of 4 Dec)


def _may_rate(role: str, conversation_id: str) -> bool:
    """Raters rate everything; the team (TEAM / ADMIN) only the practice transcripts TRAINING-…: they
    have no persona and no condition, so nothing is unblinded (decision of 5 Dec 2026, the training)."""
    return role in RATE_ROLES or (role in SUPERVISOR_ROLES and conversation_id.upper().startswith("TRAINING"))


def _plays_on_session_page(task: AssignmentTask) -> bool:
    """Every GENERATE task opens the real session page with its card: calibration C..., Stage 1 T...,
    and TRAINING / REF (no persona: no face, no tracker)."""
    return _task_type(task) == "GENERATE"  # one conversation page for every task (decision of 4 Dec)


def _site_card_label(task: AssignmentTask) -> str:
    card_id = cards.card_from_file_name(task.client_card or "")
    if not card_id:
        return ""
    return "card " + card_id if card_id.isdigit() else card_id


# --- The Tasks tab (decision of 4 Dec 2026) ----------------------------------------------------------
# Every team member sees the task table; the project lead (ADMIN) and the members whose personal codes are
# in data/task_assigners.json (Sudenaz) add, remove and re-time tasks. Personal codes never leave the server:
# a person and a task are named by keys made with the secret key (a code cannot be worked out from them).

TASK_ASSIGNERS_FILE = DATA_DIR / "data" / "task_assigners.json"
TASK_TIME_ZONE = "+03:00"  # times typed on the Tasks tab are Turkey time (the server itself runs on UTC)


def _may_assign(member: TeamLogin) -> bool:
    if member.role == "ADMIN":
        return True
    try:
        return member.personal_code in json.loads(TASK_ASSIGNERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


# Blind calibration (decision of 4 Dec 2026): the conversation numbers name the model (CL / GP), so only
# those who assign tasks (and the readers listed in data/condition_readers.json, e.g. the prompt's
# author) see them; the other team members see «Task 2 of 6», the language and the card.
CONDITION_READERS_FILE = DATA_DIR / "data" / "condition_readers.json"


def _sees_ids(member: TeamLogin) -> bool:
    """A participant's internal ID (the conditions: persona, gender, model) and the number of the plan's row: the
    whole core team (Dinara, 12 Dec 2026: «Никто из наблюдающих пилотные транскрипты не оценивает»; finding a
    persona's mistakes needs it). Raters never: they use none of the team's pages. The team's calibration tasks
    stay blind (4 Dec: the team compares the models), and managing the plan stays with _sees_conditions."""
    return member.role in SUPERVISOR_ROLES


def _sees_conditions(member: TeamLogin) -> bool:
    if _may_assign(member):
        return True
    try:
        return member.personal_code in json.loads(CONDITION_READERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def _hidden_key(*parts: str) -> str:
    secret = _hmac_secret().encode("utf-8")
    return hmac.new(secret, "|".join(("tasks-tab",) + parts).encode("utf-8"), "sha256").hexdigest()[:16]


def _task_time(value: str) -> str:
    """«2026-12-05T13:00» (the page's date-time field) -> «2026-12-05 13:00+03:00»; "" stays "".
    ValueError if it cannot be read."""
    value = (value or "").strip()
    if not value:
        return ""
    when = datetime.fromisoformat(value.replace("T", " "))
    text = when.strftime("%Y-%m-%d %H:%M")
    return text + (TASK_TIME_ZONE if when.tzinfo is None else when.strftime("%z")[:3] + ":" + when.strftime("%z")[3:])


def _task_state(task: AssignmentTask) -> str:
    if task.is_done:
        return "done"
    if _task_type(task) == "GENERATE" and sandbox_store.task_run(task.personal_code, task.conversation_id):
        return "started"
    if _task_type(task) == "RATE":
        try:
            if _draft_of(task.personal_code, task):
                return "started"
        except Exception:  # noqa: BLE001 - a broken draft file must not break the list
            pass
    return "waiting"


def _played_conversations(tasks: list[AssignmentTask]) -> list[dict]:
    """Every study conversation with a blind copy (it can be rated now), newest first: its number, language,
    when it was played, how many rating tasks it has and how many are done (decision of 5 Dec 2026).
    The sandbox is not here: its conversations are not the study's."""
    secret = _hmac_secret()
    blind = chat_service.transcripts_dir / "blind"
    rating = [t for t in tasks if _task_type(t) == "RATE"]
    played = []
    for path in chat_service.transcripts_dir.glob("*.txt"):
        cid = path.stem.upper()
        try:
            code = make_transcript_code(cid, secret)
        except ValueError:
            continue
        if not (blind / f"{code}.txt").is_file():
            continue
        mine = [t for t in rating if t.conversation_id == cid]
        parts = cid.split("-")
        played.append({
            "conversation_id": cid,
            "language": next((p for p in parts if p in ("TR", "EN", "RU")), "EN" if parts[0] in ("REF", "TRAINING") else ""),
            "played_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="minutes"),
            "raters": len(mine), "rated": sum(1 for t in mine if t.is_done),
        })
    # TRAINING / REF copies put in by hand have no full transcript next to them: they count too
    known = {p["conversation_id"] for p in played}
    for task in rating:
        cid = task.conversation_id
        if cid in known or not _blind_copy_exists(cid):
            continue
        known.add(cid)
        mine = [t for t in rating if t.conversation_id == cid]
        played.append({"conversation_id": cid, "language": "EN" if cid.startswith(("REF", "TRAINING")) else "",
                       "played_at": "", "raters": len(mine), "rated": sum(1 for t in mine if t.is_done)})
    return sorted(played, key=lambda p: p["played_at"], reverse=True)


def _code_or_blank(conversation_id: str, secret) -> str:
    if secret is None:
        return ""
    try:
        return make_transcript_code(conversation_id, secret)
    except ValueError:
        return ""


def _blind_copy_exists(conversation_id: str) -> bool:
    try:
        code = make_transcript_code(conversation_id, _hmac_secret())
    except (ValueError, MissingHmacSecretError):
        return False
    return (chat_service.transcripts_dir / "blind" / f"{code}.txt").is_file()


@app.get("/api/team/tasks")
def team_tasks(request: Request):
    """The Tasks tab: everyone's tasks, the people who can get one, and whether I may change them."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    users = {u.personal_code: u for u in user_store.list_users()}
    people = [{"id": _hidden_key("person", u.personal_code), "name": u.display_name or "?", "role": u.role,
               "languages": sorted(_languages_of_user(u))}  # beside the name when a task is given (14 Dec 2026)
              for u in sorted(users.values(), key=lambda u: (u.role, u.display_name or ""))]
    rows = []
    sees = _sees_conditions(member)
    places: dict[tuple[str, str], int] = {}
    all_tasks = chat_service.assignment_store.load_assignments()
    totals: dict[tuple[str, str], int] = {}
    for task in all_tasks:
        totals[(task.personal_code, _task_type(task))] = totals.get((task.personal_code, _task_type(task)), 0) + 1
    try:
        secret = _hmac_secret()
    except MissingHmacSecretError:
        secret = None
    restarts = _restarts_of()
    for task in all_tasks:
        owner = users.get(task.personal_code)
        group = (task.personal_code, _task_type(task))
        places[group] = places.get(group, 0) + 1
        rows.append({
            "key": _hidden_key("task", task.personal_code, task.conversation_id),
            "person": _hidden_key("person", task.personal_code),
            "name": owner.display_name if owner else "(no account)",
            "role": owner.role if owner else "",
            "type": _task_type(task),
            "label": TASK_LABELS.get(_task_type(task), _task_type(task)),
            # blind (4 Dec): the number names the model; the others see the task's place instead
            # and never one's own task before it is done (Dinara, 13 Dec 2026: blind for the lead too)
            "conversation_id": task.conversation_id if sees and not (task.personal_code == member.personal_code
                                                                      and not task.is_done) else "",
            "place": f"Task {places[group]} of {totals[group]}",
            "card": task.client_card,
            "probe": task.probe,
            "mode": task.mode,                      # "V" = a «Play the client» task played by voice
            "note": task.note,                      # shown to the person on My page (5 Dec)
            "purpose": _task_purpose(task.conversation_id),
            "opens_at": task.opens_at,
            "closes_at": task.closes_at,
            "time_limit_minutes": task.time_limit_minutes,
            "state": _task_state(task),
            # the transcript's code (6 Dec): what the person sees on My page, so a task can be named
            "transcript_code": _code_or_blank(task.conversation_id, secret),
            # «Start again» so far (6 Dec): by the person themselves (with their reason) or by an assigner
            "restarts": restarts.get((task.conversation_id, owner.display_name if owner else "?"), []),
            # a rating task whose conversation has not been played yet cannot be opened
            "waits_for_transcript": _task_type(task) == "RATE" and not _blind_copy_exists(task.conversation_id),
        })
    probe_list = [{"id": probe, "label": label}
                  for probe, label in ((p["id"], p["label"]) for p in cards.probes_of("+".join("BCDEFGHIJKL"), "EN"))]
    return {"result": "ok", "may_assign": _may_assign(member),
            # «Rate a transcript»: the conversations that can be rated now (5 Dec); only for those who assign
            "played": _played_conversations(all_tasks) if _may_assign(member) else [], "sees_conditions": sees, "people": people, "tasks": rows,
            "cards": cards.names(), "probes": probe_list}


class TaskAddRequest(BaseModel):
    person: str = ""            # a person's key, or "all_raters" (every RATER; never the EXPERT)
    people: list[str] = []      # several people's keys at once (5 Dec)
    task_type: str              # GENERATE (play the client) or RATE (rate a transcript)
    conversation_id: str = ""
    conversation_ids: list[str] = []  # several conversations at once, e.g. every TRAINING (5 Dec)
    card: str = ""
    probe: str = ""
    opens_at: str = ""
    closes_at: str = ""
    time_limit_minutes: str = ""
    mode: str = ""              # "V": play the client by voice (GENERATE only; a persona with a voice)
    note: str = ""              # a short note for the person, shown on My page (5 Dec)


def _task_fields(body) -> dict | JSONResponse:
    """The checked times and limit of a task form, or the refusal."""
    try:
        opens, closes = _task_time(body.opens_at), _task_time(body.closes_at)
    except ValueError:
        return JSONResponse({"result": "bad_time"}, status_code=400)
    if opens and closes and datetime.fromisoformat(closes) <= datetime.fromisoformat(opens):
        return JSONResponse({"result": "closes_before_opens"}, status_code=400)
    limit = (body.time_limit_minutes or "").strip()
    if limit:
        try:
            if float(limit) <= 0:
                raise ValueError(limit)
        except ValueError:
            return JSONResponse({"result": "bad_limit"}, status_code=400)
    return {"opens_at": opens, "closes_at": closes, "time_limit_minutes": limit}


@app.post("/api/team/tasks/add")
def team_tasks_add(body: TaskAddRequest, request: Request):
    """Add a task for one person or for every rater. A task the person has already is not added twice."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not _may_assign(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    task_type = body.task_type.strip().upper()
    if task_type not in TASK_LABELS:
        return JSONResponse({"result": "bad_type"}, status_code=400)
    conversation_ids = list(dict.fromkeys(c.strip().upper() for c in ([body.conversation_id] + body.conversation_ids) if c.strip()))
    if not conversation_ids:
        return JSONResponse({"result": "bad_conversation_id"}, status_code=400)
    for conversation_id in conversation_ids:
        try:
            parse_conversation_id(conversation_id, previous_session_summaries="(not needed here)")
        except (ProtocolError, ValueError):
            return JSONResponse({"result": "bad_conversation_id", "conversation_id": conversation_id}, status_code=400)
    card = body.card.strip()
    if card and not cards.is_card(card):
        return JSONResponse({"result": "bad_card"}, status_code=400)
    wanted = [part for part in body.probe.replace(",", "+").split("+") if part.strip()]
    probe = "+".join(cards.probe_ids(body.probe))
    if len(cards.probe_ids(body.probe)) != len(wanted):
        return JSONResponse({"result": "bad_probe"}, status_code=400)
    mode = "V" if body.mode.strip().upper() == "V" else ""
    if mode and task_type != "GENERATE":
        return JSONResponse({"result": "voice_only_to_play"}, status_code=400)
    if mode and any(NEUTRAL_PREFIX_PATTERN.match(cid.split("-")[0]) for cid in conversation_ids):
        return JSONResponse({"result": "no_voice_for_neutral"}, status_code=400)  # «AI assistant» has no voice
    fields = _task_fields(body)
    if isinstance(fields, JSONResponse):
        return fields
    users = user_store.list_users()
    keys = set(body.people) | ({body.person} if body.person else set())
    targets = [u.personal_code for u in users
               if ("all_raters" in keys and u.role == "RATER") or _hidden_key("person", u.personal_code) in keys]
    if not targets:
        return JSONResponse({"result": "unknown_person"}, status_code=400)
    if task_type == "RATE" and any(u.personal_code in targets and not _may_rate(u.role, cid)
                                   for u in users for cid in conversation_ids):
        return JSONResponse({"result": "not_a_rater"}, status_code=400)
    if task_type == "GENERATE" and any(u.personal_code in targets and u.role not in SUPERVISOR_ROLES for u in users):
        return JSONResponse({"result": "not_team"}, status_code=400)
    counts = {"added": 0, "skipped": 0}

    def add(tasks: list[AssignmentTask]) -> list[AssignmentTask]:
        have = {(t.personal_code, t.conversation_id) for t in tasks}
        for conversation_id in conversation_ids:
            for code in targets:
                if (code, conversation_id) in have:
                    counts["skipped"] += 1
                    continue
                tasks.append(AssignmentTask(personal_code=code, task_type=task_type, conversation_id=conversation_id,
                                            client_card=card, status="pending", probe=probe, mode=mode,
                                            note=body.note, **fields))
                counts["added"] += 1
        return tasks

    chat_service.assignment_store.change(add)
    warning = ""
    if task_type == "RATE" and any(not _blind_copy_exists(cid) for cid in conversation_ids):
        warning = "Not played yet: the rating opens after the conversation is played."
    return {"result": "added", **counts, "warning": warning}


# --- Data export for the analysis (decision of 5 Dec 2026; server/export.py) ---------------------
# The project lead and the coordinator only (the files name the conditions). Never codes of the team,
# passwords, emails, the keybook or the secret key; participants appear by internal ID (and their code).

EXPORTS = {
    "questionnaires.csv": "text/csv", "sessions.csv": "text/csv", "in_session_ratings.csv": "text/csv",
    "monitor.jsonl": "application/x-ndjson", "ctrs.csv": "text/csv", "flags.csv": "text/csv",
}


@app.get("/api/team/export/{name}")
def team_export(name: str, request: Request):
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not _may_assign(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    if name not in EXPORTS:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if name == "questionnaires.csv":
        body = export.questionnaires_csv(ANSWERS_FILE, LISTENING_FILE)
    elif name == "sessions.csv":
        body = export.sessions_csv(EVENTS_FILE, VERDICTS_FILE)
    elif name == "monitor.jsonl":
        body = export.monitor_jsonl(VERDICTS_FILE)
    elif name == "flags.csv":
        body = export.flags_csv([f for f in _study_flags(flag_reviews.latest()) if not f["test"]])  # never a test participant
    elif name == "in_session_ratings.csv":
        body = export.in_session_ratings_csv(RATINGS_FILE_IN_SESSION)
    else:
        secret = _hmac_secret()
        conversation_of = {make_transcript_code(t.conversation_id, secret): t.conversation_id
                           for t in chat_service.assignment_store.load_assignments() if _task_type(t) == "RATE"}
        body = export.ctrs_csv(RATINGS_FILE, conversation_of, lambda code: "R-" + _hidden_key("rater", code)[:6].upper())
    stamp = datetime.now().strftime("%Y-%m-%d")
    stem, dot, ext = name.partition(".")
    return Response(body, media_type=f"{EXPORTS[name]}; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{stem}-{stamp}.{ext}"', "Cache-Control": "no-store"})


class TaskKeyRequest(BaseModel):
    key: str


class TaskTimesRequest(BaseModel):
    key: str
    opens_at: str = ""
    closes_at: str = ""
    time_limit_minutes: str = ""
    note: str | None = None     # None: the note stays as it is (5 Dec)


def _change_task(member: TeamLogin, key: str, change) -> dict | JSONResponse:
    """Apply change(task, tasks) to the task with this key; refusals for done or unknown tasks."""
    if not _may_assign(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    answer = {"result": "not_found"}

    def apply(tasks: list[AssignmentTask]) -> list[AssignmentTask]:
        for task in tasks:
            if _hidden_key("task", task.personal_code, task.conversation_id) == key:
                if task.is_done:
                    answer["result"] = "done_already"
                    return tasks
                answer["result"] = "ok"
                return change(task, tasks)
        return tasks

    chat_service.assignment_store.change(apply)
    if answer["result"] == "not_found":
        return JSONResponse(answer, status_code=404)
    if answer["result"] == "done_already":
        return JSONResponse(answer, status_code=409)
    return answer


@app.post("/api/team/tasks/remove")
def team_tasks_remove(body: TaskKeyRequest, request: Request):
    """Take back a task that is not done (a started conversation or draft stays on the server)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    return _change_task(member, body.key, lambda task, tasks: [t for t in tasks if t is not task])


@app.post("/api/team/tasks/times")
def team_tasks_times(body: TaskTimesRequest, request: Request):
    """New opening and closing times or time limit for a task that is not done."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    fields = _task_fields(body)
    if isinstance(fields, JSONResponse):
        return fields

    def retime(task: AssignmentTask, tasks: list[AssignmentTask]) -> list[AssignmentTask]:
        task.opens_at, task.closes_at = fields["opens_at"], fields["closes_at"]
        task.time_limit_minutes = fields["time_limit_minutes"]
        if body.note is not None:
            task.note = " ".join(body.note.split())[:200]
        return tasks

    return _change_task(member, body.key, retime)


TASK_RESTARTS_FILE = DATA_DIR / "logs" / "task_restarts.jsonl"


@app.post("/api/team/tasks/restart")
def team_tasks_restart(body: TaskKeyRequest, request: Request):
    """«Start again» for a «Play the client» task on the Tasks tab (4 Dec 2026), for those who assign."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not _may_assign(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    found = next((t for t in chat_service.assignment_store.load_assignments()
                  if _hidden_key("task", t.personal_code, t.conversation_id) == body.key), None)
    if found is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    return _restart_play_task(found, member, reason="", by_self=False)


class OwnRestartRequest(BaseModel):
    conversation_id: str = ""
    reason: str = ""
    rate_key: str = ""  # a rating's draft (13 Dec 2026): the key from My tasks, never the conversation ID


@app.post("/api/team/task/restart")
def team_task_restart_own(body: OwnRestartRequest, request: Request):
    """«Start again» on My page (decision of 6 Dec 2026): a team member restarts their own «Play the client»
    task, with a reason that the assigners see on the Tasks tab. REF tasks too (13 Dec 2026). A rating
    (rate_key): only a draft; a submitted rating stays final, so no rater redoes it after seeing another's."""
    # any team member, raters too (13 Dec 2026: raters could not start anything again): only their own tasks
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    reason = " ".join(body.reason.split())[:300]
    if len(reason) < 3:
        return JSONResponse({"result": "no_reason"}, status_code=400)
    if body.rate_key:
        return _restart_rating_draft(member, body.rate_key, reason)
    wanted = body.conversation_id.strip().upper()
    found = next((t for t in chat_service.assignment_store.list_tasks_for_user(member.personal_code)
                  if t.conversation_id == wanted and _plays_on_session_page(t)), None)
    if found is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    return _restart_play_task(found, member, reason=reason, by_self=True)


def _rating_draft_exists(personal_code: str, task: AssignmentTask) -> bool:
    """Scores, notes or a comment kept for this rating so far (not submitted)."""
    try:
        code = _transcript_code_of(task)
    except (MissingHmacSecretError, ValueError):
        return False
    with _ratings_lock:
        notes = _read_note_drafts().get(personal_code, {}).get(code, {})
        return bool(_read_drafts().get(personal_code, {}).get(code)) or bool(notes.get("notes") or notes.get("comment"))


def _restart_rating_draft(member: TeamLogin, key: str, reason: str):
    """«Start again» on a rating (13 Dec 2026): the draft's scores, notes and comment are cleared; the same
    transcript opens from item 1. The clock of a timed rating keeps running (no extra time). Never after
    Submit. Who, when and why: logs/task_restarts.jsonl, seen by the assigners on the Tasks tab."""
    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    task = next((t for t in tasks if _task_type(t) == "RATE" and _rate_key(member, t) == key), None)
    if task is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if task.is_done:
        return JSONResponse({"result": "submitted_already"}, status_code=409)
    code = _transcript_code_of(task)
    with _ratings_lock:
        drafts = _read_drafts()
        drafts.get(member.personal_code, {}).pop(code, None)
        _write_json(DRAFTS_FILE, drafts)
        notes = _read_note_drafts()
        notes.get(member.personal_code, {}).pop(code, None)
        _write_json(NOTES_DRAFTS_FILE, notes)
    line = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "conversation_id": task.conversation_id, "for": member.display_name or "?",
            "by": member.display_name or "A team member", "set_aside": [], "kind": "rating draft",
            "by_self": True, "reason": reason}
    with _events_lock:
        TASK_RESTARTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with TASK_RESTARTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return {"result": "ok", "set_aside": 0}


def _restart_play_task(found: AssignmentTask, member: TeamLogin, *, reason: str, by_self: bool):
    """The conversation so far is set aside (transcripts/replayed/, also its blind copy, so no rater gets
    it), the task waits again, and the next Start begins a new conversation with the same number.
    Who, when and why: logs/task_restarts.jsonl."""
    if _task_type(found) != "GENERATE":
        return JSONResponse({"result": "not_play_the_client"}, status_code=400)
    code = make_transcript_code(found.conversation_id, _hmac_secret())
    if RATINGS_FILE.exists() and any(row.get("transcript_code") == code for row in _read_csv_rows(RATINGS_FILE)):
        return JSONResponse({"result": "rated_already"}, status_code=409)
    run = sandbox_store.task_run(found.personal_code, found.conversation_id)
    if run is not None and _live_sandbox_visit(run[0]) is not None:
        return JSONResponse({"result": "conversation_open"}, status_code=409)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    aside = chat_service.transcripts_dir / "replayed"
    moved = []
    for source, name in ((chat_service.transcripts_dir / f"{found.conversation_id}.txt", f"{found.conversation_id}_{stamp}.txt"),
                         (chat_service.transcripts_dir / "blind" / f"{code}.txt", f"blind_{code}_{stamp}.txt")):
        if source.is_file():
            aside.mkdir(parents=True, exist_ok=True)
            source.replace(aside / name)
            moved.append(name)
    if run is not None:
        sandbox_store.forget(run[0])
        progress.forget(run[0])

    def reopen(tasks: list[AssignmentTask]) -> list[AssignmentTask]:
        for task in tasks:
            if task.personal_code == found.personal_code and task.conversation_id == found.conversation_id:
                task.status = "pending"
        return tasks

    chat_service.assignment_store.change(reopen)
    owner = user_store.get_user(found.personal_code)
    line = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "conversation_id": found.conversation_id, "for": owner.display_name if owner else "?",
            "by": member.display_name or "A team member", "set_aside": moved,
            "by_self": by_self, "reason": reason}
    with _events_lock:
        TASK_RESTARTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with TASK_RESTARTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return {"result": "ok", "set_aside": len(moved)}


def _restarts_of() -> dict[tuple[str, str], list[dict]]:
    """(conversation ID, the person's name) -> their restarts, oldest first (for the Tasks tab)."""
    found: dict[tuple[str, str], list[dict]] = {}
    if not TASK_RESTARTS_FILE.is_file():
        return found
    for raw in TASK_RESTARTS_FILE.read_text(encoding="utf-8").splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        found.setdefault((line.get("conversation_id", ""), line.get("for", "")), []).append(
            {"time": line.get("time", ""), "by_self": bool(line.get("by_self")), "reason": line.get("reason", ""),
             "by": line.get("by", "")})
    return found


def _read_csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class TaskPlayRequest(BaseModel):
    conversation_id: str


@app.post("/api/team/task/play")
def team_task_play(body: TaskPlayRequest, request: Request, response: Response):
    """Open (or go back to) my «Play the client» task on the session page, with the task's card."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    wanted = body.conversation_id.strip().upper()
    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    task = next((t for t in tasks if t.conversation_id == wanted and _plays_on_session_page(t)), None)
    if task is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if task.is_done:
        return JSONResponse({"result": "finished"}, status_code=409)
    found = sandbox_store.task_run(member.personal_code, task.conversation_id)
    if found is None:
        try:
            parse_conversation_id(task.conversation_id, previous_session_summaries="(not needed here)")
        except ProtocolError:
            return JSONResponse({"result": "bad_task"}, status_code=400)
        card = cards.card_from_file_name(task.client_card or "") or cards.PILOT_CARD
        code, _run = sandbox_store.create_task(conversation_id=task.conversation_id, card=card, prompt_set="",
                                               owner_code=member.personal_code, owner_name=member.display_name,
                                               probe="+".join(cards.probe_ids(task.probe)), mode=task.mode)
        progress.set_consent(code, True)
    else:
        code, _run = found
    return _open_sandbox_session(code, member, response)


def _play_started(personal_code: str, task: AssignmentTask) -> bool:
    """A «Play the client» conversation that was started and not ended: «Continue» on My page (6 Dec 2026).
    Start brings the same conversation back (it is kept over a restart of the server, too)."""
    found = sandbox_store.task_run(personal_code, task.conversation_id)
    if found is None:
        return False
    visit = _live_sandbox_visit(found[0])
    return visit is not None and visit.chat is not None


def _can_open(task_type: str, role: str, conversation_id: str = "") -> bool:
    """Is there a page for this task type, and may this role open it?"""
    if task_type not in TASK_PAGES:
        return False
    return task_type != "RATE" or _may_rate(role, conversation_id)


@dataclass
class TaskRun:
    """A GENERATE task that a team member is in the middle of."""

    task: AssignmentTask
    number: int           # "Task 3 of 6": its place among this person's tasks of the same type
    total: int
    chat: SessionState
    busy: bool = False    # a message is at the model right now


task_runs: dict[str, TaskRun] = {}  # personal code -> the task in progress


def _task_type(task: AssignmentTask) -> str:
    return task.task_type.strip().upper()


def _place_of(task: AssignmentTask, tasks: list[AssignmentTask]) -> tuple[int, int]:
    """(number, total) of a task among the tasks of the same type, in the order of the table."""
    same_type = [t for t in tasks if _task_type(t) == _task_type(task)]
    return same_type.index(task) + 1, len(same_type)


def _card_name(task: AssignmentTask) -> str:
    """The name of the client card, if the table names a file (card_4.txt -> card_4)."""
    value = task.client_card
    if value and (chat_service.client_cards_dir / value).is_file():
        return Path(value).stem
    return ""


# --- «Give it up» for a task (Dinara, 13 Dec 2026; server/task_transfers.py) -------------------------------------

def _may_take(user, task_type: str, conversation_id: str, tasks: list[AssignmentTask]) -> bool:
    """May this person get this task? The same rules as when a task is added, and not someone who has it already."""
    if any(t.personal_code == user.personal_code and t.conversation_id == conversation_id for t in tasks):
        return False
    if task_type == "RATE":
        return _may_rate(user.role, conversation_id) and user.role in (*RATE_ROLES, *SUPERVISOR_ROLES)
    if task_type == "GENERATE":
        return user.role in SUPERVISOR_ROLES
    return False


def _recent(iso: str, days: int) -> bool:
    try:
        return datetime.now().astimezone() - datetime.fromisoformat(iso) < timedelta(days=days)
    except ValueError:
        return False


def _transfer_view(item: dict | None) -> dict | None:
    """What a page may show of a request: never a personal code."""
    if item is None:
        return None
    return {"id": item["id"], "task": TASK_LABELS.get(item["task_type"], item["task_type"]),
            "from_name": item["from_name"], "to_name": item["to_name"] or "anyone who may take it",
            "to_anyone": not item["to"], "reason": item["reason"], "asked_at": item["asked_at"], "status": item["status"],
            "expires_at": item.get("expires_at", ""),
            "answered_by_name": item["answered_by_name"], "answered_at": item["answered_at"],
            "answer_reason": item["answer_reason"]}


def _owned_task(code: str, conversation_id: str, tasks: list[AssignmentTask]) -> AssignmentTask | None:
    return next((t for t in tasks if t.personal_code == code and t.conversation_id == conversation_id and not t.is_done), None)


def _task_by_key(code: str, key: str, tasks: list[AssignmentTask]) -> AssignmentTask | None:
    """One of my unfinished tasks, by the key My page has (never the conversation ID)."""
    return next((t for t in tasks if t.personal_code == code and not t.is_done
                 and _hidden_key("task", code, t.conversation_id) == key), None)


def _task_offers(member: TeamLogin) -> list[dict]:
    """Open requests to me, or to anyone, for tasks I may take."""
    tasks = chat_service.assignment_store.load_assignments()
    me = user_store.get_user(member.personal_code)
    offers = []
    for item in transfer_store.all():
        if item["status"] != "open" or item["from"] == member.personal_code:
            continue
        if item["to"] and item["to"] != member.personal_code:
            continue
        if me is None or not _may_take(me, item["task_type"], item["conversation_id"], tasks):
            continue
        task = _owned_task(item["from"], item["conversation_id"], tasks)
        if task is None:
            continue
        view = _transfer_view(item)
        view["card"] = _card_name(task) or _site_card_label(task)
        view["purpose"] = _task_purpose(task.conversation_id)
        offers.append(view)
    return offers


@app.get("/api/team/task-transfer/people")
def task_transfer_people(key: str, request: Request):
    """Who may take one of my tasks (the hidden keys, as on the Tasks tab)."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    tasks = chat_service.assignment_store.load_assignments()
    task = _task_by_key(member.personal_code, key, tasks)
    if task is None:
        return JSONResponse({"result": "not_yours"}, status_code=404)
    people = [{"id": _hidden_key("person", u.personal_code), "name": u.display_name or "?"}
              for u in sorted(user_store.list_users(), key=lambda u: u.display_name or "")
              if u.personal_code != member.personal_code and _may_take(u, _task_type(task), task.conversation_id, tasks)]
    return {"result": "ok", "people": people}


TRANSFER_DAYS_DEFAULT = 2   # a request without a chosen expiry ends after two days (13 Dec 2026)
TRANSFER_DAYS_MAX = 3     # Dinara, 13 Dec 2026: «Максимум 3 дня»


def _transfer_expiry(until: str, task: AssignmentTask) -> str:
    """The request's expiry: the asker's «until» (the page's date-time field, Turkey time), else two days; never
    after the task closes. ValueError «bad_expiry» if it is not in the future or too far away."""
    now = datetime.now(schedule.ZONE)
    if until.strip():
        try:
            moment = datetime.fromisoformat(until.strip())
        except ValueError:
            raise ValueError("bad_expiry") from None
        moment = moment if moment.tzinfo else moment.replace(tzinfo=schedule.ZONE)
        if moment <= now or moment > now + timedelta(days=TRANSFER_DAYS_MAX):
            raise ValueError("bad_expiry")
    else:
        moment = now + timedelta(days=TRANSFER_DAYS_DEFAULT)
    try:
        closes = _when_it_closes(task)
    except ValueError:
        closes = None
    if closes is not None and closes < moment:
        moment = closes
    return moment.isoformat(timespec="minutes")


class TransferAskRequest(BaseModel):
    key: str          # the task's key from My page
    until: str = ""   # the request's expiry (the page's date-time field); "" = two days
    to: str = ""      # a person's hidden key; "" = anyone who may take it
    reason: str


@app.post("/api/team/task-transfer/ask")
def task_transfer_ask(body: TransferAskRequest, request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    tasks = chat_service.assignment_store.load_assignments()
    task = _task_by_key(member.personal_code, body.key, tasks)
    if task is None:
        return JSONResponse({"result": "not_yours"}, status_code=404)
    if _task_type(task) == "RATE" and _draft_of(member.personal_code, task) != {} or (
            _plays_on_session_page(task) and _play_started(member.personal_code, task)):
        return JSONResponse({"result": "started"}, status_code=409)  # a started task stays with its owner
    to, to_name = "", ""
    if body.to:
        user = next((u for u in user_store.list_users() if _hidden_key("person", u.personal_code) == body.to), None)
        if user is None or user.personal_code == member.personal_code or not _may_take(
                user, _task_type(task), task.conversation_id, tasks):
            return JSONResponse({"result": "may_not_take"}, status_code=400)
        to, to_name = user.personal_code, user.display_name or "?"
    elif not any(u.personal_code != member.personal_code and _may_take(u, _task_type(task), task.conversation_id, tasks)
                 for u in user_store.list_users()):
        return JSONResponse({"result": "nobody_may_take"}, status_code=400)
    try:
        expires = _transfer_expiry(body.until, task)
        item = transfer_store.ask(member.personal_code, member.display_name or "?", _task_type(task),
                                  task.conversation_id, to, to_name, body.reason, expires)
    except ValueError as why:
        return JSONResponse({"result": str(why)}, status_code=400)
    log.info("task transfer asked: %s -> %s", member.personal_code, to or "anyone")
    return {"result": "asked", "transfer": _transfer_view(item)}


class TransferAnswerRequest(BaseModel):
    id: str
    accept: bool
    reason: str = ""  # required to decline


@app.post("/api/team/task-transfer/answer")
def task_transfer_answer(body: TransferAnswerRequest, request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    item = transfer_store.get(body.id)
    if item is None or item["status"] != "open":
        return JSONResponse({"result": "not_open"}, status_code=409)
    if item["from"] == member.personal_code or (item["to"] and item["to"] != member.personal_code):
        return JSONResponse({"result": "not_for_you"}, status_code=403)
    who = member.display_name or member.personal_code
    if not body.accept:
        if not item["to"]:
            return JSONResponse({"result": "open_to_anyone"}, status_code=400)  # nobody has to decline those
        if not task_transfers.clean(body.reason):
            return JSONResponse({"result": "no_reason"}, status_code=400)
        transfer_store.close(item["id"], "declined", member.personal_code, who, body.reason)
        return {"result": "declined"}
    me = user_store.get_user(member.personal_code)
    outcome = {"result": "gone"}

    def move(tasks: list[AssignmentTask]) -> list[AssignmentTask]:
        task = _owned_task(item["from"], item["conversation_id"], tasks)
        if task is None or me is None or not _may_take(me, item["task_type"], item["conversation_id"], tasks):
            return tasks
        task.personal_code = member.personal_code
        # it goes to the end of my list (a person does their tasks in the order of the table)
        tasks.remove(task)
        tasks.append(task)
        outcome["result"] = "accepted"
        return tasks

    chat_service.assignment_store.change(move)
    transfer_store.close(item["id"], "accepted" if outcome["result"] == "accepted" else "gone", member.personal_code, who)
    if outcome["result"] == "accepted":
        log.info("task transfer accepted: %s -> %s", item["from"], member.personal_code)
        return {"result": "accepted"}
    return JSONResponse({"result": "gone"}, status_code=409)


class TransferIdRequest(BaseModel):
    id: str


@app.post("/api/team/task-transfer/withdraw")
def task_transfer_withdraw(body: TransferIdRequest, request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    item = transfer_store.get(body.id)
    if item is None or item["from"] != member.personal_code:
        return JSONResponse({"result": "not_yours"}, status_code=404)
    if transfer_store.close(item["id"], "withdrawn", member.personal_code, member.display_name or "?") is None:
        return JSONResponse({"result": "not_open"}, status_code=409)
    return {"result": "withdrawn"}


@app.get("/api/team/task-transfers")
def task_transfers_all(request: Request):
    """Every request with its reasons, for the lead and those who assign tasks (Tasks page)."""
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    if not _may_assign(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    return {"result": "ok", "transfers": [_transfer_view(item) for item in transfer_store.all()]}


# --- Messages (Dinara, 13 Dec 2026): one inbox for everything that waits for this person ------------------------
# Tasks someone asks me to take, the answers to my own requests, and for those who supervise: participants asking
# for a time, sessions without a supervisor, the problems of the system, flags without a decision; for the lead also
# the technical help. «action»: it waits for someone to do something (the number next to «Messages» counts these).

@app.get("/api/team/messages")
def team_messages(request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    items = []

    def add(kind: str, at: str, text: str, link: str, action: bool = True, urgent: bool = False) -> None:
        items.append({"kind": kind, "time": at, "text": text, "link": link, "action": action, "urgent": urgent})

    for item in _recent_announcements():
        # a message to all (the Team tab, 14 Dec 2026): waits until «Got it»; «id» lets the page say so
        add("announcement", item["time"], f"{item['by']}: {item['text']}", "", action=member.personal_code not in item["seen"])
        items[-1]["id"] = item["id"]
    for offer in _task_offers(member):
        add("task", offer["asked_at"], f"{offer['from_name']} asks {'anyone who may' if offer['to_anyone'] else 'you'} to take "
            f"«{offer['task']}»: «{offer['reason']}»", "messages-tasks.html")
    for item in transfer_store.all():
        if item["from"] == member.personal_code and item["status"] in ("accepted", "declined", "expired") \
                and _recent(item["answered_at"], 7):
            said = {"accepted": f"taken by {item['answered_by_name']}",
                    "declined": f"declined by {item['answered_by_name']}: «{item['answer_reason']}»",
                    "expired": "nobody took it in time"}[item["status"]]
            add("task_answer", item["answered_at"], f"Your request for «{TASK_LABELS.get(item['task_type'], item['task_type'])}»: {said}",
                "messages-tasks.html", action=False)
    if member.role in SUPERVISOR_ROLES:
        for asked in _requests_for_member(member):
            add("request", asked.get("asked_at", "") or asked["start"],
                f"{asked['code']} ({asked['language']}) asks for {_when_text(asked['start'])}, session {asked['session']}",
                "messages-supervise.html")
        mine = _team_languages().get(member.personal_code, {"EN"})
        for slot in _slots_without_supervisor(member):
            if slot["language"] in mine:
                add("supervise", slot.get("start", ""), f"Nobody supervises {slot['code']} ({slot['language']}), session "
                    f"{slot['session']}, {_when_text(slot['start']) if slot.get('start') else 'any time'}", "messages-supervise.html")
        for visit in _each_visit():
            if visit.ended_at is not None and not visit.sandbox and _after_end_unanswered(visit):
                add("after_session", datetime.fromtimestamp(visit.asked_after_end).astimezone().isoformat(timespec="seconds"),
                    f"{visit.assignment.participant_code} asks for a human after the session (session "
                    f"{visit.assignment.session})", "team.html#ended")
        for item in problems:
            if item["id"] not in problems_done:
                who = f"{item['participant_code']}: " if item["participant_code"] else ""
                add("problem", item["time"], f"{who}{item['text']}", "problems.html", urgent=item["urgent"])
        try:
            undecided = sum(1 for flag in _study_flags(flag_reviews.latest()) if not flag["review"] and not flag["test"])
        except Exception:  # noqa: BLE001 - the inbox goes on without this line
            undecided = 0
        if undecided:
            add("flags", "", f"{undecided} flag{'s' if undecided != 1 else ''} without a decision", "flags.html")
    if member.role == "ADMIN":
        for item in support_store.all().values():
            if item["status"] == "open":
                last = item["messages"][-1]["text"][:120] if item["messages"] else ""
                add("support", item.get("last_at") or item.get("started_at", ""),
                    f"Technical help: {item.get('code') or 'not logged in'} · {str(item.get('language', '')).upper()} · «{last}»",
                    "support.html")
    items.sort(key=lambda item: item["time"] or "9999", reverse=True)
    return {"result": "ok", "items": items, "count": sum(1 for item in items if item["action"]),
            "may_supervise": member.role in SUPERVISOR_ROLES, "is_admin": member.role == "ADMIN"}


@app.get("/api/team/home")
def team_home(request: Request):
    """What "my page" shows: who I am, my tasks in order, and (for supervisors) the sessions."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)

    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    # A RATE task whose time ran out while the page was closed is submitted now, before the list is drawn
    if any(_close_if_time_is_up(member, t) for t in tasks if not t.is_done):
        tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    run = task_runs.get(member.personal_code)
    rows = []
    for task in tasks:
        number, total = _place_of(task, tasks)
        rateable = _task_type(task) == "RATE" and _may_rate(member.role, task.conversation_id)
        try:
            limit = _limit_seconds(task)
        except ValueError:
            limit = None
        # Every task can be opened in any order (decision of 5 Dec 2026); only one with an opening time
        # that has not come, or a closing time that has passed, waits
        if task.is_done:
            status = "done"
        elif _not_open_yet(task):
            status = "waiting"
        else:
            status = "open"
        rows.append(
            {
                "type": _task_type(task),
                "label": TASK_LABELS.get(_task_type(task), _task_type(task)),
                "number": number,
                "total": total,
                "card": _card_name(task) or _site_card_label(task),
                "status": status,
                # «Play the client» on the real session page (prompt calibration C..., Stage 1 T...; 3 Dec)
                "play": _plays_on_session_page(task),
                "by_voice": _plays_on_session_page(task) and task.mode == "V",  # a microphone is needed
                "conversation_id": task.conversation_id if _plays_on_session_page(task) else "",
                # «Start again» on My page (6 Dec): one's own «Play the client», with a reason; REF too since
                # 13 Dec 2026. A rating: only its draft, never after Submit (another rating could sway it)
                "may_restart": _plays_on_session_page(task) or (rateable and not task.is_done
                                                                 and _rating_draft_exists(member.personal_code, task)),
                "in_progress": (run is not None and run.task == task)
                or (_task_type(task) == "RATE" and _draft_of(member.personal_code, task) != {})
                or (not task.is_done and _plays_on_session_page(task) and _play_started(member.personal_code, task)),
                "has_page": _can_open(_task_type(task), member.role, task.conversation_id),
                "page": TASK_PAGES.get(_task_type(task), ""),
                # "" if it can be opened now, else e.g. "opens Sat 5 Dec, 14:00"
                "not_open": "" if task.is_done else _not_open_yet(task),
                "minutes": None if limit is None else limit // 60,
                # what the task is for (Practice, Exam, Calibration, Study) and the assigner's note (5 Dec)
                "purpose": _task_purpose(task.conversation_id),
                "note": task.note,
                # a rater may open any open rating task, not only the next one (5 Dec)
                "rate_key": _rate_key(member, task) if rateable else "",
                # 5 Dec: a practice rating that is done can be compared with the trainers' ratings
                "feedback": bool(rateable and task.is_done and task.conversation_id.startswith("TRAINING")
                                 and member.personal_code not in _trainer_codes()),
                # the blind code of the transcript, the same for every rater: «open TS-…» in the training
                # also on «Play the client» (6 Dec): the task's name to tell the team (it never names the model)
                "transcript_code": _transcript_code_of(task) if rateable or _plays_on_session_page(task) else "",
                # «Give it up» (13 Dec 2026): a task not done and not started; the open request, if any
                "transfer": _transfer_view(transfer_store.open_for_task(member.personal_code, task.conversation_id)),
                # the task's key for «Give it up»: never the conversation ID (it can name the condition)
                "task_key": _hidden_key("task", member.personal_code, task.conversation_id),
            }
        )
        rows[-1]["may_give_up"] = status != "done" and not rows[-1]["in_progress"]

    answer = {
        "display_name": member.display_name,
        "role": member.role,
        "tasks": rows,
        "pending": sum(1 for row in rows if row["status"] != "done"),  # open or waiting
        "done": sum(1 for row in rows if row["status"] == "done"),
        "can_supervise": member.role in SUPERVISOR_ROLES,
        # «Give it up» (13 Dec 2026): tasks others ask me (or anyone who may) to take; my answered requests
        "task_offers": _task_offers(member),
        "my_transfers": [_transfer_view(item) for item in transfer_store.all()
                         if item["from"] == member.personal_code and item["status"] in ("accepted", "declined", "expired")
                         and _recent(item["answered_at"], 7)],
    }
    if answer["can_supervise"]:
        # «Sessions that need a supervisor» with «Volunteer to supervise» (11 Dec 2026)
        mine = _team_languages().get(member.personal_code, {"EN"})
        answer["need_supervisor"] = [slot for slot in _slots_without_supervisor(member) if slot["language"] in mine]
        # «I can supervise» (12 Dec 2026): times participants asked for, in my languages
        answer["time_requests"] = _requests_for_member(member)
        answer["may_decline_requests"] = member.role == "ADMIN"  # «Decline»: the lead only (12 Dec 2026)
        # «My upcoming sessions» (11 Dec 2026): the booked sessions I supervise that are not over
        answer["my_sessions"] = _my_upcoming_sessions(member.personal_code, member)
        now = time.time()
        # participants only (13 Dec 2026: «5 in a session? Сейчас только один»): the sandbox and the team's tasks
        # are the team's own conversations, some left open for days
        running = [v for v in _each_visit() if v.ended_at is None and not v.sandbox]
        answer["sessions"] = {
            "waiting": sum(1 for v in running if not _is_admitted(v, now)),
            "active": sum(1 for v in running if _is_admitted(v, now)),
            "asks_human": sum(1 for v in running if v.human_requested_at is not None),
            # the persona's own flag, an alert of the safety check, or a stop by the safety check
            "safety_flags": sum(
                1
                for v in running
                if _open_alerts(v) or v.stop_reason == "safety"  # decided flags no longer count (13 Dec 2026)
            ),
        }
        # My page as a summary of the other tabs (Dinara, 13 Dec 2026): a few numbers, each with its tab
        try:
            undecided = sum(1 for flag in _study_flags(flag_reviews.latest()) if not flag["review"] and not flag["test"])
        except Exception:  # noqa: BLE001 - the page goes on without this number
            undecided = 0
        # participants only, as on Participants → On hold (13 Dec 2026: three old holds of calibration tasks of 5 Dec
        # were counted here)
        held = sum(1 for code, _person in progress.on_hold() if sandbox_store.get(code) is None)
        summary = {"flags_undecided": undecided, "on_hold": held}
        if _sees_conditions(member) or member.role == "ADMIN":
            try:
                pilot = _pilot_progress(False)
                done = sum(item.get("sessions_done", 0) for item in pilot.get("languages", []))
                planned = sum(item.get("sessions_planned", 0) for item in pilot.get("languages", []))
                finished = sum(item.get("finished", 0) for item in pilot.get("languages", []))
                started = sum(item.get("started", 0) for item in pilot.get("languages", []))
                summary["pilot"] = {"sessions_done": done, "sessions_planned": planned, "started": started,
                                    "finished": finished}
            except Exception:  # noqa: BLE001
                pass
        answer["summary"] = summary
    return answer


def _run_view(run: TaskRun) -> dict:
    """What the task page may know. No conversation ID, no model, no prompt name.

    persona: the name the participant would see, for conversations with a persona
    (Stage 1, calibration); None for REF and TRAINING, which have no persona.
    avatar: the drawn face the participant would see (A, M, F); None without a persona.
    The character and the model are never sent.
    """
    config = run.chat.config
    has_persona = config.stage_code not in ("TRAINING", "REF")  # a TRAINING may be EN / RU now (5 Dec)
    return {
        "result": "ok",
        "persona": DISPLAY_NAMES.get(config.persona_name, config.persona_name) if has_persona else None,
        "avatar": avatar_of(config.gender_code) if has_persona else None,
        "label": TASK_LABELS.get(_task_type(run.task), ""),
        "number": run.number,
        "total": run.total,
        "card": chat_service.resolve_client_card(run.task.client_card),
        "turns": [
            {
                "who": "model" if turn["role"] == "assistant" else "me",
                "text": turn["content"].replace(SAFETY_TAG, "").strip(),
            }
            for turn in run.chat.history
        ],
    }


@app.post("/api/team/task/start")
def team_task_start(request: Request):
    """Open my next task. If I am in the middle of one, give me that one back."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)

    run = task_runs.get(member.personal_code)
    if run is None:
        tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
        task = next((t for t in tasks if not t.is_done), None)
        if task is None:
            return JSONResponse({"result": "no_task"}, status_code=404)
        if _task_type(task) != "GENERATE":
            # The next task belongs to another page (or has none yet)
            return JSONResponse({"result": "other_page"}, status_code=409)
        closed = _not_open_yet(task)
        if closed:
            return JSONResponse({"result": "not_yet", "when": closed}, status_code=409)
        try:
            # The engine reads the conversation ID, takes the prompt and opens the transcript file.
            chat = chat_service.start_assigned_task(user_store.get_user(member.personal_code), task)
        except (ProtocolError, ValueError, PermissionError) as problem:
            log.warning("task %s could not start: %s", task.conversation_id, problem)
            return JSONResponse({"result": "error"}, status_code=500)
        number, total = _place_of(task, tasks)
        run = TaskRun(task=task, number=number, total=total, chat=chat)
        task_runs[member.personal_code] = run
    return _run_view(run)


@app.post("/api/team/task/message")
def team_task_message(body: MessageRequest, request: Request):
    """One message of the team member, who plays the client; the model's reply comes back."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    run = task_runs.get(member.personal_code)
    if run is None:
        return JSONResponse({"result": "no_task"}, status_code=409)

    text = _defuse_tags(body.text.strip())  # no fake <step> or <time> (12 Dec 2026)
    if not text or len(text) > MAX_MESSAGE_CHARS:
        return JSONResponse({"result": "bad_message"}, status_code=400)
    if run.busy:
        return JSONResponse({"result": "busy"}, status_code=409)
    run.busy = True
    try:
        run.chat, _metric, reply = chat_service.send_turn(run.chat, text)
    except (LLMCallError, MissingApiKeyError, ProtocolError, ValueError) as problem:
        log.warning("task message failed for %s: %s", run.task.conversation_id, problem)
        return JSONResponse({"result": "error"}, status_code=502)
    finally:
        run.busy = False
    return {"result": "ok", "reply": reply.text.replace(SAFETY_TAG, "").strip()}


@app.post("/api/team/task/end")
def team_task_end(request: Request):
    """The conversation of my task is finished: save it and mark the task as done."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    run = task_runs.get(member.personal_code)
    if run is None:
        return JSONResponse({"result": "no_task"}, status_code=409)
    if run.busy:
        return JSONResponse({"result": "busy"}, status_code=409)
    if not run.chat.history:
        # Nothing was said: an empty transcript must not count as a finished task.
        return JSONResponse({"result": "empty"}, status_code=409)

    try:
        # The engine writes the transcript one last time and marks the row of the table as done.
        chat_service.end_session(run.chat)
    except ValueError as problem:
        # The transcript is saved; only the row of the table could not be marked (it was changed).
        log.warning("task %s ended, but its row was not marked: %s", run.task.conversation_id, problem)
    del task_runs[member.personal_code]

    return {"result": "ended", **_next_page(member)}


def _next_page(member: TeamLogin, rating: bool = False) -> dict:
    """After a task: is there another one this person can open, and on which page?
    rating: after a rating, the next rating task this person may rate (a team member's next task may be
    «Play the client», which opens from My page)."""
    if rating:
        following = next((t for t in chat_service.assignment_store.list_tasks_for_user(member.personal_code)
                          if not t.is_done and _task_type(t) == "RATE" and _may_rate(member.role, t.conversation_id)), None)
    else:
        following = chat_service.assignment_store.get_next_unfinished_task(member.personal_code)
    if (
        following is None
        or not _can_open(_task_type(following), member.role, following.conversation_id)
        or _not_open_yet(following)  # it has a set time that has not come yet
    ):
        return {"more": False, "next_page": ""}
    return {"more": True, "next_page": TASK_PAGES[_task_type(following)]}


# --- Rating a transcript (RATE) ----------------------------------------------
#
# A RATE row names the conversation by its internal ID. The rater never gets that ID:
# the server finds the blind copy of the transcript by its transcript code (TS-…),
# removes the persona's name from it, and sends only the turns, the code and the language.
# Every click is kept as a draft; "Submit" is final and writes one row of scores.

RATINGS_DIR = DATA_DIR / "ratings"
DRAFTS_FILE = RATINGS_DIR / "drafts.json"            # rater code -> transcript code -> {item: score}
RATINGS_FILE = RATINGS_DIR / "ctrs_ratings.csv"      # one row per transcript per rater
CTRS_ITEMS = 11                                      # items 1–11, each 0–6; total 0–66
RATINGS_COLUMNS = (
    ["submitted_at", "transcript_code", "language", "rater_code"]
    + [f"item_{n}" for n in range(1, CTRS_ITEMS + 1)]
    + ["total", "timed_out"]
    # RATER (the Testing Team) or EXPERT (the reference ratings); 4 Dec 2026
    + ["rater_role"]
)
# When a RATE task with a time limit was first opened: rater code -> transcript code -> time.
# On disk, so that closing the page or restarting the server does not stop the clock.
STARTED_FILE = RATINGS_DIR / "started.json"
# The rater's notes (decisions of 2 Dec 2026): a note is attached to a piece of text the rater selected
# in one turn, always names one CTRS item, and is seen by the team only, never by another rater.
# A general comment on the whole transcript is optional. Drafts until "Submit", like the scores:
#   notes_drafts.json   rater code -> transcript code -> {"notes": {id: note}, "comment": text}
#   ctrs_notes.csv      written at "Submit": one row per note, and one row for the comment
NOTES_DRAFTS_FILE = RATINGS_DIR / "notes_drafts.json"
NOTES_FILE = RATINGS_DIR / "ctrs_notes.csv"
NOTES_COLUMNS = ("submitted_at", "transcript_code", "language", "rater_code", "kind",
                 "turn", "speaker", "start", "end", "quote", "item", "text", "rater_role")
MAX_NOTE_CHARS = 2000
MAX_COMMENT_CHARS = 5000
MAX_NOTES = 200  # per transcript per rater
# The page sends its own "time is up" a moment after the server's clock: this much is allowed.
TIME_UP_GRACE_SECONDS = 5
NAME_MASK = "[name]"
_ratings_lock = threading.Lock()


def _transcript_code_of(task: AssignmentTask) -> str:
    return make_transcript_code(task.conversation_id, _hmac_secret())


def _read_drafts() -> dict:
    if not DRAFTS_FILE.exists():
        return {}
    return json.loads(DRAFTS_FILE.read_text(encoding="utf-8"))


def _read_note_drafts() -> dict:
    if not NOTES_DRAFTS_FILE.exists():
        return {}
    return json.loads(NOTES_DRAFTS_FILE.read_text(encoding="utf-8"))


def _notes_draft_of(personal_code: str, code: str) -> dict:
    """{"notes": {id: note}, "comment": text} of one rater for one transcript (call with _ratings_lock)."""
    mine = _read_note_drafts().get(personal_code, {}).get(code, {})
    return {"notes": dict(mine.get("notes", {})), "comment": mine.get("comment", "")}


def _draft_of(personal_code: str, task: AssignmentTask) -> dict:
    """The scores a rater has clicked so far for this task ({} if none)."""
    if _task_type(task) != "RATE" or task.is_done:
        return {}
    try:
        code = _transcript_code_of(task)
    except (MissingHmacSecretError, ValueError):
        return {}
    with _ratings_lock:
        return _read_drafts().get(personal_code, {}).get(code, {})


def _persona_names(internal_id: str) -> list[str]:
    """The names this conversation's persona can appear with (prompt spelling and page spelling)."""
    try:
        config = parse_conversation_id(internal_id, project_root=chat_service.project_root)
    except ProtocolError:
        return []
    if config.stage_code in ("TRAINING", "REF"):
        return []  # REF and TRAINING: no persona
    names = {config.persona_name, DISPLAY_NAMES.get(config.persona_name, config.persona_name)}
    return sorted(names, key=len, reverse=True)


def _mask_names(text: str, names: list[str]) -> str:
    """Replace the persona's name with [name]: the name tells the persona's gender.

    Only whole words with a capital letter, as a name is written ("Elif", "Elif'e");
    a word inside another word, or the same letters in small type ("deniz" = sea), stays.
    """
    for name in names:
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", NAME_MASK, text)
    return text


def _blind_turns(task: AssignmentTask) -> tuple[str, str, list[dict]]:
    """(transcript code, language, turns) of the blind copy, ready for a rater."""
    code = _transcript_code_of(task)
    path = chat_service.transcripts_dir / "blind" / f"{code}.txt"
    if not path.is_file():
        raise FileNotFoundError(code)

    language = ""
    turns: list[dict] = []
    names = _persona_names(task.conversation_id)
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("LANGUAGE: "):
            language = line[len("LANGUAGE: "):].strip()
        elif line.startswith("USER: ") or line.startswith("AGENT: "):
            speaker, text = line.split(": ", 1)
            turns.append({"who": "user" if speaker == "USER" else "agent", "text": text})
        elif turns:
            turns[-1]["text"] += "\n" + line  # a reply with several paragraphs
    for turn in turns:
        turn["text"] = _mask_names(turn["text"].replace(SAFETY_TAG, "").strip(), names)
    return code, ("" if language == "NEUTRAL" else language), turns


# --- Time on tasks ----------------------------------------------------------
#
# Two optional columns of the assignment table:
#   opens_at            the task cannot be opened before this time ("2026-12-05 14:00",
#                       the server's local time; "+03:00" at the end may be added)
#   time_limit_minutes  a RATE task must be submitted within this many minutes after it was
#                       first opened. When the time is up, what was scored is submitted
#                       (items without a score stay empty, the row is marked timed_out = yes).
#   closes_at           (4 Dec 2026) after this time the task cannot be opened; a RATE task not yet
#                       submitted is then submitted with what was scored (timed_out = yes), so a
#                       missed task does not block the next ones.


def _when_it_opens(task: AssignmentTask) -> datetime | None:
    """The opening time of a task (None: no time set). ValueError if the table has a time that cannot be read."""
    if not task.opens_at:
        return None
    when = datetime.fromisoformat(task.opens_at)
    return when.astimezone() if when.tzinfo is None else when  # no zone written: the server's own


def _when_it_closes(task: AssignmentTask) -> datetime | None:
    """The closing time of a task (None: none). ValueError if the table has a time that cannot be read."""
    if not task.closes_at:
        return None
    when = datetime.fromisoformat(task.closes_at)
    return when.astimezone() if when.tzinfo is None else when


def _readable(when: datetime) -> str:
    """"Sat 5 Dec, 14:00" """
    return f"{when:%a} {when.day} {when:%b, %H:%M}"


def _limit_seconds(task: AssignmentTask) -> int | None:
    """The time limit in seconds (None: no limit). ValueError if it cannot be read."""
    if not task.time_limit_minutes:
        return None
    minutes = float(task.time_limit_minutes)
    if minutes <= 0:
        raise ValueError(f"time limit must be positive: {task.time_limit_minutes}")
    return int(minutes * 60)


def _not_open_yet(task: AssignmentTask) -> str:
    """"" if the task can be opened now; otherwise what to tell the person.

    A time that cannot be read keeps the task closed: an exam must never open early by mistake.
    """
    try:
        when = _when_it_opens(task)
        closes = _when_it_closes(task)
        _limit_seconds(task)
    except ValueError as problem:
        log.warning("task %s has a time that cannot be read: %s", task.conversation_id, problem)
        return "the time of this task cannot be read; please tell the project lead"
    now = datetime.now().astimezone()
    if closes is not None and now >= closes:
        return "closed " + _readable(closes)
    if when is None or now >= when:
        return ""
    return "opens " + _readable(when)


def _read_started() -> dict:
    if not STARTED_FILE.exists():
        return {}
    return json.loads(STARTED_FILE.read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(path)


def _seconds_left(member: TeamLogin, task: AssignmentTask, start_clock: bool = False) -> int | None:
    """Seconds left for a RATE task with a time limit (None: no limit, or the clock has not started).

    start_clock: start the clock now if it has not started (the first time the task is opened).
    With a closing time (closes_at), never more than the time until it closes.
    """
    closes = _when_it_closes(task)
    to_close = None if closes is None else int((closes - datetime.now().astimezone()).total_seconds())
    limit = _limit_seconds(task)
    if limit is None:
        return to_close
    code = _transcript_code_of(task)
    with _ratings_lock:
        started = _read_started()
        mine = started.setdefault(member.personal_code, {})
        if code not in mine:
            if not start_clock:
                return to_close
            mine[code] = datetime.now().astimezone().isoformat(timespec="seconds")
            _write_json(STARTED_FILE, started)
        began = datetime.fromisoformat(mine[code])
    used = (datetime.now().astimezone() - began).total_seconds()
    left = int(limit - used)
    return left if to_close is None else min(left, to_close)


def _finalize_rating(member: TeamLogin, task: AssignmentTask, timed_out: bool) -> dict:
    """Write the scores as final: one row in ctrs_ratings.csv, the task marked as done.

    After a time-out the row may have items without a score; then "total" stays empty too,
    so that a part-sum is never read as a total.
    """
    code = _transcript_code_of(task)
    _, language, turns = _blind_turns(task)
    with _ratings_lock:
        drafts = _read_drafts()
        scores = drafts.get(member.personal_code, {}).get(code, {})
        complete = all(str(n) in scores for n in range(1, CTRS_ITEMS + 1))
        row = {
            "submitted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "transcript_code": code,
            "language": language,
            "rater_code": member.personal_code,
            **{f"item_{n}": scores.get(str(n), "") for n in range(1, CTRS_ITEMS + 1)},
            "total": sum(scores.values()) if complete else "",
            "timed_out": "yes" if timed_out else "no",
            "rater_role": member.role,
        }
        RATINGS_DIR.mkdir(parents=True, exist_ok=True)
        _append_rows(RATINGS_FILE, RATINGS_COLUMNS, [row])

        _write_notes(member.personal_code, code, language, row["submitted_at"], member.role)
        _write_rated_file(code, language, turns)

        # The draft and the clock are not needed any more
        drafts.get(member.personal_code, {}).pop(code, None)
        _write_json(DRAFTS_FILE, drafts)
        started = _read_started()
        started.get(member.personal_code, {}).pop(code, None)
        _write_json(STARTED_FILE, started)

    chat_service.assignment_store.mark_task_done(member.personal_code, task.conversation_id)
    return row


CTRS_ITEM_NAMES = (
    "Agenda", "Feedback", "Understanding", "Interpersonal Effectiveness", "Collaboration",
    "Pacing and Efficient Use of Time", "Guided Discovery", "Focusing on Key Cognitions or Behaviors",
    "Strategy for Change", "Application of Cognitive-Behavioral Techniques", "Homework",
)
# One readable file per rated transcript, next to the filled forms (decision of 2 Dec 2026):
# the blind transcript with the noted words marked, then each rater's scores, notes and comment.
# Rebuilt at every "Submit" for that transcript, so it always holds every rater so far.
RATED_DIR = RATINGS_DIR / "notes"


def _marked(text: str, spans: list[tuple[int, int, int]]) -> str:
    """The text with [n> before and <n] after the words of note n (places in characters)."""
    events = []
    for start, end, number in spans:
        events.append((start, 1, f"[{number}>"))
        events.append((end, 0, f"<{number}]"))  # at the same place an end comes before a start
    out, last = [], 0
    for place, _order, mark in sorted(events):
        out.append(text[last:place])
        out.append(mark)
        last = place
    out.append(text[last:])
    return "".join(out)


def _write_rated_file(code: str, language: str, turns: list[dict]) -> None:
    """(Re)write ratings/notes/<code>.txt from the submitted rows (call with _ratings_lock)."""

    def rows_of(path: Path) -> list[dict]:
        if not path.exists():
            return []
        with path.open(encoding="utf-8", newline="") as handle:
            return [row for row in csv.DictReader(handle) if row["transcript_code"] == code]

    ratings = rows_of(RATINGS_FILE)
    note_rows = rows_of(NOTES_FILE)
    notes = sorted((row for row in note_rows if row["kind"] == "note"),
                   key=lambda row: (int(row["turn"]), int(row["start"]), int(row["end"]), row["rater_code"]))
    numbers = {id(row): n for n, row in enumerate(notes, start=1)}

    line = "=" * 80
    out = [line, f"TRANSCRIPT_CODE: {code}", f"LANGUAGE: {language or '-'}",
           f"RATED BY: {len(ratings)} rater(s); last submitted {max((r['submitted_at'] for r in ratings), default='-')}",
           "Marks: [n> ... <n] are the words that note n is about. The persona's name is shown as [name].",
           line, ""]
    for index, turn in enumerate(turns):
        spans = [(int(row["start"]), int(row["end"]), numbers[id(row)]) for row in notes if int(row["turn"]) == index]
        out.append(f"{'AGENT' if turn['who'] == 'agent' else 'USER'}: {_marked(turn['text'], spans)}")
        out.append("")

    for rating in ratings:
        rater = rating["rater_code"]
        user = user_store.get_user(rater)
        name = user.display_name if user and user.display_name else rater
        out += [line,
                ("REFERENCE (EXPERT)" if rating.get("rater_role") == "EXPERT" else "RATER")
                + f": {name} ({rater}) · submitted {rating['submitted_at']} · total "
                f"{rating['total'] or '-'} / {CTRS_ITEMS * 6}" + (" · time ran out" if rating["timed_out"] == "yes" else ""),
                "-" * 80, "Scores:"]
        for n in range(1, CTRS_ITEMS + 1):
            out.append(f"  {n:>2}. {CTRS_ITEM_NAMES[n - 1]}: {rating.get(f'item_{n}') or '-'}")
        mine = [row for row in notes if row["rater_code"] == rater]
        out += ["", "Notes:" if mine else "Notes: none"]
        for row in mine:
            item = int(row["item"])
            out.append(f"  [{numbers[id(row)]}] item {item} {CTRS_ITEM_NAMES[item - 1]} · "
                       f"{'AGENT' if row['speaker'] == 'agent' else 'USER'}, turn {int(row['turn']) + 1} · \"{row['quote']}\"")
            out += [f"      {text_line}" for text_line in row["text"].splitlines()]
        comment = next((row["text"] for row in note_rows if row["kind"] == "comment" and row["rater_code"] == rater), "")
        out += ["", "General comment:" if comment else "General comment: none"]
        out += [f"      {text_line}" for text_line in comment.splitlines()]
        out.append("")

    RATED_DIR.mkdir(parents=True, exist_ok=True)
    target = RATED_DIR / f"{code}.txt"
    temp = target.with_suffix(".txt.tmp")
    temp.write_text("\n".join(out) + "\n", encoding="utf-8")
    temp.replace(target)


def _append_rows(path: Path, columns, rows: list[dict]) -> None:
    """Append rows to a CSV file. A file written before a column was added gets the new header first
    (its old rows get the new columns empty), so every row lines up with the header."""
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is not None and list(reader.fieldnames) != list(columns):
                old_rows = list(reader)
                with path.open("w", encoding="utf-8", newline="") as rewrite:
                    writer = csv.DictWriter(rewrite, fieldnames=list(columns), extrasaction="ignore")
                    writer.writeheader()
                    writer.writerows(old_rows)
    new_file = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def _write_notes(personal_code: str, code: str, language: str, submitted_at: str, role: str = "RATER") -> None:
    """At "Submit": the rater's notes and comment become rows of ctrs_notes.csv (call with _ratings_lock)."""
    draft = _notes_draft_of(personal_code, code)
    rows = [
        {"submitted_at": submitted_at, "transcript_code": code, "language": language,
         "rater_code": personal_code, "kind": "note", "rater_role": role,
         **{key: note[key] for key in ("turn", "speaker", "start", "end", "quote", "item", "text")}}
        for note in sorted(draft["notes"].values(), key=lambda n: (n["turn"], n["start"], n["end"]))
    ]
    if draft["comment"].strip():
        rows.append({"submitted_at": submitted_at, "transcript_code": code, "language": language,
                     "rater_code": personal_code, "kind": "comment", "turn": "", "speaker": "", "start": "",
                     "end": "", "quote": "", "item": "", "text": draft["comment"].strip(), "rater_role": role})
    if rows:
        _append_rows(NOTES_FILE, NOTES_COLUMNS, rows)
    note_drafts = _read_note_drafts()
    if note_drafts.get(personal_code, {}).pop(code, None) is not None:
        _write_json(NOTES_DRAFTS_FILE, note_drafts)


def _close_if_time_is_up(member: TeamLogin, task: AssignmentTask) -> bool:
    """If the time of this RATE task ran out (even with the page closed), submit what was scored."""
    if _task_type(task) != "RATE" or task.is_done:
        return False
    try:
        left = _seconds_left(member, task)
    except (ValueError, MissingHmacSecretError):
        return False
    if left is None or left > 0:
        return False
    try:
        _finalize_rating(member, task, timed_out=True)
    except FileNotFoundError as problem:
        log.warning("time ran out for %s, but its transcript is missing: %s", task.conversation_id, problem)
        return False
    log.info("time ran out: %s, rater %s", task.conversation_id, member.personal_code)
    return True


# Raters choose which transcript to rate (decision of 5 Dec 2026): «Start» on any open RATE task of
# My page remembers it here; the rating page then opens that one. rater code -> conversation ID.
RATE_CHOSEN_FILE = RATINGS_DIR / "chosen.json"


def _rate_key(member: TeamLogin, task: AssignmentTask) -> str:
    return _hidden_key("rate", member.personal_code, task.conversation_id)  # never the number itself


def _rate_task_of(member: TeamLogin) -> tuple[AssignmentTask | None, JSONResponse | None]:
    """The RATE task the rater chose on My page (else their first unfinished task), if they may open
    it; otherwise the refusal."""
    if member.role not in RATE_ROLES and member.role not in SUPERVISOR_ROLES:
        return None, JSONResponse({"result": "not_allowed"}, status_code=403)
    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    try:
        chosen_id = json.loads(RATE_CHOSEN_FILE.read_text(encoding="utf-8")).get(member.personal_code, "")
    except (OSError, ValueError):
        chosen_id = ""
    chosen = next((t for t in tasks if t.conversation_id == chosen_id and not t.is_done
                   and _task_type(t) == "RATE"), None)
    task = chosen or next((t for t in tasks if not t.is_done), None)
    if task is None:
        return None, JSONResponse({"result": "no_task"}, status_code=404)
    if _task_type(task) != "RATE":
        return None, JSONResponse({"result": "other_page"}, status_code=409)
    if not _may_rate(member.role, task.conversation_id):
        return None, JSONResponse({"result": "not_allowed"}, status_code=403)
    closed = _not_open_yet(task)
    if closed:
        return None, JSONResponse({"result": "not_yet", "when": closed}, status_code=409)
    return task, None


class RateChooseRequest(BaseModel):
    key: str


@app.post("/api/team/rate/choose")
def team_rate_choose(body: RateChooseRequest, request: Request):
    """«Start» on one of my open RATE tasks on My page: the rating page opens that transcript."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    task = next((t for t in tasks if _task_type(t) == "RATE" and _rate_key(member, t) == body.key), None)
    if task is None:
        return JSONResponse({"result": "not_found"}, status_code=404)
    if not _may_rate(member.role, task.conversation_id):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    if task.is_done:
        return JSONResponse({"result": "finished"}, status_code=409)
    closed = _not_open_yet(task)
    if closed:
        return JSONResponse({"result": "not_yet", "when": closed}, status_code=409)
    with _ratings_lock:
        try:
            chosen = json.loads(RATE_CHOSEN_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            chosen = {}
        chosen[member.personal_code] = task.conversation_id
        RATINGS_DIR.mkdir(parents=True, exist_ok=True)
        _write_json(RATE_CHOSEN_FILE, chosen)
    return {"result": "ok", "page": TASK_PAGES["RATE"]}


@app.post("/api/team/rate/start")
def team_rate_start(request: Request):
    """Open my next RATE task: the blind transcript and the scores I have clicked so far."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    task, refusal = _rate_task_of(member)
    if refusal is not None:
        return refusal
    try:
        code, language, turns = _blind_turns(task)
    except (FileNotFoundError, MissingHmacSecretError, ValueError) as problem:
        log.warning("rate task %s could not open: %s", task.conversation_id, problem)
        return JSONResponse({"result": "no_transcript"}, status_code=500)

    # The page was closed and the time ran out meanwhile: what was scored is already submitted.
    if _close_if_time_is_up(member, task):
        return {"result": "time_up", **_next_page(member, rating=True)}

    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    number, total = _place_of(task, tasks)
    limit = _limit_seconds(task)
    return {
        "result": "ok",
        "label": TASK_LABELS["RATE"],
        "number": number,
        "total": total,
        "transcript_code": code,
        "language": language,
        "turns": turns,
        "scores": _draft_of(member.personal_code, task),
        # The rater's own notes and comment so far (never another rater's)
        **_notes_for_page(member.personal_code, code),
        # The clock starts the first time the task is opened
        "time_limit_minutes": None if limit is None else limit // 60,
        "seconds_left": _seconds_left(member, task, start_clock=True),
    }


class ScoreRequest(BaseModel):
    transcript_code: str  # the transcript on the rater's screen
    item: int
    score: int | None  # None: the click was taken back


class SubmitRequest(BaseModel):
    transcript_code: str


def _is_on_screen(task: AssignmentTask, transcript_code: str) -> bool:
    """Is the transcript on the rater's screen the one of their current task?

    A page left open after "Submit" (another tab, the back button) must never
    put a score into the draft of the next transcript.
    """
    return hmac.compare_digest(transcript_code.strip().upper(), _transcript_code_of(task))


@app.post("/api/team/rate/score")
def team_rate_score(body: ScoreRequest, request: Request):
    """Keep one click as a draft. Nothing is final until "Submit"."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    task, refusal = _rate_task_of(member)
    if refusal is not None:
        return refusal
    if not 1 <= body.item <= CTRS_ITEMS or (body.score is not None and not 0 <= body.score <= 6):
        return JSONResponse({"result": "bad_score"}, status_code=400)
    if not _is_on_screen(task, body.transcript_code):
        return JSONResponse({"result": "other_transcript"}, status_code=409)
    if _close_if_time_is_up(member, task):
        # Too late for this click: the scores given before the time ran out are submitted.
        return JSONResponse({"result": "time_up", **_next_page(member, rating=True)}, status_code=409)

    code = _transcript_code_of(task)
    with _ratings_lock:
        drafts = _read_drafts()
        mine = drafts.setdefault(member.personal_code, {}).setdefault(code, {})
        if body.score is None:
            mine.pop(str(body.item), None)
        else:
            mine[str(body.item)] = body.score
        _write_json(DRAFTS_FILE, drafts)
    return {"result": "kept"}


@app.post("/api/team/rate/submit")
def team_rate_submit(body: SubmitRequest, request: Request):
    """Submit the scores: final. One row in ctrs_ratings.csv, and the task is marked as done."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    task, refusal = _rate_task_of(member)
    if refusal is not None:
        return refusal
    if not _is_on_screen(task, body.transcript_code):
        return JSONResponse({"result": "other_transcript"}, status_code=409)

    left = _seconds_left(member, task)
    time_is_up = left is not None and left <= TIME_UP_GRACE_SECONDS
    if not time_is_up:
        scores = _draft_of(member.personal_code, task)
        missing = [n for n in range(1, CTRS_ITEMS + 1) if str(n) not in scores]
        if missing:
            return JSONResponse({"result": "incomplete", "missing": missing}, status_code=409)
        # Every item needs at least one note: a highlighted passage with an explanation (decision of
        # 5 Dec 2026, the CTRS trainers). When the time runs out, what is there is submitted anyway.
        with _ratings_lock:
            draft = _notes_draft_of(member.personal_code, _transcript_code_of(task))
        noted = {int(n["item"]) for n in draft["notes"].values() if str(n.get("text", "")).strip() and n.get("quote")}
        unexplained = [n for n in range(1, CTRS_ITEMS + 1) if n not in noted]
        if unexplained:
            return JSONResponse({"result": "notes_missing", "missing": unexplained}, status_code=409)

    # With the time up, what was scored is submitted, even if some items have no score.
    row = _finalize_rating(member, task, timed_out=time_is_up)
    return {
        "result": "submitted",
        "timed_out": time_is_up,
        "total": row["total"],
        **_next_page(member, rating=True),
    }


def _notes_for_page(personal_code: str, code: str) -> dict:
    with _ratings_lock:
        draft = _notes_draft_of(personal_code, code)
    notes = sorted(draft["notes"].values(), key=lambda n: (n["turn"], n["start"], n["end"]))
    return {"notes": notes, "comment": draft["comment"]}


class NoteRequest(BaseModel):
    transcript_code: str
    id: str = ""      # empty: a new note
    turn: int         # the turn's place in the transcript (0, 1, 2 ...)
    start: int        # the selected text: characters start..end of the turn's text
    end: int
    item: int         # the CTRS item 1-11 (required)
    text: str


class NoteDeleteRequest(BaseModel):
    transcript_code: str
    id: str


class CommentRequest(BaseModel):
    transcript_code: str
    text: str


def _note_task(request: Request, transcript_code: str):
    """(member, transcript code, turns) for a note on the rater's current transcript, or a refusal."""
    member = _team_member_of(request)
    if member is None:
        return None, JSONResponse({"result": "unknown"}, status_code=401)
    task, refusal = _rate_task_of(member)
    if refusal is not None:
        return None, refusal
    if not _is_on_screen(task, transcript_code):
        return None, JSONResponse({"result": "other_transcript"}, status_code=409)
    if _close_if_time_is_up(member, task):
        return None, JSONResponse({"result": "time_up", **_next_page(member, rating=True)}, status_code=409)
    try:
        code, _, turns = _blind_turns(task)
    except (FileNotFoundError, MissingHmacSecretError, ValueError):
        return None, JSONResponse({"result": "no_transcript"}, status_code=500)
    return (member, code, turns), None


def _change_note_draft(personal_code: str, code: str, change):
    """Apply change(draft) to the rater's note draft and save it (draft = {"notes": ..., "comment": ...})."""
    with _ratings_lock:
        drafts = _read_note_drafts()
        mine = drafts.setdefault(personal_code, {}).setdefault(code, {"notes": {}, "comment": ""})
        mine.setdefault("notes", {})
        mine.setdefault("comment", "")
        result = change(mine)
        _write_json(NOTES_DRAFTS_FILE, drafts)
    return result


@app.post("/api/team/rate/note")
def team_rate_note(body: NoteRequest, request: Request):
    """Keep one note (new or changed) as a draft. The quoted text is taken from the server's own copy."""
    found, refusal = _note_task(request, body.transcript_code)
    if refusal is not None:
        return refusal
    member, code, turns = found
    text = body.text.strip()
    if not 0 <= body.turn < len(turns):
        return JSONResponse({"result": "bad_place"}, status_code=400)
    turn_text = turns[body.turn]["text"]
    if not 0 <= body.start < body.end <= len(turn_text) or not turn_text[body.start:body.end].strip():
        return JSONResponse({"result": "bad_place"}, status_code=400)
    if not 1 <= body.item <= CTRS_ITEMS:
        return JSONResponse({"result": "no_item"}, status_code=400)
    if not text or len(text) > MAX_NOTE_CHARS:
        return JSONResponse({"result": "bad_text"}, status_code=400)

    def change(draft):
        note_id = body.id.strip()
        if note_id and note_id not in draft["notes"]:
            return JSONResponse({"result": "no_note"}, status_code=404)
        if not note_id:
            if len(draft["notes"]) >= MAX_NOTES:
                return JSONResponse({"result": "too_many"}, status_code=409)
            note_id = secrets.token_hex(4)
        note = {"id": note_id, "turn": body.turn, "speaker": turns[body.turn]["who"], "start": body.start,
                "end": body.end, "quote": turn_text[body.start:body.end], "item": body.item, "text": text}
        draft["notes"][note_id] = note
        return {"result": "kept", "note": note}

    return _change_note_draft(member.personal_code, code, change)


@app.post("/api/team/rate/note/delete")
def team_rate_note_delete(body: NoteDeleteRequest, request: Request):
    found, refusal = _note_task(request, body.transcript_code)
    if refusal is not None:
        return refusal
    member, code, _turns = found
    return _change_note_draft(member.personal_code, code,
                              lambda draft: {"result": "deleted" if draft["notes"].pop(body.id, None) else "no_note"})


@app.post("/api/team/rate/comment")
def team_rate_comment(body: CommentRequest, request: Request):
    """The general comment on the whole transcript (optional), kept as a draft."""
    found, refusal = _note_task(request, body.transcript_code)
    if refusal is not None:
        return refusal
    member, code, _turns = found
    if len(body.text) > MAX_COMMENT_CHARS:
        return JSONResponse({"result": "bad_text"}, status_code=400)

    def change(draft):
        draft["comment"] = body.text
        return {"result": "kept"}

    return _change_note_draft(member.personal_code, code, change)


# Who reads the raters' notes (decision of 5 Dec 2026): the project lead and the coordinator see all of
# them; the CTRS trainers (data/trainers.json, e.g. Aiko and Bella) see the practice and exam transcripts
# only (TRAINING-…, REF-…: no persona, no condition), and the reference ratings of an exam only after
# every rater has submitted it. Nobody else in the team: the scores are about people.
TRAINERS_FILE = DATA_DIR / "data" / "trainers.json"


def _trainer_codes() -> set[str]:
    try:
        return set(json.loads(TRAINERS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _rating_notes_scope(member: TeamLogin) -> str:
    """"all", "training" (a CTRS trainer) or "" (no access)."""
    if member.role in SUPERVISOR_ROLES and _may_assign(member):
        return "all"
    try:
        if member.role in SUPERVISOR_ROLES and member.personal_code in json.loads(TRAINERS_FILE.read_text(encoding="utf-8")):
            return "training"
    except (OSError, ValueError):
        pass
    return ""


def _training_codes() -> tuple[dict[str, str], set[str]]:
    """(transcript code -> conversation ID of every TRAINING / REF rating task, the REF codes whose exam is
    still open: some rater has not submitted it yet)."""
    secret = _hmac_secret()
    users = {u.personal_code: u.role for u in user_store.list_users()}
    codes, open_exams = {}, set()
    for task in chat_service.assignment_store.load_assignments():
        cid = task.conversation_id
        if _task_type(task) != "RATE" or not (cid.startswith("TRAINING") or cid.startswith("REF")):
            continue
        code = make_transcript_code(cid, secret)
        codes[code] = cid
        if cid.startswith("REF") and users.get(task.personal_code) == "RATER" and not task.is_done:
            open_exams.add(code)
    return codes, open_exams


@app.get("/api/team/rate/feedback")
def team_rate_feedback(key: str, request: Request):
    """After my own rating of a practice transcript (TRAINING-…): my scores and notes next to the CTRS
    trainers' (decision of 5 Dec 2026). Never before my rating is submitted; never for an exam."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    tasks = chat_service.assignment_store.list_tasks_for_user(member.personal_code)
    task = next((t for t in tasks if _task_type(t) == "RATE" and _rate_key(member, t) == key), None)
    if task is None or not task.conversation_id.startswith("TRAINING"):
        return JSONResponse({"result": "not_found"}, status_code=404)
    if not task.is_done:
        return JSONResponse({"result": "rate_first"}, status_code=409)
    code = _transcript_code_of(task)
    trainers = _trainer_codes()
    with _ratings_lock:
        ratings = [r for r in _csv_rows_of(RATINGS_FILE) if r["transcript_code"] == code]
        note_rows = [r for r in _csv_rows_of(NOTES_FILE) if r["transcript_code"] == code]

    def person(rater_code: str, name: str) -> dict | None:
        row = next((r for r in reversed(ratings) if r["rater_code"] == rater_code), None)
        if row is None:
            return None
        notes = [{"item": int(n["item"]), "turn": int(n["turn"]), "speaker": n["speaker"], "quote": n["quote"],
                  "text": n["text"]} for n in note_rows if n["rater_code"] == rater_code and n["kind"] == "note"]
        comment = next((n["text"] for n in note_rows if n["rater_code"] == rater_code and n["kind"] == "comment"), "")
        return {"name": name, "scores": {str(i): row.get(f"item_{i}", "") for i in range(1, CTRS_ITEMS + 1)},
                "total": row.get("total", ""), "notes": sorted(notes, key=lambda n: (n["item"], n["turn"])),
                "comment": comment}

    def name_of(rater_code: str) -> str:
        user = user_store.get_user(rater_code)
        return user.display_name if user and user.display_name else "Trainer"

    you = person(member.personal_code, "You")
    trainer_ratings = [p for p in (person(c, name_of(c)) for c in sorted(trainers)) if p is not None]
    return {"result": "ok", "transcript_code": code, "items": list(CTRS_ITEM_NAMES), "you": you,
            "trainers": trainer_ratings}


def _item_scores(row: dict) -> list[int | None]:
    """The 11 CTRS scores of a ratings row (None for an item without a score)."""
    scores = []
    for n in range(1, CTRS_ITEMS + 1):
        value = (row.get(f"item_{n}") or "").strip()
        scores.append(int(float(value)) if value else None)
    return scores


def _csv_rows_of(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# --- «Progress» (decision of 5 Dec 2026): how the Testing Team and the Core Team are doing ---------
# The project lead, the coordinator and the reference rater (Prof. Batmaz). View only. Three parts:
#   1. Testing Team: each rater's practice / exam / other ratings, last submission, tasks closing soon;
#      each exam transcript (REF): reference given or not, how many raters have submitted it
#   2. Core Team (lead and coordinator only): each player's conversations played and left, by kind
#   3. Exam results: each rater's agreement with the reference ratings, only on transcripts that have one
# Never a conversation number or a model for the reference rater: transcripts appear by their TS code.
# His own rating stays independent: nothing here shows a rater's scores, only the agreement once his
# reference for that transcript is in.

def _may_see_progress(member: TeamLogin) -> bool:
    return member.role == "EXPERT" or (member.role in SUPERVISOR_ROLES and _may_assign(member))


def _jsonl(path: Path) -> list[dict]:
    lines = []
    try:
        with path.open(encoding="utf-8") as handle:
            for text in handle:
                try:
                    lines.append(json.loads(text))
                except ValueError:
                    continue
    except OSError:
        pass
    return lines


def _pilot_progress(sees: bool) -> dict:
    """The pilot on the Progress tab (12 Dec 2026): who was invited, booked, started, finished; the sessions
    done and the questionnaires, by language; each participant's three sessions; the safety alerts and
    stops; and (for those who see conditions) the sessions done by persona and gender, so the team sees
    whether the Latin square fills evenly. Test participants (P900-P999) are left out."""
    rows = [row for row in load_assignments(ASSIGNMENTS_FILE) if not TEST_PARTICIPANT.match(row.internal_id)]
    ids = {row.internal_id for row in rows}
    events: dict[str, list[str]] = {}
    for line in _jsonl(EVENTS_FILE):
        if line.get("internal_id") in ids:
            events.setdefault(line["internal_id"], []).append(line.get("event", ""))
    safety = {name: {"alerts": 0, "stops": 0} for name in (WARDEN_NAME, MODERATOR_NAME, PERSONA_NAME)}
    alerts_of: dict[str, int] = {}
    started_of = {i: _transcript_started(_transcript_path(i)) for i in ids}  # "" = no transcript
    for line in _jsonl(VERDICTS_FILE):
        if line.get("internal_id") not in ids or line.get("decision") not in ("alert", "stop"):
            continue
        if line.get("time", "") < started_of[line["internal_id"]]:
            continue  # an earlier try of a session that was set aside (Start again)
        verdict = SimpleNamespace(decision=line["decision"], monitor=line.get("monitor") or None,
                                  moderation_flags=line.get("moderation_flags") or [], moderation_top=line.get("moderation_top") or {})
        safety[_alert_source(verdict)["by"]]["stops" if line["decision"] == "stop" else "alerts"] += 1
        alerts_of[line["internal_id"]] = alerts_of.get(line["internal_id"], 0) + 1
    undone = sum(found.count("safety_stop_undone") for found in events.values())
    for internal_id, found in events.items():  # the persona's own safety flags
        flags = found.count("safety_flag")
        safety[PERSONA_NAME]["alerts"] += flags
        alerts_of[internal_id] = alerts_of.get(internal_id, 0) + flags
    running = {(v.assignment.participant_code, v.assignment.session) for v in _each_visit()
               if v.ended_at is None and not v.sandbox}
    today = date.today()

    invited: dict[str, set[str]] = {}
    for code, invitation in invitation_store.all().items():
        invited.setdefault(invitation.get("language", "?"), set()).add(code)
    people, totals = [], {}
    for code in sorted({row.participant_code for row in rows}):
        mine = sorted(rows_of(rows, code), key=lambda row: row.session)
        parts = mine[0].internal_id.split("-")
        language = parts[3] if len(parts) > 3 else "?"
        invited.setdefault(language, set()).add(code)
        total = totals.setdefault(language, {"booked": 0, "started": 0, "finished": 0, "sessions_done": 0,
                                             "sessions_planned": 0, "questionnaires": 0})
        sessions, done_here = [], 0
        for row in mine:
            done = _transcript_path(row.internal_id).is_file() and progress.is_complete(code, row.session, today)
            slot = schedule_store.slot_for(code, row.session)
            found = events.get(row.internal_id, [])
            questionnaire = "questionnaire_sent" in found
            sessions.append({
                "session": row.session,
                "state": "now" if (code, row.session) in running else "done" if done else "booked" if slot else "",
                "start": _transcript_started(_transcript_path(row.internal_id)) if done else (slot["start"] if slot else ""),
                "questionnaire": questionnaire,
                "stopped": "stopped_by_safety_check" in found,
                "alerts": alerts_of.get(row.internal_id, 0),
            })
            done_here += done
            total["questionnaires"] += questionnaire
        total["booked"] += 1
        total["started"] += done_here > 0
        total["finished"] += done_here == len(mine)
        total["sessions_done"] += done_here
        total["sessions_planned"] += len(mine)
        people.append({"code": code, "number": parts[0] if sees else "", "language": language,
                       "mode": "voice" if parts[-1] == "V" else "text", "sessions": sessions})
    languages = [{"language": language, "invited": len(invited.get(language, set())),
                  **totals.get(language, {"booked": 0, "started": 0, "finished": 0, "sessions_done": 0,
                                          "sessions_planned": 0, "questionnaires": 0})}
                 for language in sorted(set(invited) | set(totals))]
    conditions = []
    if sees:
        for what, place in (("persona", 4), ("gender", 5), ("mode", 7)):
            counts: dict[str, dict[str, int]] = {}
            for row in rows:
                parts = row.internal_id.split("-")
                if len(parts) <= place:
                    continue
                count = counts.setdefault(parts[place], {"done": 0, "planned": 0})
                count["planned"] += 1
                count["done"] += _transcript_path(row.internal_id).is_file() and progress.is_complete(row.participant_code, row.session, today)
            conditions += [{"kind": what, "value": value, **count} for value, count in sorted(counts.items())]
    return {"languages": languages, "people": people, "conditions": conditions,
            "safety": [{"by": name, **count} for name, count in safety.items()], "false_alarms": undone}


@app.get("/api/team/progress")
def team_progress(request: Request):
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    if not _may_see_progress(member):
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    lead = member.role in SUPERVISOR_ROLES  # the lead and the coordinator see the Core Team and the numbers
    users = {u.personal_code: u for u in user_store.list_users()}
    tasks = chat_service.assignment_store.load_assignments()
    secret = _hmac_secret()
    ratings = _csv_rows_of(RATINGS_FILE)
    drafts = _read_drafts()
    now = datetime.now().astimezone()
    code_of = {t.conversation_id: make_transcript_code(t.conversation_id, secret)
               for t in tasks if _task_type(t) == "RATE"}
    submitted = {}  # (rater code, transcript code) -> submitted_at
    for row in ratings:
        submitted[(row["rater_code"], row["transcript_code"])] = row["submitted_at"]

    def group_of(task: AssignmentTask) -> str:
        purpose = _task_purpose(task.conversation_id)
        return {"Practice": "practice", "Exam": "exam"}.get(purpose, "other")

    # 1. Testing Team
    raters = []
    for code, user in sorted(users.items(), key=lambda kv: kv[1].display_name or ""):
        if user.role != "RATER" or "test" in (user.display_name or "").lower():
            continue
        mine = [t for t in tasks if t.personal_code == code and _task_type(t) == "RATE"]
        counts = {g: {"assigned": 0, "done": 0, "started": 0} for g in ("practice", "exam", "other")}
        alerts = []
        for task in mine:
            g = counts[group_of(task)]
            g["assigned"] += 1
            if task.is_done:
                g["done"] += 1
                continue
            if drafts.get(code, {}).get(code_of.get(task.conversation_id, "")):
                g["started"] += 1
            try:
                closes = _when_it_closes(task)
            except ValueError:
                closes = None
            if closes is not None:
                hours = (closes - now).total_seconds() / 3600
                if hours < 0:
                    alerts.append(f"{_task_purpose(task.conversation_id)}: closed {_readable(closes)}, not submitted")
                elif hours < 24:
                    alerts.append(f"{_task_purpose(task.conversation_id)}: closes {_readable(closes)}")
        last = max((at for (rater, _c), at in submitted.items() if rater == code), default="")
        raters.append({"name": user.display_name or "?", **counts, "last_submitted": last, "alerts": alerts})

    expert_codes = {c for c, u in users.items() if u.role == "EXPERT"}
    exams = []
    for cid in sorted({t.conversation_id for t in tasks if _task_type(t) == "RATE" and t.conversation_id.startswith("REF")}):
        code = code_of[cid]
        rated_by = [t for t in tasks if t.conversation_id == cid and _task_type(t) == "RATE"
                    and users.get(t.personal_code) is not None and users[t.personal_code].role == "RATER"]
        exams.append({"transcript_code": code, "conversation_id": cid if lead else "",
                      "played": _blind_copy_exists(cid),
                      "reference_done": any((e, code) in submitted for e in expert_codes),
                      "raters_done": sum(1 for t in rated_by if t.is_done), "raters_assigned": len(rated_by)})

    # 2. Core Team (lead and coordinator only)
    core = []
    if lead:
        for code, user in sorted(users.items(), key=lambda kv: kv[1].display_name or ""):
            if user.role not in SUPERVISOR_ROLES or "test" in (user.display_name or "").lower():
                continue
            plays = [t for t in tasks if t.personal_code == code and _task_type(t) == "GENERATE"]
            if not plays:
                continue
            kinds = {}
            for task in plays:
                purpose = _task_purpose(task.conversation_id)
                kind = {"Practice": "practice material", "Exam": "REF material"}.get(purpose, purpose.lower())
                k = kinds.setdefault(kind, {"done": 0, "total": 0, "voice_left": 0})
                k["total"] += 1
                k["done"] += 1 if task.is_done else 0
                k["voice_left"] += 1 if (task.mode == "V" and not task.is_done) else 0
            core.append({"name": user.display_name or "?", "kinds": kinds})

    # 3. Exam results: agreement with the reference, only where the reference is in
    reference = {}
    for row in ratings:
        if row.get("rater_role") == "EXPERT":
            reference[row["transcript_code"]] = _item_scores(row)
    exam_codes = {code_of[cid] for cid in code_of if cid.startswith("REF")}
    results = []
    for code, user in sorted(users.items(), key=lambda kv: kv[1].display_name or ""):
        if user.role != "RATER" or "test" in (user.display_name or "").lower():
            continue
        diffs, transcripts = [], 0
        for row in ratings:
            if row["rater_code"] != code or row["transcript_code"] not in exam_codes or row["transcript_code"] not in reference:
                continue
            pairs = [(a, b) for a, b in zip(_item_scores(row), reference[row["transcript_code"]]) if a is not None and b is not None]
            if pairs:
                transcripts += 1
                diffs += [abs(a - b) for a, b in pairs]
        if transcripts:
            results.append({"name": user.display_name or "?", "transcripts": transcripts,
                            "mean_difference": round(sum(diffs) / len(diffs), 2),
                            "within_one": round(100 * sum(1 for d in diffs if d <= 1) / len(diffs))})
    pilot = _pilot_progress(_sees_conditions(member)) if lead else None
    return {"result": "ok", "lead": lead, "raters": raters, "exams": exams, "core": core, "results": results, "pilot": pilot}


@app.get("/api/team/rating-notes/transcript")
def team_rating_notes_transcript(code: str, request: Request):
    """The blind transcript of a rated (or to be rated) TRAINING / REF conversation, for its readers."""
    member = _team_member_of(request)
    if member is None:
        return JSONResponse({"result": "unknown"}, status_code=401)
    scope = _rating_notes_scope(member)
    codes, _open = _training_codes()
    if not scope or code not in codes:
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    try:
        _code, language, turns = _blind_turns(AssignmentTask(personal_code="", task_type="RATE", conversation_id=codes[code]))
    except FileNotFoundError:
        return JSONResponse({"result": "not_played"}, status_code=404)
    text = f"{code}{' · ' + language if language else ''}\n\n" + "\n\n".join(
        f"{'AGENT' if turn['who'] == 'agent' else 'USER'}: {turn['text']}" for turn in turns)
    return Response(text, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"})


@app.get("/api/team/rating-notes")
def team_rating_notes(request: Request):
    """Every submitted rating with its notes and comment, for the team (TEAM and ADMIN; never a rater).

    Like a mailbox (decision of 2 Dec 2026): one entry per rater per transcript, newest first, with
    that rater's scores, so the team can see which words each rater used for which item. Ratings
    without notes are listed too.
    """
    member = _supervisor_of(request)
    if isinstance(member, JSONResponse):
        return member
    scope = _rating_notes_scope(member)
    if not scope:
        return JSONResponse({"result": "not_allowed"}, status_code=403)
    training_codes, open_exams = _training_codes()

    def rows_of(path: Path) -> list[dict]:
        if not path.exists():
            return []
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    with _ratings_lock:
        note_rows = rows_of(NOTES_FILE)
        score_rows = rows_of(RATINGS_FILE)
    trainers = _trainer_codes()
    if scope == "training":
        mine = {row["transcript_code"] for row in score_rows if row["rater_code"] == member.personal_code}

        def shown(row: dict) -> bool:
            code = row["transcript_code"]
            if row["rater_code"] in trainers and row["rater_code"] != member.personal_code and code not in mine:
                return False  # another trainer's rating: only after my own (5 Dec), so the two stay independent
            return code in training_codes and not (code in open_exams and row.get("rater_role") == "EXPERT")
        score_rows = [row for row in score_rows if shown(row)]
        note_rows = [row for row in note_rows if shown(row)]
    names: dict[str, str] = {}

    def name_of(code: str) -> str:
        if code not in names:
            user = user_store.get_user(code)
            names[code] = (user.display_name if user and user.display_name else code)
        return names[code]

    submissions: dict[tuple[str, str], dict] = {}
    for row in score_rows:
        submissions[(row["transcript_code"], row["rater_code"])] = {
            "transcript_code": row["transcript_code"],
            "language": row["language"],
            "rater": name_of(row["rater_code"]),
            "rater_role": row.get("rater_role") or "RATER",
            "trainer": row["rater_code"] in trainers,  # a CTRS trainer's reference rating (5 Dec)
            # TRAINING / REF: the transcript itself can be read (/api/team/rating-notes/transcript)
            "readable": row["transcript_code"] in training_codes,
            "submitted_at": row["submitted_at"],
            "scores": {str(n): row.get(f"item_{n}", "") for n in range(1, CTRS_ITEMS + 1)},
            "total": row.get("total", ""),
            "timed_out": row.get("timed_out") == "yes",
            "notes": [],
            "comment": "",
        }
    for row in note_rows:
        entry = submissions.get((row["transcript_code"], row["rater_code"]))
        if entry is None:
            continue  # a note without its rating row (it cannot happen: both are written at Submit)
        if row["kind"] == "comment":
            entry["comment"] = row["text"]
        else:
            entry["notes"].append({
                "turn": int(row["turn"]), "speaker": row["speaker"], "quote": row["quote"],
                "item": int(row["item"]), "text": row["text"],
            })
    result = sorted(submissions.values(), key=lambda entry: entry["submitted_at"], reverse=True)
    for entry in result:
        entry["notes"].sort(key=lambda note: (note["item"], note["turn"]))
    return {"result": "ok", "submissions": result, "scope": scope}


# --- A restart loses nothing ------------------------------------------------
# After every request the server's memory is written to data/live_state.json (only when
# something changed), and read back when the server starts. See server/live_state.py.

# participants.csv is checked once at the start: a row that cannot be used stops the server here,
# with its line in the message (decision of 3 Dec 2026), not later when a participant types a code.
try:
    load_assignments(ASSIGNMENTS_FILE)
except AssignmentFileError as _problem:
    raise SystemExit(f"participants.csv cannot be used: {_problem}") from None

live_state = LiveStateFile(DATA_DIR / "data" / "live_state.json")
# A finished visit is kept this long after its end (the sessions page, the questionnaire); then it is dropped at a start.
KEEP_ENDED_SECONDS = 24 * 60 * 60
# Not written: busy means "a model call is running", and no call survives a restart.
_NOT_KEPT = ("assignment", "chat", "not_shown", "human_chat", "busy", "voices")


def _live_state_now() -> dict:
    one_each = {visit.public_id: visit for visit in list(visits.values())}
    return {
        "visits": [
            {
                **{f.name: getattr(visit, f.name) for f in fields(Visit) if f.name not in _NOT_KEPT},
                "assignment": asdict(visit.assignment),
                "chat": chat_to_dict(visit.chat),
                "not_shown": sorted(visit.not_shown),
                "human_chat": list(visit.human_chat),
            }
            for visit in one_each.values()
        ],
        "visit_cookies": {key: visit.public_id for key, visit in list(visits.items())},
        "team_logins": {key: asdict(member) for key, member in list(team_logins.items())},
        "plan_logins": dict(plan_logins),  # «My sessions» (11 Dec 2026)
        "task_runs": {
            code: {"task": asdict(run.task), "number": run.number, "total": run.total, "chat": chat_to_dict(run.chat)}
            for code, run in list(task_runs.items())
        },
        "problems": list(problems),
    }


def _save_live_state() -> None:
    try:
        live_state.write(_live_state_now())
    except (RuntimeError, OSError) as problem:
        # RuntimeError: another request changed the memory just then. The next request writes it.
        log.warning("live state not written this time: %s", problem)


def _restore_live_state() -> None:
    data = live_state.read()
    if not data:
        return
    by_id: dict[str, Visit] = {}
    too_old = time.time() - KEEP_ENDED_SECONDS
    for item in data.get("visits", []):
        try:
            over = item.get("ended_at") or item.get("stopped_at")
            if over and over < too_old:
                continue
            visit = Visit(
                **known_fields(Visit, {k: v for k, v in item.items() if k not in _NOT_KEPT}),
                assignment=Assignment(**known_fields(Assignment, item["assignment"])),
                chat=chat_from_dict(item.get("chat")),
                not_shown=set(item.get("not_shown", [])),
                human_chat=list(item.get("human_chat", [])),
            )
        except (KeyError, TypeError, ValueError) as problem:
            log.error("a live visit could not be read back and was left out: %s", problem)
            continue
        by_id[visit.public_id] = visit
    for key, public_id in data.get("visit_cookies", {}).items():
        if public_id in by_id:
            visits[key] = by_id[public_id]
    plan_logins.update({key: str(code) for key, code in data.get("plan_logins", {}).items()})
    for key, member in data.get("team_logins", {}).items():
        try:
            team_logins[key] = TeamLogin(**known_fields(TeamLogin, member))
        except TypeError as problem:
            log.error("a team login could not be read back: %s", problem)
    for code, run in data.get("task_runs", {}).items():
        try:
            task_runs[code] = TaskRun(task=AssignmentTask(**known_fields(AssignmentTask, run["task"])),
                                      number=run["number"], total=run["total"], chat=chat_from_dict(run["chat"]))
        except (KeyError, TypeError, ValueError) as problem:
            log.error("a task in progress could not be read back: %s", problem)
    problems.extend(data.get("problems", [])[-50:])
    log.info("live state read back: %d visits, %d team logins, %d tasks in progress",
             len(by_id), len(team_logins), len(task_runs))


@app.middleware("http")
async def _keep_live_state(request: Request, call_next):
    response = await call_next(request)
    # Not after the alerts stream: it answers at once and then stays open.
    if request.url.path.startswith("/api/") and request.url.path != "/api/team/alerts":
        await run_in_threadpool(_save_live_state)
    return response


@app.middleware("http")
async def _fresh_pages(request: Request, call_next):
    """The pages, styles, scripts and images: the browser asks every time whether its copy is
    still the newest (no-cache). Unchanged files come back as a short "not modified" (304),
    changed ones at once, so nobody sees an old style after an update."""
    response = await call_next(request)
    if request.url.path.startswith("/fonts/") and response.status_code == 200:
        # The font files never change (a new font gets a new file name): the browser keeps them and does not
        # ask again, so the text does not flash in a stand-in font on every page (4 Dec 2026)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


_restore_live_state()


# Everything else is a file from web/. This line stays last: the routes above win.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
