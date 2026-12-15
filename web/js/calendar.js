// The Calendar sub-tab of Sessions (calendar.html), Dinara's decision of 11 Dec 2026: the booked sessions
// of a week and who supervises them, over the team's free times. Only to look at.
//
// Plan:
// 1. The parts of the page; Turkey time; small helpers for days («2026-12-12») and minutes.
// 2. Which week is shown (Monday to Sunday); ‹ This week ›.
// 3. Blocks side by side when they overlap (lanes).
// 4. Draw the week: day heads, the «whole day» row, the hours, the free times, the sessions, «now».
// 5. A click on a session: its details under the calendar.
// 6. Start, and a fresh look every 30 seconds.

// 1. The parts of the page
const problem = document.querySelector(".team-problem");
const grid = document.querySelector(".cal-grid");
const title = document.querySelector(".cal-title-text"); // a span: the «i» of the heading stays
const legend = document.querySelector(".cal-legend");
const onlyMine = document.querySelector(".only-mine");
const detail = document.querySelector(".cal-detail");
const detailList = document.querySelector(".cal-detail-list");
const openSection = document.querySelector(".cal-open-section");
const openRows = document.querySelector(".cal-open-rows");

const ZONE = "Europe/Istanbul";
const HOUR_PX = 48;           // the height of one hour
const SESSION_MINUTES = 60;   // a block is one hour: sessions start every full hour (Availability)
const FIRST_HOUR = 9;         // shown at least from 09:00 ...
const LAST_HOUR = 22;         // ... to 22:00; more if something is booked outside
const COLOURS = 8;            // .cal-c0 ... .cal-c7 in css/calendar.css

let slots = [];
let windows = [];
let weekStart = mondayOf(todayInTurkey());
let shownId = null; // the session whose details are open

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function todayInTurkey() {
  return new Date().toLocaleDateString("en-CA", { timeZone: ZONE }); // YYYY-MM-DD
}

function minutesNowInTurkey() {
  const [hours, minutes] = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: ZONE }).split(":");
  return Number(hours) * 60 + Number(minutes);
}

// Days are «YYYY-MM-DD» strings; the arithmetic is done at noon UTC, so no time zone can shift the day.
function addDays(day, count) {
  const moment = new Date(day + "T12:00:00Z");
  moment.setUTCDate(moment.getUTCDate() + count);
  return moment.toISOString().slice(0, 10);
}

function mondayOf(day) {
  const weekday = new Date(day + "T12:00:00Z").getUTCDay(); // 0 = Sunday
  return addDays(day, weekday === 0 ? -6 : 1 - weekday);
}

function dayHead(day) {
  return new Date(day + "T12:00:00Z").toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
}

function minutesOf(text) {
  // «16:00» or the time part of «2026-12-12T16:00+03:00» (the server writes Turkey time) -> 960
  const [hours, minutes] = text.split(":");
  return Number(hours) * 60 + Number(minutes);
}

function clock(minutes) {
  return String(Math.floor(minutes / 60)).padStart(2, "0") + ":" + String(minutes % 60).padStart(2, "0");
}

// Each supervisor has their own colour (12 Dec 2026): the names of everyone in the data, in alphabetical
// order, take the colours in turn, so two people never share one (up to COLOURS people), on every week.
let colourOrder = [];

function colourOf(name) {
  let place = colourOrder.indexOf(name);
  if (place === -1) {
    colourOrder.push(name);
    place = colourOrder.length - 1;
  }
  return "cal-c" + (place % COLOURS);
}

function orderColours() {
  const names = new Set();
  for (const slot of slots) if (slot.supervisor_name) names.add(slot.supervisor_name);
  for (const window_ of windows) names.add(window_.name);
  colourOrder = Array.from(names).sort();
}

function sessionText(slot) {
  return slot.participant_code + " · S" + slot.session + " · " + slot.language + " · " + slot.mode;
}

// 2. The week
document.querySelector(".cal-prev").addEventListener("click", function () { weekStart = addDays(weekStart, -7); draw(); });
document.querySelector(".cal-next").addEventListener("click", function () { weekStart = addDays(weekStart, 7); draw(); });
document.querySelector(".cal-today").addEventListener("click", function () { weekStart = mondayOf(todayInTurkey()); draw(); });
onlyMine.addEventListener("change", draw);

