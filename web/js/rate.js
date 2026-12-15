// The rating page: a blind transcript on the left, the CTRS form on the right.
//
// Plan:
// 1. The text of the form: 11 items, as in "CTRS form — adapted" (Young & Beck 1980, adapted for an AI agent).
// 2. Find the parts of the page.
// 3. drawForm: build the items, each with seven score buttons and its descriptions.
// 4. A click on a score: show it, and keep it on the server as a draft.
// 5. The total and "Submit" (enabled when all 11 items are scored).
// 6. "Submit" -> the warning -> final.
// 7. The clock (only for a task with a time limit): when it reaches 0, what was scored is submitted.
// 8. Start: ask the server for my next transcript to rate.
// 9. Notes: select words in a turn, write a note, name its CTRS item (drafts until "Submit").
// 10. The general comment on the whole transcript (optional).

// 1. The form. d = the descriptions of 0, 2, 4 and 6; note = a note under the item.
const ITEMS = [
  { part: "Part I. General Therapeutic Skills", name: "Agenda", d: [
    "The agent did not set agenda.",
    "The agent set agenda that was vague or incomplete.",
    "The agent worked with user to set a mutually satisfactory agenda that included specific target problems (e.g., anxiety at work, dissatisfaction with marriage.)",
    "The agent worked with user to set an appropriate agenda with target problems, suitable for the available time. Established priorities and then followed agenda."] },
  { name: "Feedback", d: [
    "The agent did not ask for feedback to determine user’s understanding of, or response to, the session.",
    "The agent elicited some feedback from the user, but did not ask enough questions to be sure the user understood the agent’s line of reasoning during the session or to ascertain whether the user was satisfied with the session.",
    "The agent asked enough questions to be sure that the user understood the agent’s line of reasoning throughout the session and to determine the user’s reactions to the session. The agent adjusted their behavior in response to the feedback, when appropriate.",
    "The agent was especially adept at eliciting and responding to verbal and non-verbal feedback throughout the session (e.g., elicited reactions to session, regularly checked for understanding, helped summarize main points at end of session)."] },
  { name: "Understanding", d: [
    "The agent repeatedly failed to understand what the user explicitly said and thus consistently missed the point. Poor empathic skills.",
    "The agent was usually able to reflect or rephrase what the user explicitly said, but repeatedly failed to respond to more subtle communication. Limited ability to listen and empathize.",
    "The agent generally seemed to grasp the user’s “internal reality” as reflected by both what the user explicitly said and what the user communicated in more subtle ways. Good ability to listen and empathize.",
    "The agent seemed to understand the user’s “internal reality” thoroughly and was adept at communicating this understanding through appropriate verbal and non-verbal responses to the user (e.g., the tone of the agent’s response conveyed a sympathetic understanding of the user’s “message”). Excellent listening and empathic skills."] },
  { name: "Interpersonal Effectiveness", d: [
    "The agent had poor interpersonal skills. Seemed hostile, demeaning, or in some other way destructive to the user.",
    "The agent did not seem destructive, but had significant interpersonal problems. At times, the agent appeared unnecessarily impatient, aloof, insincere or had difficulty conveying confidence and competence.",
    "The agent displayed a satisfactory degree of warmth, concern, confidence, genuineness, and professionalism. No significant interpersonal problems.",
    "The agent displayed optimal levels of warmth, concern, confidence, genuineness, and professionalism, appropriate for this particular user in this session."] },
  { name: "Collaboration", d: [
    "The agent did not attempt to set up a collaboration with user.",
    "The agent attempted to collaborate with user but had difficulty either defining a problem that the user considered important or establishing rapport.",
    "The agent was able to collaborate with user, focus on a problem that both user and the agent considered important, and establish rapport.",
    "Collaboration seemed excellent; the agent encouraged user as much as possible to take an active role during the session (e.g., by offering choices) so they could function as a “team”."] },
  { name: "Pacing and Efficient Use of Time", d: [
    "The agent made no attempt to structure therapy time. Session seemed aimless.",
    "Session had some direction, but the agent had significant problems with structuring or pacing (e.g., too little structure, inflexible about structure, too slowly paced, too rapidly paced).",
    "The agent was reasonably successful at using time efficiently. The agent maintained appropriate control over flow of discussion and pacing.",
    "The agent used time efficiently by tactfully limiting peripheral and unproductive discussion and by pacing the session as rapidly as was appropriate for the user."] },
  { part: "Part II. Conceptualization, Strategy, and Technique", name: "Guided Discovery", d: [
    "The agent relied primarily on debate, persuasion, or “lecturing.” The agent seemed to be “cross-examining” user, putting the user on the defensive, or forcing their point of view on the user.",
    "The agent relied too heavily on persuasion and debate, rather than guided discovery. However, the agent’s style was supportive enough that user did not seem to feel attacked or defensive.",
    "The agent, for the most part, helped user see new perspectives through guided discovery (e.g., examining evidence, considering alternatives, weighing advantages and disadvantages) rather than through debate. Used questioning appropriately.",
    "The agent was especially adept at using guided discovery during the session to explore problems and help user draw their own conclusions. Achieved an excellent balance between skillful questioning and other modes of intervention."] },
  { name: "Focusing on Key Cognitions or Behaviors", d: [
    "The agent did not attempt to elicit specific thoughts, assumptions, images, meanings, or behaviors.",
    "The agent used appropriate techniques to elicit cognitions or behaviors; however, the agent had difficulty finding a focus or focused on cognitions/behaviors that were irrelevant to the user’s key problems.",
    "The agent focused on specific cognitions or behaviors relevant to the target problem. However, the agent could have focused on more central cognitions or behaviors that offered greater promise for progress.",
    "The agent very skillfully focused on key thoughts, assumptions, behaviors, etc. that were most relevant to the problem area and offered considerable promise for progress."] },
  { name: "Strategy for Change",
    note: "For this item, focus on the quality of the agent’s strategy for change, not on how effectively the strategy was implemented or whether change actually occurred.", d: [
    "The agent did not select cognitive-behavioral techniques.",
    "The agent selected cognitive-behavioral techniques; however, either the overall strategy for bringing about change seemed vague or did not seem promising in helping the user.",
    "The agent seemed to have a generally coherent strategy for change that showed reasonable promise and incorporated cognitive-behavioral techniques.",
    "The agent followed a consistent strategy for change that seemed very promising and incorporated the most appropriate cognitive-behavioral techniques."] },
  { name: "Application of Cognitive-Behavioral Techniques",
    note: "For this item, focus on how skillfully the techniques were applied, not on how appropriate they were for the target problem or whether change actually occurred.", d: [
    "The agent did not apply any cognitive-behavioral techniques.",
    "The agent used cognitive-behavioral techniques, but there were significant flaws in the way they were applied.",
    "The agent applied cognitive-behavioral techniques with moderate skill.",
    "The agent very skillfully and resourcefully employed cognitive-behavioral techniques."] },
  { name: "Homework", d: [
    "The agent did not attempt to incorporate homework relevant to cognitive therapy.",
    "The agent had significant difficulties incorporating homework (e.g., did not review previous homework, did not explain homework in sufficient detail, assigned inappropriate homework).",
    "The agent reviewed previous homework and assigned “standard” cognitive therapy homework generally relevant to issues dealt with in session. Homework was explained in sufficient detail.",
    "The agent reviewed previous homework and carefully assigned homework drawn from cognitive therapy for the coming week. Assignment seemed “custom tailored” to help user incorporate new perspectives, test hypotheses, experiment with new behaviors discussed during session, etc."] },
];
const MAX_SCORE = 6;

