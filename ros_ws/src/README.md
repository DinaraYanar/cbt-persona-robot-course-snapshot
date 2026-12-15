# ROS 2 Packages (`ros_ws/src/`)

ROS 2 Jazzy (Ubuntu 24.04, as on the server and in WSL) workspace connecting to the CBT Persona server (`server/main.py`).

## Package: `cbt_robot_bridge`

### 0. The pilot on the server (`cbt_pilot.launch.py`, `config/pilot_params.yaml`)
The site runs with `CBT_FACE=robot`. For every reply the site sends an `emotion` event; `bridge_node`
publishes it on `/cbt/session_event`; `avatar_node` (`set_faces: true`) decides the face and publishes
`{"session", "turn", "face"}` on `/cbt/robot_face`; `bridge_node` posts it to `POST /api/robot/face`.
All concurrent sessions are followed (`single_session_lock: false`). If ROS does not answer within 2 s,
the site sets the same face itself. Installed as the `cbt-ros` service: see `deploy/README.md`.

### 1. Server-Authoritative Robot Flow (`cbt_server_robot.launch.py`)
Use this launch when `server/main.py` is the single source of truth for login, admission, consent, LLM, safety checks, microphone/voice permissions, and research logs:

- `server_session_node` (`config/server_robot_params.yaml`) — authenticates via `POST /api/login` using an ephemeral participant code (`CBT_PARTICIPANT_CODE` env var popped at startup or interactive masked prompt; never stored in YAML, parameters, logs, or topics), keeps the `cbt_visit` cookie strictly in an in-memory `CookieJar`, and:
  - Polls `GET /api/participant/status` (`waiting` / `admitted`) and `GET /api/participant/session` (`needs_consent`, `voice`, `mic`, `face`, `language`).
  - Blocks message sending while `needs_consent` is true (never auto-accepts consent).
  - Captures microphone audio only when `mic: true`, posts WAV bytes to `POST /api/participant/transcribe`, and submits non-empty text (<= 4000 chars) directly to `POST /api/participant/message` without publishing personal messages to ROS topics.
  - Polls `GET /api/participant/updates` for `paused`, `stopped`, `resumed`, team message counts, and deferred `face` updates.
  - Downloads and plays `GET /api/participant/voice/{index}` MP3 audio when permitted (`voice != null`) without duplicating local TTS.
  - Publishes sanitized outputs to `/cbt/session_event`, `/llm/response` (JSON with `server_voice_handled: true`), `/avatar/emotion_tag`, and `/audio/playback_status`.
- `avatar_display_node` — subscribes to `/avatar/emotion_tag` and `/llm/response` (JSON or plain text), renders the 2D avatar, and publishes `/avatar/render_status`.
- **Disabled in this flow:** `cbt_persona_llm_node`, `safety_filter_node`, `audio_capture_stt_node`, `tts_synthesis_node`, `session_logger_node`, and `bridge_node` are NOT launched so no second LLM/safety session, duplicate TTS, or ROS-side personal message logging occurs.

### 2. Legacy Robot Events Bridge (`cbt_robot.launch.py`)
- `bridge_node` — polls `GET http://127.0.0.1:8000/api/robot/events` and publishes:
  - `/cbt/session_event` (`std_msgs/String`, JSON)
  - `/llm/response` (`std_msgs/String`, JSON by default via `reply_format: "json"`, or `"text"` for legacy consumers)
  - `/avatar/emotion_tag` (`std_msgs/String`, `thinking` / `neutral` / `attentive` / `empathic` / `concerned` / `thoughtful` / `warm`)
  - Optionally listens to `/cbt/robot_face` and posts to `POST /api/robot/face` when `face_mode: "robot"`.
- `avatar_node` — subscribes to `/avatar/emotion_tag` and `/llm/response` (JSON or plain text), tracks expression state, and publishes `/avatar/render_status`.
- **Single-session limitation:** `/api/robot/events` is shared across all active sessions on the server and `/api/participant/*` does not expose `visit.public_id`. `bridge_node` enforces `single_session_lock: true` (or `target_session`) so events from another concurrent session are ignored rather than misrouted. Multi-session `/api/robot/events` or `CBT_FACE=robot` routing requires a server change.

### 3. Standalone Local Pipeline (`cbt_pipeline.launch.py`)
Preserved unchanged for offline/standalone local testing (`audio_capture_stt_node`, `safety_filter_node`, `cbt_persona_llm_node`, `tts_synthesis_node`, `avatar_display_node`, `session_logger_node`).

## Build & Run (WSL Ubuntu 24.04)

```bash
source /opt/ros/jazzy/setup.bash
cd ros_ws
colcon build --packages-select cbt_robot_bridge
source install/setup.bash

# Server-authoritative robot flow (supply participant code ephemerally at runtime):
CBT_PARTICIPANT_CODE="YOUR_CODE" ros2 launch cbt_robot_bridge cbt_server_robot.launch.py

# Legacy /api/robot/events bridge:
ros2 launch cbt_robot_bridge cbt_robot.launch.py

# Standalone local pipeline:
ros2 launch cbt_robot_bridge cbt_pipeline.launch.py
```

## Run Unit Tests (Mock HTTP Server + Cookie Jar)

```bash
cd ros_ws/src/cbt_robot_bridge
python3 -m pytest -q test
```
