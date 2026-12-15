# Intuition prompt v3 (the emotion classifier): where it comes from

- **Decision (Dinara, 12 Dec 2026):** the helper that chooses the face is called **Intuition**. Besides the faces it now tells whether the conversation is over: the participant said goodbye and the persona said goodbye back, asking nothing more (Dinara: the participant's goodbye decides, not the persona's), so that the site can close the session without one more model call. Later it may also suggest phrases from the phrase bank.
- **Written 12 Dec 2026 from v2:** the expressions and the sentence-by-sentence faces are unchanged; one field is added, `closing`.

## How the server uses it

`server/emotion.py` asks for `closing` with the faces. `server/main.py` uses it only near the end of a session (after the tracker's summing-up step, or from minute 17 on) and never after a safety flag, a «check this session» alert, a pause for a human, or a reply that ends with a question. Each closing is written to the session's events («ended_by_intuition», with Intuition's reason).
