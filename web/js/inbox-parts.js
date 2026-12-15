// The parts of Messages that act (Dinara, 13 Dec 2026): tasks someone asks me to take (with the answers to my own
// requests), booked sessions that nobody supervises yet, and times participants asked for. Moved here from My page;
// used by messages-tasks.html and messages-supervise.html. Each page has its own refresh() (called after an action)
// and pauses it while «Inbox.writing» is true (a reason is being typed).
const Inbox = { writing: false };
const TURKEY = "Europe/Istanbul";

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text; // textContent: data from the server stays text
  return element;
}

function shortWhen(iso) {
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit",
    minute: "2-digit", timeZone: TURKEY });
}

async function postJson(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

function whenOf(slot) {
  if (slot.kind === "open") return "any time, until cancelled";
  const day = new Date(slot.start).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: TURKEY });
  if (slot.kind === "day") return day + ", any time";
  return day + ", " + new Date(slot.start).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TURKEY });
}

// Tasks offered to me, and the answers to my own requests of the last 7 days
function drawOffers(offers, answers) {
  const block = document.querySelector(".offers-block");
  const rows = document.querySelector(".offers-rows");
  const answerRows = document.querySelector(".answers-rows");
  block.hidden = offers.length === 0 && answers.length === 0;
  document.querySelector(".offers-count").textContent = offers.length ? "(" + offers.length + ")" : "";
  rows.replaceChildren();
  for (const offer of offers) {
    const row = make("li", "row offer-row", "");
    row.append(make("span", "task-label", offer.task));
    if (offer.purpose) row.append(make("span", "row-detail", offer.purpose));
    if (offer.card) row.append(make("span", "row-detail", offer.card));
    row.append(make("span", "row-detail", "from " + offer.from_name + (offer.to_anyone ? " (to anyone)" : "") + ": «" + offer.reason + "»" +
      (offer.expires_at ? " · until " + shortWhen(offer.expires_at) : "")));
    const right = make("span", "row-right", "");
    const said = make("span", "task-state", "");
    const accept = make("button", "admit", "Accept");
    accept.type = "button";
    accept.addEventListener("click", async function () {
      accept.disabled = true;
      const answer = await postJson("/api/team/task-transfer/answer", { id: offer.id, accept: true });
      if (answer.result === "accepted") { refresh(); return; }
      accept.disabled = false;
      said.textContent = answer.result === "gone" || answer.result === "not_open" ? "Someone took it already, or it was withdrawn." : "Not done: " + answer.result;
    });
    right.append(accept);
    if (!offer.to_anyone) {
      const decline = make("button", "quiet-button", "Decline");
      decline.type = "button";
      const form = make("form", "restart-form", "");
      form.hidden = true;
      const why = make("input", "restart-why", "");
      why.maxLength = 300;
      why.placeholder = "Why? e.g. no time this week";
      const send = make("button", "quiet-button", "Decline");
      send.type = "submit";
      const no = make("button", "quiet-button", "Cancel");
      no.type = "button";
      form.append(why, send, no);
      decline.addEventListener("click", function () { Inbox.writing = true; decline.hidden = true; form.hidden = false; why.focus(); });
      no.addEventListener("click", function () { Inbox.writing = false; form.hidden = true; decline.hidden = false; });
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        if (!why.value.trim()) { said.textContent = "Please write why (a few words)."; return; }
        const answer = await postJson("/api/team/task-transfer/answer", { id: offer.id, accept: false, reason: why.value });
        Inbox.writing = false;
        if (answer.result === "declined") refresh(); else said.textContent = "Not done: " + answer.result;
      });
      right.append(decline);
      row.append(form);
    }
    right.append(said);
    row.append(right);
    rows.append(row);
  }
  answerRows.replaceChildren();
  for (const item of answers) {
    const text = item.task + ": " + (item.status === "accepted" ? "taken by " + item.answered_by_name
      : item.status === "expired" ? "nobody took it in time; it stays with you, you may ask again"
      : "declined by " + item.answered_by_name + " («" + item.answer_reason + "»); it stays with you, you may ask again");
    answerRows.append(make("li", "row answer-row", text));
  }
}


function volunteerBlock() { return document.querySelector(".volunteer-block"); }
function volunteerRows() { return document.querySelector(".volunteer-rows"); }
function volunteerCount() { return document.querySelector(".volunteer-count"); }
function volunteerNote() { return document.querySelector(".volunteer-note"); }

