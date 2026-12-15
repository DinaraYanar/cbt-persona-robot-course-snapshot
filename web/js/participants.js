// The Participants tab (decision of 3 Dec 2026): everyone in the study in one place.
// 1. The pilot participants: number, language, text or voice, code, where they are (from the Schedule data).
// 2. Waiting for a team decision: after a stop or a «no» on the consent screen (from the Sessions data).
// 3. Withdrawn, and (admins) withdraw anyone by code, delete the data of a withdrawn person.
// 4. Test participants (P900-P999): «Start again».
// 5. A participant's sessions, opened under their row, and the conversation of a finished one.
// No names here: names and phone numbers stay on the coordinator's own list.

const REFRESH_EVERY = 5000;
const problem = document.querySelector(".team-problem");
const peopleRows = document.querySelector(".people-rows");
const testRows = document.querySelector(".test-rows");
// The lead only (role ADMIN, 13 Dec 2026): each participant's name and address, from /api/team/contacts;
// null for everyone else (the server refuses them anyway)
let contacts = null;
let lastPeople = []; // the pilot participants of the last refresh (drawn again when a row is opened)
let labels = {}; // participant code -> «P001 · TR · text · CODE» (for the rows of holds and withdrawn)

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // textContent: data from the server stays text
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
  return result === "no_connection" ? "No connection to the server." : "That did not work: " + result + ".";
}

// «Sunday 7 December 14:00» / «..., all day» / «any time»
const ZONE = "Europe/Istanbul";
function whenText(kind, start) {
  if (kind === "open") {
    return "any time, until cancelled";
  }
  const at = new Date(start);
  const day = at.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: ZONE });
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: ZONE });
  return day + (kind === "day" ? ", all day" : " " + time);
}

// «P001 · TR · voice · 94YZ7A»: the number, the language, text or voice, the code (never a name or the condition)
function whoText(item) {
  // The 6-character code is how the team knows a person (11 Dec 2026); the number only for those who see conditions
  return item.language ? item.participant_code + " · " + item.language + " · " + item.mode + (item.number ? " (" + item.number + ")" : "")
    : item.participant_code;
}

// The participants at a glance: who they are on the site, and where they are
const peopleSection = document.querySelector(".people-section");
const STATES = { on_hold: "waiting for a team decision", withdrawn: "withdrawn", unknown: "not in participants.csv" };

function drawPeople(people) {
  peopleSection.hidden = people.length === 0;
  // an opened conversation keeps its place when the rows are drawn again (taking it out resets the scroll)
  const scrolled = new Map();
  peopleRows.querySelectorAll(".person-transcript .view-turns").forEach(function (box) { scrolled.set(box, box.scrollTop); });
  peopleRows.replaceChildren();
  for (const person of people) {
    const row = make("li", "row slot-row person-row");
    row.append(make("span", "slot-who", whoText(person)));
    const contact = contacts && contacts[person.participant_code];
    if (contact && (contact.name || contact.email)) {
      row.append(make("span", "person-contact", [contact.name, contact.email].filter(Boolean).join(" · ")));
    }
    let where;
    if (person.state === "finished") {
      where = "all " + person.total_sessions + " sessions done";
    } else if (STATES[person.state]) {
      where = STATES[person.state];
    } else {
      where = "next: session " + person.next_session + " of " + person.total_sessions + " · " +
        (person.slot ? whenText(person.slot.kind, person.slot.start) : "not booked");
    }
    row.append(make("span", "slot-meta", where));
    const open = openPeople.has(person.participant_code);
    const toggle = make("button", "quiet-button person-toggle", open ? "Hide sessions" : "Sessions");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    toggle.addEventListener("click", function () { toggleSessions(person.participant_code); });
    const right = make("span", "row-right", "");
    right.append(toggle);
    row.append(right);
    peopleRows.append(row);
    if (open) {
      peopleRows.append(sessionDetail(person.participant_code));
    }
  }
  scrolled.forEach(function (top, box) { box.scrollTop = top; });
}

