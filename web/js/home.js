// "My page" (Dinara, 13 Dec 2026): a summary of the other tabs. One card per tab with what needs me first
// (Messages, My tasks, Sessions now, My next sessions, Flags, Participants, Pilot); each card is a link to its tab.
// Below: my sessions in my calendar, and the settings (alerts: alerts.js; the password).
//
// 1. refresh: ask the server (/api/team/home and /api/team/messages) and fill the cards.
// 2. The calendar link. 3. "Log out". 4. The password. 5. Start: refresh now, then every REFRESH_EVERY ms.

const REFRESH_EVERY = 5000;
const problem = document.querySelector(".team-problem");
const helloName = document.querySelector(".hello-name");
const logoutButton = document.querySelector(".logout");

// A small helper: make an element with a class and a text
function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text; // textContent: data from the server stays text
  return element;
}

// The times of My page: Turkey time
const TURKEY = "Europe/Istanbul";
function whenOf(slot) {
  if (slot.kind === "open") return "any time, until cancelled";
  const day = new Date(slot.start).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: TURKEY });
  if (slot.kind === "day") return day + ", any time";
  return day + ", " + new Date(slot.start).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TURKEY });
}

// One card: its big number, its line, and whether it needs me (a coloured edge)
function fillCard(name, number, text, needsMe, show) {
  const card = document.querySelector(".card-" + name);
  if (!card) return;
  card.hidden = show === false;
  card.querySelector(".card-number").textContent = number;
  card.querySelector(".card-text").textContent = text;
  card.classList.toggle("card-needs-me", needsMe === true);
}

async function drawMessages() {
  try {
    const response = await fetch("/api/team/messages");
    if (!response.ok) return;
    const data = await response.json();
    const waiting = data.items.filter(function (item) { return item.action; });
    fillCard("messages", waiting.length ? String(waiting.length) : "0",
      waiting.length ? waiting.slice(0, 2).map(function (item) { return item.text; }).join(" · ") + (waiting.length > 2 ? " …" : "")
        : "Nothing waits for you.", waiting.length > 0);
  } catch (trouble) {
    // the next refresh tries again
  }
}

function drawSessions(sessions) {
  const needs = [];
  if (sessions.asks_human > 0) needs.push(sessions.asks_human + " ask" + (sessions.asks_human === 1 ? "s" : "") + " for a human");
  if (sessions.safety_flags > 0) needs.push(sessions.safety_flags + " with a safety flag");
  let text;
  if (needs.length > 0) text = "Needs you: " + needs.join(", ") + ".";
  else if (sessions.waiting > 0) text = sessions.waiting === 1 ? "A participant is waiting to be let in." : sessions.waiting + " participants are waiting to be let in.";
  else text = sessions.active ? sessions.active + " in a session; nothing needs you now." : "Nobody is in a session now.";
  fillCard("sessions", String(sessions.waiting + sessions.active), text, needs.length > 0 || sessions.waiting > 0);
}

// 3b. Booked sessions that nobody supervises yet (11 Dec 2026): «Volunteer to supervise».
//     Two at once: the first one supervises, the other is told who.
// 3b1. The calendar link (12 Dec 2026): shown on request, copied, or replaced by a new one
const linkBox = document.querySelector(".calendar-link-box");
const linkUrl = document.querySelector(".calendar-link-url");

async function calendarLink(address, method) {
  try {
    const response = await fetch(address, { method: method });
    const answer = await response.json();
    if (answer.url) {
      linkUrl.value = answer.url;
      linkBox.hidden = false;
    }
  } catch (trouble) {
    // no connection: nothing changes
  }
}

document.querySelector(".calendar-link-show").addEventListener("click", function () {
  if (!linkBox.hidden) {
    linkBox.hidden = true;
    return;
  }
  calendarLink("/api/team/calendar-link", "GET");
});
document.querySelector(".calendar-link-copy").addEventListener("click", function () {
  linkUrl.select();
  if (navigator.clipboard) navigator.clipboard.writeText(linkUrl.value);
});
document.querySelector(".calendar-link-new").addEventListener("click", function () {
  calendarLink("/api/team/calendar-link/new", "POST");
});

