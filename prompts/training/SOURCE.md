# Training prompts H / M / L: where they come from

- **Source:** the Google Doc «Training prompts H-M-L (draft)» in Aigerim's workspace, as it was on 27 Nov 2026.
- **How it was made:** the doc was exported as plain text on 27 Nov 2026 and cut at its own markers (`=== prompt_H START ===` … `=== prompt_H END ===`, the same for M and L). Nothing was reworded: every file is an exact slice of the export.
- **Status: a snapshot of a draft, not frozen.** The doc is marked «draft for review». When the project lead freezes it, `VERSION` gets its final name and the files are never edited again.

## Files

| File | What it is |
|---|---|
| `prompt_H.txt` | The complete prompt for a high-quality conversation |
| `prompt_M.txt` | The complete prompt for a medium-quality conversation |
| `prompt_L.txt` | The complete prompt for a low-quality conversation |

Each prompt is complete and goes to the model as it is: English only, no persona, no slots. They are used for conversation IDs that start with `TRAINING` or `REF`; the last letter of the ID (H, M, L) chooses the file.

In the doc, `<safety>`, `<time_rules>`, the conversation rules and the out-of-scope rules are the same in all three; `<role>` and `<session>` differ. The cut was checked for this: `<safety>` and `<time_rules>` are identical in the three files.

These files are for the team only. A rater must never see which prompt made a transcript.