// 3. Lanes: blocks that overlap share the width of the day; each gets its lane and the number of lanes.
function inLanes(items) {
  items.sort(function (a, b) { return a.from - b.from || a.to - b.to; });
  let group = [];
  let groupEnd = -1;
  let laneEnds = [];
  function closeGroup() {
    for (const item of group) item.lanes = laneEnds.length;
    group = [];
    laneEnds = [];
  }
  for (const item of items) {
    if (item.from >= groupEnd) closeGroup();
    let lane = laneEnds.findIndex(function (end) { return end <= item.from; });
    if (lane === -1) {
      lane = laneEnds.length;
      laneEnds.push(item.to);
    } else {
      laneEnds[lane] = item.to;
    }
    item.lane = lane;
    group.push(item);
    groupEnd = Math.max(groupEnd, item.to);
  }
  closeGroup();
  return items;
}

function place(element, item, firstHour) {
  element.style.top = ((item.from - firstHour * 60) / 60) * HOUR_PX + "px";
  element.style.height = Math.max(((item.to - item.from) / 60) * HOUR_PX - 2, 18) + "px";
  element.style.left = "calc(" + (100 * item.lane) / item.lanes + "% + 2px)";
  element.style.width = "calc(" + 100 / item.lanes + "% - 4px)";
}

// 4. Draw the week
function draw() {
  const days = [0, 1, 2, 3, 4, 5, 6].map(function (n) { return addDays(weekStart, n); });
  const today = todayInTurkey();
  title.textContent = dayHead(days[0]) + " – " + dayHead(days[6]);

  const mine = onlyMine.checked;
  const timed = slots.filter(function (s) { return s.kind === "time" && days.includes(s.start.slice(0, 10)) && (!mine || s.mine); });
  const wholeDay = slots.filter(function (s) { return s.kind === "day" && days.includes(s.start.slice(0, 10)) && (!mine || s.mine); });
  const free = windows.filter(function (w) { return days.includes(w.day) && (!mine || w.mine); });

  // The hours to show: 09–22, or wider if something lies outside
  let firstHour = FIRST_HOUR;
  let lastHour = LAST_HOUR;
  for (const slot of timed) {
    const from = minutesOf(slot.start.slice(11, 16));
    firstHour = Math.min(firstHour, Math.floor(from / 60));
    lastHour = Math.max(lastHour, Math.ceil((from + SESSION_MINUTES) / 60));
  }
  for (const window_ of free) {
    firstHour = Math.min(firstHour, Math.floor(minutesOf(window_.from) / 60));
    lastHour = Math.max(lastHour, Math.ceil((window_.to === "00:00" ? 24 * 60 : minutesOf(window_.to)) / 60));
  }
  lastHour = Math.min(lastHour, 24);

  grid.replaceChildren();
  grid.style.setProperty("--hours", String(lastHour - firstHour));
  grid.style.setProperty("--hour-px", HOUR_PX + "px");

  // Day heads
  grid.append(make("div", "cal-corner"));
  for (const day of days) {
    const head = make("div", "cal-head" + (day === today ? " cal-is-today" : ""), dayHead(day));
    head.setAttribute("role", "columnheader");
    grid.append(head);
  }

  // The «whole day» row (sessions booked for any time on a day)
  grid.append(make("div", "cal-allday-label", "Whole day"));
  for (const day of days) {
    const cell = make("div", "cal-allday");
    for (const slot of wholeDay.filter(function (s) { return s.start.slice(0, 10) === day; })) {
      cell.append(sessionBlock(slot, false));
    }
    grid.append(cell);
  }

  // The hours
  const hours = make("div", "cal-hours");
  for (let hour = firstHour; hour < lastHour; hour++) {
    hours.append(make("div", "cal-hour", clock(hour * 60)));
  }
  grid.append(hours);

  // The days: free times behind, sessions in front, «now» on today
  const names = new Set();
  for (const day of days) {
    const column = make("div", "cal-day" + (day === today ? " cal-is-today" : "") + (day < today ? " cal-is-past" : ""));
    const freeItems = inLanes(free.filter(function (w) { return w.day === day; }).map(function (w) {
      // a window «until 00:00» ends at midnight (12 Dec 2026), not at the start of the day
      return { window_: w, from: minutesOf(w.from), to: w.to === "00:00" ? 24 * 60 : minutesOf(w.to) };
    }));
    for (const item of freeItems) {
      const stripe = make("div", "cal-free " + colourOf(item.window_.name));
      stripe.title = item.window_.name + " is free " + item.window_.from + "–" + item.window_.to;
      stripe.append(make("span", "cal-free-name", item.window_.name.split(" ")[0]));
      place(stripe, item, firstHour);
      column.append(stripe);
      names.add(item.window_.name);
    }
    const sessionItems = inLanes(timed.filter(function (s) { return s.start.slice(0, 10) === day; }).map(function (s) {
      const from = minutesOf(s.start.slice(11, 16));
      return { slot: s, from: from, to: from + SESSION_MINUTES };
    }));
    for (const item of sessionItems) {
      const block = sessionBlock(item.slot, true);
      place(block, item, firstHour);
      column.append(block);
      if (item.slot.supervisor_name && !item.slot.missed) names.add(item.slot.supervisor_name);
    }
    if (day === today) {
      const now = minutesNowInTurkey();
      if (now >= firstHour * 60 && now <= lastHour * 60) {
        const line = make("div", "cal-now");
        line.style.top = ((now - firstHour * 60) / 60) * HOUR_PX + "px";
        line.title = "Now (" + clock(now) + ")";
        column.append(line);
      }
    }
    grid.append(column);
  }
  for (const slot of wholeDay) if (slot.supervisor_name) names.add(slot.supervisor_name);

  // Who is which colour
  legend.replaceChildren();
  for (const name of Array.from(names).sort()) {
    const key = make("span", "cal-key");
    key.append(make("span", "cal-swatch " + colourOf(name)), document.createTextNode(name));
    legend.append(key);
  }
  if (timed.some(function (s) { return s.missed; })) {
    const key = make("span", "cal-key");
    key.append(make("span", "cal-swatch cal-missed"), document.createTextNode("Missed (nobody came)"));
    legend.append(key);
  }
  if (timed.concat(wholeDay).some(function (s) { return !s.supervisor_name && !s.missed; })) {
    const key = make("span", "cal-key");
    key.append(make("span", "cal-swatch cal-nobody"), document.createTextNode("No supervisor yet"));
    legend.append(key);
  }
  if (!timed.length && !wholeDay.length) {
    legend.append(make("span", "cal-key cal-quiet", mine ? "No sessions of yours this week." : "No sessions booked this week."));
  }

  // «Any time until cancelled»: no place in a week
  const open = slots.filter(function (s) { return s.kind === "open" && (!mine || s.mine); });
  openRows.replaceChildren();
  for (const slot of open) {
    const row = make("li", "row");
    row.append(sessionBlock(slot, false));
    openRows.append(row);
  }
  openSection.hidden = open.length === 0;

  if (shownId !== null) showDetail(slots.find(function (s) { return s.id === shownId; }));
}

