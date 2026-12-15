// Tasks → My tasks (Dinara, 13 Dec 2026; on My page before): my tasks in order, grouped by what they are for, each
// with its button (Start, Continue, Feedback), «Give it up» (to anyone who may take it or to one person, with a
// reason) and, for one's own «Play the client», «Start again». Asks the server again every 5 seconds, but not while
// a reason is being written.
const REFRESH_EVERY = 5000;
const problem = document.querySelector(".team-problem");
const taskRows = document.querySelector(".task-rows");
const tasksEmpty = document.querySelector(".tasks-empty");
const tasksCount = document.querySelector(".tasks-count");

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text; // textContent: data from the server stays text
  return element;
}

// 2. One task. The mark and the word on the right say the same thing as the colour.
function makeTaskRow(task) {
  const marks = { open: "●", waiting: "○", done: "✓" };  // any open task can be started (5 Dec)
  const row = make("li", "row task-" + task.status, "");
  row.append(make("span", "task-mark", marks[task.status]));
  row.append(make("span", "task-label", task.label));
  row.append(make("span", "row-detail", "Task " + task.number + " of " + task.total));
  if (task.transcript_code) {
    row.append(make("span", "row-code", task.transcript_code)); // the same code for every rater (5 Dec)
  }
  if (task.card !== "") {
    row.append(make("span", "row-detail", task.card));
  }
  if (task.note) {
    row.append(make("span", "row-detail task-note", task.note)); // the assigner's note (5 Dec)
  }
  if (task.by_voice) {
    row.append(make("span", "row-detail", "by voice: use headphones and a microphone"));
  }
  if (task.minutes !== null && task.status !== "done") {
    row.append(make("span", "row-detail", task.minutes + " min"));
  }

  const right = make("span", "row-right", "");
  if (task.status !== "done" && task.not_open !== "") {
    // A task with a set time: not before that time ("opens Sat 5 Dec, 14:00")
    right.append(make("span", "task-state", task.not_open));
  } else if (task.status === "open" && task.play) {
    // «Play the client»: the real session page with the task's card, in a new tab (3 Dec)
    const button = make("button", "admit", task.in_progress ? "Continue" : "Start");
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      let answer = null;
      try {
        const response = await fetch("/api/team/task/play", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ conversation_id: task.conversation_id }),
        });
        answer = await response.json();
      } catch (trouble) {
        answer = null;
      }
      button.disabled = false;
      if (answer !== null && answer.result === "ok") {
        window.open("session.html", "_blank");
      } else {
        right.append(make("span", "task-state", "Could not open: " + (answer ? answer.result : "no connection")));
      }
    });
    right.append(button);
  } else if (task.status === "done" && task.feedback) {
    // A practice rating that is done: compare it with the CTRS trainers' (5 Dec)
    const link = make("a", "quiet-button", "Compare with the trainers");
    link.href = "feedback.html?key=" + encodeURIComponent(task.rate_key);
    right.append(link);
  } else if (task.status !== "done" && task.rate_key && task.has_page) {
    // A rating task: any open one can be opened, in any order (5 Dec)
    const button = make("button", "admit", task.in_progress ? "Continue" : "Start");
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      let answer = null;
      try {
        const response = await fetch("/api/team/rate/choose", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ key: task.rate_key }),
        });
        answer = await response.json();
      } catch (trouble) {
        answer = null;
      }
      if (answer !== null && answer.result === "ok") {
        window.location.href = answer.page;
      } else {
        button.disabled = false;
        right.append(make("span", "task-state", "Could not open: " + (answer ? answer.result : "no connection")));
      }
    });
    right.append(button);
  } else if (task.status === "open" && task.has_page) {
    const button = make("a", "admit", task.in_progress ? "Continue" : "Start");
    button.href = task.page;
    right.append(button);
  } else if (task.status === "open" && task.page !== "") {
    // There is a page, but not for this role (only raters rate: the team is not blind)
    right.append(make("span", "task-state", "for raters only"));
  } else if (task.status === "open") {
    right.append(make("span", "task-state", "the page for this task is not ready yet"));
  } else {
    right.append(make("span", "task-state", task.status));
  }
  // «Start again»: a «Play the client» started or done; a rating only while it is a draft (13 Dec 2026)
  if (task.may_restart && (!task.play || task.status === "done" || task.in_progress)) {
    addRestart(row, right, task);
  }
  if (task.transfer) {
    addTransferState(row, task.transfer);
  } else if (task.may_give_up) {
    addGiveUp(row, right, task);
  }
  row.append(right);
  return row;
}

