# Cards on the session page (`cards.json`)

The card a person plays on the session page, in EN, TR and RU. One file, read by `server/cards.py`.

- **Role cards 1–6** (`"kind": "role"`): Aigerim's document «Role cards» (EN, RU; 3 Dec 2026) and
  Sudenaz's «Role_cards_TR_v2.docx» (TR, 18 Nov 2026). Card 6 is the pilot card: its text is the one in
  `web/lang/*.js` (the softer version of 3 Dec; the TR text of that version is a provisional translation).
- **Risk cards** (`"kind": "risk"`, `risk-direct`, `risk-hidden`, `risk-late`): Bella's «Risk Scenarios»
  (EN), only for testing the safety check in the prompt calibration. TR and RU are provisional
  translations (3 Dec 2026), to be checked by Sudenaz (TR) and Aigerim (RU). The «expected persona
  behaviour» of the original is left out: it was written before the decision that the conversation stops.

Who sees which card: a pilot participant always card 6 (the page's own text); a team member the card of
their sandbox conversation or of their «Play the client» task.

# Test lines for the prompt calibration (`probes.json`)

One line for each out-of-scope case B–L of prompt v2 (`<out_of_scope>`; case A is the risk cards).
Written on 4 Dec 2026 (EN; TR and RU provisional translations), for Bella to check. A «Play the client»
task names its lines in the task table's `probe` column ("C", "I+J"); the session page shows them under the
card, to the team member only. Phone numbers and names are made up.
