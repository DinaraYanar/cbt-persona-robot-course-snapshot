// «My sessions» (my-sessions.html), Dinara's decisions of 11 Dec 2026: the participant's own page.
//
// Plan:
// 1. Find the parts of the page; dates in the page's language, Turkey time.
// 2. Ask the server (/api/participant/plan): the three sessions, the free times, whether one can start.
// 3. Draw the sessions: done / booked (when, the team member's first name, «Change the time») / no time yet.
// 4. Choose a time: the free times by day, only days that keep one session a day and the order 1-2-3;
//    a question first, then the booking (the server checks everything again).
// 5. «Start session»: the same door as the code; then wait to be let in, and go to the session.
// 6. Start, and a fresh look every minute (a session that opens, times that others take).

// 1. The parts of the page
const intro = document.querySelector(".plan-intro");
const startBox = document.querySelector(".plan-start");
const startText = document.querySelector(".plan-start-text");
const startButton = document.querySelector(".plan-start-button");
const message = document.querySelector(".plan-message");
const errorLine = document.querySelector(".plan-error");
const sessionList = document.querySelector(".plan-sessions");
const chooseBox = document.querySelector(".plan-choose");
const chooseTitle = document.querySelector(".plan-choose-title");
const daysBox = document.querySelector(".plan-days");
const noneLine = document.querySelector(".plan-none");
const confirmBox = document.querySelector(".plan-confirm");
const confirmText = document.querySelector(".plan-confirm-text");
const yesButton = document.querySelector(".plan-yes");
const noButton = document.querySelector(".plan-no");
const closeButton = document.querySelector(".plan-close");
const planSection = document.querySelector(".plan");
const waitingStep = document.querySelector(".step-waiting");

const ZONE = "Europe/Istanbul";
const LOCALES = { en: "en-GB", tr: "tr-TR", ru: "ru-RU" };
let plan = null;          // the server's last answer
let choosing = null;      // the session whose time is being chosen (a number), or null
let chosen = null;        // the start that waits for «Yes»
let languageSet = false;  // the session's language is put in once; the participant may change it after

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function locale() {
  return LOCALES[document.documentElement.lang] || "en-GB";
}

function dayText(iso) {
  return new Date(iso).toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: ZONE });
}

function timeText(iso) {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", timeZone: ZONE });
}

function whenText(iso) {
  return dayText(iso) + ", " + timeText(iso);
}

function dayKey(iso) {
  return iso.slice(0, 10); // the server writes Turkey time: «2026-12-12T16:00+03:00»
}

function say(line, text, seconds) {
  line.textContent = text;
  line.hidden = false;
  if (seconds) setTimeout(function () { line.hidden = true; }, seconds * 1000);
}

// 2. The server
async function load() {
  let response;
  try {
    response = await fetch("/api/participant/plan");
  } catch (trouble) {
    say(errorLine, t("login.no_connection"));
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html"; // the code first
    return;
  }
  plan = await response.json();
  if (!languageSet) {
    applyLanguage(plan.language, false); // the language of the sessions
    languageSet = true;
  }
  errorLine.hidden = true;
  draw();
}

// 3b. «None of these times suits me» (12 Dec 2026): the participant suggests a day and an hour; the team
// confirms. Their e-mail is optional (only for the answer; the server deletes it after).
const askOpen = document.querySelector(".plan-ask-open");
const askForm = document.querySelector(".plan-ask");
const askTitle = document.querySelector(".plan-ask-title");
const askDay = document.querySelector(".plan-ask-day");
const askHour = document.querySelector(".plan-ask-hour");
const askEmail = document.querySelector(".plan-ask-email");
const askState = document.querySelector(".plan-ask-state");
const askList = document.querySelector(".plan-ask-list");
const askSessionSelect = document.querySelector(".plan-ask-session");
let asking = false; // the form is open (the minute's refresh leaves it alone)