// «Give it up» (13 Dec 2026): ask anyone who may take the task, or one person, always with a reason. The one asked
// accepts or declines; a declined task stays mine and I may ask again. The list does not redraw while I write.
let giveUpOpen = false;
const GIVE_UP_ANSWERS = {
  no_reason: "Please write why (a few words).",
  started: "This task is started: it stays with you.",
  bad_expiry: "The end of the request must be within the next 3 days.",
  already_asked: "You have asked already: withdraw that request first.",
  may_not_take: "This person may not take this task.",
  nobody_may_take: "Nobody else may take this task.",
  not_yours: "This task is not yours any more.",
};

function addGiveUp(row, right, task) {
  const open = make("button", "quiet-button", "Give it up");
  open.type = "button";
  const form = make("form", "restart-form give-up-form", "");
  form.hidden = true;
  const to = make("select", "give-up-to", "");
  to.setAttribute("aria-label", "To whom");
  const why = make("input", "restart-why", "");
  why.type = "text";
  why.maxLength = 300;
  why.placeholder = "Why? e.g. I am away until Friday";
  // the request's expiry (13 Dec 2026): two days unless changed; until then the task stays mine
  const until = make("input", "give-up-until", "");
  until.type = "datetime-local";
  until.setAttribute("aria-label", "The request ends at (Turkey time)");
  until.title = "The request ends at (Turkey time). Until someone accepts it, the task stays yours.";
  const ask = make("button", "quiet-button", "Ask");
  ask.type = "submit";
  const no = make("button", "quiet-button", "Cancel");
  no.type = "button";
  const said = make("span", "task-state", "");
  form.append(to, why, make("span", "row-detail", "until"), until, ask, no, said);
  open.addEventListener("click", async function () {
    giveUpOpen = true;
    open.hidden = true;
    form.hidden = false;
    to.replaceChildren(new Option("To anyone who may take it", ""));
    // two days from now, in Turkey time, as the field wants it: «2026-12-15T16:30»
    const later = new Date(Date.now() + 2 * 24 * 3600 * 1000);
    const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Istanbul", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(later);
    const part = function (type) { return parts.find(function (p) { return p.type === type; }).value; };
    until.value = part("year") + "-" + part("month") + "-" + part("day") + "T" + part("hour") + ":" + part("minute");
    try {
      const response = await fetch("/api/team/task-transfer/people?key=" + encodeURIComponent(task.task_key));
      const answer = await response.json();
      for (const person of answer.people || []) to.append(new Option(person.name, person.id));
    } catch (trouble) { /* «anyone» still works */ }
    why.focus();
  });
  no.addEventListener("click", function () {
    giveUpOpen = false;
    form.hidden = true;
    open.hidden = false;
  });
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (!why.value.trim()) { said.textContent = GIVE_UP_ANSWERS.no_reason; return; }
    ask.disabled = true;
    const answer = await postJson("/api/team/task-transfer/ask", { key: task.task_key, to: to.value, reason: why.value, until: until.value });
    ask.disabled = false;
    if (answer.result === "asked") {
      giveUpOpen = false;
      refresh();
    } else {
      said.textContent = GIVE_UP_ANSWERS[answer.result] || "Not done: " + answer.result;
    }
  });
  right.append(open);
  row.append(form);
}

