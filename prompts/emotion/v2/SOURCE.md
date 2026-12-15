# Emotion classifier prompt v2: where it comes from

- **Decision (Dinara, 10 Dec 2026):** the persona's reply appears word by word, and the face may change between sentences, not only once per reply. Each face stays at least 1.5 s on the page, and equal neighbours are joined.
- **Written 10 Dec 2026 from v1:** the same six expressions with the same meanings, the same rule «never anger, fear, disgust, never a judgement of the person», and the same prompt for every persona and condition (no name, character or gender).
- **What is new:** the reply comes split into numbered sentences; the model gives one expression for the whole reply (`emotion`, as in v1: the team's logs and the robot keep it) and one per sentence (`sentences`). A sentence without a move of its own keeps the expression before it, and few changes are preferred.

## How the server uses it

`server/emotion.py` splits the reply into sentences by the same rule as the session page (a word ending in `.` `!` `?` `…`, closing quotes and brackets allowed after it). If the list does not have one entry per sentence, the whole reply gets `emotion`. Any failure gives «neutral» and a line in the team's problem list, as in v1.
