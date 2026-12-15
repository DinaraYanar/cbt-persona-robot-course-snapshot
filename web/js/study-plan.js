// The Study plan tab (study-plan.html), Dinara's decisions of 11 Dec 2026: the rows of the Latin square
// and the invitations. Only the lead and the coordinator (the server says 403 to everyone else).
//
// Plan:
// 1. The parts of the page and small helpers.
// 2. The rows of the plan: held (by a code, since) or open; «Remove» on an open row.
// 3. «Add a row»: language, text or voice, a character and a gender for each session.
// 4. Invitations: make a code; turn a participant who has not started into an invitation; the list.
// 5. Start, and a fresh look every 30 seconds.

// 1. The parts of the page
const problem = document.querySelector(".team-problem");
const planRows = document.querySelector(".plan-rows");
const rowNote = document.querySelector(".row-note");
const inviteRows = document.querySelector(".invite-rows");
const inviteMade = document.querySelector(".invite-made");
const releaseNote = document.querySelector(".release-note");
const CHARACTERS = [["EXP", "EXP (expert)"], ["GUI", "GUI (guide)"], ["SUP", "SUP (supporter)"]];
const GENDERS = [["F", "F (female)"], ["M", "M (male)"], ["X", "X (androgynous)"]];
const ERRORS = {
  bad_choice: "Choose a language, and text or voice.",
  not_a_square_row: "Each character once and each gender once, please (a row of the Latin square).",
  taken: "This number was just taken. The page is refreshed; please try again.",
  not_open: "This row is held by a participant: it cannot be removed.",
  unknown_code: "This code has no row in participants.csv.",
  started: "This participant has already booked or started: their row stays theirs.",
  not_allowed: "Only the lead and the coordinator can do this.",
  bad_address: "This does not look like an e-mail address.",
};
let removing = ""; // the row whose «Remove?» question is open (it survives the refresh)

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

function say(line, text) {
  line.textContent = text;
  line.hidden = false;
}

function when(iso) {
  return iso ? iso.slice(0, 16).replace("T", " ") : "";
}

// 2. The rows
function placesText(places) {
  const parts = [];
  for (const language of ["TR", "EN", "RU"]) {
    const free = places[language] || { text: 0, voice: 0 };
    parts.push(language + ": " + free.text + " text, " + free.voice + " voice");
  }
  return "Open rows (one row = one person, three sessions): " + parts.join(" · ");
}

function drawRows(rows) {
  document.querySelector(".rows-count").textContent = String(rows.length);
  planRows.replaceChildren();
  for (const row of rows) {
    const item = make("li", "row slot-row");
    item.append(make("span", "slot-who", row.number + " · " + row.language + " · " + row.mode));
    item.append(make("span", "slot-meta", row.order.map(function (o, i) { return "S" + (i + 1) + " " + o; }).join(" → ")));
    if (row.state === "held") {
      item.append(make("span", "slot-duty", "held by " + row.code + (row.since ? " since " + when(row.since) : "") +
        (row.withdrawn ? " · withdrawn: the row is incomplete" : "")));
    } else if (removing === row.number) {
      const sure = make("span", "test-sure");
      const yes = make("button", "quiet-button", "Yes, remove " + row.number);
      yes.type = "button";
      yes.addEventListener("click", async function () {
        yes.disabled = true;
        const answer = await post("/api/team/plan/rows/remove", { number: row.number });
        removing = "";
        if (answer.result !== "removed") say(rowNote, errorText(answer.result));
        refresh();
      });
      const no = make("button", "quiet-button", "No");
      no.type = "button";
      no.addEventListener("click", function () { removing = ""; refresh(); });
      sure.append(make("span", "", "Remove this open row from the plan? "), yes, no);
      item.append(sure);
    } else {
      item.append(make("span", "slot-duty slot-no-duty", "open"));
      const remove = make("button", "quiet-button", "Remove");
      remove.type = "button";
      remove.addEventListener("click", function () { removing = row.number; refresh(); });
      item.append(remove);
    }
    planRows.append(item);
  }
}