function addTransferState(row, transfer) {
  const line = make("div", "give-up-state", "");
  line.append(make("span", "row-detail", "You asked " + transfer.to_name + " to take it: «" + transfer.reason + "»" +
    (transfer.expires_at ? " · until " + shortWhen(transfer.expires_at) : "") + " · it stays yours until someone accepts"));
  const withdraw = make("button", "quiet-button", "Withdraw");
  withdraw.type = "button";
  withdraw.addEventListener("click", async function () {
    await postJson("/api/team/task-transfer/withdraw", { id: transfer.id });
    refresh();
  });
  line.append(withdraw);
  row.append(line);
}

function shortWhen(iso) {
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit",
    minute: "2-digit", timeZone: "Europe/Istanbul" });
}

async function postJson(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

// «Start again» for one's own «Play the client» (6 Dec): the conversation so far is set aside and the task
// opens fresh. A reason is needed; the assigners see it on the Tasks tab. The list does not redraw meanwhile.
let restartOpen = false;
const RESTART_ANSWERS = {
  no_reason: "Please write why (a few words).",
  rated_already: "This conversation is rated already: ask the coordinator.",
  conversation_open: "The conversation is still open: press End in it first.",
  ask_the_assigner: "This task can be started again only by the coordinator.",
  submitted_already: "This rating is submitted: it cannot start again.",
};

function addRestart(row, right, task) {
  const again = make("button", "quiet-button", "Start again");
  again.type = "button";
  const form = make("form", "restart-form", "");
  form.hidden = true;
  const why = make("input", "restart-why", "");
  why.type = "text";
  why.maxLength = 300;
  why.placeholder = "Why? e.g. pressed End by mistake";
  const yes = make("button", "quiet-button", "Start again");
  yes.type = "submit";
  const no = make("button", "quiet-button", "Cancel");
  no.type = "button";
  const said = make("span", "task-state", "");
  form.append(make("span", "row-detail", task.play ? "The conversation so far is set aside."
    : "Your scores and notes so far are cleared" + (task.minutes ? "; the clock keeps running." : ".")), why, yes, no, said);
  again.addEventListener("click", function () {
    restartOpen = true;
    again.hidden = true;
    form.hidden = false;
    why.focus();
  });
  no.addEventListener("click", function () {
    restartOpen = false;
    form.hidden = true;
    again.hidden = false;
  });
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    yes.disabled = true;
    let answer = null;
    try {
      const response = await fetch("/api/team/task/restart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(task.play ? { conversation_id: task.conversation_id, reason: why.value }
          : { rate_key: task.rate_key, reason: why.value }),
      });
      answer = await response.json();
    } catch (trouble) {
      answer = null;
    }
    yes.disabled = false;
    if (answer !== null && answer.result === "ok") {
      restartOpen = false;
      refresh();
    } else {
      said.textContent = answer === null ? "No connection. Try again." : (RESTART_ANSWERS[answer.result] || "Not done: " + answer.result);
    }
  });
  right.append(again);
  row.append(form);
}


async function refresh() {
  if (restartOpen || giveUpOpen) return; // a reason is being written: do not wipe it
  try {
    const response = await fetch("/api/team/home");
    if (response.status === 401) {
      window.location.href = "login.html";
      return;
    }
    const home = await response.json();
    problem.hidden = true;
    // 5 Dec: the tasks under what they are for (Practice, Exam, Calibration, …), each group in the table's order
    taskRows.replaceChildren();
    const ORDER = ["Practice", "Exam", "Calibration", "Stage 1", "Study", "Other"];
    const purposes = ORDER.filter(function (p) { return home.tasks.some(function (t) { return (t.purpose || "Other") === p; }); });
    for (const purpose of purposes) {
      const tasks = home.tasks.filter(function (t) { return (t.purpose || "Other") === purpose; });
      if (purposes.length > 1) {
        const open = tasks.filter(function (t) { return t.status !== "done"; }).length;
        taskRows.append(make("li", "task-purpose", purpose + " · " + open + " open of " + tasks.length));
      }
      for (const task of tasks) taskRows.append(makeTaskRow(task));
    }
    tasksEmpty.hidden = home.tasks.length > 0;
    tasksCount.textContent = home.tasks.length > 0 ? home.pending + " to do · " + home.done + " done" : "";
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
  }
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, REFRESH_EVERY);
