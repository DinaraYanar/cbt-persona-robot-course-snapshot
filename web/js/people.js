// The Team tab (Dinara, 14 Dec 2026): everyone in the team in one table, sorted by any column; a name opens a card
// with what can be done for that person (assign a task, assign as a supervisor, languages, e-mail, password, a
// rater's progress and exam results), and «Message to all» on top. The lead sees all of it; those who assign tasks
// see the table and «Assign» (the server sends them no addresses). Asks the server again every 30 seconds, but not
// while a card is being used.

const problem = document.querySelector(".team-problem");
const head = document.querySelector(".people-head");
const body = document.querySelector(".people-rows");
const ROLE_NAMES = { ADMIN: "Lead", TEAM: "Team", RATER: "Rater", EXPERT: "Reference rater" };

let data = null;
let openId = null;      // the person whose card is open
let busy = false;       // a card is being used: no redraw
let sortKey = "name";
let sortUp = true;

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function whenText(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit",
    minute: "2-digit", timeZone: "Europe/Istanbul" });
}

async function post(address, payload) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload) });
    return await response.json();
  } catch (trouble) {
    return null;
  }
}

// 1. The table
function columns() {
  const list = [["name", "Name"], ["role", "Role"], ["languages", "Languages"]];
  if (data.lead) list.push(["email", "E-mail"]);
  list.push(["tasks", "Tasks open / done"]);
  return list;
}

function valueOf(person, key) {
  if (key === "languages") return person.languages.join(" ");
  if (key === "tasks") return person.tasks_open * 10000 + person.tasks_done;
  if (key === "role") return ROLE_NAMES[person.role] || person.role;
  return (person[key] || "").toString().toLowerCase();
}

function sorted() {
  return data.people.slice().sort(function (a, b) {
    const x = valueOf(a, sortKey);
    const y = valueOf(b, sortKey);
    const order = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
    return (sortUp ? order : -order) || a.name.localeCompare(b.name);
  });
}

function drawHead() {
  head.replaceChildren();
  for (const [key, title] of columns()) {
    const th = make("th", "", "");
    const button = make("button", "people-sort", title);
    button.type = "button";
    if (key === sortKey) button.setAttribute("aria-sort", sortUp ? "ascending" : "descending");
    button.addEventListener("click", function () {
      sortUp = key === sortKey ? !sortUp : true;
      sortKey = key;
      draw();
    });
    th.append(button);
    head.append(th);
  }
}

function draw() {
  drawHead();
  body.replaceChildren();
  for (const person of sorted()) {
    const row = make("tr", "people-row" + (person.id === openId ? " people-open" : ""));
    row.tabIndex = 0;
    row.append(make("td", "people-name", person.name + (person.me ? " (you)" : "")));
    row.append(make("td", "", ROLE_NAMES[person.role] || person.role));
    row.append(make("td", "", person.languages.join(" ")));
    if (data.lead) row.append(make("td", "", person.email || "–"));
    row.append(make("td", "", person.tasks_open + " / " + person.tasks_done));
    const toggle = function () { openId = openId === person.id ? null : person.id; busy = false; draw(); };
    row.addEventListener("click", toggle);
    row.addEventListener("keydown", function (event) { if (event.key === "Enter") toggle(); });
    body.append(row);
    if (person.id === openId) body.append(card(person));
  }
  document.querySelector(".people-count").textContent = "(" + data.people.length + ")";
  document.querySelector(".people-empty").hidden = data.people.length > 0;
}

// 2. The card of one person
function action(title) {
  const line = make("div", "people-action", "");
  line.append(make("span", "people-action-title", title));
  return line;
}

function said(line, text) {
  let note = line.querySelector(".people-said");
  if (note === null) {
    note = make("span", "people-said", "");
    note.setAttribute("role", "status");
    line.append(note);
  }
  note.textContent = text;
}