// 3b2. Times participants asked for (12 Dec 2026): «I can supervise» books the session
// «My next sessions» (11 Dec 2026): the booked sessions I supervise, the next ones first
function drawMySessions(slots) {
  const next = slots.slice(0, 2).map(function (slot) {
    return whenOf(slot) + " · " + [slot.code, slot.language, "session " + slot.session].join(" ");
  });
  fillCard("next", String(slots.length), slots.length ? next.join("; ") + (slots.length > 2 ? " …" : "")
    : "You supervise no booked session yet. Add your free times on Sessions → Availability.", false);
}

// 1. Ask the server and fill the cards
async function refresh() {
  try {
    const response = await fetch("/api/team/home");
    if (response.status === 401) {
      window.location.href = "login.html"; // not logged in (any more)
      return;
    }
    const home = await response.json();
    problem.hidden = true;
    // "Hello, Dinara." The first word of the name; without a name just "Hello."
    const firstName = home.display_name.trim().split(" ")[0];
    helloName.textContent = firstName === "" ? "" : ", " + firstName;

    // My tasks: how many to do, and the next one
    const open = home.tasks.filter(function (t) { return t.status !== "done"; });
    const startable = open.filter(function (t) { return t.status === "open"; });
    fillCard("tasks", String(open.length),
      home.tasks.length === 0 ? "You have no tasks yet."
        : open.length === 0 ? "All " + home.done + " done. Thank you!"
        : open.length + " to do · " + home.done + " done" + (startable.length ? " · next: " + startable[0].label + (startable[0].purpose ? " (" + startable[0].purpose + ")" : "") : ""),
      startable.length > 0);

    const supervise = home.can_supervise === true;
    for (const name of ["sessions", "next", "flags", "participants"]) {
      document.querySelector(".card-" + name).hidden = !supervise;
    }
    document.querySelector(".calendar-block").hidden = !supervise;
    if (supervise) {
      drawSessions(home.sessions);
      drawMySessions(home.my_sessions || []);
      const summary = home.summary || {};
      const flags = summary.flags_undecided || 0;
      fillCard("flags", String(flags), flags ? flags + " flag" + (flags === 1 ? "" : "s") + " without a decision." : "Every flag has a decision.", flags > 0);
      const held = summary.on_hold || 0;
      fillCard("participants", String(held), held ? held + " participant" + (held === 1 ? " waits" : "s wait") + " for a team decision."
        : "Nobody waits for a team decision.", held > 0);
      const pilot = summary.pilot;
      fillCard("pilot", pilot ? pilot.sessions_done + "/" + pilot.sessions_planned : "",
        pilot ? pilot.started + " participants started, " + pilot.finished + " finished all sessions." : "", false, !!pilot);
    } else {
      document.querySelector(".card-pilot").hidden = true;
    }
    drawMessages();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
  }
}

// 5. "Log out"
logoutButton.addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

// 6. Settings: change the password
const passwordOpen = document.querySelector(".password-open");
const passwordForm = document.querySelector(".change-password");
const passwordCancel = document.querySelector(".password-cancel");
const passwordMessage = document.querySelector(".password-message");

// What the page says for each answer of the server
const PASSWORD_ANSWERS = {
  changed: "Your password is changed. Use the new one from now on.",
  wrong_password: "The current password is not right.",
  weak_password: "The new password must have at least 8 characters.",
  passwords_differ: "The two new passwords are not the same.",
  locked: "Too many wrong tries. Please wait 10 minutes and try again.",
};

function sayAboutPassword(text, ok) {
  passwordMessage.textContent = text;
  passwordMessage.className = "password-message " + (ok ? "done" : "problem");
}

