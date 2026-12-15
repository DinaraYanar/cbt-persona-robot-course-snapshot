// The Schedule tab (schedule.html), decisions of 3 Dec 2026.
//
// Plan:
// 1. Find the parts of the page; small helpers for Turkey time.
// 2. The rule line (when a session opens) and the booking form (participants whose next session is free).
// 3. The booked slots, by day: time, participant, session, who supervises, note, a warning when one
//    person supervises two slots close together; «Move», «Cancel» and the supervisor's buttons on each
//    («Volunteer to supervise», «Take this slot», «Give it up»: booking and supervising are two things, 11 Dec).
// 4. The latest changes.
// 5. Start, and a fresh look every 30 seconds.

// 1. The parts of the page
const problem = document.querySelector(".team-problem");
const ruleLine = document.querySelector(".schedule-rule");
const bookForm = document.querySelector(".book-form");
const bookWho = document.querySelector(".book-who");
const bookKind = document.querySelector(".book-kind");
const bookDay = document.querySelector(".book-day");
const bookTime = document.querySelector(".book-time");
const bookNote = document.querySelector(".book-note");
const bookSupervisor = document.querySelector(".book-supervisor");
const bookError = document.querySelector(".book-error");
const bookNobody = document.querySelector(".book-nobody");
const slotDays = document.querySelector(".slot-days");
const slotsEmpty = document.querySelector(".slots-empty");
const slotsCount = document.querySelector(".slots-count");
const onlyMine = document.querySelector(".only-mine");
const showPast = document.querySelector(".show-past");
const historyRows = document.querySelector(".history-rows");

const ZONE = "Europe/Istanbul";
const ERRORS = {
  already_booked: "This session is already booked. Move its slot instead.",
  past: "This time is already over.",
  bad_time: "Please give a date and a time.",
  unknown_code: "This participant code is not in participants.csv.",
  withdrawn: "This participant has left the study.",
  finished: "This participant has finished all sessions.",
  not_found: "This slot does not exist any more. The page is refreshed.",
  unknown_supervisor: "This team member is not in the list any more. The page is refreshed.",
  wrong_language: "This team member does not speak the participant's language. Choose someone who does.",
};
let data = null;
let busy = false; // a form is open: the 30-second refresh waits

// «P001 · TR · voice · 94YZ7A»: the number, the language, text or voice, the code (never a name or the condition)
function whoText(item) {
  // The 6-character code is how the team knows a person (11 Dec 2026); the number only for those who see conditions
  return item.language ? item.participant_code + " · " + item.language + " · " + item.mode + (item.number ? " (" + item.number + ")" : "")
    : item.participant_code;
}

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function dayOf(iso) {
  return new Date(iso).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: ZONE });
}

function timeOf(iso) {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: ZONE });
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

// 2. The rule and the form
function drawRule(settings) {
  ruleLine.textContent = settings.lock
    ? "Times are Turkey time. Each slot has a supervisor: the one who gets the letter when the participant waits. A session opens " +
      settings.open_before + " minutes before its slot and closes " + settings.close_after +
      " minutes after its start; without a slot it does not open."
    : "Times are Turkey time. The lock is off on this server: sessions open without a slot.";
}

// The supervisor of a new slot: me (first), nobody yet, or someone of the team. The choice stays.
function drawSupervisors(supervisors) {
  const chosen = bookSupervisor.value || "me";
  bookSupervisor.replaceChildren();
  const me = make("option", "", "Me");
  me.value = "me";
  const nobody = make("option", "", "Not decided yet");
  nobody.value = "";
  bookSupervisor.append(me, nobody);
  for (const person of supervisors) {
    if (person.me) continue;
    const option = make("option", "", person.name + " (" + (person.languages || ["EN"]).join(" ") + ")");
    option.value = person.id;
    bookSupervisor.append(option);
  }
  bookSupervisor.value = Array.from(bookSupervisor.options).some(function (o) { return o.value === chosen; }) ? chosen : "me";
}