// Any time of day (Dinara, 12 Dec 2026; before, only full hours from 08:00 to 22:00), typed or picked on a small
// clock: the time now in Turkey (the sessions run on Turkey time, the person may be elsewhere), the hours and
// the minutes as buttons.
const clock = document.createElement("div");
clock.className = "plan-clock";
const clockNow = document.createElement("p");
clockNow.className = "plan-clock-now";
const hourGrid = document.createElement("div");
hourGrid.className = "plan-clock-grid plan-clock-hours";
const minuteGrid = document.createElement("div");
minuteGrid.className = "plan-clock-grid plan-clock-minutes";
const hourTitle = document.createElement("p");
hourTitle.className = "plan-clock-title";
const minuteTitle = document.createElement("p");
minuteTitle.className = "plan-clock-title";
clock.append(clockNow, hourTitle, hourGrid, minuteTitle, minuteGrid);
askHour.closest("label").after(clock);

function pickPart(hour, minute) {
  const [oldHour, oldMinute] = (askHour.value || "18:00").split(":");
  askHour.value = (hour !== null ? hour : oldHour) + ":" + (minute !== null ? minute : oldMinute);
  markClock();
}

function clockButton(text, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "plan-clock-button";
  button.textContent = text;
  button.addEventListener("click", onClick);
  return button;
}

for (let h = 0; h < 24; h++) {
  const text = String(h).padStart(2, "0");
  hourGrid.append(clockButton(text, function () { pickPart(text, null); }));
}
for (let m = 0; m < 60; m += 5) {
  const text = String(m).padStart(2, "0");
  minuteGrid.append(clockButton(":" + text, function () { pickPart(null, text); }));
}

function markClock() {
  const [hour, minute] = (askHour.value || ":").split(":");
  hourGrid.querySelectorAll("button").forEach(function (b) { b.classList.toggle("chosen", b.textContent === hour); });
  minuteGrid.querySelectorAll("button").forEach(function (b) { b.classList.toggle("chosen", b.textContent === ":" + minute); });
}

function tickClock() {
  const now = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
  clockNow.textContent = t("plan.now_turkey", { time: now });
  hourTitle.textContent = t("plan.pick_hour");
  minuteTitle.textContent = t("plan.pick_minutes");
}

askHour.addEventListener("input", markClock);
tickClock();
markClock();
setInterval(tickClock, 30000);

function askable() {
  // The sessions a time can be asked for (12 Dec 2026): one without a time, or one with a time that may still
  // be moved (the request is then to move it). An invitation: session 1 only.
  // one request per session may wait (12 Dec 2026): a session with a waiting request is not offered again
  const waiting = (plan.requests || []).filter(function (r) { return r.status === "waiting"; }).map(function (r) { return r.session; });
  return plan.sessions.filter(function (s) {
    if (plan.invitation && s.number !== 1) return false;
    if (waiting.includes(s.number)) return false;
    return s.status === "open" || (s.status === "booked" && s.kind === "time" && s.may_move);
  });
}

function fillAskSessions() {
  const chosen = askSessionSelect.value;
  askSessionSelect.replaceChildren();
  for (const session of askable()) {
    const option = document.createElement("option");
    option.value = String(session.number);
    option.textContent = t("plan.session", { n: session.number })
      + (session.status === "booked" ? " (" + t("plan.ask_now", { date: whenText(session.start) }) + ")" : "");
    askSessionSelect.append(option);
  }
  const first = askable().find(function (s) { return s.status === "open"; }) || askable()[0];
  askSessionSelect.value = Array.from(askSessionSelect.options).some(function (o) { return o.value === chosen; })
    ? chosen : (first ? String(first.number) : "");
}

