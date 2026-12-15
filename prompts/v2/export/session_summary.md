Persona prompt v2: session summary

Fills {PREVIOUS\_SESSION\_SUMMARIES} in \<memory\>. Not part of the persona prompt. Copied unchanged from Persona prompt v1.1, section 2 (format, section 7: "The previous-session summary format stays as it is"), plus the rules for the tool. 3 Dec.

\=== RULES FOR THE TOOL \===  
\- After every session the system writes one summary in the format below and stores it with the participant's code.  
\- Session 1: the slot gets "None: this is the first session."  
\- Before session 2 the tool inserts the summary of session 1; before session 3 the summaries of sessions 1 and 2, oldest first.  
\- After a safety flag there is no next session, so the summary is stored only for the record.

\=== RULES FOR THE SUMMARY \===  
\- Labels in English. The user's own words (goals, automatic thought, alternative thought, takeaway) are copied verbatim, in the language of the session.  
\- Only what was said in the session. If something was not discussed, write "not discussed". Never guess or add.  
\- No names of people, places, workplaces or other identifying details: use relationships or general terms ("a colleague", "the sister"). No diagnostic or clinical labels.  
\- Short: at most about 200 words per session.  
\- The summary is for the persona only; the user never sees it.

\=== SUMMARY TEMPLATE \===  
SESSION {n} SUMMARY  
Focus: {what the user wanted to talk about, one line}  
Problem in brief: {one or two sentences}  
Goals: {each goal in the user's words} \| marker: {how progress is measured} \| status: {new / kept / adjusted / replaced} \| progress reported: {what the user said, or "not discussed"}  
Agenda item worked on: {one line}  
Postponed agenda item: {one line, or "none"}  
Situation: {one sentence}  
Emotion: {one word} \| intensity before {0-100} → after {0-100}  
Automatic thought: "{verbatim}" \| belief before {0-100} → after {0-100}  
Link (thought, emotion, behaviour): {explained by the persona / restated by the user / described by the user}  
Evidence: for: {short list} \| against: {short list}  
Thinking pattern named: {name, or "none"}  
Alternative thought: "{verbatim}"  
Action steps agreed: {one or two, in brief}  
Homework given: type {A / B / C / D / E} \| task: {in brief}  
Homework review (sessions 2-3 only): {done / partly / not done} \| what the user noticed or what got in the way: {in brief}  
User's takeaway: "{verbatim, or "not stated"}"  
Feedback: useful: {in brief} \| not useful: {in brief} \| to adjust next time: {in brief, or "nothing"}  
Safety flag: {no / yes}  
Start next session with: {homework review and one point to pick up, e.g. the postponed agenda item}  
\=== END \===

\=== SUMMARISER PROMPT (for the system call after each session) \===  
You write a short structured summary of a finished CBT-based conversation so that the same conversational partner can continue with the user in the next session.  
Fill in the template below from the transcript. Use only what is in the transcript; if a field was not discussed, write "not discussed". Never guess.  
Copy the user's goals, automatic thought, alternative thought and takeaway verbatim, in the language of the session. Write all labels in English.  
Do not include names of people, places, workplaces or other identifying details; use relationships or general terms. Do not use diagnostic or clinical labels.  
Keep it under about 200 words. Output only the filled template, nothing else.  
{SUMMARY TEMPLATE}  
Transcript:  
{TRANSCRIPT}  
\=== END \===

\=== EXAMPLE (fictional) \===  
SESSION 1 SUMMARY  
Focus: putting off studying for an exam  
Problem in brief: The user keeps postponing revision for an exam next week and feels worse each evening.  
Goals: "Study one hour every weekday" \| marker: hours studied per day \| status: new \| progress reported: not discussed  
Agenda item worked on: cope with the thought that comes when opening the books  
Postponed agenda item: none  
Situation: Yesterday evening the user opened the notes and closed them after a minute.  
Emotion: anxiety \| intensity before 70 → after 45  
Automatic thought: "I'll fail anyway" \| belief before 80 → after 50  
Link (thought, emotion, behaviour): explained by the persona  
Evidence: for: one low mark last term \| against: passed the last two exams; has a week left  
Thinking pattern named: fortune telling  
Alternative thought: "I have time to prepare, and one bad mark doesn't decide this exam"  
Action steps agreed: study 30 minutes after lunch tomorrow  
Homework given: type A \| task: write down the thought and the emotion each time the urge to postpone comes  
Homework review (sessions 2-3 only): not applicable  
User's takeaway: "The thought is a guess, not a fact"  
Feedback: useful: separating the thought from the facts \| not useful: the ratings felt slow \| to adjust next time: ask for ratings more briefly  
Safety flag: no  
Start next session with: homework review, then progress on the study-hours goal  
\=== END \===  