passwordOpen.addEventListener("click", function () {
  passwordForm.hidden = false;
  passwordOpen.hidden = true;
  passwordMessage.textContent = "";
  passwordForm.querySelector("input").focus();
});

passwordCancel.addEventListener("click", function () {
  passwordForm.reset();
  passwordForm.hidden = true;
  passwordOpen.hidden = false;
});

passwordForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const fields = passwordForm.elements;
  if (fields.password.value !== fields.confirm.value) {
    sayAboutPassword(PASSWORD_ANSWERS.passwords_differ, false);
    return;
  }
  let answer = null;
  try {
    const response = await fetch("/api/team/password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        current: fields.current.value,
        password: fields.password.value,
        confirm: fields.confirm.value,
      }),
    });
    answer = await response.json();
  } catch (trouble) {
    sayAboutPassword("No connection to the server. Please try again.", false);
    return;
  }
  const changed = answer.result === "changed";
  sayAboutPassword(PASSWORD_ANSWERS[answer.result] || "The password could not be changed.", changed);
  if (changed) {
    passwordForm.reset();
    // the form closes a moment later; the message stays readable until then
    setTimeout(function () {
      passwordForm.hidden = true;
      passwordOpen.hidden = false;
    }, 4000);
  }
});

// 7. Start
refresh();
setInterval(refresh, REFRESH_EVERY);

// 6. My address for «Forgot your password?» (13 Dec 2026), and for the lead: everyone's
const EMAIL_ANSWERS = { saved: "Saved.", removed: "Removed.", bad_address: "This does not look like an e-mail address.",
  taken: "This address belongs to another account.", no_connection: "No connection. Please try again." };

async function sendJson(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

async function drawMyEmail() {
  try {
    const response = await fetch("/api/team/my-email");
    if (!response.ok) return;
    const email = (await response.json()).email;
    document.querySelector(".my-email-state").textContent = email || "none yet: add it, then you can reset your password yourself";
    const field = document.querySelector(".email-row .my-email-input"); // the Settings row's own field
    if (document.activeElement !== field) field.value = email;
  } catch (trouble) {
    // try again later
  }
}

document.querySelector(".email-row .my-email-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  // its own field (13 Dec 2026: the lead's list below has fields too; the first one on the page was read)
  const answer = await sendJson("/api/team/my-email", { email: event.currentTarget.querySelector(".my-email-input").value.trim() });
  document.querySelector(".my-email-state").textContent = EMAIL_ANSWERS[answer.result] || answer.result;
  setTimeout(drawMyEmail, 2500);
});

async function drawTeamEmails() {
  const block = document.querySelector(".team-emails-block");
  let data;
  try {
    const response = await fetch("/api/team/member-emails");
    if (!response.ok) { block.hidden = true; return; }
    data = await response.json();
  } catch (trouble) {
    return;
  }
  block.hidden = false;
  const people = data.people || [];
  document.querySelector(".team-emails-count").textContent =
    people.filter(function (p) { return p.email; }).length + " of " + people.length + " have one";
  const rows = document.querySelector(".team-emails-rows");
  rows.replaceChildren();
  for (const person of people) {
    const row = make("li", "row", "");
    row.append(make("span", "task-label", person.name));
    row.append(make("span", "row-detail", person.role));
    const form = make("form", "my-email-form team-email-form", "");
    const field = make("input", "my-email-input team-email-input", "");
    field.type = "email";
    field.maxLength = 200;
    field.value = person.email;
    field.placeholder = "no address yet";
    field.setAttribute("aria-label", "E-mail address of " + person.name);
    const save = make("button", "quiet-button", "Save");
    save.type = "submit";
    const said = make("span", "row-detail", "");
    form.append(field, save, said);
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      const answer = await sendJson("/api/team/member-email", { person: person.id, email: field.value.trim() });
      said.textContent = EMAIL_ANSWERS[answer.result] || answer.result;
    });
    row.append(form);
    rows.append(row);
  }
}

drawMyEmail();
drawTeamEmails();