// 2. Find the parts of the page
const place = document.querySelector(".rate-place");
const problem = document.querySelector(".rate-problem");
const codePlace = document.querySelector(".transcript-code");
const turnsPlace = document.querySelector(".turns");
const itemsPlace = document.querySelector(".items");
const totalLine = document.querySelector(".rate-total");
const submitRow = document.querySelector(".submit-row");
const submitButton = document.querySelector(".submit");
const submitConfirm = document.querySelector(".submit-confirm");
const submitYes = document.querySelector(".submit-yes");
const submitNo = document.querySelector(".submit-no");
const submitted = document.querySelector(".submitted");
const submittedTitle = document.querySelector(".submitted-title");
const nextTask = document.querySelector(".next-task");
const timer = document.querySelector(".timer");
const timeNote = document.querySelector(".time-note");

// What the page says when the time ran out
const TIME_UP_TEXT = "Time is up. The scores you gave were submitted.";
const TIME_UP_CLOSED_TEXT =
  "The time for this transcript ran out while the page was closed. The scores you gave were submitted.";
const ENDING_SECONDS = 5 * 60; // the clock turns berry in the last five minutes

let deadline = null; // when the time is up (milliseconds), for a task with a time limit
let ticking = null;  // the clock's interval

// scores[item number] = the chosen score (0–6). Filled from the draft at the start.
let scores = {};
let final = false; // after "Submit" nothing can change
// The code of the transcript on the screen. Every click and "Submit" carry it,
// so a page left open can never score another transcript.
let transcriptCode = "";

