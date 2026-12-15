// The Tasks tab (decision of 4 Dec 2026): everyone's tasks by person; the project lead and the
// coordinator add tasks (one person or every rater), take them back and change their times.
//
// 1. Find the parts of the page.  2. The form: the conversation number from the lists.
// 3. Draw the list.  4. Add, remove, re-time.  5. Start.

const problem = document.querySelector(".team-problem");
const addSection = document.querySelector(".add-section");
const form = document.querySelector(".task-form");
const answerLine = document.querySelector(".task-answer");
const whoList = document.querySelector(".who-list");
const whoCount = document.querySelector(".who-count");
const typeSelect = document.querySelector(".task-type");
const idField = document.querySelector(".task-id");
const cardSelect = document.querySelector(".task-card");
const probeBox = document.querySelector(".task-probes");
const groups = document.querySelector(".task-groups");
const empty = document.querySelector(".tasks-empty");
const count = document.querySelector(".task-count");
const filterPerson = document.querySelector(".filter-person");
const filterRole = document.querySelector(".filter-role"); // by role (5 Dec)
const filterType = document.querySelector(".filter-type");
const filterStage = document.querySelector(".filter-stage");
const groupBy = document.querySelector(".group-by");
const sortBy = document.querySelector(".sort-by");
const showDone = document.querySelector(".show-done");

const ERRORS = {
  not_allowed: "Only the project lead and the coordinator can change tasks.",
  bad_type: "Choose a task type.",
  bad_conversation_id: "This conversation number is not valid.",
  bad_card: "Choose a card from the list.",
  bad_probe: "A test line is not valid.",
  bad_time: "A time cannot be read.",
  closes_before_opens: "The task closes before it opens.",
  bad_limit: "The time limit must be a number of minutes.",
  unknown_person: "Choose who gets the task.",
  not_a_rater: "Only raters (and the reference rater) can rate a transcript.",
  not_team: "Only team members can play the client.",
  done_already: "This task is done already: it cannot be changed.",
  not_found: "This task is not in the table any more. The list is drawn again.",
  rated_already: "This conversation has been rated already: it cannot be played again.",
  conversation_open: "The conversation is open right now: it can start again after it ends.",
  not_play_the_client: "Only «Play the client» tasks can start again.",
  voice_only_to_play: "Only «Play the client» can be done by voice.",
  no_voice_for_neutral: "TRAINING and REF have no persona, so no voice: untick «By voice».",
};
const STATES = { waiting: "○", started: "●", done: "✓" };
let data = null;
let busy = false; // an edit is open: the list is not drawn again under it

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

