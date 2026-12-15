// The team's decision on one flag (Dinara, 13 Dec 2026): «Real», «False alarm» or «Unsure», with a short note.
// Used on Sessions → Flags and under a flagged message on Supervision (during the session too).
// window.FlagReview.controls(key, review, done): the decision (if any) and the buttons; done() after a save.
(function () {
  const TEXTS = { real: "Real", false_alarm: "False alarm", unsure: "Unsure" };

  function make(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function whenText(iso) {
    const at = new Date(iso);
    return at.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Istanbul" }) + " " +
      at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
  }

  // The note in a window of the site's own (13 Dec 2026: the browser's prompt looked dated). Outside the page's
  // lists, so the redraw every few seconds does not touch it. Resolves with the text, or null when cancelled.
  function askNote(title, explanation, required) {
    return new Promise(function (resolve) {
      const dialog = make("dialog", "alerts-dialog flag-dialog", "");
      dialog.setAttribute("aria-labelledby", "flag-dialog-title");
      const heading = make("h2", "", title);
      heading.id = "flag-dialog-title";
      const text = make("p", "", explanation);
      const field = document.createElement("textarea");
      field.className = "flag-note";
      field.rows = 3;
      field.maxLength = 300;
      field.placeholder = required ? "Why was there no risk?" : "A short note (optional)";
      const note = make("p", "dialog-note", "Describe; do not quote the participant. The team sees this note on Sessions → Flags.");
      const buttons = make("div", "form-buttons", "");
      const save = make("button", "admit", "Save");
      save.type = "button";
      const cancel = make("button", "quiet-button", "Cancel");
      cancel.type = "button";
      buttons.append(save, cancel);
      dialog.append(heading, text, field, note, buttons);
      document.body.append(dialog);
      const check = function () { save.disabled = required && !field.value.trim(); };
      field.addEventListener("input", check);
      check();
      let answer = null;
      save.addEventListener("click", function () { answer = field.value.trim(); dialog.close(); });
      cancel.addEventListener("click", function () { dialog.close(); });
      dialog.addEventListener("close", function () { dialog.remove(); resolve(answer); });
      dialog.showModal();
      field.focus();
    });
  }

  async function decide(key, verdict, done, place, liveStop) {
    // the note: the team's own words; the participant is described, not quoted. A false alarm on the stop of a
    // session that is stopped now lets it go on with the persona (13 Dec 2026): then the reason is needed
    const resumes = liveStop && verdict === "false_alarm";
    const note = resumes
      ? await askNote("False alarm: let it go on", "The conversation goes on with the persona, and this flag is marked a false alarm. Why was there no risk?", true)
      : await askNote(TEXTS[verdict], "Your decision on this flag. You can add a short note for the team.", false);
    if (note === null) return; // cancelled
    try {
      const response = await fetch("/api/team/flag-review", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: key, verdict: verdict, note: note }),
      });
      const answer = await response.json();
      if (answer.result !== "saved") {
        if (answer.result === "need_reason") {
          place.append(make("span", "flag-review-error", " A reason is needed to let the session go on."));
          return;
        }
        place.append(make("span", "flag-review-error", " That did not work (" + answer.result + ")."));
        return;
      }
    } catch (trouble) {
      place.append(make("span", "flag-review-error", " No connection; please try again."));
      return;
    }
    if (done) done();
  }

  function buttons(key, done, place, liveStop) {
    for (const verdict of ["real", "false_alarm", "unsure"]) {
      const label = liveStop && verdict === "false_alarm" ? "False alarm: let it go on" : TEXTS[verdict];
      const button = make("button", "quiet-button flag-verdict flag-" + verdict, label);
      button.type = "button";
      button.addEventListener("click", function () { decide(key, verdict, done, place, liveStop); });
      place.append(button);
    }
  }

  // The decision (if any) and always the three buttons: the view is drawn again every few seconds, so there is no
  // «Change» step to lose; the current decision's button is marked
  // reviews: every team member's decision (13 Dec 2026: two people decided, only the last one showed)
  function controls(key, review, done, liveStop, reviews) {
    const place = make("span", "flag-review", "");
    const all = reviews && reviews.length ? reviews : (review ? [review] : []);
    for (const one of all) {
      place.append(make("span", "flag-decided flag-decided-" + one.verdict,
        TEXTS[one.verdict] + " · " + one.by + ", " + whenText(one.time) + (one.note ? " · «" + one.note + "»" : "")));
    }
    buttons(key, done, place, liveStop === true);
    if (review) {
      const current = place.querySelector(".flag-" + review.verdict);
      if (current) current.setAttribute("aria-pressed", "true");
    }
    return place;
  }

  window.FlagReview = { controls: controls, TEXTS: TEXTS };
})();