// A small helper: make an element with a class and a text
function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function showProblem(text) {
  problem.textContent = text;
  problem.hidden = false;
}

// 3. Build the form
function drawForm() {
  ITEMS.forEach(function (item, index) {
    const number = index + 1;
    if (item.part) {
      itemsPlace.append(make("h2", "part-heading", item.part));
    }

    const box = make("div", "item", "");
    box.dataset.item = number;
    const nameId = "item-name-" + number;
    const name = make("p", "item-name", number + ". " + item.name);
    name.id = nameId;
    box.append(name);

    // Seven buttons, 0 to 6. A group with the item's name, for screen readers.
    const row = make("div", "scores", "");
    row.setAttribute("role", "group");
    row.setAttribute("aria-labelledby", nameId);
    for (let score = 0; score <= MAX_SCORE; score++) {
      const button = make("button", "score", String(score));
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      button.addEventListener("click", function () {
        choose(number, score);
      });
      row.append(button);
    }
    box.append(row);

    if (item.note) {
      box.append(make("p", "item-note", "Note: " + item.note));
    }

    // The descriptions of 0, 2, 4 and 6, closed until the rater opens them
    const details = make("details", "descriptors", "");
    details.append(make("summary", "", "What 0, 2, 4 and 6 mean"));
    const list = make("dl", "", "");
    item.d.forEach(function (text, i) {
      list.append(make("dt", "", String(i * 2)), make("dd", "", text));
    });
    details.append(list);
    box.append(details);

    itemsPlace.append(box);
  });
}

// Show the chosen scores on the buttons
function drawScores() {
  for (const box of itemsPlace.querySelectorAll(".item")) {
    const chosen = scores[box.dataset.item];
    box.classList.toggle("scored", chosen !== undefined);
    box.querySelectorAll(".score").forEach(function (button, score) {
      button.setAttribute("aria-pressed", String(chosen === score));
      button.disabled = final;
    });
  }
  commentBox.disabled = final;
  drawTotal();
}

// 4. A click: show it at once, then keep it on the server as a draft
async function choose(item, score) {
  if (final) {
    return;
  }
  scores[item] = score;
  drawScores();
  try {
    const response = await fetch("/api/team/rate/score", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript_code: transcriptCode, item: item, score: score }),
    });
    if (response.status === 409) {
      const answer = await response.json();
      if (answer.result === "time_up") {
        showEnd(TIME_UP_TEXT, answer); // the click came after the end of the time
        return;
      }
      // This transcript is not the current task any more (it was submitted in another tab)
      final = true;
      drawScores();
      showProblem("This transcript is already submitted. Please go back to your page.");
      return;
    }
    if (!response.ok) {
      throw new Error(String(response.status));
    }
    problem.hidden = true;
  } catch (trouble) {
    showProblem("Your last score was not saved: no connection to the server. Please click it again.");
  }
}

// 5. The total, and "Submit" only when all items are scored and every item has a note
//    (a highlighted passage with an explanation; decision of 5 Dec 2026)
function itemsWithNotes() {
  const noted = new Set();
  for (const note of Object.values(notes)) {
    if (note.text && note.text.trim() && note.quote) noted.add(String(note.item));
  }
  return noted;
}

function drawTotal() {
  const chosen = Object.keys(scores).length;
  let total = 0;
  for (const key in scores) {
    total += scores[key];
  }
  const noted = itemsWithNotes();
  totalLine.textContent = "Total " + total + " / " + ITEMS.length * MAX_SCORE + " · " + chosen + " of " + ITEMS.length +
    " items scored · " + noted.size + " of " + ITEMS.length + " explained with a note";
  for (const box of itemsPlace.querySelectorAll(".item")) {
    box.classList.toggle("needs-note", !final && !noted.has(box.dataset.item));
  }
  submitButton.disabled = chosen < ITEMS.length || noted.size < ITEMS.length || final;
}

