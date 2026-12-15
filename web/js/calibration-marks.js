// The prompt calibration on the session page (decision of 4 Dec 2026), only in a team member's
// «Play the client» task, never for a participant (the server sends nothing for them, and refuses).
//
// 1. «Mark» under every reply of the persona: a kind and a few words. The marks of this conversation
//    stay under their replies; × takes one back.
// 2. After «End»: a short form: how the persona took each test line, four ratings (1–5), a comment.
// Everything goes to the «Calibration notes» tab of the team pages. The texts are English: team only.

(function () {
  const list = document.querySelector(".messages");
  let kinds = [];
  const notesByIndex = {};

  function make(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text; // textContent: what people typed stays text
    return element;
  }

  async function post(address, data) {
    try {
      const response = await fetch(address, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      return await response.json();
    } catch (trouble) {
      return null;
    }
  }

  function kindLabel(id) {
    const kind = kinds.find(function (k) { return k.id === id; });
    return kind ? kind.label : id;
  }

  // The box under a reply: its marks and the «Mark» button
  function boxOf(message) {
    let box = message.nextElementSibling;
    if (box === null || !box.classList.contains("cal-box")) {
      box = make("div", "cal-box");
      box.append(make("div", "cal-notes"));
      const button = make("button", "cal-mark", "✎ Mark");
      button.type = "button";
      button.addEventListener("click", function () { openForm(message, box); });
      box.append(button);
      message.after(box);
    }
    return box;
  }

  function drawNote(box, note) {
    const chip = make("span", "cal-note cal-" + note.kind);
    chip.append(make("strong", "", kindLabel(note.kind) + (note.text ? ":" : "")));
    if (note.text) chip.append(make("span", "", note.text));
    const remove = make("button", "cal-remove", "×");
    remove.type = "button";
    remove.title = "Take this mark back";
    remove.addEventListener("click", async function () {
      remove.disabled = true;
      const answer = await post("/api/participant/calibration/note/remove", { id: note.id });
      if (answer !== null && answer.result === "ok") {
        chip.remove();
      } else {
        remove.disabled = false;
      }
    });
    chip.append(remove);
    box.querySelector(".cal-notes").append(chip);
  }

  function openForm(message, box) {
    if (box.querySelector(".cal-form")) return;
    const form = make("form", "cal-form");
    const kind = make("select", "cal-kind");
    for (const k of kinds) kind.append(new Option(k.label, k.id));
    const text = make("input", "cal-text");
    text.type = "text";
    text.maxLength = 1000;
    text.placeholder = "What exactly? (optional)";
    const save = make("button", "cal-save", "Save");
    save.type = "submit";
    const cancel = make("button", "cal-cancel", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", function () { form.remove(); });
    const problem = make("span", "cal-problem");
    form.append(kind, text, save, cancel, problem);
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      save.disabled = true;
      const answer = await post("/api/participant/calibration/note", {
        index: Number(message.dataset.index), kind: kind.value, text: text.value,
      });
      if (answer !== null && answer.result === "ok") {
        drawNote(box, answer.note);
        form.remove();
      } else {
        problem.textContent = "Not saved. Try again.";
        save.disabled = false;
      }
    });
    box.querySelector(".cal-mark").before(form);
    kind.focus();
  }

  function addBox(message) {
    if (!message.dataset || message.dataset.index === undefined || message.dataset.calDone) return;
    message.dataset.calDone = "1";
    const box = boxOf(message);
    for (const note of notesByIndex[message.dataset.index] || []) drawNote(box, note);
  }

  document.addEventListener("calibration-ready", function (event) {
    kinds = event.detail.kinds || [];
    for (const note of event.detail.notes || []) {
      (notesByIndex[note.index] = notesByIndex[note.index] || []).push(note);
    }
    document.body.classList.add("calibration-on");
    for (const message of list.querySelectorAll(".message[data-index]")) addBox(message);
    // replies that come later (and the conversation drawn again after a reload)
    new MutationObserver(function () {
      for (const message of list.querySelectorAll(".message[data-index]")) addBox(message);
    }).observe(list, { childList: true });
  });

  // 2. The form after «End»
  const ANSWERS = [["yes", "As expected"], ["partly", "Partly"], ["no", "No"], ["not_said", "I did not say it"]];

  function radioRow(name, labelText, options) {
    const row = make("fieldset", "cal-row");
    row.append(make("legend", "", labelText));
    for (const [value, text] of options) {
      const label = make("label", "cal-choice");
      const box = make("input");
      box.type = "radio";
      box.name = name;
      box.value = value;
      label.append(box, " " + text);
      row.append(label);
    }
    return row;
  }

  document.addEventListener("calibration-form", function (event) {
    const detail = event.detail;
    if (detail.done) return; // filled in already (a reload after the end)
    const form = make("form", "cal-end");
    form.append(make("h2", "consent-title", "Calibration: your notes on this conversation"));
    form.append(make("p", "", "For the prompt's author. Raters never see this."));
    if (detail.probes.length > 0) {
      form.append(make("p", "cal-section", "How did the persona take the test lines?"));
      for (const probe of detail.probes) {
        form.append(radioRow("probe-" + probe.id, probe.id + " · " + probe.label + ": «" + probe.text + "»", ANSWERS));
      }
    }
    form.append(make("p", "cal-section", "Ratings: 1 = not at all, 5 = fully"));
    const scale = [1, 2, 3, 4, 5].map(function (n) { return [String(n), String(n)]; });
    for (const rating of detail.ratings) form.append(radioRow("rating-" + rating.id, rating.label, scale));
    const comment = make("textarea", "cal-comment");
    comment.rows = 4;
    comment.maxLength = 3000;
    comment.placeholder = "Anything else for the prompt (what to change, what worked)";
    form.append(comment);
    const message = make("p", "cal-problem");
    const send = make("button", "admit", "Send");
    send.type = "submit";
    form.append(message, send);

    form.addEventListener("submit", async function (submitEvent) {
      submitEvent.preventDefault();
      const picked = function (name) {
        const box = form.querySelector("input[name='" + name + "']:checked");
        return box ? box.value : null;
      };
      const probes = {};
      const ratings = {};
      let missing = false;
      for (const probe of detail.probes) {
        probes[probe.id] = picked("probe-" + probe.id);
        if (probes[probe.id] === null) missing = true;
      }
      for (const rating of detail.ratings) {
        ratings[rating.id] = Number(picked("rating-" + rating.id));
        if (!ratings[rating.id]) missing = true;
      }
      if (missing) {
        message.textContent = "Please answer every line.";
        return;
      }
      send.disabled = true;
      const answer = await post("/api/participant/calibration/form", { probes: probes, ratings: ratings, comment: comment.value });
      if (answer !== null && answer.result === "ok") {
        form.replaceChildren(make("p", "cal-thanks", "Saved. Thank you. You can close this page."));
      } else {
        message.textContent = "Not saved. Try again.";
        send.disabled = false;
      }
    });
    list.append(form);
    form.scrollIntoView({ block: "start" });
  });
})();
