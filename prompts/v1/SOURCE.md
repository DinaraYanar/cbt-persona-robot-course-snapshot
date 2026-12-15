# Prompt set v1: where it comes from

- **Source:** the Google Doc «Persona prompt v1 — assembly by conversation ID (draft)» in Aigerim's workspace, as last edited on 24 Nov 2026.
- **How it was made:** the doc was exported as plain text on 26 Nov 2026 and cut into files on 27 Nov 2026 at its own markers (`=== TEMPLATE START ===`, `=== CHARACTER: … ===`, `=== LANGUAGE: … ===`, `=== NAME_BLOCK: … ===`, `=== END ===`). Nothing was reworded: every file is an exact slice of the export.
- **Status: frozen on 27 Nov 2026** (decision of the project lead). The files in this folder are never edited again. A later change in the doc goes into a new folder (`v2/`).

## Files

| File | What it is |
|---|---|
| `template.txt` | The whole prompt with six slots: `{PERSONA_NAME}`, `{SESSION_NUMBER}`, `{NAME_BLOCK}`, `{PREVIOUS_SESSION_SUMMARIES}`, `{CHARACTER}`, `{LANGUAGE}` |
| `characters/EXP.txt`, `SUP.txt`, `GUI.txt` | Fills `{CHARACTER}`: Explorer, Supporter, Guide |
| `languages/TR.txt`, `EN.txt`, `RU.txt` | Fills `{LANGUAGE}` |
| `names/<LANG>_<F|M|X>.txt` | Fills `{NAME_BLOCK}`; nine files |
| `session_summary_section.txt` | Section 2 of the doc, whole: the rules, the template and the summariser prompt for the summary of a finished session, which fills `{PREVIOUS_SESSION_SUMMARIES}`. In session 1 the slot gets: `None: this is the first session.` |

## Persona names (`{PERSONA_NAME}`), as written in the doc

| | Female | Male | Androgynous |
|---|---|---|---|
| TR | Elif | Evren | Deniz |
| EN | Eliza | Talos | River |
| RU | Aya | Arman | Nur |

The Russian names are in Latin letters in the doc. On the page they are shown in Cyrillic (Айя, Арман, Нур); the prompt and the page must agree before the pilot.
