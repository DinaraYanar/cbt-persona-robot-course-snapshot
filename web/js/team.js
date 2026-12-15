// The supervisor's page: ask the server every few seconds who is waiting,
// who is in a session and who has finished, and draw the three lists again.
//
// Plan:
// 1. Find the parts of the page.
// 2. makeRow: build one row of a list from the server's data.
// 3. draw: fill one list (or show its "nothing here" line).
// 4. refresh: ask the server for the overview and draw all three lists.
// 5. "Supervise", "Take over" and "Log out" (supervision: 11 Dec 2026).
// 6. One opened session: read the conversation, stop it, write to the participant.
// 7. Start: check who is logged in, then refresh every REFRESH_EVERY milliseconds.
// 8. The two sub-tabs: Supervision and Ended.

const REFRESH_EVERY = 3000;

// 1. Find the parts of the page
const who = document.querySelector(".team-who");
const problem = document.querySelector(".team-problem");
const logoutButton = document.querySelector(".logout");
const lists = {
  waiting: document.querySelector(".waiting-rows"),
  active: document.querySelector(".active-rows"),
  ended: document.querySelector(".ended-rows"),
};
const empties = {
  waiting: document.querySelector(".waiting-empty"),
  active: document.querySelector(".active-empty"),
  ended: document.querySelector(".ended-empty"),
};

const holdsLine = document.querySelector(".holds-line");
const endedCount = document.querySelector(".ended-count");
const notice = document.querySelector(".team-notice");
const volunteerLine = document.querySelector(".volunteer-line");

// «Take over» asks first; the question survives the redraw every few seconds
let takeOverAsked = null; // the id of the session whose row asks «Take over from …?»
let lastOverview = null;  // the server's last answer, to redraw at once after a click

// The opened session
const view = document.querySelector(".session-view");
const viewTitle = document.querySelector(".view-title");
const viewSupervision = document.querySelector(".view-supervision");
const viewTurns = document.querySelector(".view-turns");
const viewEmpty = document.querySelector(".view-empty");
const viewState = document.querySelector(".view-state");
const stopButton = document.querySelector(".view-actions > .stop");
const stopConfirm = document.querySelector(".stop-confirm");
const stopYes = document.querySelector(".stop-yes");
const stopNo = document.querySelector(".stop-no");
const closeButton = document.querySelector(".close-view");
const debugLink = document.querySelector(".debug-link");
const writeForm = document.querySelector(".view-write");
const writeInput = document.querySelector(".view-input");
const pauseButton = document.querySelector(".pause-session");
const resumeButton = document.querySelector(".resume-session");

// The id of the session that is open on this page (null: none)
let openId = null;
let jumpTo = null; // the message to show when the opened session is drawn (a safety alert's, 12 Dec 2026)

// A small helper: make an element with a class and a text
function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text; // textContent: data from the server stays text
  return element;
}

// A safety badge that says who raised it and where (12 Dec 2026): «Moderator flagged a persona's message
// (#12)», «Warden stopped the session at a participant's message (#3)», «Persona flagged its own reply (#8)».
// which: the alerts this badge is about. A click opens the session at that message.
function alertBadge(item, which, fallback, after) {
  const alerts = (item.monitor_alerts || []).filter(which);
  const said = alerts.map(function (a) {
    if (a.flag) return a.by + " flagged its own reply (#" + a.message + ")";
    const message = (a.whose ? "a " + a.whose + "'s message" : "message") + " (#" + a.message + ")";
    return a.by + (a.stop ? " stopped the session at " : " flagged ") + message;
  });
  const badge = make("button", "badge badge-alert", (said.length ? said.join(", ") : fallback) + (after || ""));
  badge.type = "button";
  badge.title = "Open the session at this message";
  badge.addEventListener("click", function () {
    jumpTo = alerts.length ? alerts[0].index : null;
    openSession(item.id);
  });
  return badge;
}

