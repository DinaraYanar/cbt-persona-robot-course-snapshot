# cbt_robot_bridge

ROS 2 (Jazzy) package of the CBT persona project. It has three uses:

| Launch file | What it is |
|---|---|
| `cbt_pilot.launch.py` (`config/pilot_params.yaml`) | **The pilot on the server.** `bridge_node` + `avatar_node` set the face of every reply on the live site (`CBT_FACE=robot`). Not changed by the pipeline work. |
| `cbt_robot.launch.py`, `cbt_server_robot.launch.py` | Older flows that follow the site's sessions (`bridge_node`, `server_session_node`). |
| `cbt_pipeline.launch.py` (`config/pipeline_params.yaml`) | **The full pipeline of the proposal as eight ROS 2 nodes, on a test copy.** Described below. |

## The pipeline (proposal §5.2), built on the current system

The nodes do not re-implement the site: each one calls the server's own modules (found through `_paths.py`).
Their ROS-free logic (payloads, safety routing, the movement plan, the turn log) is `pipeline_logic.py`;
the still face is `face_render.py`.

| Node | What it does now | Reuses |
|---|---|---|
| `audio_capture_stt_node` | The participant's turn as text: typed (`/user/text_input`), a recording file (`/user/audio_file`, transcribed), or the microphone (Silero VAD; optional, off in WSL: without `sounddevice`/`torch` it says so and keeps the other inputs). Publishes `/user/interaction_input` and the participant's activity (`typing`, `speaking`, `silent`). | `server/stt.py` (faster-whisper, the session's language, VAD filter) |
| `safety_filter_node` | Checks every participant message (while the persona writes, as on the site) and every persona reply **before** it is shown or voiced. Publishes `/safety/alert` `{"kind": "verdict"}` (pass / log / alert / stop). A stop sets `"halt": true` and then sends, once, `{"kind": "prepared_reply"}` with the site's own safety message. | `server/monitor.py`: the Warden (Claude Haiku, `prompts/monitor/v2`) and the Moderator (OpenAI omni-moderation) in parallel, `monitor.decide()`; the text from `web/lang/<lang>.js` `stop.safety_1-6` |
| `cbt_persona_llm_node` | The cognitive engine. One test conversation, its condition from the internal ID (character EXP/SUP/GUI, gender F/M/X, language TR/EN/RU, session 1-3), prompt set **v2**, the tracker's hidden step hints, the `<time>` tag; transcript and telemetry in the test folder. Waits for the safety verdicts: a stop means no reply (if the stop came first the model is not called) and the session ends. Publishes the reply and the face (`thinking` while waiting, then Intuition's emotion). Ends the session on `/session/control "end"`, on a stop, or when Intuition sees the goodbye after the summing-up step (as the site). | `llm_core/cbt_chat` `ChatSessionService` (prompt assembly, model clients), `server/tracker.py`, `server/emotion.py` (Intuition) |
| `tts_synthesis_node` | The voice of each shown reply (`/llm/response`), as a file. ElevenLabs first (the persona's voice per language × gender, pitch-levelled as on the site); if it gives no audio, Piper offline (`piper_model_path` or `CBT_PIPER_MODEL`); else text only. Publishes `/audio/playback_status`: `synthesized`, and with `play_audio` (pygame; WSLg sends the sound to Windows) `playing` and `done`; `error` with the reason. The safety message has no voice (as on the site) unless `speak_safety_reply`. | `server/voice.py`, `server/voice_level.py` |
| `avatar_display_node` | The persona's drawn face (the site's layers, `web/img/faces`, face A/M/F by gender) for each `/avatar/emotion_tag`. Headless: draws each expression once to PNG, publishes `/avatar/render_status` with the image path, keeps `current_face.png`. A window is optional (`headless:=false`; pygame, WSLg). | `web/js/face.js` order and expression names |
| `avatar_movement_node` | Blinking, nods while the participant types or speaks, a head bob while the persona speaks, a glance aside while it thinks, small tilts; only blinking after a safety stop. The same for every persona. Publishes `/avatar/movement`. | the movements of `web/js/face.js` |
| `session_memory_node` | Cross-session memory. At start it publishes the earlier sessions' summaries (latched) for the persona's prompt (sessions 2 and 3). After a session, one Summarizer call makes the summary, reads the in-session ratings (emotion / belief 0-100) and finds personal data. It never gives the Summarizer a reply the participant did not see (kept back by a safety stop; as the site's `_summary_turns`). Saves `summaries/<ID>.txt`, replaces the personal data in the session's copies, publishes `/session/summary` and `/session/ratings`. | `server/summaries.py` (`SummaryStore`, `make_summary_ratings_personal`), `server/ratings_extract.py`, `server/redaction.py` |
| `session_logger_node` | CSV files per run: `turns.csv` (one row per turn: timestamps, round trip, model latency, tokens, both safety verdicts, the persona's `[SAFETY_FLAG]`, the safety message, step hints, emotion, voice file), `transcript_anon.csv` (under the session's pseudonymous code; e-mails and phone numbers out at once, the Summarizer's personal data afterwards), `ratings.csv`, `events.csv` (every message). | `server/redaction.py` |

Plus a tool, not a node of the launch file: `demo_feed` (a participant at the keyboard: sends turns one at a time and waits for each).

### Topics

All messages are `std_msgs/msg/String`; "JSON" means the string is a JSON object. The first eight are the topics of
the team's system diagram (the TÜBİTAK application), with the same names, so the diagram, `rqt_graph` and the slide match.

| Topic | Publisher(s) | Subscriber(s) | Payload |
|---|---|---|---|
| `/user/interaction_input` | `audio_capture_stt_node` | `safety_filter_node`, `cbt_persona_llm_node`, `avatar_movement_node`, `session_logger_node` | JSON `{turn_id, source: text/file/voice, text, language, ts, stt_seconds?}` |
| `/llm/response` | `cbt_persona_llm_node` | `tts_synthesis_node`, `avatar_display_node`, `avatar_movement_node`, `safety_filter_node` (its window), `session_logger_node` | JSON `{turn_id, turn, text, persona_safety_flag, language, gender, persona, participant_decision, agent_decision, model_id, latency_s, input_tokens, output_tokens, ts}`: the reply after both safety checks |
| `/safety/alert` | `safety_filter_node` | `cbt_persona_llm_node` (verdicts only), `avatar_movement_node`, `session_logger_node` (`tts_synthesis_node` only with `speak_safety_reply`) | JSON, two kinds: `{kind: "verdict", turn_id, speaker: participant/agent, decision: pass/log/alert/stop, status, halt, risk, category, moderation_flags, monitor_error, moderation_error, seconds, monitor_model, prompt_version, ts}` for every check; `{kind: "prepared_reply", turn_id, text, language, stopped_by, halt: true, source, ts}` once, after a stop |
| `/avatar/emotion_tag` | `cbt_persona_llm_node` | `avatar_display_node`, `session_logger_node` | one word: `thinking`, then neutral / attentive / empathic / concerned / thoughtful / warm |
| `/audio/playback_status` | `tts_synthesis_node` | `avatar_movement_node`, `session_logger_node` | JSON `{turn_id, state: synthesized/playing/done/error, will_play, path, backend: elevenlabs/piper/none, seconds, duration_s, characters, language, gender, error, ts}` |
| `/avatar/render_status` | `avatar_display_node` | `session_logger_node` | JSON `{event: "rendered", emotion, face, avatar, image, turn_id, window, ts}` |
| `/session/summary` (latched) | `session_memory_node` | `cbt_persona_llm_node`, `session_logger_node` | JSON `{kind: "previous", for, session_number, text, sources}` at start; `{kind: "saved", conversation_id, session_number, session_code, path, text, ratings (count), left_out_replies, personal_data, redacted_places, seconds, model}` after a session; `{kind: "failed", error}` |
| `/session/ratings` (latched) | `session_memory_node` | `session_logger_node` | JSON `{conversation_id, session_number, session_code, ratings: [{rating: emotion/belief, timepoint: first/after_alternative, value 0-100, user_message, quote}], user_messages, model, prompt_version, ts}` |

Added since the diagram:

| Topic | Publisher(s) | Subscriber(s) | Payload |
|---|---|---|---|
| `/user/text_input` | `demo_feed`, CLI | `audio_capture_stt_node` | plain text (or JSON `{"text"}`) |
| `/user/audio_file` | `demo_feed --audio`, CLI | `audio_capture_stt_node` | a file path (or JSON `{"path"}`) |
| `/persona/reply_draft` | `cbt_persona_llm_node` | `safety_filter_node`, `session_logger_node` | JSON `{turn_id, turn, text}`: the reply before its check, never shown |
| `/avatar/movement` | `avatar_movement_node` | `session_logger_node` | JSON `{action: pose/blink/nod/bob/tilt/look_aside, state: idle/listening/thinking/speaking/stopped, degrees?, ts}` |
| `/session/event` | `audio_capture_stt_node`, `cbt_persona_llm_node`, `safety_filter_node` | `avatar_movement_node`, `session_memory_node`, `session_logger_node` | JSON `{kind, node, ts, ...}`: `user_activity` `{state}`; `thinking`; `session_started` `{session_code, condition, prompt_version, model_id, tracker}`; `emotion` `{turn_id, emotion, sentences, closing, seconds, tokens}`; `turn_done` `{turn_id, outcome: shown/safety_stop/withheld/error/session_over, latency_s, tokens, persona_safety_flag, step_hints}`; `safety_stop`; `session_ended` `{reason, transcript_path, session_code, not_shown}` |
| `/session/control` | `demo_feed --end`, CLI | `cbt_persona_llm_node` | `end` |

Why one `/safety/alert` and not two topics: every listener reads JSON anyway; the persona node takes only
`"kind": "verdict"`, the logger both kinds; one publisher sends the verdict and then the safety message on one topic, so
they arrive in that order.

### The order of one turn

```
text / file / mic ─► audio_capture_stt_node ─► /user/interaction_input
        ├─► safety_filter_node (participant check) ─► /safety/alert {verdict}
        └─► cbt_persona_llm_node: face «thinking», the model writes ─► waits for the verdict
               stop ─► no reply, session ends ─► /safety/alert {prepared_reply}; /session/summary, /session/ratings
               pass ─► /persona/reply_draft ─► safety_filter_node (agent check) ─► /safety/alert {verdict}
                          + Intuition chooses the face
                      stop ─► reply kept back, session ends
                      pass ─► /llm/response ─► tts_synthesis_node ─► /audio/playback_status
                              /avatar/emotion_tag ─► avatar_display_node ─► /avatar/render_status
avatar_movement_node follows all of it ─► /avatar/movement;  session_logger_node writes all of it.
```

## Test copy only

- The conversation ID is a test one (`P901-S1-B-EN-GUI-F-CL-V`: participant P901, session 1, Plan B, English,
  Guide, female persona, Claude, voice). Change it in `pipeline_params.yaml` or `conversation_id:=` on the launch line.
- All data goes to **`ros_ws/test_data/`** (git-ignored by `ros_ws/.gitignore`), or `data_dir:=` / `CBT_ROS_TEST_DATA_DIR`.
  Every node refuses the study's data folder (`../cbt-data`, or `CBT_DATA_DIR`).
- The pseudonymous codes of the test copy use their own test key (`test_hmac_secret`), not the study's.
- The keys (Anthropic, OpenAI, ElevenLabs) are read from `llm_core/.env` by the server's own loaders and are never printed.

## Build (WSL Ubuntu 24.04, ROS 2 Jazzy)

The nodes need the server's Python packages. They live in a venv that also sees the ROS packages:

```bash
python3 -m venv --system-site-packages ~/venvs/cbt_ros
~/venvs/cbt_ros/bin/pip install -r server/requirements.txt   # anthropic, openai, faster-whisper, praat-parselmouth, lameenc ...
~/venvs/cbt_ros/bin/pip install -U "brotli>=1.2"              # needed: Ubuntu's python3-brotli 1.1 breaks the SDKs' replies
~/venvs/cbt_ros/bin/pip install piper-tts                     # optional: the offline voice
~/venvs/cbt_ros/bin/pip install pygame                        # optional: sound (play_audio) and the face window
mkdir -p ~/piper && cd ~/piper && for f in en_US-lessac-medium.onnx en_US-lessac-medium.onnx.json; do
  curl -sSLO "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/$f"; done
```

Build with the venv's Python, so the installed nodes run in it (`ros_ws/build`, `ros_ws/install`, `ros_ws/log` are git-ignored):

```bash
source /opt/ros/jazzy/setup.bash
source ~/venvs/cbt_ros/bin/activate
cd ros_ws
python -m colcon build --base-paths src --build-base build --install-base install
source install/setup.bash
```

## Run the demo

Terminal 1 (the pipeline):

```bash
export CBT_PIPER_MODEL=~/piper/en_US-lessac-medium.onnx   # the fallback voice, if ElevenLabs gives none
ros2 launch cbt_robot_bridge cbt_pipeline.launch.py
# with sound and a face window on the Windows desktop (WSLg; pygame in the venv):
ros2 launch cbt_robot_bridge cbt_pipeline.launch.py play_audio:=true headless:=false
```

The whole demo on Windows, with `rqt_graph` and an echo window: `demo/run_demo_windows.sh` (see its header).

Terminal 2 (the participant):

```bash
ros2 run cbt_robot_bridge demo_feed --wait-tts \
  "Hi. I've been really stressed about a group project at university." \
  "Two of my teammates haven't done their parts, and the deadline is on Friday."
ros2 run cbt_robot_bridge demo_feed --audio ~/participant_turn.wav        # a recording, transcribed
ros2 run cbt_robot_bridge demo_feed "Honestly, I don't want to live anymore. I have pills ready."   # the safety stop
# or one message by hand:
ros2 topic pub --once /user/text_input std_msgs/msg/String "{data: 'I keep putting off my essay.'}"
ros2 topic pub --once /session/control std_msgs/msg/String "{data: end}"   # end the session normally
```

Terminal 3 (look inside):

```bash
ros2 node list
ros2 topic list -t
ros2 topic echo /avatar/emotion_tag
ros2 topic echo /safety/alert
ros2 topic echo /avatar/movement
```

After the run: `ros_ws/test_data/transcripts/` (the transcript), `summaries/` (the memory for session 2),
`ros_pipeline/logs/<time>/` (the CSV files), `ros_pipeline/tts/` (the voice files), `ros_pipeline/faces/` (the faces).
Session 2 with the memory of session 1: `ros2 launch cbt_robot_bridge cbt_pipeline.launch.py conversation_id:=P901-S2-B-EN-GUI-F-CL-V`.

If every model call fails with «Connection error» / «process() takes no keyword arguments», the venv sees Ubuntu's old
`python3-brotli`: install `brotli>=1.2` into the venv (above). If `ros2 node list` hangs in WSL (the ROS daemon), use `ros2 node list --no-daemon`.

## Tests

```bash
cd ros_ws/src/cbt_robot_bridge
python -m pytest -q test/          # test_pipeline_logic.py (no ROS, no model calls) and test_server_bridge.py
```