function drawForm(people) {
  const chosen = bookWho.value;
  bookWho.replaceChildren();
  const free = people.filter(function (p) { return p.next_session !== null && !p.booked; });
  for (const person of free) {
    const option = make("option", "", whoText(person) + " · session " + person.next_session + " of " +
      person.total_sessions + (person.state === "on_hold" ? " · on hold" : ""));
    option.value = person.participant_code;
    bookWho.append(option);
  }
  if (free.some(function (p) { return p.participant_code === chosen; })) {
    bookWho.value = chosen;
  }
  bookForm.hidden = free.length === 0;
  bookNobody.hidden = free.length > 0;
}

// The kind of slot decides which fields are needed: a time needs both, a day only the date, «open» neither
function showKindFields(kind, dayField, timeField, dayInput, timeInput) {
  dayField.hidden = kind === "open";
  timeField.hidden = kind !== "time";
  dayInput.required = kind !== "open";
  timeInput.required = kind === "time";
}

bookKind.addEventListener("change", function () {
  showKindFields(bookKind.value, document.querySelector(".book-day-field"), document.querySelector(".book-time-field"),
    bookDay, bookTime);
});

bookForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const answer = await post("/api/team/schedule/book", {
    participant_code: bookWho.value, kind: bookKind.value, day: bookDay.value, time: bookTime.value,
    note: bookNote.value, supervisor: bookSupervisor.value,
  });
  if (answer.result === "booked") {
    bookError.hidden = true;
    bookNote.value = "";
    refresh();
  } else {
    bookError.textContent = errorText(answer.result);
    bookError.hidden = false;
    if (answer.result === "unknown_supervisor") refresh();
  }
});

// 3. The slots
function drawSlots(slots) {
  const shown = slots.filter(function (slot) {
    return (!onlyMine.checked || slot.mine) && (showPast.checked || !slot.past);
  });
  slotsCount.textContent = String(shown.length);
  slotDays.replaceChildren();
  let lastDay = "";
  let list = null;
  // «Any time, until cancelled» first, then the days
  shown.sort(function (a, b) { return (a.kind === "open" ? 0 : 1) - (b.kind === "open" ? 0 : 1); });
  for (const slot of shown) {
    const day = slot.kind === "open" ? "Any time, until cancelled" : dayOf(slot.start);
    if (day !== lastDay) {
      slotDays.append(make("h3", "slot-day", day));
      list = make("ul", "rows slot-rows", "");
      slotDays.append(list);
      lastDay = day;
    }
    list.append(drawSlot(slot));
  }
  slotsEmpty.hidden = shown.length > 0;
}

function drawSlot(slot) {
  const row = make("li", "row slot-row" + (slot.past ? " slot-past" : ""), "");
  const main = make("div", "slot-main", "");
  const label = { time: timeOf(slot.start), day: "all day", open: "any time" }[slot.kind];
  main.append(
    make("span", "slot-time", label),
    make("span", "slot-who", whoText(slot) + " · session " + slot.session),
    make("span", "slot-duty" + (slot.supervisor_name ? "" : " slot-no-duty"),
      slot.mine ? "you supervise" : slot.supervisor_name ? slot.supervisor_name + " supervises" : "no supervisor yet"),
  );
  if (slot.note) {
    main.append(make("span", "slot-note", slot.note));
  }
  if (slot.clash) {
    main.append(make("span", "slot-clash", "Two slots of one person within an hour"));
  }
  if (slot.wrong_language) {
    main.append(make("span", "slot-clash", "The supervisor does not speak " + slot.language + ": give it to someone who does"));
  }
  if (slot.kind === "time") {
    main.append(make("span", "slot-window", "opens " + timeOf(slot.opens) + ", closes " + timeOf(slot.closes)));
  } else {
    main.append(make("span", "slot-window", slot.kind === "day"
      ? "opens any time this day" : "opens any time, until the slot is cancelled"));
  }
  row.append(main);

  if (!slot.past) {
    const actions = make("div", "slot-actions", "");
    // The supervisor: take a free slot at once; someone else's or giving it up asks first
    let duty;
    if (!slot.supervisor_name) {
      duty = make("button", "admit", "Volunteer to supervise");
      duty.addEventListener("click", function () { setSupervisor(row, slot, "me", null); });
    } else if (slot.mine) {
      duty = make("button", "quiet-button", "Give it up");
      duty.addEventListener("click", function () {
        setSupervisor(row, slot, "", "Give up this slot? Nobody supervises it then, and the letter goes to everyone.");
      });
    } else {
      duty = make("button", "quiet-button", "Take this slot");
      duty.addEventListener("click", function () {
        setSupervisor(row, slot, "me", "Supervise this slot instead of " + slot.supervisor_name + "?");
      });
    }
    duty.type = "button";
    // No «Move» or «Cancel slot» (12 Dec 2026): a time is changed only with the participant, on their page
    actions.append(duty);
    row.append(actions);
  }
  return row;
}