// 2. One row. kind is "waiting", "active" or "ended"; item is one line of the server's answer.
function makeRow(kind, item) {
  const row = make("li", "row", "");
  // A participant's code; a team task's transcript code, as on the Tasks tab and My page (11 Dec 2026)
  row.append(make("span", "row-code", item.label || item.participant_code));
  // The kind of conversation (11 Dec 2026): pilot, main study, test participant, calibration, Stage 1, sandbox …
  row.append(make("span", "row-detail row-category row-" + item.category, item.category_label));
  if (item.conversation_id) {
    row.append(make("span", "row-detail", item.conversation_id)); // as on the Tasks tab: only for those who may see conditions
  }
  if (item.played_by) {
    row.append(make("span", "row-detail", "played by " + item.played_by));
  }
  row.append(make("span", "row-detail", "session " + item.session));
  if (item.language !== "") {
    row.append(make("span", "row-detail", item.language));
  }

  if (kind === "waiting") {
    row.append(make("span", "row-detail", "waiting " + item.waiting_seconds + " s"));
    if (item.on_duty) {
      // the one who booked the slot in the Schedule
      row.append(make("span", "row-detail", item.on_duty === "you" ? "you are on duty" : "on duty: " + item.on_duty));
    }
  } else if (kind === "active") {
    row.append(make("span", "row-detail", item.talking ? item.minutes + " min"
      : item.task_unstarted ? "opened, nothing written yet" : "reading the welcome"));
    if (item.supervisor) {
      row.append(make("span", "row-detail", item.supervisor_mine ? "you supervise" : "supervised by " + item.supervisor));
    }
  }

  const right = make("span", "row-right", "");
  const lost = kind === "active" && item.supervisor && !item.supervisor_here;
  if (lost) {
    // The supervisor's Sessions page has not answered for a minute (11 Dec): someone should take over
    const away = item.supervisor_away_seconds;
    const since = away < 60 ? away + " s" : Math.round(away / 60) + " min";
    right.append(make("span", "badge", (item.supervisor_mine ? "you" : item.supervisor) + " lost the connection · " + since));
    row.classList.add("needs-human");
  }
  if (item.safety_flag) {
    right.append(alertBadge(item, function (a) { return a.flag; }, "safety flag"));
  }
  if (item.human_requested) {
    right.append(make("span", "badge", "asks for a human"));
  } else if (item.paused && item.paused_by) {
    right.append(make("span", "badge", "paused by " + item.paused_by.split(" ")[0])); // a team pause (12 Dec 2026)
  }
  if (item.monitor_alert) {
    // who raised it and where (12 Dec 2026): «safety alert: Moderator at message 12»; a click opens the
    // session at that message
    right.append(alertBadge(item, function (a) { return !a.stop && !a.flag; }, "safety alert"));
  }
  // The Warden's «off task» / «abusing the persona» (12 Dec 2026): grey, no sound; a click opens the message
  for (const off of item.off_task || []) {
    const text = off.kind === "abuse" ? "Warden: abusing the persona (#" + off.from + ")"
      : "Warden: off task (#" + off.from + (off.to !== off.from ? "–#" + off.to : "") + ")";
    const badge = make("button", "badge badge-alert badge-off-task", text);
    badge.type = "button";
    badge.title = "Open the session at this message";
    badge.addEventListener("click", function () {
      jumpTo = off.index;
      openSession(item.id);
    });
    right.append(badge);
  }
  if (item.end_text && item.end_text.indexOf("early") !== -1) {
    // «ended early by the participant (minute 14, step S8): no time» (13 Dec 2026)
    right.append(make("span", "badge", item.end_text));
  }
  if (item.refused) {
    right.append(make("span", "badge", "the model declined to answer" + (item.refusal_reason ? " · " + item.refusal_reason : "")));
    row.classList.add("needs-human");
  }
  if (item.team_away) {
    // Nobody has followed this session for a while: the persona waits until someone opens it (9 Dec)
    right.append(make("span", "badge", "nobody follows · the persona waits · take it over"));
    row.classList.add("needs-human");
  }
  // A safety stop needs a person at once only in the pilot and the main study (11 Dec 2026): there a
  // participant waits for the team's message. In a calibration, the sandbox or a team task it is only noted.
  const stoppedBySafety = item.stopped && item.stop_reason === "safety";
  if (item.study && (item.safety_flag || item.human_requested || item.monitor_alert || stoppedBySafety)) {
    row.classList.add("needs-human");
  }

  if (stoppedBySafety && item.study) {
    // The safety check stopped it: the participant now waits for a message from the team
    right.append(alertBadge(item, function (a) { return a.stop; }, "stopped by the safety check", " · write to them"));
  } else if (item.stopped) {
    right.append(make("span", "badge", "stopped"));
  }

  if (kind === "waiting") {
    // «Supervise» (was «Let in»): you let them in and you are the supervisor of the session
    const button = make("button", "admit", "Supervise");
    button.type = "button";
    button.addEventListener("click", function () {
      supervise(item.id);
    });
    right.append(button);
  } else {
    if (kind === "active" && item.supervisor && !item.supervisor_mine) {
      if (takeOverAsked === item.id) {
        right.append(make("span", "row-detail", "Take over from " + item.supervisor + "?"));
        const yes = make("button", "admit", "Yes, take over");
        yes.type = "button";
        yes.addEventListener("click", function () {
          takeOver(item.id, item.supervision_round);
        });
        const no = make("button", "quiet-button", "No");
        no.type = "button";
        no.addEventListener("click", function () {
          takeOverAsked = null;
          redraw();
        });
        right.append(yes, no);
      } else {
        const take = make("button", lost ? "admit" : "quiet-button", "Take over");
        take.type = "button";
        take.addEventListener("click", function () {
          takeOverAsked = item.id;
          redraw();
        });
        right.append(take);
      }
    }
    // A session that is running or has ended can be opened and read
    const button = make("button", "quiet-button", "Open");
    button.type = "button";
    button.addEventListener("click", function () {
      openSession(item.id);
    });
    right.append(button);
  }

  row.append(right);
  return row;
}

