// «Technical help» (Dinara, 12 Dec 2026): a floating button on the participant's pages, next to «Report a
// problem». It opens a small chat about the site with the team (not for moral support: in a session that is
// «Talk to a human»). One conversation per browser; the server keeps it (server/support.py).
// Texts: the page's language files (web/lang/*.js, keys support.*) when the page has them, else English.
(function () {
  const ENGLISH = {
    "support.button": "Technical help",
    "support.title": "Technical help",
    "support.intro": "A problem with the site? Write to the team here; the answer appears in this window.",
    "support.placeholder": "What is the problem?",
    "support.email": "Your e-mail (optional): to get the answer by e-mail too. We delete it after the answer.",
    "support.send": "Send",
    "support.close": "Close",
    "support.you": "You",
    "support.team": "Team",
    "support.waiting": "The team will answer here as soon as possible.",
    "support.failed": "The message could not be sent. Please try again.",
    "support.too_many": "Too many messages in a short time. Please wait a few minutes.",
    "support.bad_email": "Please check the e-mail address.",
  };
  const ZONE = "Europe/Istanbul";

  function lang() {
    return (document.documentElement.lang || "en").slice(0, 2);
  }

  function say(key) {
    const texts = (window.TEXTS && window.TEXTS[lang()]) || {};
    return texts[key] || ENGLISH[key];
  }

  function make(tag, className, text) {
    const element = document.createElement(tag);
    element.className = className;
    if (text) element.textContent = text;
    return element;
  }

  const button = make("button", "support-button support-fixed", "");
  button.type = "button";
  const dot = make("span", "support-dot", "");
  dot.hidden = true;
  const buttonText = make("span", "support-button-text", "");
  button.append(buttonText, dot);

  const panel = make("section", "support-panel", "");
  panel.hidden = true;
  panel.setAttribute("role", "dialog");
  const head = make("div", "support-head", "");
  const title = make("h2", "support-title", "");
  const close = make("button", "support-close", "×");
  close.type = "button";
  head.append(title, close);
  const intro = make("p", "support-intro", "");
  const list = make("ol", "support-messages", "");
  const form = make("form", "support-form", "");
  const box = make("textarea", "support-text", "");
  box.rows = 3;
  box.maxLength = 1000;
  const emailLabel = make("label", "support-email-label", "");
  const email = make("input", "support-email", "");
  email.type = "email";
  email.autocomplete = "email";
  email.maxLength = 200;
  const emailText = make("span", "", "");
  emailLabel.append(emailText, email);
  const line = make("p", "support-line", "");
  line.setAttribute("role", "status");
  const send = make("button", "support-send", "");
  send.type = "submit";
  form.append(box, emailLabel, line, send);
  panel.append(head, intro, list, form);
  document.body.append(button, panel);

  function label() {
    buttonText.textContent = say("support.button");
    title.textContent = say("support.title");
    intro.textContent = say("support.intro");
    box.placeholder = say("support.placeholder");
    box.setAttribute("aria-label", say("support.placeholder"));
    emailText.textContent = say("support.email");
    send.textContent = say("support.send");
    close.setAttribute("aria-label", say("support.close"));
  }
  label();
  new MutationObserver(label).observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });

  let seen = Number(localStorage.getItem("cbt-support-seen") || "0"); // the team's answers already read
  let last = null;

  function draw(view) {
    last = view;
    list.replaceChildren();
    for (const message of view.messages) {
      const item = make("li", "support-message support-" + message.who, "");
      const when = new Date(message.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: ZONE });
      item.append(make("span", "support-who", (message.who === "team" ? say("support.team") : say("support.you")) + " · " + when));
      item.append(make("span", "support-body", message.text));
      list.append(item);
    }
    const answers = view.messages.filter(function (m) { return m.who === "team"; }).length;
    if (!panel.hidden) {
      seen = answers;
      localStorage.setItem("cbt-support-seen", String(seen));
    }
    dot.hidden = answers <= seen;
    emailLabel.hidden = view.known === true; // logged in: the answer appears on their page anyway
    if (view.status === "open" && view.messages.length > 0 && !line.dataset.keep) {
      line.textContent = say("support.waiting");
    }
    list.scrollTop = list.scrollHeight;
  }

  async function load() {
    try {
      const response = await fetch("/api/support");
      if (response.ok) draw(await response.json());
    } catch (trouble) {
      // no connection: the next look
    }
  }

  button.addEventListener("click", function () {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) {
      load();
      box.focus();
    }
  });
  close.addEventListener("click", function () { panel.hidden = true; });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const text = box.value.trim();
    if (!text) return;
    send.disabled = true;
    let response = null;
    try {
      response = await fetch("/api/support", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text, email: emailLabel.hidden ? "" : email.value.trim(), language: lang() }),
      });
    } catch (trouble) {
      response = null;
    }
    send.disabled = false;
    if (response === null) {
      line.textContent = say("support.failed");
      return;
    }
    const answer = await response.json();
    if (answer.result === "ok") {
      box.value = "";
      line.textContent = say("support.waiting");
      draw(answer);
    } else {
      line.textContent = say(answer.result === "too_many" ? "support.too_many" : answer.result === "bad_email" ? "support.bad_email" : "support.failed");
    }
  });

  load();
  setInterval(function () { if (!panel.hidden || (last && last.messages.length > 0)) load(); }, 15000);
})();