// 6. "Submit" -> the warning -> final
submitButton.addEventListener("click", function () {
  if (!editor.hidden) {
    showProblem("Please save or cancel the open note first.");
    return;
  }
  submitRow.hidden = true;
  submitConfirm.hidden = false;
  submitNo.focus();
});

submitNo.addEventListener("click", function () {
  submitConfirm.hidden = true;
  submitRow.hidden = false;
});

// Send "Submit" to the server and return its answer (or null: no connection)
async function sendSubmit() {
  try {
    const response = await fetch("/api/team/rate/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript_code: transcriptCode }),
    });
    return await response.json();
  } catch (trouble) {
    return null;
  }
}

// The end of this task: everything is locked, one line says what happened, and the way on
function showEnd(text, answer) {
  final = true;
  closeEditor();
  clearInterval(ticking);
  drawScores();
  submitRow.hidden = true;
  submitConfirm.hidden = true;
  submittedTitle.textContent = text;
  submitted.hidden = false;
  nextTask.hidden = !answer.more;
  nextTask.href = answer.next_page || "rate.html";
  if (text !== "Submitted. This task is done.") {
    // The time ran out: the rater may be looking anywhere, so say it at the top as well
    timeNote.textContent = text;
    timeNote.classList.add("time-up");
    timeNote.hidden = false;
  }
}

submitYes.addEventListener("click", async function () {
  await saveComment(); // the last words of the comment go with the scores
  const answer = await sendSubmit();
  submitConfirm.hidden = true;
  if (answer !== null && answer.result === "submitted") {
    showEnd(answer.timed_out ? TIME_UP_TEXT : "Submitted. This task is done.", answer);
  } else if (answer !== null && answer.result === "notes_missing") {
    submitRow.hidden = false;
    showProblem("Every item needs a note: highlight a passage and explain your score. Missing: item " +
      answer.missing.join(", ") + ".");
  } else {
    submitRow.hidden = false;
    showProblem("Your scores were not submitted. Please try again.");
  }
});

// 7. The clock
function tick() {
  const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
  const minutes = Math.floor(left / 60);
  const seconds = left % 60;
  timer.textContent = minutes + ":" + String(seconds).padStart(2, "0") + " left";
  timer.classList.toggle("ending", left <= ENDING_SECONDS);
  if (left === 0 && !final) {
    timeIsUp();
  }
}

// The time is up: submit what was scored. The server checks the time itself too.
async function timeIsUp() {
  clearInterval(ticking);
  closeEditor();
  await saveComment();
  final = true;
  drawScores();
  submitConfirm.hidden = true;
  const answer = await sendSubmit();
  if (answer !== null && (answer.result === "submitted" || answer.result === "other_transcript")) {
    // other_transcript: the server had already submitted it (its own clock ran out first)
    showEnd(TIME_UP_TEXT, answer.result === "submitted" ? answer : { more: false });
  } else {
    showProblem("The time is up, but the page could not reach the server. Your scores are kept; the server submits them.");
  }
}

function startClock(secondsLeft, minutes) {
  deadline = Date.now() + secondsLeft * 1000;
  timeNote.textContent =
    "This transcript has a time limit of " + minutes + (minutes === 1 ? " minute. " : " minutes. ") +
    "When the time is up, the scores you have given are submitted, and items without a score stay empty.";
  timeNote.hidden = false;
  timer.hidden = false;
  tick();
  ticking = setInterval(tick, 1000);
}

// 9. Notes (decisions of 2 Dec 2026). The rater selects words inside one turn and writes a note;
//    every note names one CTRS item. The notes and the general comment are drafts until "Submit",
//    like the scores, and only the project team reads them (never another rater).
//    Places in a turn are counted in characters as the server counts them (code points),
//    so a turn with an emoji keeps its notes in the right place.
const noteHint = document.querySelector(".notes-hint");
const editor = document.querySelector(".note-editor");
const editorQuote = document.querySelector(".note-quote");
const editorItem = document.querySelector(".note-item");
const editorText = document.querySelector(".note-text");
const editorError = document.querySelector(".note-error");
const editorSave = document.querySelector(".note-save");
const editorCancel = document.querySelector(".note-cancel");
const editorDelete = document.querySelector(".note-delete");
const commentBox = document.querySelector(".general-comment");
const commentState = document.querySelector(".general-state");

