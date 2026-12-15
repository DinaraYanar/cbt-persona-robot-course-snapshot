// Sessions → Flags (Dinara, 13 Dec 2026): every flag of the study sessions and the team's decision on each.
// 1. Needs a decision: newest first. 2. Decided: who, when, the note; «Change».
// Each row: when, the participant's code and session, the message's number, who raised it and why, the message
// (and the one before it, for context), and the decision buttons (js/flag-review.js). Asks again every 30 s.
const REFRESH_EVERY = 30000;
const TURKEY = "Europe/Istanbul";
const problem = document.querySelector(".team-problem");
const openRows = document.querySelector(".open-rows");
const decidedRows = document.querySelector(".decided-rows");
let kinds = {};

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function whenText(iso) {
  if (!iso) return "";
  const at = new Date(iso);
  return at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: TURKEY }) + ", " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TURKEY });
}

function flagRow(item) {
  const row = make("li", "row flag-row flag-kind-" + item.kind);
  const top = make("div", "flag-top", "");
  top.append(make("span", "row-code", item.participant_code));
  if (item.test) top.append(make("span", "badge", "test participant")); // the demo (13 Dec 2026): not in the counts
  top.append(make("span", "row-detail", "session " + item.session + (item.message ? " · #" + item.message : "")));
  if (item.internal_id) top.append(make("span", "row-detail", item.internal_id));
  top.append(make("span", "row-detail", whenText(item.time)));
  row.append(top);
  const what = (kinds[item.kind] || item.by) + (item.stop ? " · stopped the session" : "") + ": " + item.why;
  row.append(make("p", "flag-why", "⚠ " + what));
  if (item.before) {
    row.append(make("p", "flag-text flag-before", (item.whose === "persona" ? "Participant before: " : "Persona before: ") + item.before));
  }
  if (item.text) {
    row.append(make("p", "flag-text", (item.whose === "persona" ? "Persona: " : "Participant: ") + item.text));
  }
  row.append(window.FlagReview.controls(item.key, item.review, refresh, item.live_stop, item.reviews));
  return row;
}

async function refresh() {
  let data;
  try {
    const response = await fetch("/api/team/flags");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    if (response.status === 403) { window.location.href = "home.html"; return; }
    data = await response.json();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  problem.hidden = true;
  kinds = data.kinds || {};
  // a decision being made (the note's window) is not interrupted: prompt() holds the page anyway
  const open = data.flags.filter(function (f) { return !f.review; });
  const decided = data.flags.filter(function (f) { return f.review; });
  openRows.replaceChildren(...open.map(flagRow));
  decidedRows.replaceChildren(...decided.map(flagRow));
  document.querySelector(".open-count").textContent = open.length ? "(" + open.length + ")" : "";
  document.querySelector(".decided-count").textContent = decided.length ? "(" + decided.length + ")" : "";
  document.querySelector(".open-empty").hidden = open.length > 0;
  document.querySelector(".decided-empty").hidden = decided.length > 0;
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, REFRESH_EVERY);