function sessionBlock(slot, timed) {
  const colour = slot.supervisor_name ? colourOf(slot.supervisor_name) : "cal-nobody";
  const block = make("button", "cal-session " + (slot.missed ? "cal-missed" : colour) + (slot.past && !slot.missed ? " cal-is-past" : "") + (slot.clash || slot.wrong_language ? " cal-clash" : "") + (timed ? "" : " cal-inline"));
  block.type = "button";
  block.append(make("span", "cal-session-what", sessionText(slot)));
  const who = (slot.missed ? "missed · " : "")
    + (slot.supervisor_name ? slot.supervisor_name.split(" ")[0] + (slot.mine ? " (you)" : "") : "no supervisor yet")
    + (slot.wrong_language ? " · no " + slot.language + "!" : "");
  block.append(make("span", "cal-session-who", (timed ? slot.start.slice(11, 16) + " · " : "") + who));
  block.setAttribute("aria-label", sessionText(slot) + ", " + slot.start.slice(0, 16).replace("T", " ") + ", " + who);
  block.title = sessionText(slot) + "\n" + (timed ? slot.start.slice(11, 16) + " · " : "") + (slot.supervisor_name || "no supervisor yet");
  block.addEventListener("click", function () {
    shownId = slot.id;
    showDetail(slot);
  });
  return block;
}

// 5. The details of one session
function showDetail(slot) {
  if (!slot) {
    detail.hidden = true;
    shownId = null;
    return;
  }
  const when = slot.kind === "time" ? slot.start.slice(0, 10) + ", " + slot.start.slice(11, 16) + " (Turkey)"
    : slot.kind === "day" ? slot.start.slice(0, 10) + ", any time that day" : "any time until cancelled";
  const lines = [
    ["Participant", slot.participant_code + " (" + slot.language + ", " + slot.mode + (slot.number ? ", " + slot.number : "") + ")"],
    ["Session", String(slot.session)],
    ["When", when + (slot.past ? " · over" : "")],
    ["Supervisor", slot.supervisor_name ? slot.supervisor_name + (slot.mine ? " (you)" : "") : "nobody yet"],
    ["Booked by", slot.booked_by_name || "?"],
  ];
  if (slot.missed) lines.push(["Missed", "Nobody came: the booking was freed, and the participant got the letter to choose a new time"]);
  if (slot.wrong_language) lines.push(["Language", "The supervisor does not speak " + slot.language + ": give it to someone who does"]);
  if (slot.clash) lines.push(["Note", "Clashes with another session of the same supervisor"]);
  if (slot.note) lines.push(["Note", slot.note]);
  detailList.replaceChildren();
  for (const [name, value] of lines) {
    detailList.append(make("dt", "", name), make("dd", "", value));
  }
  detailActions.replaceChildren(...supervisorActions(slot));
  detail.hidden = false;
}

