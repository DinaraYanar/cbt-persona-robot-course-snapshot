// «Mark» under a persona's reply in a pilot session (Dinara, 12 Dec 2026), the same kinds as the marks in the
// team's calibration tasks. Used by the Supervision view (team.js) and Participants → Open transcript
// (participants.js). The marks of a reply stay under it; × takes back your own (the lead: any). All of them
// are on Transcript notes → Sessions. A form that is open survives the page's refresh every few seconds.
(function () {
  let kinds = null;           // kind -> label, from the server once
  let open = null;            // {key, index, kind, text}: the form that is open
  const waiting = [];

  function make(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  async function loadKinds() {
    if (kinds !== null) return kinds;
    try {
      const response = await fetch("/api/team/session-marks");
      kinds = (await response.json()).kinds || {};
    } catch (trouble) {
      kinds = {};
    }
    return kinds;
  }

  async function post(address, body) {
    try {
      const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      return await response.json();
    } catch (trouble) {
      return { result: "no_connection" };
    }
  }

  // turn: the reply's element; line: {index, marks}; target: {id} (an open session) or {code, session};
  // done: called after a change (the page draws again)
  function decorate(turn, line, target, done) {
    const key = (target.id || target.code + ":" + target.session) + ":" + line.index;
    const box = make("div", "marks", "");
    for (const mark of line.marks || []) {
      const item = make("span", "mark-item mark-" + mark.kind, "");
      item.append(make("strong", "", mark.label || mark.kind), mark.text ? " · " + mark.text : "", make("span", "mark-by", " — " + mark.by));
      const remove = make("button", "mark-remove", "×");
      remove.type = "button";
      remove.title = "Take this mark back";
      remove.addEventListener("click", async function () {
        const answer = await post("/api/team/mark/remove", { id: mark.id });
        if (answer.result !== "removed") window.tell("Not removed", answer.result === "not_yours" ? "Only its author (or the lead) can take it back." : "That did not work.");
        done();
      });
      item.append(remove);
      box.append(item);
    }
    if (open && open.key === key) {
      box.append(form(key, line, target, done));
    } else {
      const button = make("button", "quiet-button mark-open", "Mark");
      button.type = "button";
      button.addEventListener("click", function () {
        open = { key: key, index: line.index, kind: "", text: "" };
        button.replaceWith(form(key, line, target, done)); // in place: the page holds its redraw while a form is open
      });
      box.append(button);
    }
    turn.append(box);
  }

  function form(key, line, target, done) {
    const element = make("span", "mark-form", "");
    const select = make("select", "mark-kind", "");
    select.append(new Option("What is it?", ""));
    loadKinds().then(function (found) {
      for (const [value, label] of Object.entries(found)) select.append(new Option(label, value));
      select.value = open && open.key === key ? open.kind : "";
    });
    const text = make("input", "mark-text", "");
    text.type = "text";
    text.maxLength = 1000;
    text.placeholder = "A few words (optional)";
    text.value = open.text;
    select.addEventListener("change", function () { if (open) open.kind = select.value; });
    text.addEventListener("input", function () { if (open) open.text = text.value; });
    const save = make("button", "admit", "Save");
    save.type = "button";
    save.addEventListener("click", async function () {
      if (!select.value) {
        select.focus();
        return;
      }
      const answer = await post("/api/team/mark", Object.assign({ index: line.index, kind: select.value, text: text.value }, target));
      if (answer.result !== "ok") {
        window.tell("Not saved", "The mark was not saved (" + answer.result + ").");
        return;
      }
      open = null;
      done();
    });
    const cancel = make("button", "quiet-button", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", function () { open = null; done(); });
    element.append(select, text, save, cancel);
    return element;
  }

  window.SessionMarks = { decorate: decorate, isOpen: function () { return open !== null; } };
})();