let turns = [];     // the turns of the transcript, as the server sent them
let notes = {};     // note id -> {id, turn, start, end, quote, item, text}
let editing = null; // the note in the editor: {id ("" for a new one), turn, start, end}

// Characters (code points) <-> places in a JavaScript string (UTF-16 units)
function toPoints(text, units) {
  return Array.from(text.slice(0, units)).length;
}
function toUnits(text, points) {
  return Array.from(text).slice(0, points).join("").length;
}

function fillItemChoices() {
  ITEMS.forEach(function (item, index) {
    const option = make("option", "", index + 1 + ". " + item.name);
    option.value = String(index + 1);
    editorItem.append(option);
  });
}

// Draw one turn's text with its notes marked. Where notes overlap, the mark is darker,
// and a click opens the shortest note under it.
function drawTurn(index) {
  const place = turnsPlace.querySelector('.turn-text[data-turn="' + index + '"]');
  const text = turns[index].text;
  const here = Object.values(notes).filter(function (note) { return note.turn === index; });
  const cuts = new Set([0, text.length]);
  const spans = here.map(function (note) {
    const span = { note: note, start: toUnits(text, note.start), end: toUnits(text, note.end) };
    cuts.add(span.start);
    cuts.add(span.end);
    return span;
  });
  const points = Array.from(cuts).sort(function (a, b) { return a - b; });
  place.textContent = "";
  for (let k = 0; k < points.length - 1; k++) {
    const a = points[k];
    const b = points[k + 1];
    const covering = spans.filter(function (span) { return span.start <= a && span.end >= b; });
    if (covering.length === 0) {
      place.append(document.createTextNode(text.slice(a, b)));
      continue;
    }
    covering.sort(function (x, y) { return (x.end - x.start) - (y.end - y.start); });
    const mark = make("mark", "note-mark", text.slice(a, b));
    mark.dataset.note = covering[0].note.id;
    mark.title = covering.map(function (span) { return "Item " + span.note.item + ": " + span.note.text; }).join("\n");
    if (covering.length > 1) {
      mark.classList.add("note-mark-overlap");
    }
    place.append(mark);
  }
}

// Under each CTRS item: the notes that name it
function drawItemNotes() {
  setTimeout(drawTotal, 0); // the notes changed: «Submit» and the marks of items without a note too
  for (const box of itemsPlace.querySelectorAll(".item")) {
    let list = box.querySelector(".item-notes");
    if (!list) {
      list = make("ul", "item-notes", "");
      list.setAttribute("aria-label", "Your notes for this item");
      box.querySelector(".scores").after(list);
    }
    list.textContent = "";
    const mine = Object.values(notes)
      .filter(function (note) { return String(note.item) === box.dataset.item; })
      .sort(function (x, y) { return x.turn - y.turn || x.start - y.start; });
    for (const note of mine) {
      const line = make("li", "", "");
      const quote = note.quote.length > 90 ? note.quote.slice(0, 90) + "…" : note.quote;
      const link = make("button", "note-link", "“" + quote + "”");
      link.type = "button";
      link.title = "Show it in the transcript";
      link.addEventListener("click", function () { showNoteInText(note.id); });
      line.append(link, " ", make("span", "note-says", note.text));
      list.append(line);
    }
    list.hidden = mine.length === 0;
  }
}

function showNoteInText(id) {
  const mark = turnsPlace.querySelector('.note-mark[data-note="' + id + '"]');
  if (!mark) {
    return;
  }
  mark.scrollIntoView({ block: "center", behavior: "smooth" });
  mark.classList.add("flash");
  setTimeout(function () { mark.classList.remove("flash"); }, 1600);
  if (!final) {
    openEditor(notes[id], mark.getBoundingClientRect());
  }
}