// A new supervisor for a slot. question: asked first (null: at once). Two at once: the first one wins.
async function setSupervisor(row, slot, who, question) {
  const send = async function () {
    let answer = await post("/api/team/schedule/supervisor", { id: slot.id, supervisor: who, expected: slot.supervisor_id });
    if (answer.result === "wrong_language" && await window.ask("Supervise anyway?", "This participant speaks " + answer.language + ", which is not on the list of languages.", "Supervise anyway", "Cancel")) { // as for requests (13 Dec 2026)
      answer = await post("/api/team/schedule/supervisor", { id: slot.id, supervisor: who, expected: slot.supervisor_id, anyway: true });
    }
    busy = false;
    if (answer.result !== "set") {
      problem.textContent = answer.result === "already"
        ? (answer.by === "nobody" ? "Someone has just given this slot up." : answer.by + " has just taken this slot.")
        : errorText(answer.result);
      problem.hidden = false;
      setTimeout(function () { problem.hidden = true; }, 8000);
    }
    refresh();
  };
  if (question === null) {
    await send();
    return;
  }
  busy = true;
  const box = make("div", "slot-form", "");
  box.append(make("span", "", question));
  const yes = make("button", "quiet-button", "Yes");
  yes.type = "button";
  const no = make("button", "quiet-button", "No");
  no.type = "button";
  box.append(yes, no);
  row.append(box);
  no.addEventListener("click", function () { busy = false; box.remove(); });
  yes.addEventListener("click", send);
}

onlyMine.addEventListener("change", function () { drawSlots(data.slots); });
showPast.addEventListener("change", function () { drawSlots(data.slots); });

// 4. The latest changes
// «Monday 7 December 14:00», «Monday 7 December, all day» or «any time»
function whenText(kind, start) {
  if (kind === "open") {
    return "any time, until cancelled";
  }
  return dayOf(start) + (kind === "day" ? ", all day" : " " + timeOf(start));
}

function drawHistory(lines) {
  historyRows.replaceChildren(...lines.map(function (line) {
    if (line.what === "supervisor") {
      return make("li", "", dayOf(line.time) + " " + timeOf(line.time) + " · " + line.by + " set the supervisor of " +
        line.participant_code + " · session " + line.session + ": " + (line.supervisor || "nobody") +
        (line.before ? " (before: " + line.before + ")" : ""));
    }
    const what = line.what === "moved"
      ? "moved " + line.participant_code + " · session " + line.session + " from " +
        whenText(line.before_kind || "time", line.before) + " to " + whenText(line.kind || "time", line.start)
      : line.what + " " + line.participant_code + " · session " + line.session + ", " +
        whenText(line.kind || "time", line.start);
    return make("li", "", dayOf(line.time) + " " + timeOf(line.time) + " · " + line.by + " " + what);
  }));
}

// 5. Start
async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/schedule");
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
    window.location.href = "home.html"; // raters do not book sessions
    return;
  }
  problem.hidden = true;
  data = await response.json();
  drawRule(data.settings);
  drawSupervisors(data.supervisors || []);
  drawForm(data.participants.filter(function (person) { return !person.test; }));
  drawSlots(data.slots);
  drawHistory(data.history);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

// The form starts on today's date
bookDay.value = new Date().toLocaleDateString("en-CA", { timeZone: ZONE });
refresh();
setInterval(function () {
  if (!busy) {
    refresh();
  }
}, 30000);