function drawVolunteer(slots) {
  volunteerBlock().hidden = slots.length === 0;
  volunteerCount().textContent = slots.length > 0 ? String(slots.length) : "";
  volunteerRows().replaceChildren();
  for (const slot of slots) {
    const row = make("li", "row", "");
    row.append(make("span", "row-code", whenOf(slot)));
    row.append(make("span", "row-detail", [slot.code, slot.language, slot.mode, "session " + slot.session, slot.number ? "(" + slot.number + ")" : ""].filter(Boolean).join(" · ")));
    const right = make("span", "row-right", "");
    const button = make("button", "admit", "Volunteer to supervise");
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      let answer = {};
      try {
        const response = await fetch("/api/team/schedule/supervisor", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: slot.id, supervisor: "me", expected: "" }),
        });
        answer = await response.json();
        if (answer.result === "wrong_language" && await window.ask("Supervise anyway?", "This participant speaks " + answer.language + ", which is not on the list of languages.", "Supervise anyway", "Cancel")) { // as for requests (13 Dec 2026)
          const again = await fetch("/api/team/schedule/supervisor", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: slot.id, supervisor: "me", expected: "", anyway: true }) });
          answer = await again.json();
        }
      } catch (trouble) {
        answer = { result: "no_connection" };
      }
      volunteerNote().textContent = answer.result === "set" ? "Thank you: you supervise " + whenOf(slot) + "."
        : answer.result === "already" ? answer.by + " has just volunteered for it."
        : answer.result === "wrong_language" ? "This session is in " + answer.language + ": someone who speaks it should supervise."
        : "That did not work. Please try again.";
      volunteerNote().hidden = false;
      setTimeout(function () { volunteerNote().hidden = true; }, 8000);
      refresh();
    });
    right.append(button);
    row.append(right);
    volunteerRows().append(row);
  }
}


function requestsBlock() { return document.querySelector(".requests-block"); }
function requestsRows() { return document.querySelector(".requests-rows"); }
function requestsNote() { return document.querySelector(".requests-note"); }

function drawRequests(items, mayDecline) {
  requestsBlock().hidden = items.length === 0;
  document.querySelector(".requests-count").textContent = items.length > 0 ? String(items.length) : "";
  requestsRows().replaceChildren();
  for (const item of items) {
    const row = make("li", "row", "");
    row.append(make("span", "row-code", whenOf({ kind: "time", start: item.start })));
    row.append(make("span", "row-detail", [item.code, item.language, "session " + item.session].join(" · ")
      + (item.instead_of ? " · to move it from " + whenOf({ kind: "time", start: item.instead_of }) : "")));
    const right = make("span", "row-right", "");
    const button = make("button", "admit", "I can supervise");
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      let answer = {};
      try {
        const response = await fetch("/api/team/request/confirm", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: item.id }) });
        answer = await response.json();
        if (answer.result === "wrong_language" && await window.ask("Supervise anyway?", "This participant speaks " + answer.language + ", which is not on your list of languages.", "Supervise anyway", "Cancel")) {
          const again = await fetch("/api/team/request/confirm", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: item.id, anyway: true }) });
          answer = await again.json();
        }
      } catch (trouble) {
        answer = { result: "no_connection" };
      }
      requestsNote().textContent = answer.result === "confirmed" ? "Thank you: the session is booked, you supervise it. The participant is told."
        : answer.result === "already" ? "Someone was faster: " + answer.by + "."
        : answer.result === "busy" ? "You supervise another session within that hour."
        : answer.result === "full" ? "No place is left in the plan for this person; they are told."
        : answer.result === "wrong_language" ? "This participant speaks " + answer.language + "."
        : "That did not work. Please try again.";
      requestsNote().hidden = false;
      setTimeout(function () { requestsNote().hidden = true; }, 10000);
      refresh();
    });
    if (item.may_supervise !== false) right.append(button); // the lead also sees requests in languages she does not speak
    if (mayDecline) {
      // «Decline» (the lead only, 12 Dec 2026): the participant gets a letter and may ask for another time
      const decline = make("button", "quiet-button", "Decline");
      decline.type = "button";
      decline.addEventListener("click", async function () {
        if (!(await window.ask("Decline this time?", "The participant is told by letter (if we have the address) and can ask for another time.", "Decline", "Cancel"))) return;
        decline.disabled = true;
        let answer = {};
        try {
          const response = await fetch("/api/team/request/decline", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: item.id }) });
          answer = await response.json();
        } catch (trouble) {
          answer = { result: "no_connection" };
        }
        requestsNote().textContent = answer.result === "declined"
          ? (answer.told ? "Declined: the participant is told by letter and can ask for another time." : "Declined. No address is known: please tell the participant yourself.")
          : answer.result === "already" ? "This request was already answered." : "That did not work. Please try again.";
        requestsNote().hidden = false;
        setTimeout(function () { requestsNote().hidden = true; }, 10000);
        refresh();
      });
      right.append(decline);
    }
    row.append(right);
    requestsRows().append(row);
  }
}