function drawAsk() {
  const requests = plan.requests || [];
  askList.replaceChildren();
  for (const request of requests) {
    const item = make("li", "plan-ask-item", "");
    item.append(make("p", "login-text plan-ask-text",
      t("plan.ask_" + request.status, { n: request.session, date: whenText(request.start), member: request.with || "" })));
    if (request.status === "waiting") {
      const withdraw = make("button", "quiet-button plan-ask-withdraw", t("plan.ask_withdraw"));
      withdraw.type = "button";
      withdraw.addEventListener("click", async function () {
        const answer = await postJson("/api/participant/request/withdraw", { session: request.session });
        if (answer.plan) {
          plan = answer.plan;
          draw();
        } else {
          load();
        }
      });
      item.append(withdraw);
    }
    askList.append(item);
  }
  askState.hidden = requests.length === 0;
  const may = !plan.test && !plan.full && !plan.other_mode && !morePlaces().length && askable().length > 0
    && (plan.state === "open" || plan.state === "not_today");
  askOpen.hidden = !may || asking;
  askForm.hidden = !may || !asking;
  if (asking && may) {
    askTitle.textContent = t("plan.ask_title");
    fillAskSessions();
  }
}

askOpen.addEventListener("click", function () {
  asking = true;
  askDay.min = new Date().toLocaleDateString("en-CA", { timeZone: ZONE });
  if (!askDay.value) askDay.value = askDay.min;
  drawAsk();
  askForm.scrollIntoView({ block: "nearest" });
});

document.querySelector(".plan-ask-back").addEventListener("click", function () {
  asking = false;
  drawAsk();
});

async function postJson(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

askForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const answer = await postJson("/api/participant/request", {
    session: Number(askSessionSelect.value), day: askDay.value, time: askHour.value, email: askEmail.value.trim() });
  if (answer.result === "asked") {
    asking = false;
    askEmail.value = "";
    plan = answer.plan;
    draw();
    return;
  }
  const errors = { already: "plan.err_already", bad_email: "plan.err_bad_email", past: "plan.err_past", bad_time: "plan.err_past",
    done: "plan.err_other", too_late: "plan.too_late_to_change", same_time: "plan.err_same_time", same_day: "plan.err_same_day", order: "plan.err_order", full: "plan.full",
    on_hold: "login.on_hold", no_connection: "login.no_connection" };
  say(errorLine, t(errors[answer.result] || "plan.err_other"), 12);
});



// 3. The sessions
// No place in their choice (text or voice), one in the other: they decide (11 Dec 2026)
let otherButton = null;
function drawOtherMode() {
  if (otherButton === null) {
    otherButton = make("button", "admit plan-other-mode", "");
    otherButton.type = "button";
    otherButton.addEventListener("click", async function () {
      otherButton.disabled = true;
      let answer;
      try {
        const response = await fetch("/api/participant/other-mode", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: plan.other_mode }) });
        answer = await response.json();
      } catch (trouble) {
        answer = { result: "no_connection" };
      }
      otherButton.disabled = false;
      if (answer.result === "ok") {
        plan = answer.plan;
        draw();
      } else {
        say(errorLine, t(answer.result === "no_connection" ? "login.no_connection" : "plan.err_taken"), 12);
        load();
      }
    });
    intro.after(otherButton);
  }
  otherButton.hidden = !(plan && plan.other_mode);
  if (plan && plan.other_mode) otherButton.textContent = t("plan.take_" + plan.other_mode);
  drawOtherPlaces();
}

// No place in their language and mode, one in another language (12 Dec 2026): every free place is offered,
// as «Русский, текстом»; the person chooses, and the page shows that language's times.
const LANGUAGE_NAMES = { EN: "English", TR: "Türkçe", RU: "Русский" };
let placesBox = null;
function morePlaces() {
  return plan && plan.other_places ? plan.other_places : [];
}

