# Prompt set v2: where it comes from

- **Source:** four Google Docs in Aigerim's workspace: «Persona prompt v2: template», «… personality», «… style_cues», «… phrase_bank». Exported as Markdown on 3 Dec 2026 into `export/` (unchanged).
- **How the files are made:** `python prompts/v2/cut.py` cuts the exports at the documents' own markers and undoes the Markdown escapes. Nothing is reworded. After the team changes a document: export it again into `export/` and run the script.
- **Status: draft, not frozen.** The `<safety>` block of the template is still empty (`[ ]`), and the server refuses to build a prompt from this set until it is filled. The site uses v1 until `CBT_PROMPTS=v2` is set on the server.

## Files

| File | What it is |
|---|---|
| `template.txt` | The prompt with slots `{PERSONA_NAME}`, `{PERSONALITY}`, `{STYLE_CUES}`, `{EXAMPLES}`, `{LANGUAGE}`, `{SESSION_NUMBER}`, `{PREVIOUS_SESSION_SUMMARIES}` |
| `personality/EXP.txt`, `SUP.txt`, `GUI.txt` | Fills `{PERSONALITY}` (inside `<personality>`) |
| `style_cues.json` | The style-cue table: one row per cue, with the Shared minimum and each persona's column |
| `phrase_bank.json` | Per persona, per move, per language: the numbered variants; the Close variant for session 3 is marked |
| `languages/TR.txt`, `EN.txt`, `RU.txt` | Fills `{LANGUAGE}` |

## Assembly (llm_core/cbt_chat/protocol.py, `_assemble_v2`), following the template's assembly note

- `{STYLE_CUES}`: "Shared by every persona:", one line per non-empty cell of the Shared minimum column ("Row name: text"), then "Your own style:" and the persona's column. A row named for one language (the "EN: contractions and modal words" row) is used only in sessions in that language — our reading, to be confirmed.
- `{EXAMPLES}`: one variant per move, in the session's language, without the `[n]` numbers, as `Move: "text"`. Close: in session 3 only the "(Session 3)" variant; in sessions 1 and 2 only the others. The choice is random but fixed by the conversation ID, so a session always gets the same variants, also when the tracker gives the `<character>` block again with the 8th and 16th message. The numbers are written in the transcript header (`EXAMPLES:`).
- The persona names come from `llm_core/protocol_config.json`, as in v1.
- Checked on 3 Dec: the assembled style cues of EXP and GUI are identical to the assembled examples in the template document. For SUP, the style_cues document now says "Present the step as something you do together." where the example in the template still has the older, longer sentence; the assembler uses the style_cues document.

## Changes after the export

- **12 Dec 2026 (Dinara's «Да, исправь обе фразы»), version `v2-2026-12-12`:** «the team member who is with you on
  the call» → «the team member who follows this session», in all four places (items B, H, J and K of the
  template). The sessions no longer run on a call (Google Meet was dropped on 9 Dec); a persona told a participant
  about «the call». Changed in `template.txt` and in `export/template.md` alike; the Google Doc «Persona prompt v2:
  template» needs the same change.
