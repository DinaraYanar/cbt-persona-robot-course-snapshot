// Transcript notes → Sessions (Dinara, 12 Dec 2026): the marks the core team put on the persona's replies in
// the pilot's sessions, by session, with the message number and the reply. Filters: language, kind of mark.
const problem = document.querySelector(".team-problem");
const list = document.querySelector(".marks-list");
const fLanguage = document.querySelector(".f-language");
const fKind = document.querySelector(".f-kind");
const sortBy = document.querySelector(".f-sort");
const SORT_KEY = "cbt-sort-session-notes";
try { sortBy.value = localStorage.getItem(SORT_KEY) || "newest"; } catch (trouble) { /* no storage */ }
let data = null;

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // textContent: data from the server stays text
  return element;
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" }) : "";
}

function draw() {
  const language = fLanguage.value;
  const kind = fKind.value;
  list.replaceChildren();
  let shown = 0;
  const sorted = sortConversations(data.sessions, sortBy.value,
    function (item) { return item.marks || []; },
    function (item) { return (item.internal_id || item.participant_code) + " " + item.session; },
    function (item) { return ((item.marks || [])[0] || {}).by || ""; });
  for (const item of sorted) {
    if (language && item.language !== language) continue;
    const marks = item.marks.filter(function (m) { return !kind || m.kind === kind; });
    if (!marks.length) continue;
    shown++;
    const box = make("article", "team-section marks-session", "");
    box.append(make("h3", "marks-session-title", [item.internal_id || "", item.participant_code, "session " + item.session].filter(Boolean).join(" · ")));
    for (const mark of marks) {
      const row = make("div", "marks-row", "");
      const top = make("p", "marks-row-top", "");
      top.append(make("strong", "", "#" + mark.message + " · " + (mark.label || mark.kind)), " — " + mark.by + ", " + when(mark.at));
      row.append(top);
      if (mark.text) row.append(make("p", "marks-row-text", mark.text));
      if (mark.reply) row.append(make("blockquote", "marks-row-reply", mark.reply));
      box.append(row);
    }
    list.append(box);
  }
  document.querySelector(".marks-count").textContent = shown ? String(shown) : "";
  document.querySelector(".marks-empty").hidden = shown > 0;
}

async function start() {
  try {
    const response = await fetch("/api/team/session-marks");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    if (response.status === 403) { window.location.href = "home.html"; return; }
    data = await response.json();
  } catch (trouble) {
    problem.textContent = "No connection to the server.";
    problem.hidden = false;
    return;
  }
  for (const [value, label] of Object.entries(data.kinds || {})) fKind.append(new Option(label, value));
  draw();
}

fLanguage.addEventListener("change", draw);
fKind.addEventListener("change", draw);
sortBy.addEventListener("change", function () {
  try { localStorage.setItem(SORT_KEY, sortBy.value); } catch (trouble) { /* no storage */ }
  draw();
});
document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});
start();

// Sort (13 Dec 2026: «Нет сортировки»): newest / oldest (by the latest mark), conversation, most marks, the person.
// The choice is kept in this browser.
function sortConversations(items, how, marksOf, nameOf, personOf) {
  const latest = function (item) {
    return marksOf(item).reduce(function (most, mark) { return mark.at && mark.at > most ? mark.at : most; }, "");
  };
  const list = items.slice();
  const by = {
    newest: function (a, b) { return latest(b).localeCompare(latest(a)); },
    oldest: function (a, b) { return latest(a).localeCompare(latest(b)); },
    conversation: function (a, b) { return nameOf(a).localeCompare(nameOf(b)); },
    most: function (a, b) { return marksOf(b).length - marksOf(a).length || latest(b).localeCompare(latest(a)); },
    person: function (a, b) { return personOf(a).localeCompare(personOf(b)) || latest(b).localeCompare(latest(a)); },
  }[how] || null;
  return by ? list.sort(by) : list;
}