// 3. Add a row: a character and a gender for each of the three sessions
const orderBox = document.querySelector(".row-order");
const DEFAULT_ORDER = [["EXP", "F"], ["GUI", "M"], ["SUP", "X"]];
for (let n = 0; n < 3; n++) {
  const line = make("span", "book-field");
  line.append(make("span", "", "Session " + (n + 1)));
  const character = make("select", "row-character");
  for (const [value, label] of CHARACTERS) {
    const option = make("option", "", label);
    option.value = value;
    character.append(option);
  }
  character.value = DEFAULT_ORDER[n][0];
  const gender = make("select", "row-gender");
  for (const [value, label] of GENDERS) {
    const option = make("option", "", label);
    option.value = value;
    gender.append(option);
  }
  gender.value = DEFAULT_ORDER[n][1];
  line.append(character, gender);
  orderBox.append(line);
}

document.querySelector(".row-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const characters = Array.from(document.querySelectorAll(".row-character")).map(function (s) { return s.value; });
  const genders = Array.from(document.querySelectorAll(".row-gender")).map(function (s) { return s.value; });
  const answer = await post("/api/team/plan/rows", {
    language: document.querySelector(".row-language").value,
    mode: document.querySelector(".row-mode").value,
    order: characters.map(function (c, i) { return [c, genders[i]]; }),
  });
  say(rowNote, answer.result === "added" ? "Added " + answer.number + ": it is open for the next person who books." : errorText(answer.result));
  refresh();
});

// 4. Invitations
function inviteState(item) {
  if (item.closed) return item.closed; // a withdrawn person's code (12 Dec 2026): «withdrawn; was P003»
  if (item.number) return "took " + item.number + " · " + when(item.claimed_at);
  const reminded = item.reminders && item.reminders.length ? " · reminders sent: " + item.reminders.length : "";
  return (item.logged_in ? "logged in, nothing booked yet" : "not used yet") + reminded;
}

function drawInvitations(items) {
  document.querySelector(".invite-count").textContent = String(items.length);
  inviteRows.replaceChildren();
  for (const item of items) {
    const row = make("li", "row slot-row");
    row.append(make("span", "slot-who", item.code + " · " + item.language + " · " + item.mode));
    row.append(make("span", "slot-meta", inviteState(item)));
    row.append(make("span", "slot-note", (item.note ? item.note + " · " : "") + "made by " + item.by + ", " + when(item.made_at) +
      (item.email_on_file ? " · e-mail on file" : "")));
    inviteRows.append(row);
  }
}

document.querySelector(".invite-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const answer = await post("/api/team/plan/invitations", {
    language: document.querySelector(".invite-language").value,
    mode: document.querySelector(".invite-mode").value,
    note: document.querySelector(".invite-note").value,
    email: document.querySelector(".invite-email").value,
  });
  say(inviteMade, answer.result === "made"
    ? "New code: " + answer.code + ". Send it to the person; they book on «My sessions»."
    : errorText(answer.result));
  if (answer.result === "made") {
    document.querySelector(".invite-note").value = "";
    document.querySelector(".invite-email").value = ""; // the address stays on the server only
  }
  refresh();
});

document.querySelector(".release-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const code = document.querySelector(".release-code").value.trim().toUpperCase();
  if (!code) return;
  const answer = await post("/api/team/plan/release", { participant_code: code, mode: document.querySelector(".release-mode").value });
  say(releaseNote, answer.result === "released"
    ? code + " is an invitation now; " + answer.number + " is open again. The code still works."
    : errorText(answer.result));
  if (answer.result === "released") document.querySelector(".release-code").value = "";
  refresh();
});

// 5. Start
async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/plan");
  } catch (trouble) {
    say(problem, "No connection to the server. Trying again...");
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }
  if (response.status === 403) {
    window.location.href = "home.html"; // only the lead and the coordinator
    return;
  }
  problem.hidden = true;
  const data = await response.json();
  document.querySelector(".plan-places").textContent = placesText(data.free_places || {}) + " · next number: " + data.next_number;
  drawRows(data.rows || []);
  drawInvitations(data.invitations || []);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 30000);