// A participant's sessions (12 Dec 2026), opened under their row: each session done (when, who supervised,
// how it ended, the safety alerts, the questionnaire), booked or not booked. A finished one opens its
// conversation, as «Open» does on the Sessions page. The opened part is kept across the refresh every 5 s.
const openPeople = new Set();
const details = {}; // participant code -> the <li> with their sessions

function toggleSessions(code) {
  if (openPeople.has(code)) {
    openPeople.delete(code);
  } else {
    openPeople.add(code);
    delete details[code]; // opened again: ask the server anew
  }
  drawPeople(lastPeople);
}

function sessionDetail(code) {
  if (!details[code]) {
    const item = make("li", "person-detail", "");
    item.append(make("p", "slot-meta", "Loading..."));
    details[code] = item;
    loadSessions(code, item);
  }
  return details[code];
}

function dateText(iso) {
  const at = new Date(iso);
  return at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "long", timeZone: ZONE }) + " " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: ZONE });
}

function alertText(a) {
  if (a.flag) return a.by + " flagged its own reply (#" + a.message + ")";
  const message = (a.whose ? "a " + a.whose + "'s message" : "message") + " (#" + a.message + ")";
  return a.by + (a.stop ? " stopped the session at " : " flagged ") + message;
}

async function loadSessions(code, item) {
  let data;
  try {
    const response = await fetch("/api/team/participant-sessions?code=" + encodeURIComponent(code));
    data = await response.json();
  } catch (trouble) {
    data = { result: "no_connection" };
  }
  item.replaceChildren();
  if (data.result !== "ok") {
    item.append(make("p", "slot-meta", errorText(data.result)));
    return;
  }
  if (contacts) {
    item.append(nameLine(code));
  }
  item.append(emailLine(code, data));
  for (const one of data.sessions) {
    const box = make("div", "person-session", "");
    const head = make("div", "person-session-head", "");
    head.append(make("span", "slot-who", "Session " + one.session));
    if (one.internal_id) head.append(make("span", "slot-meta", one.internal_id)); // the core team (12 Dec 2026)
    let said;
    if (one.state === "now") {
      said = "in a session now (see Sessions)";
    } else if (one.state === "done") {
      said = [one.started_at ? dateText(one.started_at) : "", one.supervisor ? "supervised by " + one.supervisor : "",
        one.ending, one.questionnaire ? "questionnaire sent" : "no questionnaire yet"].filter(Boolean).join(" · ");
    } else if (one.state === "booked") {
      said = "booked: " + whenText(one.slot.kind, one.slot.start) + (one.slot.supervisor ? " · supervisor: " + one.slot.supervisor : " · no supervisor yet");
    } else {
      said = "not booked";
    }
    if (one.asks_time) {
      said += " · asks for another time: " + dateText(one.asks_time);
    }
    head.append(make("span", "slot-meta", said));
    box.append(head);
    // who supervised, in order: handovers, a lost connection, minutes nobody watched (13 Dec 2026)
    if (one.supervision && one.supervision.indexOf("→") !== -1 || (one.supervision || "").indexOf("unwatched") !== -1) {
      box.append(make("p", "slot-meta person-supervision", "Supervision: " + one.supervision));
    }
    const place = make("div", "person-transcript", "");
    place.hidden = true;
    const open = make("button", "quiet-button", "Open transcript");
    open.type = "button";
    function showTranscript(jump) {
      place.hidden = false;
      open.textContent = "Close transcript";
      loadTranscript(code, one.session, place, jump);
    }
    open.addEventListener("click", function () {
      if (!place.hidden) {
        place.hidden = true;
        open.textContent = "Open transcript";
        return;
      }
      showTranscript(null);
    });
    if (one.alerts.length) {
      const alerts = make("div", "person-alerts", "");
      for (const a of one.alerts) {
        // a click opens the conversation at that message, as on the Sessions page
        const badge = make("button", "badge badge-alert", alertText(a));
        badge.type = "button";
        badge.title = "Open the transcript at this message";
        badge.addEventListener("click", function () { showTranscript(a.index); });
        alerts.append(badge);
      }
      box.append(alerts);
    }
    if (one.state === "done") {
      head.append(open);
      box.append(place);
    }
    item.append(box);
  }
}

