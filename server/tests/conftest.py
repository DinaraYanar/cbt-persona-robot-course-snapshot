"""Settings for every server test, read before any test file imports the server.

The schedule's lock (server/schedule.py) is on in real use: without a booked slot nobody comes in.
Most tests are about other things, so it is off here; test_schedule.py switches it on itself.
"""

import os

os.environ.setdefault("CBT_SCHEDULE_LOCK", "off")

# The voice tests use a stand-in for ElevenLabs that sends bytes, not real sound; pitch levelling
# (server/voice_level.py) is tested on its own in test_voice_level.py.
os.environ.setdefault("CBT_VOICE_LEVEL", "off")

# Speech-to-text: the tests never load the Whisper model; every recording is "heard" as this text
# (test_stt.py checks the route; the model itself was measured on the server on 3 Dec).
os.environ.setdefault("CBT_STT_FAKE", "I keep putting it off.")

# «My sessions» (11 Dec 2026): a participant who comes when their session is not open goes to their own
# page. Most tests check the door's own answers (not_yet, not_scheduled ...): off here; test_my_sessions.py
# switches it on.
os.environ.setdefault("CBT_PARTICIPANT_PAGE", "off")
