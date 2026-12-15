// The Requests sub-tab of Sessions (Dinara, 12 Dec 2026): times participants asked for.
// 1. Waiting: every request in every language, earliest first. «I can supervise» for everyone; if the
//    participant's language is not on your list, the page asks first («Supervise anyway?»).
//    «Decline» for the lead only: the participant gets a letter and may ask for another time.
// 2. Answered in the last 7 days: confirmed by whom, declined, expired, full or withdrawn.
// Asks the server again every 30 seconds.
const REFRESH_EVERY = 30000;
const TURKEY = "Europe/Istanbul";
const problem = document.querySelector(".team-problem");
const waitingRows = document.querySelector(".waiting-rows");
const answeredRows = document.querySelector(".answered-rows");
const note = document.querySelector(".requests-note");
const STATUS = {
  confirmed: "confirmed", declined: "declined", expired: "nobody took it in time", full: "no place left",
  withdrawn: "withdrawn by the participant",
};

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // textContent: data from the server stays text
  return element;
}

function whenText(iso) {
  if (!iso) return "";
  const at = new Date(iso);
  return at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: TURKEY }) + ", " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TURKEY });
}

function say(text) {
  note.textContent = text;
  note.hidden = false;
  setTimeout(function () { note.hidden = true; }, 10000);
}

async function post(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

async function supervise(item, button) {
  if (!item.speaks && !(await window.ask("Supervise anyway?", "This participant speaks " + item.language + ", which is not on your list of languages.", "Supervise anyway", "Cancel"))) {
    return;
  }
  button.disabled = true;
  const answer = await post("/api/team/request/confirm", { id: item.id, anyway: !item.speaks });
  say(answer.result === "confirmed" ? "Thank you: the session is booked, you supervise it. The participant is told."
    : answer.result === "already" ? "Someone was faster: " + answer.by + "."
    : answer.result === "busy" ? "You supervise another session within that hour."
    : answer.result === "full" ? "No place is left in the plan for this person; they are told."
    : "That did not work (" + answer.result + "). Please try again.");
  refresh();
}

async function decline(item, button) {
  if (!(await window.ask("Decline this time?", "The participant is told by letter (if we have the address) and can ask for another time.", "Decline", "Cancel"))) return;
  button.disabled = true;
  const answer = await post("/api/team/request/decline", { id: item.id });
  say(answer.result === "declined"
    ? (answer.told ? "Declined: the participant is told by letter and can ask for another time." : "Declined. No address is known: please tell the participant yourself.")
    : answer.result === "already" ? "This request was already answered." : "That did not work (" + answer.result + ").");
  refresh();
}

function drawWaiting(items, mayDecline) {
  document.querySelector(".waiting-count").textContent = items.length ? String(items.length) : "";
  document.querySelector(".requests-tab-count").textContent = items.length ? String(items.length) : "";
  document.querySelector(".waiting-empty").hidden = items.length > 0;
  waitingRows.replaceChildren();
  for (const item of items) {
    const row = make("li", "row needs-human", "");
    row.append(make("span", "row-code", whenText(item.start)));
    row.append(make("span", "row-detail", [item.code, item.language + (item.speaks ? "" : " (not on your list)"), "session " + item.session].join(" · ")
      + (item.instead_of ? " · to move it from " + whenText(item.instead_of) : "") + " · asked " + whenText(item.made_at)));
    const right = make("span", "row-right", "");
    const take = make("button", "admit", "I can supervise");
    take.type = "button";
    take.addEventListener("click", function () { supervise(item, take); });
    right.append(take);
    if (mayDecline) {
      const no = make("button", "quiet-button", "Decline");
      no.type = "button";
      no.addEventListener("click", function () { decline(item, no); });
      right.append(no);
    }
    row.append(right);
    waitingRows.append(row);
  }
}

function drawAnswered(items) {
  document.querySelector(".answered-empty").hidden = items.length > 0;
  answeredRows.replaceChildren();
  for (const item of items) {
    const row = make("li", "row", "");
    row.append(make("span", "row-code", whenText(item.start)));
    row.append(make("span", "row-detail", [item.code, item.language, "session " + item.session].join(" · ")));
    row.append(make("span", "row-detail", (STATUS[item.status] || item.status)
      + (item.by && (item.status === "confirmed" || item.status === "declined") ? " by " + item.by : "")
      + " · " + whenText(item.decided_at)));
    answeredRows.append(row);
  }
}

async function refresh() {
  let data;
  try {
    const response = await fetch("/api/team/requests");
    if (response.status === 401) {
      window.location.href = "login.html";
      return;
    }
    if (response.status === 403) {
      window.location.href = "home.html";
      return;
    }
    data = await response.json();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  problem.hidden = true;
  drawWaiting(data.waiting || [], data.may_decline === true);
  drawAnswered(data.answered || []);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, REFRESH_EVERY);