function card(person) {
  const row = make("tr", "people-card");
  const cell = make("td", "", "");
  cell.colSpan = columns().length;
  const box = make("div", "people-actions", "");
  box.addEventListener("focusin", function () { busy = true; });

  // Assign a task: the Tasks tab, «Add a task», with this person chosen
  const task = action("Assign a task");
  const go = make("a", "quiet-button", "Add a task for " + person.name.split(" ")[0]);
  go.href = "tasks.html?for=" + encodeURIComponent(person.id) + "#add";
  task.append(go);
  box.append(task);

  // Assign as a supervisor (team members): one of the booked sessions that are not over
  if (person.supervisor_id) {
    const line = action("Assign as supervisor");
    const choices = data.slots.filter(function (slot) { return slot.supervisor_id !== person.supervisor_id; });
    if (choices.length === 0) {
      line.append(make("span", "people-said", "No booked session to give."));
    } else {
      const select = make("select", "", "");
      for (const slot of choices) {
        const when = slot.kind === "day" ? slot.start.slice(0, 10) + ", any time" : whenText(slot.start);
        const now = slot.supervisor_name ? "now " + slot.supervisor_name.split(" ")[0] : "nobody yet";
        select.append(new Option(slot.participant_code + " · S" + slot.session + " · " + slot.language + " · " + when + " · " + now, slot.id));
      }
      const give = make("button", "quiet-button", "Assign");
      give.type = "button";
      give.addEventListener("click", async function () {
        const slot = choices.find(function (s) { return s.id === select.value; });
        give.disabled = true;
        const payload = { id: slot.id, supervisor: person.supervisor_id, expected: slot.supervisor_id };
        let answer = await post("/api/team/schedule/supervisor", payload);
        if (answer && answer.result === "wrong_language" && await window.ask("Assign anyway?",
          person.name + " does not have " + answer.language + " on the list of languages.", "Assign anyway", "Cancel")) {
          payload.anyway = true;
          answer = await post("/api/team/schedule/supervisor", payload);
        }
        give.disabled = false;
        said(line, answer === null ? "No connection. Try again." : answer.result === "set" ? "Done: " + person.name + " supervises it, and gets the letter."
          : answer.result === "already" ? "Someone changed it meanwhile: now " + answer.by + "." : answer.result === "wrong_language" ? "Not changed."
          : "Not done: " + answer.result);
        busy = false;
        refresh();
      });
      line.append(select, give);
    }
    box.append(line);
  }

  // A rater: progress and exam results on the Progress tab, only this person
  if (person.role === "RATER" || person.role === "EXPERT") {
    const line = action("Ratings");
    const progress = make("a", "quiet-button", "See progress");
    progress.href = "progress.html?who=" + encodeURIComponent(person.name) + "#testing";
    const exams = make("a", "quiet-button", "See exam results");
    exams.href = "progress.html?who=" + encodeURIComponent(person.name) + "#exams";
    line.append(progress, exams);
    box.append(line);
  }

  if (data.lead) {
    // Languages
    const line = action("Languages");
    const boxes = [];
    for (const language of data.languages) {
      const label = make("label", "", "");
      const tick = make("input", "", "");
      tick.type = "checkbox";
      tick.value = language;
      tick.checked = person.languages.includes(language);
      tick.disabled = language === "EN"; // everyone in the team speaks English
      label.append(tick, " " + language);
      boxes.push(tick);
      line.append(label);
    }
    const save = make("button", "quiet-button", "Save");
    save.type = "button";
    save.addEventListener("click", async function () {
      const answer = await post("/api/team/people/languages", { person: person.id,
        languages: boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }) });
      said(line, answer && answer.result === "saved" ? "Saved." : "Not saved.");
      busy = false;
      refresh();
    });
    line.append(save);
    box.append(line);

    // E-mail
    const mail = action("E-mail");
    const field = make("input", "", "");
    field.type = "email";
    field.value = person.email || "";
    field.placeholder = "name@example.com";
    const keep = make("button", "quiet-button", "Save");
    keep.type = "button";
    keep.addEventListener("click", async function () {
      const answer = await post("/api/team/member-email", { person: person.id, email: field.value.trim() });
      said(mail, answer === null ? "No connection." : answer.result === "saved" ? "Saved." : answer.result === "removed" ? "Removed."
        : answer.result === "taken" ? "Someone else has this address." : answer.result === "bad_address" ? "This is not an e-mail address." : "Not saved.");
      busy = false;
      refresh();
    });
    mail.append(field, keep);
    box.append(mail);

    // Password
    if (!person.me) {
      const pass = action("Password");
      const reset = make("button", "quiet-button", "Reset password");
      reset.type = "button";
      reset.addEventListener("click", async function () {
        const how = person.email ? "They get a link by e-mail (30 minutes) and choose a new password; the old one works until then."
          : "There is no e-mail address: the password is cleared, and at the next login with their personal code they choose a new one.";
        if (!await window.ask("Reset " + person.name + "'s password?", how, "Reset", "Cancel")) return;
        const answer = await post("/api/team/people/reset-password", { person: person.id });
        said(pass, answer === null ? "No connection." : answer.result === "link_sent" ? "The link went to " + person.email + "."
          : answer.result === "cleared" ? "Cleared: they choose a new password at their next login." : answer.result === "letter_failed"
          ? "The letter could not be sent (see Problems)." : "Not done: " + answer.result);
      });
      pass.append(reset);
      box.append(pass);
    }
  }
  cell.append(box);
  row.append(cell);
  return row;
}

// 3. Message to all (the lead)
const announceSection = document.querySelector(".announce-section");
document.querySelector(".announce-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const text = document.querySelector(".announce-text");
  const note = document.querySelector(".announce-said");
  if (!text.value.trim()) { note.textContent = "Write the message first."; return; }
  if (!await window.ask("Send this to everyone?", "It shows in everyone's Messages.", "Send", "Cancel")) return;
  const answer = await post("/api/team/announce", { text: text.value });
  if (answer && answer.result === "sent") {
    text.value = "";
    note.textContent = "Sent.";
    refresh();
  } else {
    note.textContent = answer === null ? "No connection. Try again." : "Not sent: " + answer.result;
  }
});

function drawAnnouncements() {
  announceSection.hidden = !data.lead;
  const list = document.querySelector(".announce-rows");
  list.replaceChildren();
  for (const item of data.announcements) {
    const row = make("li", "row", "");
    row.append(make("span", "row-detail", whenText(item.time) + " · " + item.by), make("span", "inbox-text", item.text));
    list.append(row);
  }
}

async function refresh() {
  try {
    const response = await fetch("/api/team/people");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    if (response.status === 403) {
      problem.textContent = "This page is for the project lead and those who assign tasks.";
      problem.hidden = false;
      return;
    }
    data = await response.json();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  problem.hidden = true;
  drawAnnouncements();
  if (!busy) draw();
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 30000);
