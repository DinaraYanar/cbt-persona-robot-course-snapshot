// «Report a problem»: one small button on every page (decision of 3 Dec 2026).
//
// The person writes what went wrong; the page adds where (the page), the browser and the window size;
// the server adds when and who (a participant's visit, or a team member). The message goes to the
// team's problems list on the sessions page, never to an outside service.
//
// Where the button stands: floating in the bottom right corner of every page, always in view
// (decision of 5 Dec 2026; before, the session page had it under the input field).
// Texts: from the page's language files (web/lang/*.js, keys report.*) when the page has them,
// otherwise in English (the team's pages are in English).
(function () {
  const ENGLISH = {
    "report.button": "Report a problem",
    "report.title": "Report a problem",
    "report.help": "What went wrong? The team sees your message with the page, the time and your browser. Please do not write personal details here.",
    "report.send": "Send",
    "report.cancel": "Cancel",
    "report.sent": "Thank you. The team has your message.",
    "report.too_many": "Too many messages in a short time. Please wait a few minutes.",
    "report.failed": "The message could not be sent. Please try again.",
    "report.empty": "Please write what went wrong.",
  };

  function say(key) {
    const lang = (document.documentElement.lang || "en").slice(0, 2);
    const texts = (window.TEXTS && window.TEXTS[lang]) || {};
    return texts[key] || ENGLISH[key];
  }

  function make(tag, className, text) {
    const element = document.createElement(tag);
    element.className = className;
    if (text) {
      element.textContent = text;
    }
    return element;
  }

  // The button
  const button = make("button", "report-button", say("report.button"));
  button.type = "button";
  button.classList.add("report-fixed");
  if (document.querySelector(".input-row")) {
    document.body.classList.add("has-input-row"); // the session page: on a phone, above the input field
  }
  document.body.append(button);

  // The window
  const dialog = make("dialog", "report-dialog", "");
  const form = make("form", "report-form", "");
  form.method = "dialog";
  const title = make("h2", "report-title", "");
  const help = make("p", "report-help", "");
  const box = make("textarea", "report-text", "");
  box.rows = 4;
  box.maxLength = 2000;
  const line = make("p", "report-line-state", "");
  line.setAttribute("role", "status");
  const buttons = make("div", "report-buttons", "");
  const send = make("button", "report-send", "");
  send.type = "submit";
  const cancel = make("button", "report-cancel", "");
  cancel.type = "button";
  buttons.append(send, cancel);
  form.append(title, help, box, line, buttons);
  dialog.append(form);
  document.body.append(dialog);

  // The texts, again whenever the page changes its language (the session page does)
  function label() {
    button.textContent = say("report.button");
    title.textContent = say("report.title");
    help.textContent = say("report.help");
    box.setAttribute("aria-label", say("report.title"));
    send.textContent = say("report.send");
    cancel.textContent = say("report.cancel");
  }
  label();
  new MutationObserver(label).observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });

  button.addEventListener("click", function () {
    label();
    line.textContent = "";
    send.disabled = false;
    dialog.showModal();
    box.focus();
  });
  cancel.addEventListener("click", function () { dialog.close(); });
  box.addEventListener("input", function () { line.textContent = ""; });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const text = box.value.trim();
    if (text === "") {
      line.textContent = say("report.empty");
      return;
    }
    send.disabled = true;
    let answer = null;
    try {
      const response = await fetch("/api/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: text,
          page: location.pathname,
          browser: navigator.userAgent,
          window: window.innerWidth + "x" + window.innerHeight,
        }),
      });
      answer = await response.json();
    } catch (trouble) {
      answer = null;
    }
    if (answer && answer.result === "sent") {
      box.value = "";
      line.textContent = say("report.sent");
      setTimeout(function () { dialog.close(); }, 1800);
    } else {
      line.textContent = say(answer && answer.result === "too_many" ? "report.too_many" : "report.failed");
      send.disabled = false;
    }
  });
})();
