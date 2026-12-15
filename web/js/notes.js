// The raters' notes for the team (notes.html), like a mailbox (decision of 2 Dec 2026).
//
// Plan:
// 1. The names of the CTRS items (the same 11 as on the rating page).
// 2. One row per submitted rating (a rater, a transcript), newest first: who, which transcript,
//    how many notes, the total, the date, and the start of the comment. A click opens it.
// 3. Opened: the rater's notes by CTRS item, with the score of that item, and the comment.
// 4. A filter by rater.
// 5. Start: ask the server; a rater or a stranger is sent away.

// 1. The items
const ITEM_NAMES = [
  "Agenda", "Feedback", "Understanding", "Interpersonal Effectiveness", "Collaboration",
  "Pacing and Efficient Use of Time", "Guided Discovery", "Focusing on Key Cognitions or Behaviors",
  "Strategy for Change", "Application of Cognitive-Behavioral Techniques", "Homework",
];

const listPlace = document.querySelector(".note-mails");
const empty = document.querySelector(".notes-empty");
const problem = document.querySelector(".team-problem");
const raterFilter = document.querySelector("#rater-filter");
const codeFilter = document.querySelector(".code-filter");
const sortBy = document.querySelector(".sort-by");
const comparePlace = document.querySelector(".compare-place");
const compareTable = document.querySelector(".compare-table");
const countLine = document.querySelector(".notes-count");

let submissions = [];

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