// The editor: a small window next to the selected words
function openEditor(note, box) {
  editing = { id: note.id || "", turn: note.turn, start: note.start, end: note.end };
  const text = turns[note.turn].text;
  editorQuote.textContent = "“" + text.slice(toUnits(text, note.start), toUnits(text, note.end)) + "”";
  editorItem.value = note.item ? String(note.item) : "";
  editorText.value = note.text || "";
  editorError.hidden = true;
  editorDelete.hidden = !note.id;
  editor.hidden = false;
  const width = editor.offsetWidth;
  const height = editor.offsetHeight;
  let top = box.bottom + 8;
  if (top + height > window.innerHeight - 8) {
    top = Math.max(8, box.top - height - 8); // no room below the words: above them
  }
  const left = Math.min(Math.max(8, box.left), window.innerWidth - width - 8);
  editor.style.top = top + "px";
  editor.style.left = left + "px";
  (note.id ? editorText : editorItem).focus();
}

function closeEditor() {
  editor.hidden = true;
  editing = null;
}

function editorProblem(text) {
  editorError.textContent = text;
  editorError.hidden = false;
}

// The node -> the turn text it is in (or null)
function turnTextOf(node) {
  const element = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
  return element ? element.closest(".turn-text") : null;
}

// Characters from the start of the turn's text to (node, offset)
function unitsBefore(container, node, offset) {
  const range = document.createRange();
  range.selectNodeContents(container);
  range.setEnd(node, offset);
  return range.toString().length;
}

// The rater let go of the mouse (or of Shift): selected words become a new note
function selectionToNote() {
  if (final) {
    return;
  }
  const selection = window.getSelection();
  if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
    return;
  }
  const range = selection.getRangeAt(0);
  const from = turnTextOf(range.startContainer);
  const to = turnTextOf(range.endContainer);
  if (!from && !to) {
    return; // nothing of the transcript text is selected
  }
  if (from !== to) {
    noteHint.textContent = "A note belongs to one turn: select words inside one turn.";
    noteHint.classList.add("warn");
    return;
  }
  noteHint.textContent = NOTE_HINT;
  noteHint.classList.remove("warn");
  const index = Number(from.dataset.turn);
  const text = turns[index].text;
  let start = unitsBefore(from, range.startContainer, range.startOffset);
  let end = unitsBefore(from, range.endContainer, range.endOffset);
  while (start < end && /\s/.test(text[start])) {
    start++;
  }
  while (end > start && /\s/.test(text[end - 1])) {
    end--;
  }
  if (start >= end) {
    return;
  }
  openEditor({ turn: index, start: toPoints(text, start), end: toPoints(text, end) }, range.getBoundingClientRect());
}

const NOTE_HINT = "Select words in a turn to add a note. Every note names one CTRS item. Only the project team reads your notes.";

turnsPlace.addEventListener("mouseup", function () {
  setTimeout(selectionToNote, 0); // after the browser has finished the selection
});
turnsPlace.addEventListener("keyup", function (event) {
  if (event.key === "Shift") {
    selectionToNote();
  }
});
// A click on marked words (without selecting) opens that note
turnsPlace.addEventListener("click", function (event) {
  const mark = event.target.closest(".note-mark");
  const selection = window.getSelection();
  if (mark && !final && (!selection || selection.isCollapsed)) {
    openEditor(notes[mark.dataset.note], mark.getBoundingClientRect());
  }
});

// Send a note request; returns the answer, or null after a problem (already shown)
async function sendNote(address, data) {
  try {
    const response = await fetch(address, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ transcript_code: transcriptCode }, data)),
    });
    const answer = await response.json();
    if (response.status === 409 && answer.result === "time_up") {
      closeEditor();
      showEnd(TIME_UP_TEXT, answer);
      return null;
    }
    if (response.status === 409 && answer.result === "other_transcript") {
      closeEditor();
      final = true;
      drawScores();
      showProblem("This transcript is already submitted. Please go back to your page.");
      return null;
    }
    return answer;
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

editorSave.addEventListener("click", async function () {
  if (editing === null) {
    return;
  }
  if (!editorItem.value) {
    editorProblem("Choose the CTRS item this note is about.");
    editorItem.focus();
    return;
  }
  if (!editorText.value.trim()) {
    editorProblem("Write the note.");
    editorText.focus();
    return;
  }
  editorSave.disabled = true;
  const answer = await sendNote("/api/team/rate/note", {
    id: editing.id, turn: editing.turn, start: editing.start, end: editing.end,
    item: Number(editorItem.value), text: editorText.value,
  });
  editorSave.disabled = false;
  if (answer === null) {
    return;
  }
  if (answer.result !== "kept") {
    editorProblem(answer.result === "no_connection"
      ? "Not saved: no connection to the server. Please try again."
      : "This note could not be saved. Please try again.");
    return;
  }
  notes[answer.note.id] = answer.note;
  const turn = editing.turn;
  closeEditor();
  window.getSelection().removeAllRanges();
  drawTurn(turn);
  drawItemNotes();
});