// 3. Fill one list
function draw(kind, items) {
  lists[kind].replaceChildren(); // empty the list
  for (const item of items) {
    lists[kind].append(makeRow(kind, item));
  }
  empties[kind].hidden = items.length > 0;
}

// 4. Ask the server and draw everything again
async function refresh() {
  try {
    const response = await fetch("/api/team/overview?following=1");
    if (response.status === 401) {
      window.location.href = "login.html"; // not logged in (any more)
      return;
    }
    if (response.status === 403) {
      problem.textContent = "Your account has no access to this page.";
      problem.hidden = false;
      return;
    }
    const overview = await response.json();
    problem.hidden = true;
    lastOverview = overview;
    redraw();
    const unsupervised = overview.without_supervisor || 0;
    volunteerLine.hidden = unsupervised === 0;
    volunteerLine.firstChild.textContent = unsupervised === 1
      ? "1 booked session has no supervisor yet: "
      : unsupervised + " booked sessions have no supervisor yet: ";
    // Decisions about people (after a stop, a «no» on the consent screen) are on the Participants tab
    const holds = (overview.on_hold || []).length;
    holdsLine.hidden = holds === 0;
    holdsLine.firstChild.textContent = holds === 1
      ? "1 participant is waiting for a team decision: "
      : holds + " participants are waiting for a team decision: ";
    refreshView(); // the opened session, if there is one
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
  }
}

// Draw the three lists from the server's last answer
function redraw() {
  if (lastOverview === null) {
    return;
  }
  if (takeOverAsked !== null && !lastOverview.active.some(function (item) { return item.id === takeOverAsked; })) {
    takeOverAsked = null; // that session is not running any more
  }
  draw("waiting", lastOverview.waiting);
  draw("active", lastOverview.active);
  draw("ended", lastOverview.ended);
  endedCount.textContent = lastOverview.ended.length > 0 ? String(lastOverview.ended.length) : "";
}

// A short line under the sub-tabs, for a few seconds
let noticeTimer = null;
function showNotice(text) {
  notice.textContent = text;
  notice.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(function () { notice.hidden = true; }, 8000);
}