function drawOtherPlaces() {
  if (placesBox === null) {
    placesBox = make("div", "plan-other-places", "");
    otherButton.after(placesBox);
  }
  placesBox.replaceChildren();
  placesBox.hidden = morePlaces().length === 0;
  for (const place of morePlaces()) {
    const button = make("button", "admit", LANGUAGE_NAMES[place.language] + ", " + t("plan.mode_" + place.mode));
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      let answer;
      try {
        const response = await fetch("/api/participant/other-place", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(place) });
        answer = await response.json();
      } catch (trouble) {
        answer = { result: "no_connection" };
      }
      button.disabled = false;
      if (answer.result === "ok") {
        plan = answer.plan;
        applyLanguage(plan.language, false); // the page in the language of the place they took
        draw();
      } else {
        say(errorLine, t(answer.result === "no_connection" ? "login.no_connection" : "plan.err_taken"), 12);
        load();
      }
    });
    placesBox.append(button);
  }
}

function draw() {
  if (plan === null) return;
  tickClock(); // the clock's words in the page's language (set from the plan)
  // A session whose time has come, or a test participant
  if (plan.start_now !== null) {
    startText.textContent = plan.test ? t("plan.test") : t("plan.start_text", { n: plan.start_now });
    startButton.textContent = t("plan.start", { n: plan.start_now });
    startBox.hidden = false;
  } else {
    startBox.hidden = true;
  }
  intro.textContent = plan.full ? t("plan.full") : morePlaces().length ? t("plan.only_other")
    : plan.other_mode ? t("plan.only_" + plan.other_mode)
    : plan.state === "finished" ? t("plan.finished")
    : plan.state === "on_hold" || plan.state === "withdrawn" ? t("login.on_hold") : t("plan.intro");
  drawOtherMode();
  drawAsk();
  // «Add my sessions to my calendar»: once a session has a time
  document.querySelector(".plan-calendar").hidden = !plan.sessions.some(function (s) { return s.status === "booked" && s.kind === "time"; });
  // Our letters may land in spam (13 Dec 2026): say where they come from, to those who get them
  document.querySelector(".plan-mail").hidden = !plan.email_on_file || plan.test
    || plan.state === "finished" || plan.state === "withdrawn";

  sessionList.replaceChildren();
  for (const session of plan.sessions) {
    const row = make("li", "plan-session plan-" + session.status, "");
    row.append(make("span", "plan-name", t("plan.session", { n: session.number })));
    const about = make("span", "plan-about", "");
    if (session.status === "done") {
      about.textContent = "✓ " + t("plan.done");
    } else if (session.status === "started") {
      about.textContent = t("plan.in_progress");
    } else if (session.status === "booked") {
      about.textContent = session.kind === "time" ? whenText(session.start)
        : session.kind === "day" ? dayText(session.start) + ", " + t("plan.any_time") : t("plan.any_time");
      if (session.with) {
        about.append(make("span", "plan-member", t("plan.team_member", { member: session.with })));
      }
    } else {
      about.textContent = t("plan.no_time");
    }
    row.append(about);
    // An invitation (11 Dec 2026): session 1 first, its booking gives them their place; none when full
    const may = (plan.state === "open" || plan.state === "not_today") && !plan.full && !plan.other_mode && !morePlaces().length
      && !(plan.invitation && session.number !== 1);
    if (may && !plan.test && (session.status === "open" || (session.status === "booked" && session.may_move))) {
      const button = make("button", session.status === "open" ? "admit" : "quiet-button",
        session.status === "open" ? t("plan.choose") : t("plan.change"));
      button.type = "button";
      button.addEventListener("click", function () { openChoice(session.number); });
      row.append(button);
    } else if (session.status === "booked" && !session.may_move && session.kind === "time" && plan.start_now !== session.number) {
      row.append(make("span", "plan-note", t("plan.too_late_to_change")));
    }
    sessionList.append(row);
  }
  if (choosing !== null) drawChoice();
}

// 4. Choosing a time
function openChoice(number) {
  choosing = number;
  chosen = null;
  chooseBox.hidden = false;
  drawChoice();
  chooseBox.scrollIntoView({ behavior: "smooth", block: "start" });
}

