// The applications (applications.html), ADMIN only. One row per application, newest first; a click opens
// all the answers. «Written to» marks the person as contacted; «Delete» removes the application.

const LABELS = {
  study: { pilot: "pilot", main: "main study", either: "either study" },
  gender: { woman: "woman", man: "man", non_binary: "non-binary", self_describe: "own words", prefer_not: "not said" },
  occupation: { student: "student", employed: "employed", self_employed: "self-employed", not_working: "not working", other: "other" },
  field: { psychology: "psychology", medicine_health: "medicine and health", engineering_technology: "engineering and technology", other: "other field" },
  ai_use: { never: "never", less_than_monthly: "less than monthly", monthly: "a few times a month", weekly: "a few times a week", daily: "every day" },
  cbt_knowledge: { none: "nothing", a_little: "a little", some: "some", a_lot: "a lot" },
};

const listPlace = document.querySelector(".apps-list");
const empty = document.querySelector(".apps-empty");
const count = document.querySelector(".apps-count");
const stateLine = document.querySelector(".apps-state");
const newOnly = document.querySelector(".apps-new-only");
const problem = document.querySelector(".team-problem");
let applications = [];

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function label(kind, value) {
  return (LABELS[kind] || {})[value] || value || "–";
}

function readable(stamp) {
  const when = new Date(stamp);
  return isNaN(when) ? stamp : when.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

async function post(address, body) {
  try {
    const response = await fetch(address, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    return response.ok;
  } catch (trouble) {
    return false;
  }
}

function drawOne(app) {
  const mail = make("details", "note-mail", "");
  const head = make("summary", "note-mail-head", "");
  head.append(make("span", "note-mail-from", app.name || "(no name)"));
  const subject = make("span", "note-mail-subject", "");
  subject.append(make("span", "note-mail-code", app.email));
  subject.append(make("span", "note-mail-facts", " · " + label("study", app.study) + " · " + app.language.toUpperCase() +
    " · " + app.country + " · " + app.age + (app.contacted_by ? " · written to by " + app.contacted_by : "")));
  head.append(subject, make("span", "note-mail-date", readable(app.time)));
  mail.append(head);

  const body = make("div", "note-mail-body", "");
  const rows = [
    ["Gender", app.gender === "self_describe" ? app.gender_text : label("gender", app.gender)],
    ["Does", label("occupation", app.occupation) + (app.field ? " · " + label("field", app.field) : "")],
    ["AI chatbots", label("ai_use", app.ai_use)],
    ["Knows CBT", label("cbt_knowledge", app.cbt_knowledge)],
    ["In our pilot before", app.pilot_before],
    ["Information text read", app.information_text + ", consent: " + app.consent],
  ];
  const list = make("dl", "apps-answers", "");
  for (const [name, value] of rows) {
    list.append(make("dt", "", name), make("dd", "", value));
  }
  body.append(list);

  const actions = make("div", "slot-actions", "");
  const written = make("button", "quiet-button", app.contacted_by ? "Not written to yet" : "Mark as written to");
  written.type = "button";
  written.addEventListener("click", async function () {
    if (await post("/api/admin/applications/contacted", { id: app.id, done: !app.contacted_by })) {
      refresh();
    }
  });
  const remove = make("button", "quiet-button", "Delete");
  remove.type = "button";
  remove.addEventListener("click", async function () {
    if (await window.ask("Delete this application?", "The application of " + app.email + " is deleted. This cannot be undone.", "Delete", "Cancel")) {
      if (await post("/api/admin/applications/delete", { id: app.id, done: true })) {
        refresh();
      }
    }
  });
  actions.append(written, remove);
  body.append(actions);
  mail.append(body);
  return mail;
}

function draw() {
  const shown = applications.filter(function (app) { return !newOnly.checked || !app.contacted_by; });
  listPlace.replaceChildren(...shown.map(drawOne));
  count.textContent = shown.length + " of " + applications.length;
  empty.hidden = applications.length > 0;
}

newOnly.addEventListener("change", draw);

async function refresh() {
  let response;
  try {
    response = await fetch("/api/admin/applications");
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
    window.location.href = "home.html"; // only an ADMIN sees the applications
    return;
  }
  const answer = await response.json();
  applications = answer.applications;
  stateLine.textContent = answer.open
    ? "The form on the Participate page is ON. Only admins see this page."
    : "The form on the Participate page is OFF (it opens after ethics approval: CBT_APPLY_OPEN=1). Only admins see this page.";
  draw();
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
