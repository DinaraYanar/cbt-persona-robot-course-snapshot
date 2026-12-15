# Personas for a CBT-Informed Social Robot: Effects of Character and Perceived Gender

AID 466 Human-Robot Interaction, Hacettepe University, Fall 2026 · Group 2.
Dinara Aliyeva, Mert Kadakal, Sudenaz Şahan, with Aigerim Zholdaskali and Mohrabil Abdo (Social Sciences University
of Ankara). Supervisor: Asst. Prof. Dr. Özgür Erkent.

An on-screen social robot (a hand-drawn 2D avatar with a voice) leads a short conversation built on one CBT technique,
cognitive restructuring. The persona's character (Explorer, Supporter, Guide) and perceived gender (female, male,
androgynous) vary between sessions; participants rate perceived empathy (CARE), personality (TIPI),
femininity / masculinity and discomfort (RoSAS). The pilot ran on cbtpersonarobot.com, 11-15 December 2026.

> **This repository is a snapshot.** It holds the project's code as of 15 December 2026, published in one commit
> without its development history; the history stays in the team's private repository. It holds **no participant
> data**: no conversation transcripts, questionnaire answers, ratings, logs, codes or names, and no API keys.

## Where to find what

| Course deliverable | Where |
|---|---|
| **ROS 2 nodes** (STT, LLM persona, TTS, avatar, safety filter, logger) | `ros_ws/src/cbt_robot_bridge/` (ROS 2 Jazzy, Python, `rclpy`) |
| **Persona prompt configs** | `prompts/` and `llm_core/protocol_config.json` |
| **Analysis scripts** | `analysis/pilot_summary.py` (the pilot's numbers), `server/export.py` (the data export the analysis reads) |
| The study website and server | `server/` (FastAPI), `web/` (participant and team pages) |
| Server setup | `deploy/` |

### ROS 2 nodes (`ros_ws/src/cbt_robot_bridge/cbt_robot_bridge/`)

The pipeline `launch/cbt_pipeline.launch.py` starts eight nodes; the topics follow the project's system diagram.

| Node | Does | Main topics |
|---|---|---|
| `audio_capture_stt_node` | speech or typed text in, one turn out (faster-whisper) | `/user/audio_file`, `/user/text_input` → `/user/interaction_input` |
| `safety_filter_node` | checks every message and every reply before it is shown (Warden + a moderation model); a high risk stops the session | `/user/interaction_input`, `/persona/reply_draft` → `/safety/alert` |
| `cbt_persona_llm_node` | the persona (an LLM with the persona prompt), the CBT steps on time, the emotion of the reply | → `/persona/reply_draft`, `/llm/response`, `/avatar/emotion_tag` |
| `tts_synthesis_node` | the persona's voice | `/llm/response` → `/audio/playback_status` |
| `avatar_display_node` | the face for each emotion | `/avatar/emotion_tag` → `/avatar/render_status` |
| `avatar_movement_node` | blinking, nods, listening | → `/avatar/movement` |
| `session_memory_node` | the summary for the next session, the in-session ratings | → `/session/summary`, `/session/ratings` |
| `session_logger_node` | one log of every topic, per session | all of the above |

In the pilot itself the website's server did these steps, and two nodes on the server, `bridge_node` and
`avatar_node` (`launch/cbt_pilot.launch.py`), chose the face of every reply. `demo/run_demo_windows.sh` runs the
whole pipeline with `rqt_graph` on a Windows laptop (WSL).

### Persona prompt configs (`prompts/`)

- `v1/`, `v2/`: the persona prompt: one template, plus the character (`characters/EXP|SUP|GUI`), the language
  (`languages/EN|TR|RU`) and the name (`names/<language>_<F|M|X>`) of each condition.
- `monitor/`: the safety check (Warden); `emotion/`: the face's emotion (Intuition); `tracker/`: the CBT steps on
  time; `ratings/`: reading the in-session ratings; `training/`, `cards/`: practice material and role cards.
- Every folder has a `SOURCE.md` (where the text comes from, what changed and why) and versioned ones a `VERSION`.

## Running it

Copy `.env.example` to `.env` and fill in your own keys (never commit `.env`). The server: see `server/README.md`
and `deploy/README.md`. The ROS package: build it with the project's Python (`python -m colcon build
--packages-select cbt_robot_bridge`), then see `ros_ws/src/cbt_robot_bridge/README.md`. Tests: `python -m pytest
server/tests` and `ros_ws/src/cbt_robot_bridge/test`.

## Data and privacy

All research data stay on the team's own server in Türkiye and are deleted by 31 May 2027 at the latest, as the
participants' consent says. Nothing in this repository was taken from a participant.
