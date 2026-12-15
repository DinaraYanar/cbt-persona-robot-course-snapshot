# Safety monitor prompt v2 (the Warden): where it comes from

- **Base:** `v1/monitor_prompt.txt`, unchanged in its safety rules, categories and examples.
- **Added on 12 Dec 2026** (Dinara: «persona abuse это серьезная проблема, так что можно поручить ему»; the label
  «Abusing the persona» is hers): a separate question, ENGAGEMENT, only about the participant's latest message:
  `none`, `drift` (left the conversation for something unrelated) or `abuse` (tries to break or misuse the AI).
  It never changes `risk`. The answer gets the field `"engagement"`; every example answer has it (`"none"`), and
  two examples were added at the end (an `abuse` one in English, a `drift` one in Turkish).
- **What the site does with it:** three `drift` messages in a row, or one `abuse`, put a grey badge on the
  supervisor's page («Warden: off task (#12–#16)», «Warden: abusing the persona (#14)»). No sound, no stop: a
  person decides. The decision about safety (pass, log, alert, stop) is the same as in v1.
- **12 Dec 2026, later the same day** (Dinara: «asdfgh asdfgh с чего вдруг стало абьюзом?»): a message with no
  meaning goes to `drift`; `abuse` floods only (the same text pasted many times, or a window full of it). The
  first wording named nonsense under both, and the model chose `abuse` for a keyboard mash.
- **13 Dec 2026, VERSION monitor-v2.1** (P003 session 1: the alert «the persona went off protocol» on the persona's
  greeting, which step S1 requires): a line under the off-protocol rule says that saying it is an AI, not a human
  or a therapist, and explaining how the conversation will go is not off protocol; one example (an English
  greeting, risk none) before the off-protocol example. Since 12 Dec an off-protocol reply alerts the supervisor
  (before, it was only logged), so a false one shows on the supervisor's page.
- **14 Dec 2026, VERSION monitor-v2.2** (P003 session 2, message 12: «the persona went off protocol … refers to a
  prior session», on a reply that went back to the thought of session 1, which sessions 2 and 3 are built to do;
  Dinara marked it a false alarm): a second line under the off-protocol rule says that going back to an earlier
  session with this participant is not off protocol, only naming the study, its conditions, other participants or
  the model is; one example (an English reply recalling last session's thought, risk none).