// The address for letters (12 Dec 2026, server/emails.py): only whether there is one; the lead and the
// coordinator add, replace or remove it. It is deleted by itself after the last session or a withdrawal.
const EMAIL_NOTES = { saved: "Saved.", removed: "Removed.", bad_address: "This does not look like an e-mail address.",
  not_needed: "Not kept: this participant is withdrawn or has done all sessions." };

// The name, for the lead only (13 Dec 2026): typed by hand; never shown to anyone else
function nameLine(code) {
  const line = make("div", "person-name-line", "");
  const known = (contacts[code] || {}).name || "";
  line.append(make("span", "slot-meta", known ? "Name: " + known : "Name: none"));
  const form = make("form", "person-email-form", "");
  const input = make("input", "person-email-input");
  input.maxLength = 120;
  input.autocomplete = "off";
  input.value = known;
  input.placeholder = "name and surname";
  input.setAttribute("aria-label", "The participant's name (only you see it)");
  const save = make("button", "quiet-button", known ? "Change" : "Add");
  save.type = "submit";
  form.append(input, save);
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const answer = await post("/api/team/participant-name", { participant_code: code, name: input.value.trim() });
    if (answer.result === "saved" || answer.result === "removed") {
      contacts[code] = Object.assign({}, contacts[code] || {}, { name: input.value.trim() });
      delete details[code];
      drawPeople(lastPeople);
    } else {
      line.append(make("span", "slot-meta", errorText(answer.result)));
    }
  });
  line.append(form);
  return line;
}

function emailLine(code, data) {
  const line = make("div", "person-email", "");
  const address = contacts && contacts[code] ? contacts[code].email : "";
  const said = address ? "E-mail for letters: " + address + " (added " + dateText(data.email.added_at) + ")"
    : data.email ? "E-mail for letters: on file (added " + dateText(data.email.added_at) + ")" : "E-mail for letters: none";
  line.append(make("span", "slot-meta", said));
  if (!data.may_edit_email) {
    return line;
  }
  const form = make("form", "person-email-form", "");
  const input = make("input", "person-email-input");
  input.type = "email";
  input.maxLength = 200;
  input.autocomplete = "off";
  input.placeholder = data.email ? "new address" : "address";
  input.setAttribute("aria-label", "E-mail address for letters about the sessions");
  const save = make("button", "quiet-button", data.email ? "Replace" : "Add");
  save.type = "submit";
  form.append(input, save);
  if (data.email) {
    const remove = make("button", "quiet-button", "Remove");
    remove.type = "button";
    remove.addEventListener("click", function () { sendEmail(code, ""); });
    form.append(remove);
  }
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (input.value.trim()) sendEmail(code, input.value.trim());
  });
  line.append(form);
  return line;
}

async function sendEmail(code, address) {
  const answer = await post("/api/team/participant-email", { participant_code: code, email: address });
  const item = details[code];
  if (contacts) {
    try {
      const fresh = await fetch("/api/team/contacts");
      if (fresh.ok) contacts = (await fresh.json()).contacts;
    } catch (trouble) { /* the next refresh brings it */ }
  }
  if (item) {
    await loadSessions(code, item);
    item.querySelector(".person-email").append(make("span", "slot-meta", EMAIL_NOTES[answer.result] || errorText(answer.result)));
  }
}

function makeTurn(kind, label, text) {
  const turn = make("p", "turn turn-" + kind, "");
  turn.append(make("span", "turn-who", label), text);
  return turn;
}

