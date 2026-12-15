// The login screen: one door for everyone.
// A participant's code -> wait until a team member lets the person in.
// A team member's code -> the password step -> the team page.
//
// Plan:
// 1. Find the parts of the page.
// 2. While the person types: turn the letters into capitals.
// 3. On "Continue": send the code to the server and act on its answer.
// 4. The waiting step: ask the server every 2 seconds "may I come in?".
// 5. The password step, for team members only.
//
// The page shows how many places a code has, and nothing else about it, on purpose:
// everything in this file can be read by anyone who opens the page.
// Whether a code is real is decided by the server only, and the server counts wrong tries.

// All the words of this screen are in web/lang/ (en, tr, ru); t("key") gives them in the current language.
// One message for every wrong code ("login.not_found"): it must not say what a right code looks like.

// "Your next session is on 8 December." (the date from the server, "2026-12-08"), in the page's language
const DATE_LOCALES = { en: "en-GB", tr: "tr-TR", ru: "ru-RU" };
// "2026-12-07T14:00+03:00" -> "7 December" and "14:00", always in Istanbul time (the study's time)
function sessionTimeMessage(isoStart) {
  const when = new Date(isoStart);
  const locale = DATE_LOCALES[document.documentElement.lang] || "en-GB";
  const day = when.toLocaleDateString(locale, { day: "numeric", month: "long", timeZone: "Europe/Istanbul" });
  const time = when.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Istanbul" });
  return t("login.session_at", { date: day, time: time });
}

function sessionDayMessage(isoDate) {
  const day = new Date(isoDate + "T12:00:00");
  const words = day.toLocaleDateString(DATE_LOCALES[document.documentElement.lang] || "en-GB", {
    day: "numeric",
    month: "long",
  });
  return t("login.session_on", { date: words });
}

// The messages of the password step: the server's answer -> the key of the text
const PASSWORD_MESSAGES = {
  wrong_password: "login.wrong_password",
  weak_password: "login.weak_password",
  passwords_differ: "login.passwords_differ",
  locked: "login.locked",
};


// 1. Find the parts of the page
const form = document.querySelector(".step-code .login-form");
const input = document.querySelector(".code-input");
const error = document.querySelector(".step-code .login-error");
const stepCode = document.querySelector(".step-code");
const stepWaiting = document.querySelector(".step-waiting");
const stepPassword = document.querySelector(".step-password");
const passwordForm = document.querySelector(".password-form");
const passwordHelp = document.querySelector(".password-help");
const password = document.querySelector("#password");
const repeatPassword = document.querySelector(".repeat-password");
const password2 = document.querySelector("#password2");
const passwordError = document.querySelector(".password-error");
const usernameForBrowser = document.querySelector(".username-for-browser");

// The team member's code, kept between the code step and the password step
let teamCode = "";

function showError(message) {
  error.textContent = message;
  error.hidden = false;
  input.focus();
}

