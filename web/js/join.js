// "Participate": the notification form.
// 1. Ask the server whether the form is on (it is off until the team turns it on).
// 2. On: show the form and the text that asks for the email; hide the "write to us" card.
// 3. Send: email, language, and the tick. The server never says whether an email was already on the list.

const signupForm = document.querySelector("#notify .signup"); // not the application form, which is also .signup
const signupNote = document.querySelector("#notify .signup-note");

// Three states: the full application form is on (apply), only the «tell me» list is on (open), or neither
function showOpen(open, apply) {
  if (apply) {
    // the title of the page says the study is open (i18n.js keeps it in the chosen language)
    const lead = document.querySelector(".statement-lead");
    lead.dataset.tHtml = "join.title_apply";
    lead.innerHTML = t("join.title_apply");
  }
  for (const element of document.querySelectorAll(".apply-only")) {
    element.hidden = !apply;
  }
  for (const element of document.querySelectorAll(".open-only")) {
    element.hidden = !open || apply;
  }
  for (const element of document.querySelectorAll(".closed-only")) {
    element.hidden = open || apply;
  }
}

async function askIfOpen() {
  try {
    const response = await fetch("/api/signup/status");
    const answer = await response.json();
    showOpen(answer.open === true, answer.apply === true);
  } catch (trouble) {
    showOpen(false, false); // no server (or no connection): the page stays as it is, collecting nothing
  }
}

// The email's language follows the page's language until the person chooses one
const languageSelect = signupForm.querySelector("select[name=language]");
let languageChosen = false;
languageSelect.addEventListener("change", function () {
  languageChosen = true;
});
function followPageLanguage() {
  if (!languageChosen) {
    languageSelect.value = document.documentElement.lang || "en";
  }
}
document.addEventListener("languagechange", followPageLanguage);
followPageLanguage();

signupForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const email = signupForm.email.value.trim();
  if (!signupForm.agree.checked) {
    signupNote.textContent = t("join.need_agree");
    return;
  }
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
    signupNote.textContent = t("join.bad_email");
    return;
  }
  signupNote.textContent = "";
  let answer = null;
  try {
    const response = await fetch("/api/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email, language: languageSelect.value, agree: true }),
    });
    answer = await response.json();
  } catch (trouble) {
    answer = null;
  }
  const notes = {
    ok: "join.done",
    bad_email: "join.bad_email",
    need_agree: "join.need_agree",
    too_many: "join.too_many",
    closed: "join.closed_now",
  };
  signupNote.textContent = t(answer && notes[answer.result] ? notes[answer.result] : "join.error");
  if (answer && answer.result === "ok") {
    signupForm.reset();
    followPageLanguage();
  }
});

// --- «I want to take part» (decisions of 3 Dec 2026): on only when the server says apply is open ---
// Screen 1 asks what to call the person (kept in this page only); screen 2 is the form; screen 3 thanks.
const applyHello = document.querySelector(".apply-hello");
const applyNameForm = document.querySelector(".apply-name-form");
const applyForm = document.querySelector(".apply-form");
const applyGreeting = document.querySelector(".apply-greeting");
const applyNote = document.querySelector(".apply-note");
const applyThanks = document.querySelector(".apply-thanks");
const applyThanksTitle = document.querySelector(".apply-thanks-title");
let applicantName = "";

function showApplyForm(name) {
  applicantName = name.trim().slice(0, 60);
  applyHello.hidden = true;
  applyForm.hidden = false;
  greet();
  applyForm.scrollIntoView({ block: "start", behavior: "smooth" });
}

// The greeting again whenever the page's language changes
function greet() {
  applyGreeting.textContent = applicantName
    ? t("apply.greeting_named", { who: applicantName })
    : t("apply.greeting");
  applyThanksTitle.textContent = applicantName
    ? t("apply.thanks_named", { who: applicantName })
    : t("apply.thanks");
}
document.addEventListener("languagechange", greet);

applyNameForm.addEventListener("submit", function (event) {
  event.preventDefault();
  showApplyForm(applyNameForm.querySelector("input[name=name]").value); // form.name is the form's own name
});
document.querySelector(".apply-skip").addEventListener("click", function () {
  showApplyForm("");
});

// A field that belongs to an answer appears only with that answer
applyForm.gender.addEventListener("change", function () {
  document.querySelector(".apply-gender-text").hidden = applyForm.gender.value !== "self_describe";
});
applyForm.occupation.addEventListener("change", function () {
  document.querySelector(".apply-field").hidden = applyForm.occupation.value !== "student";
});

applyForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  const form = applyForm;
  const age = parseInt(form.age.value, 10);
  if (!Number.isNaN(age) && age < 18) {
    applyNote.textContent = t("apply.under_18"); // nothing is sent
    return;
  }
  if (!form.read_information.checked || !form.consent.checked) {
    applyNote.textContent = t("apply.need_ticks");
    return;
  }
  const required = ["study", "email", "language", "country", "age", "gender", "occupation", "ai_use",
                    "cbt_knowledge", "pilot_before"];
  if (form.occupation.value === "student") {
    required.push("field");
  }
  const missing = required.find(function (name) { return !String(form[name].value).trim(); });
  if (missing) {
    applyNote.textContent = t("apply.missing");
    form[missing].focus();
    return;
  }
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.value.trim())) {
    applyNote.textContent = t("join.bad_email");
    form.email.focus();
    return;
  }
  applyNote.textContent = "";
  const body = { name: applicantName, read_information: true, consent: true };
  for (const name of required.concat(["gender_text", "field"])) {
    body[name] = String(form[name].value).trim();
  }
  let answer = null;
  try {
    const response = await fetch("/api/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    answer = await response.json();
  } catch (trouble) {
    answer = null;
  }
  if (answer && answer.result === "ok") {
    form.hidden = true;
    applyThanks.hidden = false;
    greet();
    applyThanks.scrollIntoView({ block: "start", behavior: "smooth" });
    return;
  }
  const notes = {
    bad_email: "join.bad_email",
    under_18: "apply.under_18",
    need_ticks: "apply.need_ticks",
    too_many: "join.too_many",
    closed: "join.closed_now",
  };
  const result = answer ? answer.result : "";
  applyNote.textContent = t(notes[result] || (result.startsWith("missing:") ? "apply.missing" : "join.error"));
});

askIfOpen();