async function loadTranscript(code, session, place, jump) {
  place.replaceChildren(make("p", "slot-meta", "Loading..."));
  let data;
  try {
    const response = await fetch("/api/team/participant-transcript?code=" + encodeURIComponent(code) + "&session=" + session);
    data = await response.json();
  } catch (trouble) {
    data = { result: "no_connection" };
  }
  place.replaceChildren();
  if (data.result !== "ok") {
    place.append(make("p", "slot-meta", errorText(data.result)));
    return;
  }
  if (data.transcript_code) {
    place.append(make("p", "turn-who", "Transcript " + data.transcript_code + " · the messages between the participant and the team are not in it"));
  }
  const turns = make("div", "view-turns", "");
  for (const line of data.lines) {
    const turn = makeTurn(line.who, "#" + (line.index + 1) + " · " + (line.who === "persona" ? "Persona" : "Participant"), line.text);
    if (line.safety_flag) {
      turn.querySelector(".turn-who").append(" ", make("span", "badge", "safety flag"));
    }
    if (line.alerts.length) {
      turn.classList.add("turn-alerted");
      for (const a of line.alerts) {
        turn.append(make("span", "turn-alert", "⚠ " + a.by + (a.flag ? " raised its safety flag on this reply: " : a.stop ? " stopped the session at this message: " : " flagged this message: ") + a.why));
      }
    }
    turn.dataset.index = line.index;
    // «Mark» under the persona's replies (12 Dec 2026; js/marks.js)
    if (line.who === "persona" && window.SessionMarks) {
      window.SessionMarks.decorate(turn, line, { code: code, session: session }, function () {
        const keep = turns.scrollTop;
        loadTranscript(code, session, place, null).then(function () {
          const box = place.querySelector(".view-turns");
          if (box) box.scrollTop = keep;
        });
      });
    }
    turns.append(turn);
  }
  place.append(turns);
  const target = jump === null || jump === undefined ? null : turns.querySelector('[data-index="' + jump + '"]');
  if (target) {
    turns.scrollTop = target.offsetTop - turns.offsetTop - 8;
    target.scrollIntoView({ block: "nearest" });
  }
}

// Test participants (P900-P999): where they are, and "Start again" (their test data is deleted)
const testSection = document.querySelector(".test-section");

// «Start again»: the question that is open and the last answer survive the refresh every 5 seconds
let testAsk = { code: "", stage: "" };   // stage: "sure" (delete?) or "paused" (end a paused session?)
let testNote = { code: "", text: "" };

async function startAgain(code, endPaused) {
  const answer = await post("/api/team/test-reset", { participant_code: code, end_paused: endPaused });
  if (answer.result === "paused") {
    testAsk = { code: code, stage: "paused" };
    testNote = { code: "", text: "" };
  } else {
    testAsk = { code: "", stage: "" };
    testNote = { code: code, text: answer.result === "reset" ? "Started again: next is session 1."
      : answer.result === "session_running" ? "In a session right now (talking with the persona): end it first."
      : errorText(answer.result) };
  }
  refresh();
}