// The same as on the Schedule (Dinara, 12 Dec 2026): volunteer for a session nobody supervises, take one
// over, or give yours up. Taking or giving up asks first; the question stays open through the refresh.
const detailActions = make("div", "cal-detail-actions", "");
detail.append(detailActions);
let detailAsk = null;   // {id, who, question}: the question that is open
let detailNote = null;  // {id, text}: the last answer

function supervisorActions(slot) {
  const items = [];
  if (detailNote && detailNote.id === slot.id) items.push(make("p", "cal-detail-note", detailNote.text));
  if (slot.past) return items;
  if (detailAsk && detailAsk.id === slot.id) {
    const box = make("div", "cal-detail-ask", "");
    box.append(make("span", "", detailAsk.question));
    const yes = make("button", "quiet-button", "Yes");
    yes.type = "button";
    yes.addEventListener("click", function () { const who = detailAsk.who; detailAsk = null; setSupervisor(slot, who); });
    const no = make("button", "quiet-button", "No");
    no.type = "button";
    no.addEventListener("click", function () { detailAsk = null; showDetail(slot); });
    box.append(yes, no);
    items.push(box);
    return items;
  }
  let button;
  if (!slot.supervisor_name) {
    button = make("button", "admit", "Volunteer to supervise");
    button.addEventListener("click", function () { setSupervisor(slot, "me"); });
  } else if (slot.mine) {
    button = make("button", "quiet-button", "Give it up");
    button.addEventListener("click", function () {
      detailAsk = { id: slot.id, who: "", question: "Give up this session? Nobody supervises it then, and the letter goes to everyone." };
      showDetail(slot);
    });
  } else {
    button = make("button", "quiet-button", "Take this slot");
    button.addEventListener("click", function () {
      detailAsk = { id: slot.id, who: "me", question: "Supervise this session instead of " + slot.supervisor_name + "?" };
      showDetail(slot);
    });
  }
  button.type = "button";
  items.push(button);
  return items;
}

async function setSupervisor(slot, who) {
  let answer;
  try {
    const response = await fetch("/api/team/schedule/supervisor", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: slot.id, supervisor: who, expected: slot.supervisor_id }),
    });
    answer = await response.json();
    if (answer.result === "wrong_language" && await window.ask("Supervise anyway?", "This participant speaks " + answer.language + ", which is not on the list of languages.", "Supervise anyway", "Cancel")) { // as for requests (13 Dec 2026)
      const again = await fetch("/api/team/schedule/supervisor", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: slot.id, supervisor: who, expected: slot.supervisor_id, anyway: true }) });
      answer = await again.json();
    }
  } catch (trouble) {
    answer = { result: "no_connection" };
  }
  detailNote = { id: slot.id, text: answer.result === "set" ? (who === "me" ? "You supervise it now." : "Given up: everyone has been told.")
    : answer.result === "already" ? (answer.by === "nobody" ? "Someone has just given this session up." : answer.by + " has just taken this session.")
    : answer.result === "no_connection" ? "No connection to the server." : "That did not work: " + answer.result + "." };
  await refresh();
}

document.querySelector(".cal-detail-close").addEventListener("click", function () {
  detailAsk = null;
  detailNote = null;
  showDetail(null);
});

// 6. Start
async function load(address) {
  const response = await fetch(address);
  if (response.status === 401) {
    window.location.href = "login.html";
    return null;
  }
  if (response.status === 403) {
    window.location.href = "home.html"; // raters do not supervise
    return null;
  }
  return response.json();
}

async function refresh() {
  try {
    const [schedule, availability] = await Promise.all([load("/api/team/schedule"), load("/api/team/availability")]);
    if (!schedule || !availability) return;
    // the sessions nobody came to (14 Dec 2026): drawn dashed, nothing to do with them
    slots = (schedule.slots || []).concat(schedule.missed || []);
    windows = availability.windows || [];
    orderColours();
    problem.hidden = true;
  } catch (trouble) {
    problem.textContent = "No connection to the server.";
    problem.hidden = false;
    return;
  }
  draw();
}

// 7. The calendar link (12 Dec 2026, the same as on My page): shown on request, copied, or replaced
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

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 30000);
