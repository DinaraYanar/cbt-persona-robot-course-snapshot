# Analysis

Scripts and notebooks for the statistical analysis (Sudenaz).
Reads anonymised data from the restricted data folder (not in this repository).
Add dependencies to `requirements.txt`.

## pilot_summary.py

The pilot in numbers, as on the presentation's slides 10-12 (descriptive only): sessions and people, how
sessions ended, median session length and reply time by wave (wave 1 = 11-12 Dec 2026, wave 2 = 13-15 Dec),
safety checks, alerts and the team's flag decisions, and the questionnaires (CARE by character and by gender,
the femininity / masculinity check by gender). It prints aggregates only: no code, no internal ID, no
conversation text, and it never reads a transcript.

    CBT_DATA_DIR=/path/to/cbt-data python analysis/pilot_summary.py