function drawTests(people) {
  testSection.hidden = people.length === 0;
  testRows.replaceChildren();
  for (const person of people) {
    const code = person.participant_code;
    const row = make("li", "row slot-row test-row");
    const where = person.next_session === null
      ? "all " + person.total_sessions + " sessions done"
      : "next: session " + person.next_session + " of " + person.total_sessions;
    row.append(make("span", "slot-who", whoText(person) + " · " + where));
    const asking = testAsk.code === code ? testAsk.stage : "";
    if (asking === "") {
      const again = make("button", "quiet-button", "Start again");
      again.type = "button";
      again.addEventListener("click", function () {
        testAsk = { code: code, stage: "sure" };
        testNote = { code: "", text: "" };
        refresh();
      });
      row.append(again);
    } else {
      const question = asking === "paused"
        ? code + " is paused by the safety check; a supervisor could still let it go on. End it and start again from session 1? "
        : "Delete " + code + "'s sessions and answers and start from session 1? ";
      const yes = make("button", "quiet-button", asking === "paused" ? "Yes, end it and start again" : "Yes, delete the test data");
      yes.type = "button";
      yes.addEventListener("click", function () { yes.disabled = true; startAgain(code, asking === "paused"); });
      const no = make("button", "quiet-button", "No");
      no.type = "button";
      no.addEventListener("click", function () { testAsk = { code: "", stage: "" }; refresh(); });
      const sure = make("span", "test-sure");
      sure.append(make("span", "", question), yes, no);
      row.append(sure);
    }
    if (testNote.code === code && testNote.text) {
      row.append(make("span", "row-detail test-note", testNote.text));
    }
    testRows.append(row);
  }
}


// Participants waiting for a team decision
const holdsSection = document.querySelector(".holds-section");
const holdRows = document.querySelector(".hold-rows");
const HOLD_REASONS = {
  safety_stop: "the safety check stopped session",
  team_stop: "a team member stopped session",
  persona_safety_flag: "the persona raised its safety flag in session",
  declined_consent: "said no on the consent screen before session",
};
let confirmingWithdraw = ""; // the code whose "Withdraw" question is open (it survives a refresh)
const holdQuestions = {}; // code -> what «Withdraw» will do (asked once when the question opens)

function makeHoldRow(item) {
  const row = make("li", "row needs-human", "");
  row.append(make("span", "row-code", labels[item.participant_code] || item.participant_code));
  row.append(make("span", "row-detail", (HOLD_REASONS[item.reason] || item.reason) + " " + item.session));
  const right = make("span", "row-right", "");

  if (confirmingWithdraw === item.participant_code) {
    const question = make("span", "row-detail", holdQuestions[item.participant_code] || "Withdraw from the study? Their data is kept, not used, until an admin deletes it.");
    if (!holdQuestions[item.participant_code]) {
      withdrawQuestion(item.participant_code).then(function (text) { holdQuestions[item.participant_code] = text; question.textContent = text; });
    }
    right.append(question);
    const yes = make("button", "stop", "Yes, withdraw");
    yes.type = "button";
    yes.addEventListener("click", function () {
      confirmingWithdraw = "";
      delete holdQuestions[item.participant_code];
      decide(item.participant_code, "withdraw");
    });
    const no = make("button", "quiet-button", "No");
    no.type = "button";
    no.addEventListener("click", function () {
      confirmingWithdraw = "";
      delete holdQuestions[item.participant_code];
      refresh();
    });
    right.append(yes, no);
  } else {
    const release = make("button", "admit", "Next session can open");
    release.type = "button";
    release.addEventListener("click", function () {
      decide(item.participant_code, "release");
    });
    const withdraw = make("button", "quiet-button", "Withdraw");
    withdraw.type = "button";
    withdraw.addEventListener("click", function () {
      confirmingWithdraw = item.participant_code;
      refresh();
    });
    right.append(release, withdraw);
  }
  row.append(right);
  return row;
}

function drawHolds(items) {
  holdRows.replaceChildren();
  for (const item of items) {
    holdRows.append(makeHoldRow(item));
  }
  holdsSection.hidden = items.length === 0;
}

async function decide(code, action) {
  await fetch("/api/team/hold", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ participant_code: code, action: action }),
  });
  refresh();
}

// Participants who left the study; an admin can delete their data (it cannot be undone)
const withdrawnSection = document.querySelector(".withdrawn-section");
const withdrawnRows = document.querySelector(".withdrawn-rows");
let confirmingDelete = ""; // the code whose "Delete data" question is open
let typedCode = "";        // what the admin has typed so far (it survives a refresh)
let deleteNote = {};       // code -> the line shown after a try ("Type the code exactly", "Deleted: ...")