// 5. The buttons
async function postJson(address, body) {
  try {
    const response = await fetch(address, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return { status: response.status, data: await response.json() };
  } catch (trouble) {
    return { status: 0, data: {} };
  }
}

// «Supervise»: let the participant in and become the supervisor. Two at once: the first one wins.
async function supervise(id) {
  const answer = await postJson("/api/team/admit", { id: id });
  if (answer.status === 409) {
    showNotice("Already supervised by " + answer.data.by + ".");
  } else if (answer.status === 0) {
    showNotice("No connection to the server. Please try again.");
  }
  refresh();
}

// «Take over»: become the supervisor instead of someone else (round: what this page saw)
async function takeOver(id, round) {
  takeOverAsked = null;
  const answer = await postJson("/api/team/take-over", { id: id, round: round });
  if (answer.status === 409) {
    showNotice("Someone was faster: " + answer.data.by + " supervises it now.");
  } else if (answer.status === 200 && answer.data.before) {
    showNotice("You supervise it now (instead of " + answer.data.before + ").");
  } else if (answer.status === 0) {
    showNotice("No connection to the server. Please try again.");
  }
  refresh();
}

logoutButton.addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

// 6. One opened session

function openSession(id) {
  openId = id;
  stopConfirm.hidden = true;
  view.hidden = false;
  refreshView();
  view.scrollIntoView({ behavior: "smooth", block: "start" });
}

closeButton.addEventListener("click", function () {
  openId = null;
  view.hidden = true;
});

// One line of the conversation. kind decides the label's colour.
function makeTurn(kind, label, text, flagged) {
  const turn = make("p", "turn turn-" + kind, "");
  const whoLine = make("span", "turn-who", label);
  if (flagged) {
    whoLine.append(" ", make("span", "badge", "safety flag"));
  }
  turn.append(whoLine, text);
  return turn;
}

// Ask the server for the opened session and draw it again
async function refreshView() {
  if (openId === null) {
    return;
  }
  let data;
  try {
    const response = await fetch("/api/team/session/" + openId);
    if (!response.ok) {
      return;
    }
    data = await response.json();
  } catch (trouble) {
    return; // refresh() shows the connection problem
  }

  // Was the reader at the bottom of the conversation? Then stay at the bottom after the redraw.
  const atBottom = viewTurns.scrollHeight - viewTurns.scrollTop - viewTurns.clientHeight < 40;

  // the transcript code too (TS-…): how this conversation is named later, in the transcripts (11 Dec 2026)
  const transcript = data.transcript_code && data.transcript_code !== data.row.label ? " · " + data.transcript_code : "";
  // and the internal ID (its conditions) for the core team (12 Dec 2026)
  viewTitle.textContent = (data.row.label || data.row.participant_code) + transcript +
    (data.internal_id ? " · " + data.internal_id : "") + " · session " + data.row.session +
    (data.row.supervisor ? " · " + (data.row.supervisor_mine ? "you supervise" : "supervised by " + data.row.supervisor) : "");
  viewSupervision.textContent = data.supervision ? "Supervision: " + data.supervision : "";
  viewSupervision.hidden = !data.supervision;
  // A «Mark» form open under a reply: the conversation is not drawn again until it is saved or cancelled
  const keepTurns = window.SessionMarks && window.SessionMarks.isOpen() && viewTurns.children.length > 0;
  if (!keepTurns) viewTurns.replaceChildren();
  // The server sends the lines in the order they were said
  const labels = {
    participant: "Participant",
    persona: "Persona",
    participant_to_team: "Participant, to the team",
  };
  for (const line of keepTurns ? [] : data.lines) {
    if (line.who === "tracker") {
      // a hidden hint from the tracker to the persona (the participant never sees it)
      viewTurns.append(makeTurn("tracker", "Tracker (hidden from the participant)", line.text, false));
    } else if (line.who === "team") {
      viewTurns.append(makeTurn("team", "Team · " + line.name, line.text, false));
    } else {
      const kind = line.who === "persona" ? "persona" : "participant";
      const label = labels[line.who] + (line.not_shown ? " · not shown to the participant" : "");
      const numbered = typeof line.index === "number"; // a message of the conversation (not one to the team)
      const turn = makeTurn(kind, (numbered ? "#" + (line.index + 1) + " · " : "") + label, line.text, line.safety_flag);
      if (numbered) turn.dataset.index = line.index;
      // «check this session» on this message: who raised it and why (12 Dec 2026)
      for (const alert of line.alerts || []) {
        turn.classList.add("turn-alerted");
        turn.append(make("span", "turn-alert", "⚠ " + alert.by + (alert.flag ? " raised its safety flag on this reply: " : alert.stop ? " stopped the session at this message: " : " flagged this message: ") + alert.why));
        // the decision on this flag, also during the session (13 Dec 2026; js/flag-review.js)
        if (alert.key && window.FlagReview && !data.row.sandbox) turn.append(window.FlagReview.controls(alert.key, alert.review, refreshView, alert.live_stop, alert.reviews));
      }
      if (line.engagement === "drift" || line.engagement === "abuse") {
        turn.append(make("span", "turn-off-task", line.engagement === "abuse" ? "Warden: abusing the persona" : "Warden: off task"));
      }
      for (const off of line.off_task || []) { // where an «off task» run or an «abusing the persona» starts
        if (off.key && window.FlagReview && !data.row.sandbox) turn.append(window.FlagReview.controls(off.key, off.review, refreshView));
      }
      // «Mark» under a persona's reply of a pilot session (12 Dec 2026; js/marks.js)
      if (kind === "persona" && numbered && !data.row.sandbox && window.SessionMarks) {
        window.SessionMarks.decorate(turn, line, { id: openId }, refreshView);
      }
      viewTurns.append(turn);
    }
  }
  viewEmpty.hidden = viewTurns.children.length > 0;
  if (jumpTo !== null) {
    // opened from a safety alert: show that message
    const target = viewTurns.querySelector('[data-index="' + jumpTo + '"]');
    jumpTo = null;
    if (target) {
      viewTurns.scrollTop = target.offsetTop - viewTurns.offsetTop - 20;
    }
  } else if (atBottom) {
    viewTurns.scrollTop = viewTurns.scrollHeight;
  }

  // What can be done now.
  // Stop: any session that is running. Write: only during a pause or after a stop,
  // so that the persona and a human never write at the same time.
  const stopped = data.row.stopped;
  const paused = data.row.paused;
  if (data.ended && data.after_end_chat) {
    viewState.textContent = "This session has ended, but the participant asked for a human afterwards: write to them here.";
  } else if (data.ended) {
    viewState.textContent = "This session has ended.";
  } else if (stopped && data.row.stop_reason === "safety" && data.row.study) {
    viewState.textContent = "Stopped by the safety check. The participant sees the safety message and waits for you: please write.";
  } else if (stopped && data.row.stop_reason === "safety") {
    viewState.textContent = "Stopped by the safety check (" + data.row.category_label + ": nobody waits for a message).";
  } else if (stopped) {
    viewState.textContent = "Stopped. The participant now writes to you.";
  } else if (paused && data.row.paused_by) {
    viewState.textContent = "Paused by " + data.row.paused_by + ". The persona waits; write to the participant. They or you can go on.";
  } else if (paused) {
    viewState.textContent = "The participant asked for a human. The persona waits; you can write.";
  } else if (!data.ended) {
    viewState.textContent = "Writing to the participant pauses the persona first.";
  } else {
    viewState.textContent = "";
  }
  // Pause / Resume: only while the session runs and is not stopped
  pauseButton.hidden = stopped || data.ended || paused;
  resumeButton.hidden = stopped || data.ended || !paused;
  if (stopped || data.ended) {
    stopButton.hidden = true;
    stopConfirm.hidden = true;
  } else if (stopConfirm.hidden) {
    stopButton.hidden = false;
  }
  // at any time (12 Dec 2026); a message pauses the persona first. After the end only when the participant asked
  // for a human afterwards (13 Dec 2026)
  writeForm.hidden = Boolean(data.ended) && !data.after_end_chat;

  // ADMIN only: the debug transcript (the whole prompt and every hidden tag) in a new tab
  debugLink.hidden = !data.can_debug;
  if (data.can_debug) debugLink.href = "/api/admin/debug/" + encodeURIComponent(openId);

  // A safety stop can be undone after reading the conversation (with a reason): the form opens on a click
  if (!data.can_resume) {
    resumeOpened = false;
  }
  // «False alarm» is one button since 13 Dec 2026: under the message that stopped the session (js/flag-review.js)
  resumeOpen.hidden = true;
  resumeForm.hidden = !(data.can_resume && resumeOpened);
  pastStops.replaceChildren();
  for (const stop of data.past_stops || []) {
    pastStops.append(make("li", "", "Safety stop undone by " + stop.resumed_by + ": " + stop.why));
  }
  pastStops.hidden = pastStops.children.length === 0;
}

const resumeForm = document.querySelector(".resume-form");
const resumeReason = document.querySelector(".resume-reason");
const resumeError = document.querySelector(".resume-error");
const resumeOpen = document.querySelector(".resume-open");
const resumeCancel = document.querySelector(".resume-cancel");
let resumeOpened = false; // the «False alarm?» form is open (it survives the refresh every few seconds)

resumeOpen.addEventListener("click", function () {
  resumeOpened = true;
  resumeOpen.hidden = true;
  resumeForm.hidden = false;
  resumeReason.focus();
});

resumeCancel.addEventListener("click", function () {
  resumeOpened = false;
  resumeForm.hidden = true;
  resumeOpen.hidden = false;
  resumeError.hidden = true;
});
const pastStops = document.querySelector(".past-stops");

resumeForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const reason = resumeReason.value.trim();
  if (reason === "") {
    resumeError.hidden = false;
    resumeReason.focus();
    return;
  }
  resumeError.hidden = true;
  const response = await fetch("/api/team/resume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: openId, reason: reason }),
  });
  if (response.ok) {
    resumeReason.value = "";
    resumeOpened = false;
  }
  await refreshView();
});

