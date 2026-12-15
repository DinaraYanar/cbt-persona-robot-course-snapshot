// «Compare with the trainers» (decision of 5 Dec 2026): after a rater has submitted a practice rating,
// their scores next to the CTRS trainers', item by item, and the trainers' notes under each item.

const problem = document.querySelector(".team-problem");
const table = document.querySelector(".feedback-table");
const itemsPlace = document.querySelector(".feedback-items");
const sub = document.querySelector(".feedback-sub");

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text; // what people wrote stays text
  return element;
}

function number(value) {
  return value === "" || value === undefined || value === null ? null : Number(value);
}

function draw(data) {
  if (!data.trainers.length) {
    sub.textContent = "The trainers have not rated this transcript yet. Come back later.";
  }
  const people = [data.you].concat(data.trainers);
  const head = make("tr");
  head.append(make("th", "", data.transcript_code));
  for (const p of people) head.append(make("th", "", p.name));
  table.append(head);
  data.items.forEach(function (name, i) {
    const row = make("tr");
    row.append(make("th", "", (i + 1) + ". " + name));
    const trainerScores = data.trainers.map(function (t) { return number(t.scores[String(i + 1)]); })
      .filter(function (v) { return v !== null; });
    const mean = trainerScores.length ? trainerScores.reduce(function (a, b) { return a + b; }, 0) / trainerScores.length : null;
    people.forEach(function (p, index) {
      const score = number(p.scores[String(i + 1)]);
      const cell = make("td", "", score === null ? "–" : String(score));
      if (index === 0 && score !== null && mean !== null && Math.abs(score - mean) >= 2) cell.classList.add("score-far");
      row.append(cell);
    });
    table.append(row);
  });
  const total = make("tr", "compare-median");
  total.append(make("th", "", "Total (of 66)"));
  for (const p of people) total.append(make("td", "compare-total", p.total === "" ? "–" : p.total));
  table.append(total);

  data.items.forEach(function (name, i) {
    const notes = [];
    for (const p of people) {
      for (const note of p.notes.filter(function (n) { return n.item === i + 1; })) notes.push([p.name, note]);
    }
    if (!notes.length) return;
    const box = make("div", "feedback-item");
    box.append(make("p", "note-item-name", (i + 1) + ". " + name));
    const list = make("ul", "note-list");
    for (const [who, note] of notes) {
      const line = make("li");
      line.append(make("span", "note-speaker", who), make("q", "note-quote", note.quote), make("span", "note-text", note.text));
      list.append(line);
    }
    box.append(list);
    itemsPlace.append(box);
  });
  for (const p of people) {
    if (p.comment) {
      const box = make("div", "feedback-item");
      box.append(make("p", "note-item-name", "General comment · " + p.name), make("p", "note-comment", p.comment));
      itemsPlace.append(box);
    }
  }
}

async function start() {
  const key = new URLSearchParams(location.search).get("key") || "";
  let response;
  try {
    response = await fetch("/api/team/rate/feedback?key=" + encodeURIComponent(key));
  } catch (trouble) {
    problem.textContent = "No connection to the server.";
    problem.hidden = false;
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html";
    return;
  }
  const data = await response.json();
  if (data.result !== "ok") {
    problem.textContent = data.result === "rate_first"
      ? "Submit your own rating first: then you can compare it with the trainers."
      : "This comparison is not available.";
    problem.hidden = false;
    return;
  }
  draw(data);
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

start();