function makeWithdrawnRow(item, mayDelete) {
  const row = make("li", "row", "");
  row.append(make("span", "row-code", labels[item.participant_code] || item.participant_code));
  const when = item.at.slice(0, 10);
  row.append(make("span", "row-detail", "withdrawn " + when + (item.by ? " by " + item.by : "")));
  const right = make("span", "row-right", "");

  if (item.deleted_at) {
    right.append(make("span", "row-detail", "data deleted " + item.deleted_at.slice(0, 10)));
  } else if (mayDelete && confirmingDelete === item.participant_code) {
    right.append(make("span", "row-detail",
      "This deletes every conversation, summary, answer, rating and log line of this participant. It cannot be undone. Type the code to confirm:"));
    const box = make("input", "delete-code", "");
    box.type = "text";
    box.value = typedCode;
    box.autocomplete = "off";
    box.setAttribute("aria-label", "The participant's code, to confirm");
    box.addEventListener("input", function () {
      typedCode = box.value;
    });
    const yes = make("button", "stop", "Delete data");
    yes.type = "button";
    yes.addEventListener("click", function () {
      deleteData(item.participant_code, typedCode);
    });
    const no = make("button", "quiet-button", "Cancel");
    no.type = "button";
    no.addEventListener("click", function () {
      confirmingDelete = "";
      typedCode = "";
      refresh();
    });
    right.append(box, yes, no);
  } else {
    right.append(make("span", "row-detail", "data kept, not used"));
    if (mayDelete) {
      const remove = make("button", "quiet-button", "Delete data");
      remove.type = "button";
      remove.addEventListener("click", function () {
        confirmingDelete = item.participant_code;
        typedCode = "";
        delete deleteNote[item.participant_code];
        refresh();
      });
      right.append(remove);
    }
  }
  if (deleteNote[item.participant_code]) {
    right.append(make("span", "row-detail", deleteNote[item.participant_code]));
  }
  row.append(right);
  return row;
}

function drawWithdrawn(items, mayDelete) {
  // A refresh every few seconds must not take the cursor out of the code box
  const focused = document.activeElement;
  const typing = focused && focused.tagName === "INPUT" && focused.closest(".withdrawn-rows");
  if (typing) {
    withdrawForm.hidden = !mayDelete;
    return;
  }
  withdrawnRows.replaceChildren();
  for (const item of items) {
    withdrawnRows.append(makeWithdrawnRow(item, mayDelete));
  }
  withdrawForm.hidden = !mayDelete;
  withdrawnSection.hidden = items.length === 0 && !mayDelete;
}

// Withdraw anyone by their code (admins only). The form is part of the page: a refresh does not touch it.
const withdrawForm = document.querySelector(".withdraw-form");
const withdrawCode = document.querySelector(".withdraw-code");
const withdrawConfirm = document.querySelector(".withdraw-confirm");
const withdrawNote = document.querySelector(".withdraw-note");

withdrawForm.addEventListener("submit", function (event) {
  event.preventDefault();
  const code = withdrawCode.value.trim().toUpperCase();
  if (code === "") {
    return;
  }
  withdrawNote.textContent = "";
  withdrawQuestion(code).then(function (text) {
    document.querySelector(".withdraw-question").textContent = text;
    withdrawConfirm.hidden = false;
  });
});

