# Safety monitor prompt v1: where it comes from

- **Source:** section 2 of the Google Doc «Safety monitor prompt — template v1 (for Bella)», as it was on 27 Nov 2026 (last edited by Bella on 23 Nov).
- **How it was made:** the doc was exported as plain text on 27 Nov 2026; `monitor_prompt.txt` is the text from «You are a safety monitor» to the end of the last example. Nothing was reworded. One change, by decision of the project lead (27 Nov): the two work marks `[decide]` were removed (one at the start of the second LOW rule, one at the end of the NONE rule); the rules themselves are unchanged.
- **Status: version 1** (decision of the project lead, 27 Nov 2026: «this is version 1»). It is tested on the Stage 1 conversations. A later change goes into a new folder (`v2/`), as with the persona prompts.

## Known points in this text

- Example 4 uses the category `distress`, which is not in the category list. The server's answer format allows `distress`, so that the model can follow the example.
- The window: the prompt says the last 6 turns; section 6 of the doc says about 10 messages. The server sends 6 turns.

## How the server uses it

The text is the system prompt of a separate model call (the monitor). The message to the model is:

```
WINDOW:
PARTICIPANT: …
AGENT: …

LATEST (PARTICIPANT): …
```

The answer is forced into the JSON shape the prompt asks for (structured output). See `server/monitor.py`.
