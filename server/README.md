# Server

One Python program that serves the pages in `web/` and answers their questions. It uses the conversation engine in `llm_core/cbt_chat/`.

## Start

The server runs in Ubuntu (WSL), in the Python environment `~/venvs/cbt`. From a PowerShell window:

```powershell
.\server\start.ps1
```

Then open <http://127.0.0.1:8000> in the browser. Stop the server with `Ctrl+C`.

## What it needs

- The Python environment `~/venvs/cbt` in Ubuntu, with `fastapi`, `uvicorn`, `anthropic`, `openai`, `python-dotenv`.
- The data folder next to the repository: `..\cbt-data\`. It is not part of the repository and never will be.
  - `participants.csv`: one row per participant per session: `participant_code,internal_id,date` (the session number comes from the internal ID; `date` may be empty).

## Team accounts

Until the site has an admin page, accounts are made from the command line. From a PowerShell window in the repository folder:

```powershell
.\server\users.ps1 add sudenaz "Sudenaz Sahan" TEAM     # short name, shown name, role (TEAM, ADMIN or RATER)
.\server\users.ps1 list
.\server\users.ps1 reset <personal code>       # the person chooses a new password at the next login
```

(Inside Ubuntu, with the environment active, the same commands are `python -m server.users ...`.)

`add` makes the personal code from the short name and the secret key (`make_login_code` in `llm_core/cbt_chat/id_crypto.py`): the same short name always gives the same code, and it is never a code a participant can have. A short name has only small Latin letters, digits and `-`. No password is set here: each person chooses their own at the first login. Accounts are kept in `..\cbt-data\data\users.json` with a salted hash of the password, never the password.

## One door

Everyone enters at `login.html` with a 6-character code. A participant then waits until a team member lets them in. A team member is asked for a password and goes to `home.html` ("my page").

## My page and tasks

`home.html` is the first page after a team member logs in: a greeting, the person's own tasks, and (for TEAM and ADMIN) one line about the sessions with a button to `team.html`.

The tasks are the rows of the assignment table in the data folder, `data/assignments.csv`:

```
personal_code,task_type,conversation_id,client_card,status,opens_at,time_limit_minutes
```

- `task_type`: `GENERATE` (play the client; the conversation becomes a transcript) or `RATE` (score a blind transcript with the CTRS; for RATER accounts only, because the team is not blind).
- `client_card`: the name of a text file in `data/client_cards/`, or the text of the card itself.
- `status`: `pending` or `done`. The server writes `done` when the conversation of a task is ended.
- `opens_at` (may be empty): the task cannot be opened before this time, for example `2026-12-05 14:00` (the server's local time). A time the server cannot read keeps the task closed, so that an exam never opens early by mistake.
- `time_limit_minutes` (may be empty; RATE tasks): the clock starts when the rater first opens the transcript and keeps running if the page is closed. When it reaches zero, what was scored is submitted: items without a score stay empty, `total` stays empty, and the row gets `timed_out = yes`. The page shows the clock, berry in the last five minutes, and says when the time is up.

A table in the old format (five columns) still reads.

A person does the tasks in the order of the table: only the first unfinished one can be opened. A task that was left in the middle can be continued (until the server is restarted).

A RATE task opens `rate.html`: the blind transcript on the left, the CTRS form on the right (11 items, 0–6 each, total 0–66; the text of "CTRS form — adapted"). The server finds the blind copy by the transcript code (`transcripts/blind/TS-….txt`), replaces the persona's name with `[name]` (the name tells the persona's gender) and removes the safety tag. Every click is kept as a draft in `ratings/drafts.json`; "Submit" asks once more and is final: it writes one row to `ratings/ctrs_ratings.csv` (transcript code, language, rater code, items 1–11, total, timed out yes / no) and marks the task as done. The scores are mapped back to internal IDs with the key, as planned; the ratings file holds no internal ID.

A GENERATE task opens `generate.html`: the chat with the model and the client card. For conversation IDs that start with `REF` or `TRAINING` the model gets one of the complete prompts in `prompts/training/` (the last letter of the ID chooses H, M or L). The pages never get the conversation ID, the model or the name of the prompt: the person who plays the client must not know which prompt is behind a conversation.

## What it answers now

| Request | Question | Answer |
|---|---|---|
| `POST /api/login` | Whose code is this? | `waiting` (participant), `password` (team member), `not_found` or `locked`; for a participant whose next session cannot open now: `on_hold`, `finished` or `not_today` |
| `GET /api/participant/status` | Have I been let in? | `waiting` or `admitted` |
| `GET /api/participant/session` | Who am I talking to? | the persona's name, the language, the session number and how many there are, whether the consent screen is needed |
| `POST /api/participant/questionnaire` | Here are my answers after the session. | `saved`; `incomplete`, `already_sent` (once per session) or `not_now` |
| `POST /api/participant/consent` | Here is my answer on the consent screen. | `agreed`, or `declined` (the visit ends; the participant is put on hold) |
| `POST /api/participant/message` | Here is my message; what does the persona say? | the reply, and whether the persona raised its safety flag. During a pause and after a stop: `sent_to_team` (the message goes to the team member, not to the model) |
| `GET /api/participant/updates` | Is my session paused or stopped? Did the team write to me? | `paused`, `stopped`, the team member's name, the new messages |
| `POST /api/participant/human` | I want to talk to a human. | `asked`; the supervisor's page shows it, and the persona is paused |
| `POST /api/participant/resume` | I want to continue with the persona. | `resumed`; the pause is over (`stopped` after a stop) |
| `POST /api/participant/end` | I want to end the conversation. | `ended`; after it no more messages are taken |
| `POST /api/team/login` | Here is my password. | `ok`, or why not |
| `GET /api/team/overview` | Who is waiting, who is in a session, who has finished? | three lists (TEAM and ADMIN only) |
| `POST /api/team/admit` | «Supervise»: let this participant in and become the supervisor of the session. Someone else was faster: 409 with their name. | `admitted` / `already` |
| `POST /api/team/take-over` | «Take over»: become the supervisor of a running session (`round`: the one the page showed). | `taken` / `already` |
| `POST /api/team/hold` | About a participant on hold: the next session can open / withdraw them. | `released` or `withdrawn` |
| `GET /api/team/session/{id}` | What has been said in this session? | one list in the order things were said: the turns with the persona, and the messages between the participant and the team |
| `POST /api/team/stop` | Stop this session. | `stopped`; the persona answers no more, the participant sees the stop message |
| `POST /api/team/message` | Here is my message to the participant. | `sent`; only during a pause or after a stop (otherwise `persona_is_talking`) |
| `POST /api/team/password` | Here is my current password and a new one. | `changed`; `wrong_password` (counts toward the lock), `weak_password`, `passwords_differ`, `locked` |
| `GET /api/team/alerts` | Tell me when something needs a person. | a stream of alerts (server-sent events); TEAM and ADMIN only |
| `GET /api/team/home` | What are my tasks, and does a session need me? | my name and role, my tasks in order (no conversation IDs), counts of the sessions (TEAM and ADMIN only) |
| `POST /api/team/task/start` | Open my next task (or the one I am in the middle of). | the label, "task 3 of 6", the client card, what was said so far; `no_task`, or `no_page_yet` for a RATE task |
| `POST /api/team/task/message` | Here is what my client says; what does the model answer? | the reply |
| `POST /api/team/task/end` | This conversation is finished. | `ended`, and whether another task waits; `empty` if nothing was said |
| `POST /api/team/rate/start` | Open my next transcript to rate. | "task 2 of 8", the transcript code, the language, the turns (persona's name replaced with `[name]`), my draft scores. RATER only |
| `POST /api/team/rate/score` | I clicked this score (with the transcript code on my screen). | `kept` (a draft); `other_transcript` if the screen shows an older transcript |
| `POST /api/team/rate/submit` | My scores are final. | `submitted`, the total, whether another task waits; `incomplete` if an item has no score |

`/message` needs the API keys in `llm_core/.env` (never committed). Transcripts and logs are written to the data folder. The server also keeps two files there:

- `logs/session_events.jsonl`: one line for each arrival, admission, start, safety flag, request for a human, return to the persona, stop and end.
- `logs/human_chat.jsonl`: the messages between a participant and a team member during a pause or after a stop. They are not part of the transcript.

## Languages

The participant's pages (`index.html`, `join.html`, `login.html`, `session.html`) speak English, Turkish and Russian. Every text is in `web/lang/en.js`, `tr.js` and `ru.js` (the same keys in each); an element marked `data-t="key"` gets its text from there (`web/js/i18n.js`). On the front page, "Participate" and the door the EN · TR · RU buttons choose the language, and the browser keeps the choice; the first time, the browser's own language is used if it is one of the three. The session page always speaks the language of the participant's session, from the internal ID. The team's pages are in English.

The Turkish and Russian welcome messages are Dinara's text; the Turkish role card is Sudenaz's translation; everything else in `tr.js` and `ru.js` must be checked by the team.

## Sessions 1, 2 and 3

`participants.csv` has one row per participant per session: `participant_code,internal_id,date` (decision of 3 Dec). The session number is read from the internal ID (`P001-S2-…` → session 2). A file that still has a `session` column is accepted only if each row matches its ID. A row that cannot be used (an ID without 8 parts or without `S<number>` second, a mismatch, a session twice, a wrong date) stops the server at its start, and the message names the line; if the file is changed while the server runs, the team sees it on the problems list and nobody is let in until it is fixed. The `date` column is optional (`2026-12-08`): with a date, the session opens only on that day; without one, it opens on any day after the participant's previous session (one session per day; `CBT_SAME_DAY_SESSIONS=1` allows the same day, for trying the site alone).

At the door the server picks the participant's next session that is not behind them (`server/participants.py`, `choose_session`). Where each participant is, is kept in `data/participant_progress.json` (`server/progress.py`): the status of each session (started, done, stopped), the consent, a hold, a withdrawal, and a history of who decided what. A session in which nothing was said does not count. A session started but left open counts as behind the participant from the next day.

**Memory.** When a session ends, its summary is made in the background with the summariser prompt of the persona prompt document (`prompts/v1/session_summary_section.txt`, one model for every condition: `CBT_SUMMARY_MODEL`, default `claude-sonnet-5-5`) and kept in `summaries/<internal ID>.txt`. Session 2 gets the summary of session 1 in its prompt; session 3 those of sessions 1 and 2. A missing summary is made at the start of the next session from the saved transcript; if that fails too, the prompt says plainly that it is not available. The participant never sees a summary.

**Information and consent.** Before the first session the page shows the information and consent screen (a placeholder until the text is written). "I do not want to take part" ends the visit and puts the participant on hold.

**Hold** (decision of the project lead, 28 Nov): after a stop by the safety check, a stop by a team member, the persona's own safety flag, or "no" on the consent screen, the next session does not open. At the door the participant reads only "Your next session is not open yet. A team member will contact you." On `team.html`, under "Waiting for a team decision", a team member who has talked with the person chooses "Next session can open" or "Withdraw" (the participant leaves the study; their data is not used). Who decided is written to the participant's history.

**The questionnaire** (proposal 5.4 and 5.6, pilot without CARE). After a session the participant ended (not after a stop, not without a conversation), the session page asks for TIPI (10 items about the persona, 1–7); after the last session also the persona's femininity and masculinity (1–7) and "did you like the persona, and why". Every scale must be answered; the open question may stay empty. The answers go to `answers/questionnaires.csv` in the data folder, one row per session, by internal ID (for the data sheet). The item texts in `web/lang/` are placeholders until Bella's validated versions arrive.

Sessions 2 and 3 skip the welcome messages: the page says "Welcome back. This is session 2 of 3." and the persona continues from its memory.

## The safety check

Two checks run on every participant message, and on every persona reply before it is shown, at the same time (decision of the project lead, 27 Nov: parallel, not a cascade). See `server/monitor.py`.

1. **The monitor:** a separate model (`claude-haiku-5-5`, the same in every condition; `CBT_MONITOR_MODEL` changes it) with its own prompt (`prompts/monitor/v1/`). It answers none / low / high in a fixed JSON shape.
2. **The OpenAI Moderation API** (`omni-moderation-latest`): an independent second opinion on the self-harm, violence and threat categories.

| What they say | What happens |
|---|---|
| monitor high | the session stops: the reply is not shown, the participant sees the fixed safety message with the name of the team member who let them in, and writes to the team from then on |
| monitor low or none, Moderation flags a risk | "check: safety alert" on the supervisor's page; the conversation goes on |
| monitor low | written to the log only |
| monitor none | nothing |
| the monitor failed (error, time-out, refusal) | Moderation decides (flag = stop), and otherwise the supervisor gets an alert |

The participant's message is checked while the persona writes its reply, so only the check of the reply adds to the wait (about 2 seconds). Every verdict is written to `logs/monitor_verdicts.jsonl` (team only: it quotes the message as evidence). Messages written to the team during a pause or after a stop are not checked: a person reads them. GENERATE tasks are not checked: the team plays the client there, risk scenarios included.

The persona's own safety protocol (`[SAFETY_FLAG]` in a reply: "safety flag" on the supervisor's page) is a third layer.

Using the Moderation API sends the participant's messages to OpenAI in every condition, also when the persona runs on Claude. The information and consent text must say so.

## Problems

Every problem of the system is written to `logs/problems.jsonl` in the data folder, with every detail, and the newest appear on `team.html` under "Problems"; new ones also come through the alerts (two notes when a participant is waiting for an answer):

- **the model declined to answer** (Anthropic `stop_reason: "refusal"`, with the provider's category and explanation when it gives them; OpenAI's refusal part). The participant reads "The AI could not answer this message. A team member has been told and will help you." The row of the session gets the badge "the model declined to answer". The message is kept in the problem log (the transcript has no turn for it);
- **the model gave no reply** (an error or a time-out);
- **one of the two safety checks did not run** for a message;
- **a summary could not be made** (it is tried again before the next session).

The page names no provider and no model; the file does.

## Token counts

`logs/all_turns.csv` counts ALL the input of a turn in `input_tokens`, the cached system prompt included (about 12 000 tokens); `cache_read_tokens` and `cache_write_tokens` say how much of it came from or went to the cache, because the cache is priced differently. (Until 27 Nov Anthropic turns counted only the part outside the cache, about 30–200 tokens; only test conversations were made before that.) A file with older columns is renamed, never mixed.

## Reply latency

"Reply latency" in the report (proposal §7, Stage 1: median ≤ 2.5 s) is the time a participant waits: from the message reaching the server until the reply leaves it, the safety check of the reply included (decision of 27 Nov). There is no streaming: the reply is checked before it is shown. Every message writes one line to `logs/reply_times.jsonl`: `wait_s` and its parts (`model_s`, `reply_check_s`, `message_check_extra_s` when the check of the message took longer than the model, `start_s` before the model). `python -m server.latency_report` prints the medians per model and language. The way through the network to the browser is not in it.

## A restart

A restart of the server (an update, a crash, the host restarting the machine) loses no live session. After every request the server writes what it has in memory to `data/live_state.json` in the data folder, when something changed: the visits (who waits, who talks, the conversation so far, a pause, a stop, the messages with the team), who of the team is logged in, the GENERATE tasks in progress and the newest problems. At the start it reads the file back, and the same browsers go on: nobody types a code again, and the persona has the whole conversation.

- The file holds no cookie, only its SHA-256: it cannot be used to log in.
- It holds conversations, so it is participant data, like the transcripts.
- A model call that was running at the moment of the restart is lost; the page says the message did not go through, and it can be sent again.
- A finished visit is dropped at a start 24 hours after its end.
- A file that cannot be read is left as it is (for a look), and the server starts with no live sessions.

## Withdrawal and deleting data

"Withdraw" ends a participant's part in the study: no session opens again, and their data is not used. On `team.html` it is a button on a participant waiting for a team decision (any supervisor), and, under **Withdrawn**, a box for any code (ADMIN only: someone writes "I want to stop"). A participant who is in a session now is not withdrawn: stop the session first. The data is not deleted by itself. The participant then appears under **Withdrawn**, and an ADMIN can press **Delete data**; it asks for the participant's code to be typed again, because a deletion cannot be undone. TEAM members see the list but no button.

What is deleted and what stays is listed at the top of `server/deletion.py`. In short: the transcripts (and their older copies), the summaries, the telemetry, the lines of the event, team-chat, safety-check and problem logs, the questionnaire answers and the CTRS ratings of their transcripts. What stays: `participants.csv`, the progress record (with who deleted and when), the keybook (codes only) and one line in `logs/deletions.jsonl` (code, time, who, how many files and lines; no content). Copies outside the data folder (a host backup, a download) are deleted by hand.

## Alerts for the supervisor

The first time a TEAM or ADMIN member opens `home.html` or `team.html` in a browser, a window asks whether to turn alerts on, and says why. Later they are turned on and off under **Settings** on `home.html`. The choice is kept in that browser. The browser asks once whether the site may show notifications. With alerts on:

- someone waits to be let in: a notification and one soft note;
- someone asks for a human, the persona raises its safety flag, the safety check asks for a look or stops a session: a notification and two notes.

The server sends the alerts by itself (`GET /api/team/alerts`, server-sent events), so they arrive at once also when the page is in a tab that is not on the screen. A click on the notification opens the sessions page. Each alert sounds once per tab, also when the person moves between the two pages. A browser plays sound only after a click on the page: after moving to the other page, the first click anywhere turns the sound on again (the page says so). Notifications work on `127.0.0.1` and, later, only over HTTPS.

## Supervision and its letters (11 Dec 2026)

The Sessions page has two sub-tabs: **Supervision** (who waits, who is in a session, the opened session) and **Ended**. «Supervise» lets a participant in and makes you the session's supervisor; a session always has exactly one, and «Take over» hands it to you (two clicks at once: the first one wins, the other hears who it is). While either sub-tab is open, your sessions count as supervised.

The site writes to the team from contact@cbtpersonarobot.com (English, no participant code in the letter, only the time and the link):

- a participant waits: at once to the one on duty (the slot's supervisor in the Schedule); nobody on duty with an address: to everyone who may supervise; still waiting after 3 minutes: to everyone;
- the supervisor's Sessions page has not answered for 1 minute: to the supervisor (the team sees «lost the connection» and an alert); after 90 s the persona waits (see `_team_away`); still nobody after 3 minutes: to everyone, «Take over».

Each letter goes once. Test participants (P9xx) write only to the one on duty; the sandbox and the team's tasks never write. The addresses come from the login-letter files in the data folder (`data/login_letters*.csv`: `short_name,display_name,email`) and from `data/team_contacts.csv` in the same form (for those who got no login letter; there the short name may be empty, and the account is found by its display name); only TEAM and ADMIN accounts get letters. Every step goes into the session's events (`admitted`, `taken_over`, `supervisor_lost`, `supervisor_back`, `mail_sent` / `mail_failed` / `mail_skipped` with the names, never the addresses). A letter that cannot be sent is also a line on the Problems tab. `CBT_SUPERVISOR_LOST_SECONDS` (60) and `CBT_SUPERVISION_TEAM_SECONDS` (180) change the times.

## A pause and a stop

The persona and a human never write at the same time. There are two ways to hand the conversation to a human.

**A pause** is started by the participant with "Talk to a human". The persona stops where it is, also in the middle of the welcome messages. The input field writes to the team, and the team member can write back from `team.html`. "Continue with <persona>" ends the pause: the persona goes on from the place where it stopped. A reply of the model that arrives during a pause is shown after the pause.

**A stop** is final. A team member (TEAM or ADMIN) can stop a session from `team.html`. The conversation with the persona is closed and cannot be opened again. The participant sees a fixed stop message with the team member's name (a short neutral one for a stop by hand; the longer safety text is kept for the safety monitor, which is not built yet), and from then on the input field writes to that team member.
The internal ID, the character, the persona's gender and the model never leave the server.

## Settings (environment variables)

| Name | Default | Meaning |
|---|---|---|
| `CBT_DATA_DIR` | `../cbt-data` | where the data folder is |
| `CBT_COOKIE_SECURE` | `0` | set to `1` when the site runs behind HTTPS |
| `CBT_AUTO_ADMIT_SECONDS` | `off` | for trying the site alone: with `3` the server lets a participant in by itself after 3 seconds, without a team member |
| `CBT_SAME_DAY_SESSIONS` | `0` | for trying the site alone: `1` opens the next session on the same day |
| `CBT_FACE` | `server` | who chooses the face: `server` (the emotion classifier), `robot` (the ROS program through `/api/robot/face`), `off` (always neutral) |
| `CBT_EMOTION_MODEL` | `claude-haiku-5-5` | the model of the emotion classifier |
| `CBT_VOICE` | `on` | `off`: the site has no sound at all |
| `CBT_SIGNUP_OPEN` | `0` | `1`: the «tell me when sign-up opens» list on the Participate page (email and language only) |
| `CBT_APPLY_OPEN` | `0` | `1`: the full «I want to take part» form on the Participate page (after ethics approval) |
| `CBT_SCHEDULE_LOCK` | `on` | `off`: a session opens without a booked slot |
| `CBT_SCHEDULE_OPEN_BEFORE`, `CBT_SCHEDULE_CLOSE_AFTER` | `10`, `30` | the window of a slot, in minutes before and after its start |
| `ELEVENLABS_API_KEY` | | the ElevenLabs key (in `llm_core/.env`, with the other keys) |
| `CBT_VOICE_F`, `CBT_VOICE_M`, `CBT_VOICE_X` | | the voice ID for each persona gender; `CBT_VOICE_F_TR` and so on give one language its own voice |
| `CBT_VOICE_MODEL` | `eleven_flash_v2_5` | the ElevenLabs model (about 100 ms; Turkish and Russian) |

## The face and the voice

The face shows one of `neutral`, `attentive`, `empathic`, `concerned`, `thoughtful`, `warm` for each reply of the persona, and `thinking` while the participant waits. A small classifier call (`server/emotion.py`, prompt in `prompts/emotion/v1/`) chooses it at the same time as the safety check of the reply; a failure gives `neutral` and a line on the problems list. Each choice is written to `logs/emotions.jsonl`.

The voice (`server/voice.py`): ElevenLabs is called only after the reply has passed the safety check, and only with the persona's words. The audio is kept in memory for the visit (for ▶), never on disk. Without a key or a voice ID the session has no sound; if a voice fails, the participant sees the text only and the team sees one line on the problems list.

The welcome is voiced in advance, once, into `<data>/voice/welcome/<LANG>-<GENDER>/<key>.mp3`:

```bash
python -m server.voice welcome --dry-run      # how many messages and characters, nothing is sent
python -m server.voice welcome                # all languages and voices that have a voice ID
python -m server.voice welcome --only TR-F    # one set; --again makes existing files once more
```

## The robot

The ROS program reads events from `GET /api/robot/events?after=<last id>` (`thinking`, `reply_shown` with the persona's words, `emotion`) and, with `CBT_FACE=robot`, sets the face with `POST /api/robot/face`. Both answer only on this machine. The events never hold the participant's code, the internal ID, the condition or the participant's messages.

## The schedule

The team books each participant's next session on the **Schedule** sub-tab of Sessions (`schedule.html`, TEAM and ADMIN). Booking and supervising are two things (11 Dec 2026): anyone books, and each slot has its own supervisor, chosen when it is booked («Me», someone of the team, or «Not decided yet»), or taken later with «Volunteer to supervise» / «Take this slot» (two clicks at once: the first one wins); «Give it up» leaves it to nobody. Moving a slot keeps its supervisor. A slot booked before 11 Dec has its booker as supervisor. **The lock:** a session opens only in its slot, from `CBT_SCHEDULE_OPEN_BEFORE` minutes before its start to `CBT_SCHEDULE_CLOSE_AFTER` minutes after it (10 and 30 by default); outside it the door says when the session is, or that it is not scheduled yet. Three kinds of slot: **at a time** (with that window), **any time on a day** (a tentative schedule: the door opens all that day) and **any time, until cancelled** (the test participant, special cases). In every kind the slot's supervisor is on duty (the letters go to them). A team member still lets the participant in, and the one-session-per-day rule stays. A visit already going on is never locked out. Every booking, move, cancel and change of supervisor is written to the history in `data/schedule.json` (Europe/Istanbul times; participant codes only), which is deleted with the participant's data. `CBT_SCHEDULE_LOCK=off` switches the lock off (for trying the site alone, and in most tests).

## The team's availability and «My sessions» (11 Dec 2026)

**Availability** (a sub-tab of Sessions, `availability.html`, `server/availability.py`): each team member adds the windows when they can supervise, a day and a stretch of time (Turkey time), and removes their own (an ADMIN anyone's). A window with sessions booked in it can be removed: those sessions keep their supervisor.

**My sessions** (`my-sessions.html`): a participant whose session is not open now goes there after their code (`/api/login` answers `sessions` and sets the `cbt_plan` cookie). They see their three sessions and book each from the team's free times: a start every full hour of a window that leaves a whole hour, at least 2 hours ahead; one session a day, in order (1, 2, 3). A booked session can be moved until 2 hours before it. The owner of the window supervises the session (of two people free then, the one with fewer upcoming sessions) and gets a letter (booked / moved / moved away); one team member supervises at most one session an hour. The participant sees the supervisor's first name. When a session's time has come, «Start session» opens the same door as the code (waiting to be let in). In the Schedule these slots say «booked by the participant». `CBT_PARTICIPANT_PAGE=off` keeps the old door (the tests do). The page is in the session's language (EN, TR, RU: `plan.*` in `web/lang/`).

## «I want to take part» (the Participate page)

OFF until `CBT_APPLY_OPEN=1` (after the ethics committee approves; decision of 3 Dec 2026). Three screens: the mascot asks what to call the person (kept in the browser until the form is sent), the form (the sign-up fields of the proposal §5.4 and those added on 3 Dec: study, email, language, country, age, gender, occupation and field of study, AI chatbot use, knowledge of CBT, earlier pilot), the information text with two separate ticks (read; explicit consent), and a thank-you: the team writes by email, no code is given. Under 18: nothing is kept. Stored in `data/applications.csv` on our server only; only an ADMIN sees it on `applications.html` (mark «written to», delete). `python -m server.applications count | delete <email>`. The information text is a draft in English (`apply.info` in `web/lang/en.js`, version `INFORMATION_TEXT_VERSION` in `server/applications.py`); change the version whenever the text changes.
