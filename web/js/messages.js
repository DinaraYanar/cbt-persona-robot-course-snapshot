// Messages → Inbox (Dinara, 13 Dec 2026): everything that waits for me, newest first, with «Open» to the place where I
// act on it (Tasks, Supervise, Problems, Support, Sessions → Flags). Asks the server again every 20 seconds.
const KINDS = { task: "Task", task_answer: "Your request", request: "Asks for a time", supervise: "Needs a supervisor",
  problem: "Problem", flags: "Flags", support: "Technical help", announcement: "To everyone" };
const rows = document.querySelector(".inbox-rows");
const problem = document.querySelector(".team-problem");

function make(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function whenText(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit",
    minute: "2-digit", timeZone: "Europe/Istanbul" });
}

async function refresh() {
  let data;
  try {
    const response = await fetch("/api/team/messages");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    data = await response.json();
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  problem.hidden = true;
  rows.replaceChildren();
  for (const item of data.items) {
    const row = make("li", "row inbox-row inbox-" + item.kind + (item.action ? " inbox-action" : "") + (item.urgent ? " needs-human" : ""));
    row.append(make("span", "row-code", KINDS[item.kind] || item.kind));
    if (item.time) row.append(make("span", "row-detail", whenText(item.time)));
    row.append(make("span", "inbox-text", item.text));
    const right = make("span", "row-right", "");
    if (item.kind === "announcement") {
      // a message to all (14 Dec 2026): it waits until «Got it»
      if (item.action) {
        const seen = make("button", "quiet-button", "Got it");
        seen.type = "button";
        seen.addEventListener("click", async function () {
          seen.disabled = true;
          await fetch("/api/team/announcements/seen", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: item.id }) });
          refresh();
        });
        right.append(seen);
      }
    } else {
      const open = make("a", "quiet-button", "Open");
      open.href = item.link;
      right.append(open);
    }
    row.append(right);
    rows.append(row);
  }
  document.querySelector(".inbox-empty").hidden = data.items.length > 0;
  document.querySelector(".inbox-count").textContent = data.count ? "(" + data.count + " waiting)" : "";
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 20000);