// Send a small piece of JSON to the server and return its answer (or null: no connection).
async function ask(address, data) {
  try {
    const response = await fetch(address, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    return await response.json();
  } catch (problem) {
    return null;
  }
}

// 2. Capitals while typing, no spaces; the old message goes away
// The codes use Latin letters and digits. Someone whose keyboard is set to Russian (or Turkish)
// presses the right keys but gets other letters: they are turned back into the letters of the same keys.
const SAME_KEY = {
  "Й": "Q", "Ц": "W", "У": "E", "К": "R", "Е": "T", "Н": "Y", "Г": "U", "Ш": "I", "Щ": "O", "З": "P",
  "Ф": "A", "Ы": "S", "В": "D", "А": "F", "П": "G", "Р": "H", "О": "J", "Л": "K", "Д": "L",
  "Я": "Z", "Ч": "X", "С": "C", "М": "V", "И": "B", "Т": "N", "Ь": "M",
  "I": "I", "İ": "I", "ı": "I", // Turkish dotless and dotted i
};
function toCodeLetters(text) {
  return Array.from(text.replace(/\s/g, ""))
    .map(function (ch) {
      const upper = ch === "ı" ? "I" : ch.toLocaleUpperCase("ru");
      return SAME_KEY[upper] || upper.toUpperCase();
    })
    .join("");
}

input.addEventListener("input", function () {
  const at = input.selectionStart; // writing the value again would move the place to the end
  const clean = toCodeLetters(input.value);
  if (clean !== input.value) {
    input.value = clean;
    input.setSelectionRange(Math.min(at, clean.length), Math.min(at, clean.length));
  }
  error.hidden = true;
  hideCaretAtTheEnd();
});

// The six cells behave like six boxes, not like one line of text:
// a. a click puts the place into the cell that was clicked;
// b. typing in a cell that already has a character replaces it (nothing moves);
// c. after the sixth character the blinking line would stand outside the cells: it is hidden there.
const cells = document.querySelectorAll(".code-slots span");

input.addEventListener("click", function (event) {
  for (let index = 0; index < cells.length; index++) {
    const box = cells[index].getBoundingClientRect();
    if (event.clientX <= box.right + 4) {
      const at = Math.min(index, input.value.length);
      input.setSelectionRange(at, at);
      break;
    }
  }
  hideCaretAtTheEnd();
});

input.addEventListener("beforeinput", function (event) {
  if (!event.inputType.startsWith("insert") || !event.data) {
    return; // deleting and moving work as usual
  }
  const start = input.selectionStart;
  const end = input.selectionEnd;
  if (start === end && start >= input.value.length) {
    return; // at the end: an ordinary new character
  }
  event.preventDefault();
  const typed = toCodeLetters(event.data);
  const before = input.value.slice(0, start);
  const after = input.value.slice(Math.max(end, start + typed.length));
  input.value = (before + typed + after).slice(0, 6);
  const at = Math.min(start + typed.length, input.value.length);
  input.setSelectionRange(at, at);
  error.hidden = true;
  hideCaretAtTheEnd();
});

function hideCaretAtTheEnd() {
  const full = input.value.length >= 6 && input.selectionStart >= 6;
  input.classList.toggle("caret-hidden", full);
}
document.addEventListener("selectionchange", hideCaretAtTheEnd); // the arrow keys move the place

// 3. "Continue" (the button or the Enter key).
//    "async" lets the function wait for the server with "await" without freezing the page.
form.addEventListener("submit", async function (event) {
  event.preventDefault(); // do not reload the page, as a form normally does

  const code = input.value.trim().toUpperCase();
  if (code === "") {
    showError(t("login.not_found"));
    return;
  }

  const answer = await ask("/api/login", { code: code });

  // The server answers with one word: "waiting", "password", "not_found" or "locked";
  // for a known participant code also "on_hold", "finished", "not_today", or "sessions" (their own page).
  if (answer === null) {
    showError(t("login.no_connection"));
  } else if (answer.result === "waiting") {
    showWaiting();
  } else if (answer.result === "sessions") {
    // Not the time of a session: the participant's own page, to book, move or start (11 Dec 2026)
    window.location.href = "my-sessions.html";
  } else if (answer.result === "password") {
    askForPassword(code, answer.first_time);
  } else if (answer.result === "locked") {
    showError(t("login.locked"));
  } else if (answer.result === "on_hold") {
    showError(t("login.on_hold"));
  } else if (answer.result === "finished") {
    showError(t("login.finished"));
  } else if (answer.result === "not_today") {
    showError(answer.date ? sessionDayMessage(answer.date) : t("login.tomorrow"));
  } else if (answer.result === "not_yet") {
    showError(sessionTimeMessage(answer.start)); // the schedule: the session opens in its slot
  } else if (answer.result === "not_scheduled") {
    showError(t("login.not_scheduled"));
  } else if (answer.result === "error") {
    showError(t("login.server_problem"));
  } else {
    showError(t("login.not_found"));
  }
});

// 4. Wait for the team member (the asking itself: js/waiting.js, shared with «My sessions»).
function showWaiting() {
  stepCode.hidden = true;
  stepWaiting.hidden = false;
  waitToBeLetIn();
}

function filledByBrowser(field) {
  for (const state of [":autofill", ":-webkit-autofill"]) {
    try {
      if (field.matches(state)) return true;
    } catch (trouble) {
      // this browser does not know the name: try the other one
    }
  }
  return false;
}

// 5. The password step. firstTime: the person has no password yet and chooses one now.
function askForPassword(code, firstTime) {
  teamCode = code;
  usernameForBrowser.value = code; // the password manager saves the code with the password
  // The browser may have filled in the password of ANOTHER saved code when the page opened (the field
  // was hidden); typing after it gives a wrong password (seen 3 Dec). Keep a filled-in password only
  // when the browser filled in the code too: then the two belong together.
  if (!filledByBrowser(input)) {
    password.value = "";
  }
  stepCode.hidden = true;
  stepPassword.hidden = false;
  repeatPassword.hidden = !firstTime;
  if (firstTime) {
    passwordHelp.dataset.t = "login.first_login"; // so it stays right if the language changes
    passwordHelp.textContent = t("login.first_login");
    password.autocomplete = "new-password";
  }
  password.focus();
}

// After a correct password: Chrome and Edge are asked to offer «Save password?» for the code + password
// (other browsers notice the form by themselves). Never stops the login if the browser says no.
async function offerToRemember(code, secret) {
  if (!window.PasswordCredential || !navigator.credentials) {
    return;
  }
  try {
    await navigator.credentials.store(new PasswordCredential({ id: code, password: secret }));
  } catch (trouble) {
    // the browser refused or does not support it: nothing to do
  }
}

passwordForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  passwordError.hidden = true;

  const answer = await ask("/api/team/login", {
    code: teamCode,
    password: password.value,
    confirm: password2.value,
  });

  if (answer !== null && answer.result === "ok") {
    await offerToRemember(teamCode, password.value);
    window.location.href = "home.html"; // "my page": tasks first, the sessions are one click away
    return;
  }

  if (answer === null) {
    passwordError.textContent = t("login.no_connection");
  } else {
    passwordError.textContent = t(PASSWORD_MESSAGES[answer.result] || "login.not_found");
  }
  passwordError.hidden = false;
  password.focus();
});
