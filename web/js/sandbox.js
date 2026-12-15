// The team's sandbox page (decisions of 3 Dec 2026): start a conversation with any persona, go on with
// sessions 2 and 3, delete it. The conversation itself happens on the real session page.

const problem = document.querySelector(".team-problem");
const form = document.querySelector(".sandbox-form");
const formError = document.querySelector(".book-error");
const rows = document.querySelector(".sandbox-rows");
const empty = document.querySelector(".sandbox-empty");

const NAMES = { EXP: "Explorer", SUP: "Supporter", GUI: "Guide", F: "female", M: "male", X: "androgynous",
                T: "text", V: "voice", CL: "Claude", GP: "GPT" };
const ERRORS = {
  full: "All 50 sandbox places are in use. Delete old sandbox conversations first.",
  bad_choice: "Something in the choice is not valid. Please reload the page.",
  finished: "All three sessions of this conversation are done.",
  not_yours: "This is another team member's sandbox conversation.",
};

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
  return ERRORS[result] || (result === "no_connection" ? "No connection to the server." : "That did not work: " + result + ".");
}

function goToSession(answer, where) {
  if (answer.result === "ok") {
    window.open("session.html", "_blank"); // the real session page, in a new tab
    refresh();
  } else {
    where.textContent = errorText(answer.result);
    where.hidden = false;
  }
}

form.addEventListener("submit", async function (event) {
  event.preventDefault();
  formError.hidden = true;
  const choice = {};
  for (const field of form.querySelectorAll("select")) choice[field.name] = field.value;
  goToSession(await post("/api/team/sandbox/start", choice), formError);
});

function drawRows(data) {
  rows.replaceChildren();
  empty.hidden = data.conversations.length > 0;
  for (const item of data.conversations) {
    const row = make("li", "slot-row");
    const card = /^\d$/.test(item.card || "6") ? "card " + (item.card || "6") : item.card;
    const label = (item.task ? "Task " + (item.number ? item.number + " · " : "") : "") + NAMES[item.character] + " · " +
      NAMES[item.gender] + " · " + item.language + " · " + NAMES[item.mode] + " · " +
      (item.prompt_set ? "prompt " + item.prompt_set + " · " : "") + (item.model ? NAMES[item.model] + " · " : "") + card;
    const main = make("span", "slot-main");
    main.append(make("span", "slot-who", label));
    const state = item.next_session === null ? "all 3 sessions done"
      : (item.running ? "session " + item.next_session + " is open" : "next: session " + item.next_session);
    main.append(make("span", "slot-meta", state + (item.number ? " · " + item.number : "") + " · " + item.owner));
    // Read a finished (or running) session again, in a new tab: for the prompt calibration's test log
    for (const session of item.transcripts || []) {
      const link = make("a", "quiet-button", "Transcript " + session);
      link.href = "/api/team/sandbox/transcript?code=" + encodeURIComponent(item.code) + "&session=" + session;
      link.target = "_blank";
      link.rel = "noopener";
      main.append(link);
    }
    row.append(main);

    const actions = make("span", "slot-actions");
    if (item.next_session !== null) {
      const open = make("button", "quiet-button",
        item.running || item.next_session === 1 ? "Open session " + item.next_session : "Start session " + item.next_session);
      open.type = "button";
      open.addEventListener("click", async function () {
        goToSession(await post("/api/team/sandbox/open", { code: item.code }), problem);
      });
      actions.append(open);
    }
    const remove = make("button", "quiet-button", "Delete");
    remove.type = "button";
    const sure = make("span", "test-sure");
    sure.hidden = true;
    const yes = make("button", "quiet-button", "Yes, delete it");
    yes.type = "button";
    const no = make("button", "quiet-button", "No");
    no.type = "button";
    sure.append(make("span", "", "Delete this conversation and everything it wrote? "), yes, no);
    remove.addEventListener("click", function () { remove.hidden = true; sure.hidden = false; });
    no.addEventListener("click", function () { sure.hidden = true; remove.hidden = false; });
    yes.addEventListener("click", async function () {
      yes.disabled = true;
      const answer = await post("/api/team/sandbox/delete", { code: item.code });
      if (answer.result !== "deleted") {
        problem.textContent = errorText(answer.result);
        problem.hidden = false;
      }
      refresh();
    });
    actions.append(remove, sure);
    row.append(actions);
    rows.append(row);
  }
}

async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/sandbox");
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
    window.location.href = "home.html"; // raters have no sandbox
    return;
  }
  problem.hidden = true;
  drawRows(await response.json());
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