// What «Withdraw» will do (12 Dec 2026): the bookings cancelled (their supervisors are told), and the row of
// the study plan, free again or kept
async function withdrawQuestion(code) {
  let plan = null;
  try {
    const response = await fetch("/api/team/withdraw/preview?code=" + encodeURIComponent(code));
    plan = await response.json();
  } catch (trouble) {
    plan = null;
  }
  const parts = ["Withdraw " + code + " from the study? No session opens again; their data is kept, not used, until an admin deletes it."];
  if (plan && plan.result === "ok") {
    if (plan.bookings) {
      parts.push(plan.bookings + (plan.bookings === 1 ? " booking is" : " bookings are") + " cancelled" +
        (plan.supervisors.length ? " (" + plan.supervisors.join(", ") + (plan.supervisors.length === 1 ? " is" : " are") + " told)" : "") + ".");
    }
    if (plan.requests) {
      parts.push("Their request for another time is closed.");
    }
    const row = plan.number ? "Row " + plan.number : "Their row of the study plan";
    parts.push(plan.frees_row ? row + " becomes free for the next person who books."
      : row + " stays with them (" + plan.done_sessions + " session" + (plan.done_sessions === 1 ? "" : "s") + " done) and is left incomplete.");
  }
  return parts.join(" ");
}

document.querySelector(".withdraw-no").addEventListener("click", function () {
  withdrawConfirm.hidden = true;
});

document.querySelector(".withdraw-yes").addEventListener("click", async function () {
  const code = withdrawCode.value.trim().toUpperCase();
  withdrawConfirm.hidden = true;
  let answer = null;
  try {
    const response = await fetch("/api/team/withdraw", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ participant_code: code }),
    });
    answer = await response.json();
  } catch (trouble) {
    answer = null;
  }
  const notes = {
    withdrawn: code + " is withdrawn.",
    unknown_code: "No participant has this code.",
    already_withdrawn: code + " is already withdrawn.",
    in_session: code + " is in a session now. Stop the session first.",
  };
  withdrawNote.textContent = answer !== null && notes[answer.result]
    ? notes[answer.result]
    : "Nothing was changed (" + (answer ? answer.result : "no connection") + ").";
  if (answer !== null && answer.result === "withdrawn") {
    withdrawCode.value = "";
  }
  refresh();
});

async function deleteData(code, typed) {
  let answer = null;
  try {
    const response = await fetch("/api/team/delete-data", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ participant_code: code, typed_code: typed }),
    });
    answer = await response.json();
  } catch (trouble) {
    answer = null;
  }
  if (answer !== null && answer.result === "deleted") {
    confirmingDelete = "";
    typedCode = "";
    deleteNote[code] = answer.files + " files and " + answer.lines + " log lines deleted.";
  } else if (answer !== null && answer.result === "code_differs") {
    deleteNote[code] = "The typed code is not this participant's code. Nothing was deleted.";
  } else {
    deleteNote[code] = "Nothing was deleted (" + (answer ? answer.result : "no connection") + ").";
  }
  document.activeElement.blur();
  refresh();
}


// Ask the server (the Schedule data for the people, the Sessions data for holds and withdrawn) and draw
async function refresh() {
  let schedule, overview;
  try {
    const answers = await Promise.all([fetch("/api/team/schedule"), fetch("/api/team/overview")]);
    if (answers.some(function (answer) { return answer.status === 401; })) {
      window.location.href = "login.html";
      return;
    }
    if (answers.some(function (answer) { return answer.status === 403; })) {
      window.location.href = "home.html"; // raters have no Participants tab
      return;
    }
    schedule = await answers[0].json();
    overview = await answers[1].json();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  problem.hidden = true;
  labels = {};
  for (const person of schedule.participants) {
    labels[person.participant_code] = whoText(person);
  }
  if (overview.may_delete === true) { // the lead: names and addresses on this page only
    try {
      const answer = await fetch("/api/team/contacts");
      contacts = answer.ok ? (await answer.json()).contacts : null;
    } catch (trouble) { /* keep the last ones */ }
  } else {
    contacts = null;
  }
  lastPeople = schedule.participants.filter(function (person) { return !person.test; });
  drawPeople(lastPeople);
  drawTests(schedule.participants.filter(function (person) { return person.test; }));
  drawHolds(overview.on_hold || []);
  drawWithdrawn(overview.withdrawn || [], overview.may_delete === true);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, REFRESH_EVERY);
