// The Availability sub-tab of Sessions (availability.html), Dinara's decisions of 11 Dec 2026.
//
// Plan:
// 1. Find the parts of the page; Turkey time.
// 2. «Add my free time»: a day, from, to.
// 3. The free windows by day: who, when, the sessions booked in it; «Remove» on one's own
//    (an ADMIN may remove anyone's). A window with booked sessions asks first: they stay with their supervisor.
// 4. The latest changes.
// 5. Start, and a fresh look every 30 seconds.

// 1. The parts of the page
const problem = document.querySelector(".team-problem");
const windowForm = document.querySelector(".window-form");
const windowDay = document.querySelector(".window-day");
const windowFrom = document.querySelector(".window-from");
const windowTo = document.querySelector(".window-to");
const windowError = document.querySelector(".window-error");
const windowDays = document.querySelector(".window-days");
const windowsEmpty = document.querySelector(".windows-empty");
const windowsCount = document.querySelector(".windows-count");
const onlyMine = document.querySelector(".only-mine");
const showPast = document.querySelector(".show-past");
const historyRows = document.querySelector(".history-rows");

const ZONE = "Europe/Istanbul";
const ERRORS = {
  too_short: "A window needs at least one hour.",
  past: "This time is already over.",
  overlap: "You already have a free time that overlaps this one on that day.",
  bad_time: "Please give a date, and a start before the end.",
  not_found: "This window does not exist any more. The page is refreshed.",
  not_yours: "This is someone else's free time.",
};
let data = null;
let busy = false; // a question is open: the 30-second refresh waits

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function dayOf(day) {
  // «2026-12-12» -> «Saturday 12 December» (the day itself, no time zone shift)
  return new Date(day + "T12:00:00+03:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: ZONE });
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

// 2. Add
windowForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const answer = await post("/api/team/availability/add", { day: windowDay.value, start: windowFrom.value, end: windowTo.value });
  if (answer.result === "added") {
    windowError.hidden = true;
    refresh();
  } else {
    windowError.textContent = errorText(answer.result);
    windowError.hidden = false;
  }
});

// 3. The windows
function drawWindows(windows) {
  const shown = windows.filter(function (w) { return (!onlyMine.checked || w.mine) && (showPast.checked || !w.past); });
  windowsCount.textContent = String(shown.length);
  windowDays.replaceChildren();
  let lastDay = "";
  let list = null;
  for (const window_ of shown) {
    if (window_.day !== lastDay) {
      windowDays.append(make("h3", "slot-day", dayOf(window_.day)));
      list = make("ul", "rows slot-rows", "");
      windowDays.append(list);
      lastDay = window_.day;
    }
    list.append(drawWindow(window_));
  }
  windowsEmpty.hidden = shown.length > 0;
}

function drawWindow(window_) {
  const row = make("li", "row slot-row" + (window_.past ? " slot-past" : ""), "");
  const main = make("div", "slot-main", "");
  main.append(
    make("span", "slot-time", window_.from + "–" + window_.to),
    make("span", "slot-duty", window_.mine ? "you" : window_.name),
  );
  if (window_.sessions.length > 0) {
    const booked = window_.sessions.map(function (s) { return timeOf(s.start) + " " + s.code + (s.number ? " (" + s.number + ")" : "") + " · session " + s.session; });
    main.append(make("span", "slot-note", "booked: " + booked.join(", ")));
  } else {
    main.append(make("span", "slot-window", "nothing booked yet"));
  }
  row.append(main);
  if (!window_.past && (window_.mine || data.may_remove_any)) {
    const actions = make("div", "slot-actions", "");
    const remove = make("button", "quiet-button", "Remove");
    remove.type = "button";
    actions.append(remove);
    row.append(actions);
    remove.addEventListener("click", function () { openRemove(row, window_); });
  }
  return row;
}

function openRemove(row, window_) {
  busy = true;
  const box = make("div", "slot-form", "");
  const count = window_.sessions.length;
  box.append(make("span", "", count === 0
    ? "Remove this free time? Participants will not see it any more."
    : "Remove this free time? " + (count === 1 ? "1 session is" : count + " sessions are") +
      " booked in it: " + (window_.mine ? "you still supervise them" : window_.name + " still supervises them") +
      ", unless someone takes them on the Schedule."));
  const yes = make("button", "quiet-button", "Yes, remove it");
  yes.type = "button";
  const no = make("button", "quiet-button", "No");
  no.type = "button";
  box.append(yes, no);
  row.append(box);
  no.addEventListener("click", function () { busy = false; box.remove(); });
  yes.addEventListener("click", async function () {
    const answer = await post("/api/team/availability/remove", { id: window_.id });
    busy = false;
    if (answer.result !== "removed") {
      problem.textContent = errorText(answer.result);
      problem.hidden = false;
    }
    refresh();
  });
}

onlyMine.addEventListener("change", function () { drawWindows(data.windows); });
showPast.addEventListener("change", function () { drawWindows(data.windows); });

// 4. The latest changes
function drawHistory(lines) {
  historyRows.replaceChildren(...lines.map(function (line) {
    const when = new Date(line.time).toLocaleString("en-GB", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", timeZone: ZONE });
    const what = line.what === "removed" && line.owner && line.owner !== line.by
      ? "removed " + line.owner + "'s free time" : line.what + " a free time";
    return make("li", "", when + " · " + line.by + " " + what + ": " + dayOf(line.day) + ", " + line.from + "–" + line.to);
  }));
}

// 5. Start
async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/availability");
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
    window.location.href = "home.html"; // raters do not supervise
    return;
  }
  problem.hidden = true;
  data = await response.json();
  drawWindows(data.windows);
  drawHistory(data.history);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

windowDay.value = new Date().toLocaleDateString("en-CA", { timeZone: ZONE }); // today, YYYY-MM-DD
windowFrom.value = "09:00";
windowTo.value = "16:00";
refresh();
setInterval(function () {
  if (!busy) refresh();
}, 30000);
