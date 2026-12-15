// The Problems tab (decision of 3 Dec 2026): open problems newest first, «Done» for each,
// and the last ones that were done. Asks the server again every 10 seconds.

const problem = document.querySelector(".team-problem");
const openRows = document.querySelector(".open-rows");
const openEmpty = document.querySelector(".open-empty");
const openCount = document.querySelector(".open-count");
const doneSection = document.querySelector(".done-section");
const doneRows = document.querySelector(".done-rows");

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // textContent: what people wrote stays text
  return element;
}

// «2026-12-03T12:02:10+03:00» -> «3 Dec, 12:02»
function whenText(iso) {
  const at = new Date(iso);
  if (isNaN(at)) return iso || "";
  return at.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Istanbul" }) + ", " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
}

function makeRow(item, done) {
  const row = make("li", "row" + (item.urgent && !done ? " needs-human" : ""), "");
  row.append(make("span", "row-detail", whenText(item.time)));
  if (item.participant_code) {
    row.append(make("span", "row-code", item.participant_code));
  }
  row.append(make("span", "", item.text));
  if (item.reason) {
    row.append(make("span", "row-detail", item.reason)); // why the model declined (12 Dec 2026)
  }
  if (item.said) {
    // «Report a problem»: who wrote it, on which page, and what they wrote
    row.append(make("span", "row-detail", item.who + (item.page ? " · " + item.page : "")));
    row.append(make("span", "problem-said", "“" + item.said + "”"));
  }
  const right = make("span", "row-right", "");
  if (done) {
    right.append(make("span", "row-detail", "done by " + item.done_by + ", " + whenText(item.done_at)));
  } else {
    const button = make("button", "quiet-button", "Done");
    button.type = "button";
    button.addEventListener("click", async function () {
      button.disabled = true;
      try {
        await fetch("/api/team/problems/done", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: item.id }),
        });
      } catch (trouble) {
        // the next refresh shows it again
      }
      refresh();
    });
    right.append(button);
  }
  row.append(right);
  return row;
}

async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/problems");
  } catch (trouble) {
    problem.textContent = "No connection to the server. Trying again...";
    problem.hidden = false;
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }
  if (response.status === 403) {
    window.location.href = "home.html"; // raters have no Problems tab
    return;
  }
  problem.hidden = true;
  const data = await response.json();
  openRows.replaceChildren(...data.open.map(function (item) { return makeRow(item, false); }));
  openEmpty.hidden = data.open.length > 0;
  openCount.textContent = data.open.length > 0 ? String(data.open.length) : "";
  doneRows.replaceChildren(...data.done.map(function (item) { return makeRow(item, true); }));
  doneSection.hidden = data.done.length === 0;
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 10000);
