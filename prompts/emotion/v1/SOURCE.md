# Emotion classifier prompt v1: where it comes from

- **Decisions (Dinara, 1–2 Dec 2026):** the face's emotion comes from a separate classifier call on each reply, not from a tag in the persona prompt (1 Dec). The expressions: **neutral, attentive, empathic, thoughtful, warm** (2 Dec), and **concerned** (2 Dec, later the same day): care about the person's wellbeing or safety, apart from «empathic» (a hard feeling acknowledged). **thinking** is not chosen here: the server shows it while the participant waits for a reply.
- **Written 2 Dec 2026**, from those decisions. The four expressions of the proposal (§5.2: neutral, attentive, empathic, thoughtful) and «warm» for greetings, praise and closing. The rule «never anger, fear, disgust, never a judgement of the person» follows the reasoning of 2 Dec: the face shows how the persona relates to the person, not what a human would feel.
- **The same prompt for every persona and condition:** it gets no persona name, character or gender, so it cannot be a confound.
- A change goes into a new folder (`v2/`), as with the other prompts.

## How the server uses it

`server/emotion.py`. The model (Claude Haiku, the same as the safety monitor) reads:

```
LAST MESSAGE: …
REPLY: …
```

and answers in a fixed JSON shape: `{"emotion": one of the five, "reason": "…"}`. It runs at the same time as the safety check of the reply. Any failure gives «neutral» and a line in the team's problem list.