// "Stop session": first a question, because a stop cannot be undone
stopButton.addEventListener("click", function () {
  stopButton.hidden = true;
  stopConfirm.hidden = false;
});

stopNo.addEventListener("click", function () {
  stopConfirm.hidden = true;
  stopButton.hidden = false;
});

stopYes.addEventListener("click", async function () {
  stopConfirm.hidden = true;
  await fetch("/api/team/stop", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: openId }),
  });
  await refreshView();
  writeInput.focus();
});

// «Pause session» and «Resume with the persona» (12 Dec 2026)
async function teamAction(address) {
  await fetch(address, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: openId }),
  });
  await refreshView();
}

pauseButton.addEventListener("click", async function () {
  await teamAction("/api/team/pause");
  writeInput.focus();
});
resumeButton.addEventListener("click", function () { teamAction("/api/team/unpause"); }); // not /resume: that undoes a safety stop

// Write to the participant: Enter sends, Shift+Enter makes a new line (3 Dec)
writeInput.addEventListener("keydown", function (event) {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    writeForm.requestSubmit();
  }
});

writeForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const text = writeInput.value.trim();
  if (text === "") {
    return;
  }
  writeInput.value = "";
  await fetch("/api/team/message", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: openId, text: text }),
  });
  refreshView();
});

