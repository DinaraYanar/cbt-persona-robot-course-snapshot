// The Support tab (support.html, Dinara's decision of 12 Dec 2026): the «Technical help» conversations.
// ADMIN only (the server says 403 to everyone else). Waiting ones first; an answer and «Close» under each.

const problem = document.querySelector(".team-problem");
const threadsBox = document.querySelector(".support-threads");
const ZONE = "Europe/Istanbul";
let typing = {}; // conversation id -> the answer being written (it survives the refresh)

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function when(iso) {
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: ZONE });
}

async function post(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

const STATES = { open: "waiting for an answer", answered: "answered", closed: "closed" };

function draw(threads) {
  document.querySelector(".support-count").textContent = String(threads.filter(function (t) { return t.status === "open"; }).length || "");
  document.querySelector(".support-empty").hidden = threads.length > 0;
  threadsBox.replaceChildren();
  for (const thread of threads) {
    const box = make("article", "support-thread support-thread-" + thread.status);
    const who = thread.code ? thread.code + (thread.number ? " (" + thread.number + ")" : "") : "not logged in";
    box.append(make("h3", "support-thread-head", who + " · " + thread.language + " · " + STATES[thread.status]
      + (thread.email_left ? " · left an e-mail" : "")));
    const list = make("ol", "support-thread-messages");
    for (const message of thread.messages) {
      const item = make("li", "support-thread-message support-thread-" + message.who);
      item.append(make("span", "support-thread-who", (message.who === "team" ? (message.by || "Team") : "Participant") + " · " + when(message.at)));
      item.append(make("span", "support-thread-text", message.text));
      list.append(item);
    }
    box.append(list);
    if (thread.status !== "closed") {
      const form = make("form", "support-thread-form");
      const area = make("textarea", "support-thread-answer");
      area.rows = 3;
      area.maxLength = 1000;
      area.placeholder = "Your answer (in their language: " + thread.language + ")";
      area.value = typing[thread.id] || "";
      area.addEventListener("input", function () { typing[thread.id] = area.value; });
      const send = make("button", "admit", "Send the answer");
      send.type = "submit";
      const close = make("button", "quiet-button", "Close");
      close.type = "button";
      const note = make("span", "row-detail");
      form.append(area, send, close, note);
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        if (!area.value.trim()) return;
        send.disabled = true;
        const answer = await post("/api/team/support/answer", { id: thread.id, text: area.value.trim() });
        if (answer.result === "answered") {
          delete typing[thread.id];
          refresh();
        } else {
          send.disabled = false;
          note.textContent = "That did not work: " + answer.result + ".";
        }
      });
      close.addEventListener("click", async function () {
        await post("/api/team/support/close", { id: thread.id });
        refresh();
      });
      box.append(form);
    }
    threadsBox.append(box);
  }
}

async function refresh() {
  if (document.activeElement && document.activeElement.classList.contains("support-thread-answer")) return; // writing
  let response;
  try {
    response = await fetch("/api/team/support");
  } catch (trouble) {
    problem.textContent = "No connection to the server.";
    problem.hidden = false;
    return;
  }
  if (response.status === 401) { window.location.href = "login.html"; return; }
  if (response.status === 403) { window.location.href = "home.html"; return; }
  problem.hidden = true;
  draw((await response.json()).threads || []);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 15000);
