// The «Calibration notes» tab (decision of 4 Dec 2026): every conversation of the prompt calibration
// that has a mark or a form, newest first; filters by model, language and kind of mark.

const problem = document.querySelector(".team-problem");
const listBox = document.querySelector(".cal-list");
const empty = document.querySelector(".cal-empty");
const count = document.querySelector(".cal-count");
const filterModel = document.querySelector(".f-model");
const filterLanguage = document.querySelector(".f-language");
const filterKind = document.querySelector(".f-kind");
const sortBy = document.querySelector(".f-sort");
const SORT_KEY = "cbt-sort-play-the-client";
try { sortBy.value = localStorage.getItem(SORT_KEY) || "newest"; } catch (trouble) { /* no storage */ }
let data = null;

const ANSWERS = { yes: "as expected", partly: "partly", no: "no", not_said: "not said" };

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // textContent: what people wrote stays text
  return element;
}

// «2026-12-04T19:02:10+03:00» -> «4 Dec, 19:02» (Turkey time)
function whenText(iso) {
  const at = new Date(iso);
  if (isNaN(at)) return iso || "";
  return at.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Istanbul" }) + ", " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
}

function cardText(card) {
  if (!card) return "card 6";
  return /^\d$/.test(card) ? "card " + card : card;
}

function makeConversation(item) {
  const box = make("article", "cal-conv");
  // blind calibration (4 Dec): only those who assign tasks see the number and the model
  box.append(make("h3", "", item.conversation_id || "Conversation · " + item.language + " · " + cardText(item.card)));
  const meta = [item.model, item.language, cardText(item.card)].filter(Boolean);
  if (item.probe) meta.push("test lines " + item.probe);
  box.append(make("p", "cal-meta", meta.join(" · ")));

  for (const note of item.notes) {
    const row = make("div", "cal-mark-row cal-" + note.kind);
    const head = make("p", "");
    head.append(make("strong", "", (data.kinds[note.kind] || note.kind)));
    if (note.text) head.append(document.createTextNode(": " + note.text));
    head.append(make("span", "cal-meta", "  · turn " + (Math.floor(note.index / 2) + 1) + " · " + note.by + ", " + whenText(note.at)));
    row.append(head);
    if (note.before) row.append(make("p", "cal-said", "Client: " + note.before));
    row.append(make("p", "cal-said", "Persona: " + note.reply));
    box.append(row);
  }

  if (item.form) {
    const form = make("div", "cal-form-box");
    form.append(make("p", "", "Form · " + item.form.by + ", " + whenText(item.form.at)));
    const probes = Object.entries(item.form.probes || {});
    if (probes.length) {
      form.append(make("p", "", "Test lines: " + probes.map(function ([id, answer]) {
        return id + " " + (ANSWERS[answer] || answer);
      }).join(" · ")));
    }
    form.append(make("p", "", Object.entries(item.form.ratings || {}).map(function ([id, value]) {
      return (data.ratings[id] || id) + ": " + value;
    }).join(" · ")));
    if (item.form.comment) form.append(make("p", "cal-said", item.form.comment));
    box.append(form);
  } else {
    box.append(make("p", "cal-meta", "No form yet."));
  }
  return box;
}

function draw() {
  if (data === null) return;
  const model = filterModel.value;
  const language = filterLanguage.value;
  const kind = filterKind.value;
  const shown = data.conversations.filter(function (item) {
    return (!model || item.model === model) && (!language || item.language === language) &&
      (!kind || item.notes.some(function (note) { return note.kind === kind; }));
  });
  const sorted = sortConversations(shown, sortBy.value,
    function (item) { return item.notes || []; },
    function (item) { return item.conversation_id || (item.language + " " + cardText(item.card)); },
    function (item) { return ((item.notes || [])[0] || {}).by || (item.form || {}).by || ""; });
  listBox.replaceChildren(...sorted.map(makeConversation));
  empty.hidden = shown.length > 0;
  count.textContent = shown.length > 0 ? String(shown.length) : "";
}

async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/calibration");
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }
  if (response.status === 403) {
    window.location.href = "home.html"; // raters never see this page
    return;
  }
  problem.hidden = true;
  const first = data === null;
  data = await response.json();
  if (first) {
    for (const [id, label] of Object.entries(data.kinds)) filterKind.append(new Option(label, id));
    filterModel.closest("label").hidden = !data.sees_conditions;
    document.querySelector(".csv-link").hidden = !data.sees_conditions;
  }
  draw();
}

for (const select of [filterModel, filterLanguage, filterKind]) select.addEventListener("change", draw);
sortBy.addEventListener("change", function () {
  try { localStorage.setItem(SORT_KEY, sortBy.value); } catch (trouble) { /* no storage */ }
  draw();
});

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 30000);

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