// 7. Start
async function start() {
  try {
    const response = await fetch("/api/team/me");
    if (response.status === 401) {
      window.location.href = "login.html";
      return;
    }
    const me = await response.json();
    who.textContent = me.display_name + " · " + me.role;
  } catch (trouble) {
    // refresh() below shows the connection problem
  }
  refresh();
  setInterval(refresh, REFRESH_EVERY);
}

// 8. The two sub-tabs (11 Dec 2026). Both keep asking the server, so your sessions stay supervised
// whichever is open. The address remembers the choice (#ended), so a reload keeps it.
const subtabs = document.querySelectorAll(".subtab[data-tab]"); // Schedule is a link to its own page
const panels = document.querySelectorAll(".subtab-panel");

function showSubtab(name) {
  for (const tab of subtabs) {
    const on = tab.dataset.tab === name;
    tab.setAttribute("aria-selected", on ? "true" : "false");
    tab.classList.toggle("pill-current", on);
  }
  for (const panel of panels) {
    panel.hidden = panel.dataset.panel !== name;
  }
}

for (const tab of subtabs) {
  tab.addEventListener("click", function () {
    showSubtab(tab.dataset.tab);
    history.replaceState(null, "", tab.dataset.tab === "ended" ? "#ended" : location.pathname);
  });
}
showSubtab(location.hash === "#ended" ? "ended" : "supervision");

start();