async function post(address, body) {
  try {
    const response = await fetch(address, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

function errorText(result) {
  return ERRORS[result] || (result === "no_connection" ? "No connection to the server." : "That did not work: " + result + ".");
}

// 2. The conversation number from the lists: C001-TR-EXP-F-CL-D, REF-05-H, TRAINING-05-M, T001-…
function buildId() {
  const stage = document.querySelector(".b-stage").value;
  const number = Math.max(1, parseInt(document.querySelector(".b-number").value || "1", 10));
  const neutral = stage === "REF" || stage === "TRAINING";
  for (const field of document.querySelectorAll(".b-persona")) field.hidden = neutral;
  document.querySelector(".b-level").hidden = !neutral;
  if (neutral) {
    idField.value = stage + "-" + String(number).padStart(2, "0") + "-" + document.querySelector(".b-language").value + "-" +
      document.querySelector(".b-level-value").value;
  } else {
    idField.value = stage + String(number).padStart(3, "0") + "-" + document.querySelector(".b-language").value + "-" +
      document.querySelector(".b-character").value + "-" + document.querySelector(".b-gender").value + "-" +
      document.querySelector(".b-model").value + "-" + document.querySelector(".b-kind").value;
  }
}

for (const field of document.querySelectorAll(".task-builder select, .task-builder .b-number")) {
  field.addEventListener("input", buildId);
}

// A card and test lines belong to «Play the client»; a time limit to «Rate a transcript»
function showTypeFields() {
  const play = typeSelect.value === "GENERATE";
  for (const field of document.querySelectorAll(".play-only")) field.hidden = !play;
  for (const field of document.querySelectorAll(".rate-only")) field.hidden = play;
  showPlayedChoice();
}

// «Rate a transcript» (5 Dec): pick played conversations (any number, by stage, language, order);
// «Not played yet» builds one number for a task set up in advance
const builder = document.querySelector(".task-builder");
const playedList = document.querySelector(".played-list");
const playedCount = document.querySelector(".p-count");
const pStage = document.querySelector(".p-stage");
const pLang = document.querySelector(".p-lang");
const pSort = document.querySelector(".p-sort");
const pLater = document.querySelector(".p-later");
const chosenPlayed = new Set();

function stageOf(conversationId) {
  if (conversationId.startsWith("TRAINING")) return "TRAINING";
  if (conversationId.startsWith("REF")) return "REF";
  const first = conversationId.charAt(0);
  return first === "M" ? "P" : first; // pilot and main sessions together under «pilot»
}

function showPlayedChoice() {
  const rate = typeSelect.value === "RATE";
  builder.hidden = rate && !pLater.checked;
  playedList.closest("fieldset").classList.toggle("is-later", pLater.checked);
  buildId();
}

function fillPlayed() {
  const items = (data.played || []).filter(function (item) {
    return (!pStage.value || stageOf(item.conversation_id) === pStage.value) &&
      (!pLang.value || item.language === pLang.value);
  });
  const order = {
    newest: function (a, b) { return (b.played_at || "").localeCompare(a.played_at || ""); },
    number: function (a, b) { return a.conversation_id.localeCompare(b.conversation_id); },
    fewest: function (a, b) { return a.raters - b.raters || a.conversation_id.localeCompare(b.conversation_id); },
  }[pSort.value];
  items.sort(order);
  playedList.replaceChildren();
  for (const item of items) {
    const label = make("label", "pick-item");
    const box = make("input");
    box.type = "checkbox";
    box.value = item.conversation_id;
    box.checked = chosenPlayed.has(item.conversation_id);
    box.addEventListener("change", function () {
      if (box.checked) chosenPlayed.add(box.value); else chosenPlayed.delete(box.value);
      countPlayed();
    });
    const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const when = item.played_at
      ? Number(item.played_at.slice(8, 10)) + " " + MONTHS[Number(item.played_at.slice(5, 7)) - 1] + ", " + item.played_at.slice(11, 16)
      : "copy put in by hand";
    label.append(box, " ", make("span", "pick-id", item.conversation_id),
                 make("span", "pick-meta", (item.language || "?") + " · " + when + " · " +
                   (item.raters ? item.rated + " of " + item.raters + " rated" : "no raters yet")));
    playedList.append(label);
  }
  if (items.length === 0) playedList.append(make("p", "rows-empty", "Nothing played in this group yet."));
  countPlayed();
}

function countPlayed() {
  playedCount.textContent = chosenPlayed.size ? chosenPlayed.size + " chosen" : "";
}

for (const field of [pStage, pLang, pSort]) field.addEventListener("change", fillPlayed);
pLater.addEventListener("change", showPlayedChoice);
document.querySelector(".p-all").addEventListener("click", function () {
  for (const box of playedList.querySelectorAll("input")) { box.checked = true; chosenPlayed.add(box.value); }
  countPlayed();
});
document.querySelector(".p-none").addEventListener("click", function () {
  chosenPlayed.clear();
  for (const box of playedList.querySelectorAll("input")) box.checked = false;
  countPlayed();
});

// Who (5 Dec): people by role, any number of them
function fillWho() {
  const roles = [["RATER", "Raters"], ["EXPERT", "Reference rater"], ["TEAM", "Team"], ["ADMIN", "Admin"]];
  for (const [role, title] of roles) {
    const people = data.people.filter(function (p) { return p.role === role; })
      .sort(function (a, b) { return a.name.localeCompare(b.name); });
    if (people.length === 0) continue;
    const group = make("div", "who-group");
    group.append(make("p", "who-title", title));
    for (const person of people) {
      const label = make("label", "pick-item");
      const box = make("input");
      box.type = "checkbox";
      box.value = person.id;
      box.dataset.role = role;
      box.addEventListener("change", countWho);
      // the languages beside the name (14 Dec 2026): a transcript or a session in a language the person has
      label.append(box, " " + person.name + (person.languages ? " · " + person.languages.join(" ") : ""));
      group.append(label);
    }
    whoList.append(group);
  }
}

function chosenPeople() {
  return Array.from(whoList.querySelectorAll("input:checked")).map(function (box) { return box.value; });
}

function countWho() {
  const n = chosenPeople().length;
  whoCount.textContent = n ? n + " chosen" : "";
}

function pickRole(roles) {
  for (const box of whoList.querySelectorAll("input")) box.checked = roles.includes(box.dataset.role);
  countWho();
}
document.querySelector(".pick-raters").addEventListener("click", function () { pickRole(["RATER"]); });
document.querySelector(".pick-team").addEventListener("click", function () { pickRole(["TEAM", "ADMIN"]); });
document.querySelector(".pick-none").addEventListener("click", function () { pickRole([]); });
typeSelect.addEventListener("change", showTypeFields);

let formFilled = false;
function fillForm() {
  if (formFilled) return; // once
  formFilled = true;
  fillWho();
  // «Assign a task» on the Team tab (14 Dec 2026): that person is chosen already
  const wanted = new URLSearchParams(location.search).get("for");
  if (wanted) {
    for (const box of whoList.querySelectorAll("input")) if (box.value === wanted) box.checked = true;
    countWho();
  }
  for (const person of data.people.slice().sort(function (a, b) { return a.name.localeCompare(b.name); })) {
    filterPerson.append(new Option(person.name + " · " + person.role, person.id));
  }
  cardSelect.append(new Option("no card", ""));
  for (const card of data.cards) {
    cardSelect.append(new Option(/^\d$/.test(card) ? "Role card " + card : card, card));
  }
  for (const probe of data.probes) {
    const label = make("label", "probe-choice");
    const box = make("input");
    box.type = "checkbox";
    box.value = probe.id;
    label.append(box, " " + probe.id + " · " + probe.label);
    probeBox.append(label);
  }
  buildId();
  showTypeFields();
}

// 3. The list: one group per person, in the order of the table
function whenText(task) {
  const parts = [];
  if (task.opens_at) parts.push("opens " + task.opens_at.replace("+03:00", ""));
  if (task.closes_at) parts.push("closes " + task.closes_at.replace("+03:00", ""));
  if (task.time_limit_minutes) parts.push(task.time_limit_minutes + " min");
  return parts.join(" · ");
}

function makeTaskRow(task, byConversation) {
  const row = make("li", "row slot-row" + (task.state === "done" ? " slot-past" : ""));
  const main = make("span", "slot-main");
  main.append(make("span", "task-mark", STATES[task.state] || "?"));
  main.append(make("span", "slot-who", byConversation
    ? task.name + " · " + task.label
    : task.label + " · " + (task.conversation_id || task.place)));  // blind: the place, not the number
  const details = [];
  if (task.transcript_code) details.push(task.transcript_code);  // the code the person sees on My page (6 Dec)
  if (task.card) details.push(/^\d$/.test(task.card) ? "card " + task.card : task.card);
  if (task.probe) details.push("test lines " + task.probe);
  if (task.mode === "V") details.push("by voice");
  if (task.note) details.push("note: «" + task.note + "»");
  if (whenText(task)) details.push(whenText(task));
  if (task.waits_for_transcript && task.state !== "done") details.push("not played yet");
  // «Start again» so far (6 Dec): by the person (with their reason) or by an assigner
  for (const again of task.restarts || []) {
    details.push("started again " + again.time.slice(0, 16).replace("T", " ") + " "
      + (again.by_self ? "by themselves: «" + again.reason + "»" : "by " + again.by + (again.reason ? ": «" + again.reason + "»" : "")));
  }
  if (details.length) main.append(make("span", "slot-meta", details.join(" · ")));
  row.append(main);

  const actions = make("span", "slot-actions");
  // «Start again»: a «Play the client» task that was started or done (4 Dec): the conversation so far is set aside
  if (data.may_assign && task.type === "GENERATE" && task.state !== "waiting") {
    const again = make("button", "quiet-button", "Start again");
    again.type = "button";
    const sureAgain = make("span", "test-sure");
    sureAgain.hidden = true;
    const yesAgain = make("button", "quiet-button", "Yes, start again");
    yesAgain.type = "button";
    const noAgain = make("button", "quiet-button", "No");
    noAgain.type = "button";
    sureAgain.append(make("span", "", "The conversation so far is kept aside (not rated); the task opens fresh. "), yesAgain, noAgain);
    again.addEventListener("click", function () { busy = true; again.hidden = true; sureAgain.hidden = false; });
    noAgain.addEventListener("click", function () { busy = false; sureAgain.hidden = true; again.hidden = false; });
    yesAgain.addEventListener("click", async function () {
      yesAgain.disabled = true;
      const answer = await post("/api/team/tasks/restart", { key: task.key });
      busy = false;
      if (answer.result !== "ok") showProblem(errorText(answer.result));
      refresh();
    });
    actions.append(again, sureAgain);
  }
  if (data.may_assign && task.state !== "done") {
    const times = make("button", "quiet-button", "Edit"); // times and the note
    times.type = "button";
    times.addEventListener("click", function () { openTimes(row, task); });
    const remove = make("button", "quiet-button", "Remove");
    remove.type = "button";
    const sure = make("span", "test-sure");
    sure.hidden = true;
    const yes = make("button", "quiet-button", "Yes, remove");
    yes.type = "button";
    const no = make("button", "quiet-button", "No");
    no.type = "button";
    sure.append(make("span", "", task.state === "started" ? "Started already. Remove anyway? " : "Remove this task? "), yes, no);
    remove.addEventListener("click", function () { busy = true; remove.hidden = true; sure.hidden = false; });
    no.addEventListener("click", function () { busy = false; sure.hidden = true; remove.hidden = false; });
    yes.addEventListener("click", async function () {
      yes.disabled = true;
      const answer = await post("/api/team/tasks/remove", { key: task.key });
      busy = false;
      if (answer.result !== "ok") showProblem(errorText(answer.result));
      refresh();
    });
    actions.append(times, remove, sure);
  }
  if (actions.children.length) row.append(actions);
  return row;
}

function toLocalField(value) {
  return value ? value.replace(" ", "T").slice(0, 16) : "";
}

function openTimes(row, task) {
  if (row.querySelector(".times-form")) return;
  busy = true;
  const edit = make("form", "book-form times-form");
  const opens = make("input");
  opens.type = "datetime-local";
  opens.value = toLocalField(task.opens_at);
  const closes = make("input");
  closes.type = "datetime-local";
  closes.value = toLocalField(task.closes_at);
  const limit = make("input");
  limit.type = "number";
  limit.min = "1";
  limit.placeholder = "no limit";
  limit.value = task.time_limit_minutes;
  const opensLabel = make("label", "book-field", "Opens");
  opensLabel.append(opens);
  const closesLabel = make("label", "book-field", "Closes");
  closesLabel.append(closes);
  const limitLabel = make("label", "book-field", "Minutes");
  limitLabel.append(limit);
  const note = make("input");
  note.type = "text";
  note.maxLength = 200;
  note.value = task.note || "";
  const noteLabel = make("label", "book-field", "Note");
  noteLabel.append(note);
  const save = make("button", "admit", "Save");
  save.type = "submit";
  const cancel = make("button", "quiet-button", "Cancel");
  cancel.type = "button";
  edit.append(opensLabel, closesLabel, limitLabel, noteLabel, save, cancel);
  cancel.addEventListener("click", function () { busy = false; edit.remove(); });
  edit.addEventListener("submit", async function (event) {
    event.preventDefault();
    const answer = await post("/api/team/tasks/times", {
      key: task.key, opens_at: opens.value, closes_at: closes.value, time_limit_minutes: limit.value, note: note.value,
    });
    if (answer.result !== "ok") {
      showProblem(errorText(answer.result));
      return;
    }
    busy = false;
    refresh();
  });
  row.append(edit);
}

// 3b. The list (5 Dec): filters by role, person, task, stage; grouped by person or by conversation;
//     sorted by the table's order, the number, the opening time, or open tasks first
const SORT_TASKS = {
  table: function () { return 0; },
  number: function (a, b) { return a.conversation_id.localeCompare(b.conversation_id) || a.name.localeCompare(b.name); },
  opens: function (a, b) { return (a.opens_at || "").localeCompare(b.opens_at || ""); },
  state: function (a, b) { return ["started", "waiting", "done"].indexOf(a.state) - ["started", "waiting", "done"].indexOf(b.state); },
};

function drawList() {
  if (busy) return;
  groups.replaceChildren();
  const shown = data.tasks.filter(function (task) {
    return (showDone.checked || task.state !== "done") &&
      (!filterPerson.value || task.person === filterPerson.value) &&
      (!filterRole.value || task.role === filterRole.value) &&
      (!filterType.value || task.type === filterType.value) &&
      (!filterStage.value || (task.conversation_id && stageOf(task.conversation_id) === filterStage.value));
  }).map(function (task, index) { return Object.assign({ index: index }, task); });
  const sorter = SORT_TASKS[sortBy.value] || SORT_TASKS.table;
  shown.sort(function (a, b) { return sorter(a, b) || a.index - b.index; });

  const byConversation = groupBy.value === "conversation";
  const keyOf = function (task) { return byConversation ? (task.conversation_id || task.place) : task.person; };
  const grouped = new Map();
  for (const task of shown) {
    if (!grouped.has(keyOf(task))) grouped.set(keyOf(task), []);
    grouped.get(keyOf(task)).push(task);
  }
  const keys = Array.from(grouped.keys());
  if (byConversation) keys.sort(); else keys.sort(function (a, b) { return grouped.get(a)[0].name.localeCompare(grouped.get(b)[0].name); });
  for (const key of keys) {
    const tasks = grouped.get(key);
    const all = data.tasks.filter(function (t) { return keyOf(t) === key; });
    const done = all.filter(function (t) { return t.state === "done"; }).length;
    const group = make("div", "task-group");
    const title = byConversation
      ? key + " · " + all.length + " " + (all.length === 1 ? "person" : "people") + " · " + done + " done"
      : tasks[0].name + " · " + tasks[0].role + " · " + done + " of " + all.length + " done";
    group.append(make("h3", "slot-day", title));
    const list = make("ul", "rows");
    for (const task of tasks) list.append(makeTaskRow(task, byConversation));
    group.append(list);
    groups.append(group);
  }
  empty.hidden = shown.length > 0;
  count.textContent = data.tasks.length ? data.tasks.filter(function (t) { return t.state !== "done"; }).length + " open · " +
    data.tasks.length + " in all" + (shown.length !== data.tasks.length ? " · " + shown.length + " shown" : "") : "";
}

for (const field of [filterPerson, filterRole, filterType, filterStage, groupBy, sortBy, showDone]) {
  field.addEventListener("change", drawList);
}

function showProblem(text) {
  problem.textContent = text;
  problem.hidden = false;
}

// 4. Add
form.addEventListener("submit", async function (event) {
  event.preventDefault();
  answerLine.hidden = true;
  const values = new FormData(form);
  const play = typeSelect.value === "GENERATE";
  const probes = play ? Array.from(probeBox.querySelectorAll("input:checked")).map(function (box) { return box.value; }) : [];
  const people = chosenPeople();
  const picked = !play && !pLater.checked ? Array.from(chosenPlayed) : [];
  if (people.length === 0) {
    answerLine.textContent = "Choose who gets the task.";
    answerLine.classList.remove("task-ok");
    answerLine.hidden = false;
    return;
  }
  if (!play && !pLater.checked && picked.length === 0) {
    answerLine.textContent = "Choose at least one played conversation (or «Not played yet»).";
    answerLine.classList.remove("task-ok");
    answerLine.hidden = false;
    return;
  }
  const answer = await post("/api/team/tasks/add", {
    people: people,
    task_type: values.get("task_type"),
    conversation_id: picked.length ? "" : values.get("conversation_id"),
    conversation_ids: picked,
    card: play ? values.get("card") : "",
    probe: probes.join("+"),
    mode: play && values.get("mode") === "V" ? "V" : "",
    note: values.get("note") || "",
    opens_at: values.get("opens_at") || "",
    closes_at: values.get("closes_at") || "",
    time_limit_minutes: play ? "" : (values.get("time_limit_minutes") || ""),
  });
  answerLine.textContent = answer.result === "added"
    ? "Added: " + answer.added + (answer.skipped ? " · already there: " + answer.skipped : "") + (answer.warning ? " · " + answer.warning : "")
    : errorText(answer.result);
  answerLine.classList.toggle("task-ok", answer.result === "added");
  answerLine.hidden = false;
  refresh();
});

// 5. Start: ask the server, and again every 15 seconds (others change tasks too)
async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/tasks");
  } catch (trouble) {
    showProblem("No connection to the server. Trying again...");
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
  data = await response.json();
  addSection.hidden = !data.may_assign;
  fillForm();
  const played = JSON.stringify(data.played || []);
  if (played !== lastPlayed) { // drawn again only when it changed: a choice in progress is kept
    lastPlayed = played;
    fillPlayed();
  }
  drawList();
  if (data.may_assign) drawTransfers();
}
let lastPlayed = "";

// «Give it up» (13 Dec 2026): every request, newest first, with both reasons
const TRANSFER_STATES = { open: "waiting for an answer", accepted: "taken", declined: "declined", withdrawn: "withdrawn",
  gone: "no longer possible", expired: "expired: nobody took it in time" };
async function drawTransfers() {
  let answer;
  try {
    const response = await fetch("/api/team/task-transfers");
    if (!response.ok) return;
    answer = await response.json();
  } catch (trouble) {
    return;
  }
  const items = answer.transfers || [];
  document.querySelector(".transfers-section").hidden = items.length === 0;
  document.querySelector(".transfers-count").textContent = items.filter(function (t) { return t.status === "open"; }).length
    ? "(" + items.filter(function (t) { return t.status === "open"; }).length + " open)" : "";
  const rows = document.querySelector(".transfers-rows");
  rows.replaceChildren();
  for (const item of items) {
    const at = new Date(item.asked_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
    const until = item.expires_at ? new Date(item.expires_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" }) : "";
    let text = at + " · " + item.task + " · " + item.from_name + " → " + item.to_name + ": «" + item.reason + "»" +
      (item.status === "open" && until ? " · until " + until : "") + " · " + (TRANSFER_STATES[item.status] || item.status);
    if (item.answered_by_name && item.status !== "withdrawn") text += " by " + item.answered_by_name;
    if (item.answer_reason) text += ": «" + item.answer_reason + "»";
    rows.append(make("li", "row transfer-row transfer-" + item.status, text));
  }
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 15000);
