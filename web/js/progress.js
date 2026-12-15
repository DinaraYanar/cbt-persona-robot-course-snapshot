// The «Progress» tab (decision of 5 Dec 2026): the Testing Team, the exam transcripts, the exam results
// and (for the lead and the coordinator) the pilot (12 Dec 2026) and the Core Team. View only; asks the server again every minute.

const problem = document.querySelector(".team-problem");

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function whenText(iso) {
  if (!iso) return "–";
  const at = new Date(iso);
  if (isNaN(at)) return iso;
  return at.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Istanbul" }) + ", " +
    at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
}

function fill(table, empty, headings, rows) {
  table.replaceChildren();
  empty.hidden = rows.length > 0;
  table.closest(".compare-scroll").hidden = rows.length === 0; // no empty frame
  if (!rows.length) return;
  const head = make("tr");
  for (const h of headings) head.append(make("th", "", h));
  table.append(head);
  for (const cells of rows) {
    const row = make("tr");
    cells.forEach(function (cell, i) {
      const td = make(i === 0 ? "th" : "td", typeof cell === "object" ? cell.className : "", typeof cell === "object" ? cell.text : cell);
      row.append(td);
    });
    table.append(row);
  }
}

function count(g) {
  if (!g.assigned) return "–";
  return g.done + " / " + g.assigned + (g.started ? " (" + g.started + " started)" : "");
}

// «See progress» / «See exam results» on the Team tab (14 Dec 2026): only that rater, with a way back to everyone
const onlyWho = new URLSearchParams(location.search).get("who");

function forWho(rows) {
  return onlyWho ? rows.filter(function (r) { return r.name === onlyWho; }) : rows;
}

function showOnlyWho() {
  if (!onlyWho || document.querySelector(".only-who")) return;
  const line = make("p", "home-sub only-who", "Only " + onlyWho + ". ");
  const all = make("a", "", "Show everyone");
  all.href = "progress.html" + location.hash;
  line.append(all);
  const bar = document.querySelector(".subtabs.local-tabs");
  bar.after(line);
}

function draw(data) {
  showOnlyWho();
  data.raters = forWho(data.raters);
  data.results = forWho(data.results);
  fill(document.querySelector(".progress-raters"), document.querySelector(".raters-empty"),
    ["Rater", "Practice done", "Exam done", "Other ratings", "Last submitted", "Needs attention"],
    data.raters.map(function (r) {
      return [r.name, count(r.practice), count(r.exam), count(r.other), whenText(r.last_submitted),
        { text: r.alerts.join(" · ") || "", className: r.alerts.length ? "score-far" : "" }];
    }));
  fill(document.querySelector(".progress-exams"), document.querySelector(".exams-empty"),
    ["Transcript", "Played", "Reference rating", "Raters submitted"],
    data.exams.map(function (e) {
      return [e.transcript_code + (e.conversation_id ? " · " + e.conversation_id : ""), e.played ? "yes" : "not yet",
        e.reference_done ? "done" : "not yet", e.raters_done + " / " + e.raters_assigned];
    }));
  fill(document.querySelector(".progress-results"), document.querySelector(".results-empty"),
    ["Rater", "Exam transcripts compared", "Mean difference per item (0–6)", "Items within ±1"],
    data.results.map(function (r) {
      return [r.name, String(r.transcripts), String(r.mean_difference), r.within_one + " %"];
    }));
  drawPilot(data.lead ? data.pilot : null);
  const coreSection = document.querySelector(".core-section");
  coreSection.hidden = !data.lead || data.core.length === 0;
  if (data.lead) {
    const kinds = ["calibration", "practice material", "REF material"];
    const table = document.querySelector(".progress-core");
    table.replaceChildren();
    const head = make("tr");
    for (const h of ["Player"].concat(kinds)) head.append(make("th", "", h));
    table.append(head);
    for (const p of data.core) {
      const row = make("tr");
      row.append(make("th", "", p.name));
      for (const kind of kinds) {
        const k = p.kinds[kind];
        row.append(make("td", "", k ? k.done + " / " + k.total + (k.voice_left ? " (" + k.voice_left + " by voice left)" : "") : "–"));
      }
      table.append(row);
    }
  }
}

// The pilot (12 Dec 2026): by language, each participant's sessions, safety, and the conditions
function dayText(iso) {
  return iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Istanbul" }) : "";
}

function sessionCell(one) {
  let text;
  if (one.state === "done") {
    text = "✓ " + dayText(one.start) + (one.questionnaire ? " · Q" : "");
  } else if (one.state === "booked") {
    text = "booked " + whenText(one.start);
  } else if (one.state === "now") {
    text = "now";
  } else {
    text = "–";
  }
  if (one.stopped) text += " · stopped";
  if (one.alerts) text += " · ⚠ " + one.alerts;
  return { text: text, className: one.stopped ? "score-far" : "" };
}

function drawPilot(pilot) {
  document.querySelectorAll(".pilot-section").forEach(function (section) { section.hidden = !pilot; });
  document.querySelector(".pilot-conditions-section").hidden = !pilot || !pilot.conditions.length;
  if (!pilot) return;
  const sum = { language: "All", invited: 0, booked: 0, started: 0, finished: 0, sessions_done: 0, sessions_planned: 0, questionnaires: 0 };
  for (const l of pilot.languages) {
    for (const key in sum) if (key !== "language") sum[key] += l[key];
  }
  const lines = pilot.languages.length > 1 ? pilot.languages.concat([sum]) : pilot.languages;
  fill(document.querySelector(".progress-pilot"), document.querySelector(".pilot-empty"),
    ["Language", "Codes given", "Have a place", "Started", "All sessions done", "Sessions done", "Questionnaires"],
    lines.map(function (l) {
      return [l.language, String(l.invited), String(l.booked), String(l.started), String(l.finished),
        l.sessions_done + " / " + l.sessions_planned, String(l.questionnaires)];
    }));
  const most = Math.max(0, ...pilot.people.map(function (p) { return p.sessions.length; }));
  const heads = ["Participant"];
  for (let n = 1; n <= most; n++) heads.push("Session " + n);
  fill(document.querySelector(".progress-people"), document.createElement("p"), heads,
    pilot.people.map(function (p) {
      const cells = [p.code + " · " + p.language + " · " + p.mode + (p.number ? " (" + p.number + ")" : "")];
      for (let n = 0; n < most; n++) cells.push(p.sessions[n] ? sessionCell(p.sessions[n]) : "");
      return cells;
    }));
  fill(document.querySelector(".progress-safety"), document.createElement("p"), ["Raised by", "Alerts", "Stops"],
    pilot.safety.map(function (s) { return [s.by, String(s.alerts), String(s.stops)]; }));
  document.querySelector(".pilot-false-alarms").textContent =
    "Stops a team member undid as a false alarm: " + pilot.false_alarms + ".";
  fill(document.querySelector(".progress-conditions"), document.createElement("p"), ["", "Sessions done / planned"],
    pilot.conditions.map(function (c) { return [c.kind + ": " + c.value, c.done + " / " + c.planned]; }));
}

async function refresh() {
  let response;
  try {
    response = await fetch("/api/team/progress");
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
    window.location.href = "home.html";
    return;
  }
  problem.hidden = true;
  draw(await response.json());
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 60000);