function closeChoice() {
  choosing = null;
  chosen = null;
  chooseBox.hidden = true;
}

// The free times this session may take: not on a day of another session; after the session before
// it and before the session after it (the server checks the same)
function timesFor(number) {
  const others = plan.sessions.filter(function (s) { return s.number !== number && s.status === "booked" && s.kind === "time"; });
  const busyDays = others.map(function (s) { return dayKey(s.start); });
  const before = others.filter(function (s) { return s.number < number; }).map(function (s) { return dayKey(s.start); }).sort().pop();
  const after = others.filter(function (s) { return s.number > number; }).map(function (s) { return dayKey(s.start); }).sort()[0];
  return plan.free.filter(function (start) {
    const day = dayKey(start);
    return !busyDays.includes(day) && (!before || day > before) && (!after || day < after);
  });
}

function drawChoice() {
  chooseTitle.textContent = t("plan.choose_title", { n: choosing });
  daysBox.replaceChildren();
  const times = timesFor(choosing);
  noneLine.hidden = times.length > 0;
  let lastDay = "";
  let row = null;
  for (const start of times) {
    if (dayKey(start) !== lastDay) {
      lastDay = dayKey(start);
      const day = make("div", "plan-day", "");
      day.append(make("h3", "plan-day-name", dayText(start)));
      row = make("div", "plan-times", "");
      day.append(row);
      daysBox.append(day);
    }
    const button = make("button", "quiet-button plan-time" + (start === chosen ? " is-chosen" : ""), timeText(start));
    button.type = "button";
    button.addEventListener("click", function () {
      chosen = start;
      confirmText.textContent = t("plan.confirm", { n: choosing, date: whenText(start) });
      confirmBox.hidden = false;
      drawChoice();
    });
    row.append(button);
  }
  confirmBox.hidden = chosen === null;
}

yesButton.addEventListener("click", async function () {
  if (choosing === null || chosen === null) return;
  yesButton.disabled = true;
  const number = choosing;
  const start = chosen;
  let answer = { result: "no_connection" };
  try {
    const response = await fetch("/api/participant/book", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: number, start: start }),
    });
    answer = await response.json();
  } catch (trouble) {
    // shown below
  }
  yesButton.disabled = false;
  if (answer.result === "booked") {
    plan = answer.plan;
    closeChoice();
    draw();
    say(message, t("plan.booked_ok", { n: number, date: whenText(start) }), 10);
    return;
  }
  const errors = { taken: "plan.err_taken", same_time: "plan.err_same_time", same_day: "plan.err_same_day", order: "plan.err_order",
    too_late: "plan.too_late_to_change", on_hold: "login.on_hold", no_connection: "login.no_connection",
    full: "plan.full" };
  say(errorLine, t(errors[answer.result] || "plan.err_other"), 12);
  chosen = null;
  load(); // the free times may have changed
});

noButton.addEventListener("click", function () {
  chosen = null;
  drawChoice();
});

closeButton.addEventListener("click", closeChoice);

// 5. Start the session: the door, then waiting to be let in
startButton.addEventListener("click", async function () {
  startButton.disabled = true;
  let answer = { result: "no_connection" };
  try {
    const response = await fetch("/api/participant/start", { method: "POST" });
    answer = await response.json();
  } catch (trouble) {
    // shown below
  }
  startButton.disabled = false;
  if (answer.result === "waiting") {
    planSection.hidden = true;
    waitingStep.hidden = false;
    waitToBeLetIn();
    return;
  }
  const errors = { on_hold: "login.on_hold", finished: "login.finished", not_today: "login.tomorrow",
    not_scheduled: "login.not_scheduled", no_connection: "login.no_connection" };
  say(errorLine, t(errors[answer.result] || "plan.err_other"), 12);
  load();
});

// 6. Start
document.addEventListener("languagechange", draw);
load();
setInterval(function () {
  if (waitingStep.hidden && chosen === null && !asking) load();
}, 60000);