// "2026-12-07T15:02:11+03:00" -> "7 Dec, 15:02"
function readable(stamp) {
  const when = new Date(stamp);
  if (isNaN(when)) {
    return stamp;
  }
  return when.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function plural(n, word) {
  return n + " " + word + (n === 1 ? "" : "s");
}

// The reference rating of a transcript (the reference rater), if the page has it
function referenceOf(code) {
  return submissions.find(function (e) { return e.transcript_code === code && e.rater_role === "EXPERT"; }) || null;
}

function number(value) {
  return value === "" || value === undefined || value === null ? null : Number(value);
}

// The 11 scores as a table: item, score with a bar, notes on it, the reference's score (5 Dec)
function scoreTable(entry) {
  const reference = entry.rater_role === "EXPERT" ? null : referenceOf(entry.transcript_code);
  const counts = {};
  for (const note of entry.notes) counts[note.item] = (counts[note.item] || 0) + 1;
  const table = make("table", "score-table", "");
  const head = make("tr", "", "");
  for (const title of ["", "CTRS item", "Score", "Notes"].concat(reference ? ["Reference"] : [])) {
    head.append(make("th", "", title));
  }
  table.append(head);
  ITEM_NAMES.forEach(function (name, i) {
    const score = number(entry.scores[String(i + 1)]);
    const row = make("tr", "", "");
    row.append(make("td", "score-n", String(i + 1)), make("td", "score-name", name));
    const cell = make("td", "score-cell", "");
    const bar = make("span", "score-bar", "");
    bar.style.width = score === null ? "0" : (score / 6 * 100) + "%";
    cell.append(make("span", "score-value", score === null ? "–" : String(score)), make("span", "score-track", ""));
    cell.lastChild.append(bar);
    row.append(cell, make("td", "score-notes", counts[i + 1] ? String(counts[i + 1]) : ""));
    if (reference) {
      const ref = number(reference.scores[String(i + 1)]);
      const refCell = make("td", "score-ref", ref === null ? "–" : String(ref));
      if (ref !== null && score !== null && Math.abs(ref - score) >= 2) refCell.classList.add("score-far");
      row.append(refCell);
    }
    table.append(row);
  });
  const total = make("tr", "score-total", "");
  total.append(make("td", "", ""), make("td", "", "Total (of 66)"), make("td", "", entry.total === "" ? "–" : entry.total),
               make("td", "", String(entry.notes.length)));
  if (reference) total.append(make("td", "", reference.total === "" ? "–" : reference.total));
  table.append(total);
  return table;
}

// 3. The opened rating
function drawBody(entry, body) {
  body.append(scoreTable(entry));
  const byItem = {};
  for (const note of entry.notes) {
    (byItem[note.item] = byItem[note.item] || []).push(note);
  }
  const items = Object.keys(byItem).map(Number).sort(function (a, b) { return a - b; });
  if (items.length === 0) {
    body.append(make("p", "note-none", "No notes on words in the transcript."));
  }
  for (const item of items) {
    const score = entry.scores[String(item)];
    body.append(make("p", "note-item-name",
      item + ". " + ITEM_NAMES[item - 1] + (score !== "" ? " · score " + score : " · no score")));
    const list = make("ul", "note-list", "");
    for (const note of byItem[item]) {
      const line = make("li", "", "");
      line.append(
        make("span", "note-speaker", note.speaker === "agent" ? "Agent" : "User"),
        make("q", "note-quote", note.quote),
        make("span", "note-text", note.text),
      );
      list.append(line);
    }
    body.append(list);
  }
  if (entry.comment) {
    body.append(make("p", "note-item-name", "General comment"), make("p", "note-comment", entry.comment));
  }
}

// 2. One row
function drawMail(entry) {
  const mail = make("details", "note-mail", "");
  const head = make("summary", "note-mail-head", "");
  head.append(make("span", "note-mail-from", entry.rater + (entry.rater_role === "EXPERT" ? " (reference)" : entry.trainer ? " (trainer)" : "")));
  const subject = make("span", "note-mail-subject", "");
  subject.append(make("span", "note-mail-code",
    entry.transcript_code + (entry.language ? " · " + entry.language : "")));
  const facts = plural(entry.notes.length, "note") +
    (entry.total !== "" ? " · total " + entry.total + " / 66" : "") + (entry.timed_out ? " · time ran out" : "");
  subject.append(make("span", "note-mail-facts", " · " + facts));
  const preview = entry.comment || (entry.notes[0] ? entry.notes[0].text : "");
  if (preview) {
    subject.append(make("span", "note-mail-preview", " — " + preview));
  }
  head.append(subject, make("span", "note-mail-date", readable(entry.submitted_at)));
  mail.append(head);

  const body = make("div", "note-mail-body", "");
  if (entry.readable) {
    // TRAINING / REF: the transcript itself, for the CTRS trainers (5 Dec)
    const link = make("a", "note-transcript-link", "Read the transcript " + entry.transcript_code);
    link.href = "/api/team/rating-notes/transcript?code=" + encodeURIComponent(entry.transcript_code);
    link.target = "_blank";
    link.rel = "noopener";
    mail.append(link);
  }
  let drawn = false;
  mail.addEventListener("toggle", function () {
    if (mail.open && !drawn) {
      drawBody(entry, body); // drawn the first time it is opened: a long list stays light
      drawn = true;
    }
  });
  mail.append(body);
  return mail;
}

// 4. The rows of the chosen rater and transcript (or of all), in the chosen order
const SORTS = {
  newest: function (a, b) { return a.submitted_at < b.submitted_at ? 1 : -1; },
  oldest: function (a, b) { return a.submitted_at < b.submitted_at ? -1 : 1; },  // 13 Dec 2026
  rater: function (a, b) { return a.rater.localeCompare(b.rater) || (a.submitted_at < b.submitted_at ? 1 : -1); },
  code: function (a, b) { return a.transcript_code.localeCompare(b.transcript_code) || a.rater.localeCompare(b.rater); },
  total_high: function (a, b) { return (number(b.total) ?? -1) - (number(a.total) ?? -1); },
  total_low: function (a, b) { return (number(a.total) ?? 99) - (number(b.total) ?? 99); },
};

function drawList() {
  const who = raterFilter.value;
  const code = codeFilter.value;
  const shown = submissions.filter(function (entry) {
    return (!who || entry.rater === who) && (!code || entry.transcript_code === code);
  }).sort(SORTS[sortBy.value] || SORTS.newest);
  listPlace.replaceChildren(...shown.map(drawMail));
  countLine.textContent = plural(shown.length, "rating");
  empty.hidden = submissions.length > 0;
  drawCompare(code);
}

// 5 Dec: one transcript chosen -> a table of every rater's 11 scores, the reference on top
function median(values) {
  const sorted = values.slice().sort(function (a, b) { return a - b; });
  if (sorted.length === 0) return null;
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function drawCompare(code) {
  comparePlace.hidden = !code;
  if (!code) return;
  document.querySelector(".compare-code").textContent = code;
  const entries = submissions.filter(function (e) { return e.transcript_code === code; })
    .sort(function (a, b) { return (a.rater_role === "EXPERT" ? -1 : 0) - (b.rater_role === "EXPERT" ? -1 : 0) || a.rater.localeCompare(b.rater); });
  const reference = entries.find(function (e) { return e.rater_role === "EXPERT"; }) || null;
  const raters = entries.filter(function (e) { return e.rater_role !== "EXPERT"; });
  compareTable.replaceChildren();
  const head = make("tr", "", "");
  head.append(make("th", "", "Rater"));
  ITEM_NAMES.forEach(function (name, i) {
    const th = make("th", "", String(i + 1));
    th.title = name;
    head.append(th);
  });
  head.append(make("th", "", "Total"));
  compareTable.append(head);
  const medians = ITEM_NAMES.map(function (_n, i) {
    return median(raters.map(function (e) { return number(e.scores[String(i + 1)]); }).filter(function (v) { return v !== null; }));
  });
  for (const entry of entries) {
    const row = make("tr", entry.rater_role === "EXPERT" ? "compare-reference" : "", "");
    row.append(make("th", "", entry.rater + (entry.rater_role === "EXPERT" ? " (reference)" : entry.trainer ? " (trainer)" : "")));
    ITEM_NAMES.forEach(function (_n, i) {
      const score = number(entry.scores[String(i + 1)]);
      const cell = make("td", "", score === null ? "–" : String(score));
      const against = reference && entry !== reference ? number(reference.scores[String(i + 1)]) : (reference ? null : medians[i]);
      if (entry.rater_role !== "EXPERT" && score !== null && against !== null && Math.abs(score - against) >= 2) {
        cell.classList.add("score-far");
      }
      row.append(cell);
    });
    row.append(make("td", "compare-total", entry.total === "" ? "–" : entry.total));
    compareTable.append(row);
  }
  if (raters.length > 1) {
    const row = make("tr", "compare-median", "");
    row.append(make("th", "", "Median of the raters"));
    for (const value of medians) row.append(make("td", "", value === null ? "–" : String(value)));
    row.append(make("td", "compare-total", String(median(raters.map(function (e) { return number(e.total); })
      .filter(function (v) { return v !== null; })) ?? "–")));
    compareTable.append(row);
  }
}

raterFilter.addEventListener("change", drawList);
codeFilter.addEventListener("change", drawList);
sortBy.addEventListener("change", drawList);

// 5. Start
async function start() {
  let response;
  try {
    response = await fetch("/api/team/rating-notes");
  } catch (trouble) {
    problem.textContent = "No connection to the server.";
    problem.hidden = false;
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }
  if (response.status === 403) {
    window.location.href = "home.html"; // a rater: this page is not for them
    return;
  }
  const answer = await response.json();
  submissions = answer.submissions;
  const raters = Array.from(new Set(submissions.map(function (entry) { return entry.rater; }))).sort();
  for (const name of raters) {
    const option = make("option", "", name);
    option.value = name;
    raterFilter.append(option);
  }
  const codes = Array.from(new Set(submissions.map(function (entry) { return entry.transcript_code; }))).sort();
  for (const code of codes) {
    const count = submissions.filter(function (e) { return e.transcript_code === code; }).length;
    const option = make("option", "", code + " (" + plural(count, "rating") + ")");
    option.value = code;
    codeFilter.append(option);
  }
  drawList();
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

start();