editorDelete.addEventListener("click", async function () {
  if (editing === null || !editing.id) {
    return;
  }
  const answer = await sendNote("/api/team/rate/note/delete", { id: editing.id });
  if (answer === null) {
    return;
  }
  if (answer.result !== "deleted" && answer.result !== "no_note") {
    editorProblem("Not deleted: no connection to the server. Please try again.");
    return;
  }
  delete notes[editing.id];
  const turn = editing.turn;
  closeEditor();
  drawTurn(turn);
  drawItemNotes();
});

editorCancel.addEventListener("click", closeEditor);
document.addEventListener("keydown", function (event) {
  if (event.key === "Escape" && !editor.hidden) {
    closeEditor();
  }
});

// 10. The general comment: kept a moment after the rater stops typing, and when they leave the box
let commentTimer = null;
let commentSaved = "";

async function saveComment() {
  clearTimeout(commentTimer);
  commentTimer = null;
  if (final || commentBox.value === commentSaved) {
    return;
  }
  const text = commentBox.value;
  const answer = await sendNote("/api/team/rate/comment", { text: text });
  if (answer !== null && answer.result === "kept") {
    commentSaved = text;
    commentState.textContent = "Saved.";
  } else if (answer !== null) {
    commentState.textContent = "Not saved: no connection to the server. It is kept on this page; it will be tried again.";
  }
}

commentBox.addEventListener("input", function () {
  commentState.textContent = "";
  clearTimeout(commentTimer);
  commentTimer = setTimeout(saveComment, 800);
});
commentBox.addEventListener("blur", saveComment);

// After "start": the turns with their notes, the notes under the items, the comment
function showNotes(task) {
  turns = task.turns;
  notes = {};
  for (const note of task.notes || []) {
    notes[note.id] = note;
  }
  turns.forEach(function (turn, index) { drawTurn(index); });
  drawItemNotes();
  commentBox.value = task.comment || "";
  commentSaved = commentBox.value;
  noteHint.textContent = NOTE_HINT;
  noteHint.hidden = false;
}

// 8. Start
async function start() {
  drawForm();
  fillItemChoices();

  let response;
  try {
    response = await fetch("/api/team/rate/start", { method: "POST" });
  } catch (trouble) {
    showProblem("No connection to the server.");
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }

  const task = await response.json();
  if (task.result === "time_up") {
    showEnd(TIME_UP_CLOSED_TEXT, task);
    itemsPlace.hidden = true;
    return;
  }
  if (task.result !== "ok") {
    const reasons = {
      no_task: "You have no open task.",
      other_page: "Your next task is not a rating. Please open it from your page.",
      not_allowed: "Only raters rate transcripts.",
      not_yet: "This transcript cannot be opened yet: it " + task.when + ".",
    };
    showProblem(reasons[task.result] || "This transcript could not be opened. Please tell the project lead.");
    itemsPlace.hidden = true;
    submitRow.hidden = true;
    return;
  }

  transcriptCode = task.transcript_code;
  place.textContent = task.label + " · Task " + task.number + " of " + task.total;
  codePlace.textContent = task.transcript_code + (task.language ? " · " + task.language : "");
  task.turns.forEach(function (turn, index) {
    const line = make("p", "turn turn-" + turn.who, "");
    const words = make("span", "turn-text", turn.text); // notes are marked inside it (section 9)
    words.dataset.turn = index;
    line.append(make("span", "turn-who", turn.who === "agent" ? "Agent" : "User"), words);
    turnsPlace.append(line);
  });
  scores = {};
  for (const key in task.scores) {
    scores[key] = task.scores[key];
  }
  showNotes(task);
  drawScores();

  if (task.seconds_left !== null) {
    startClock(task.seconds_left, task.time_limit_minutes);
  }
}

start();
