// The languages of the participant's pages: English, Turkish, Russian.
//
// Plan:
// 1. The texts live in web/lang/en.js, tr.js, ru.js (one object per language, same keys).
// 2. On a page, an element with data-t="key" gets the text of that key;
//    data-t-html="key" the same, but the text may hold a little markup of ours (<em>, a link);
//    data-t-placeholder and data-t-label do the same for a field's placeholder and aria-label.
// 3. {name} in a text becomes <span class="persona-name"></span> (the page puts the persona's name in),
//    {member} becomes <span class="stop-name"></span> (the team member's name).
// 4. The language: the one the person chose with the EN · TR · RU buttons (kept in this browser),
//    else the browser's language if it is one of the three, else English.
//    On the session page the language is the one of the participant's session (from the server).
// 5. t("key", {n: 2}) gives a text for the scripts, with {n} filled in.
//
// The texts come only from our own files, never from a person or the server,
// so it is safe to put the few with markup in with innerHTML.

const LANGUAGES = ["en", "tr", "ru"];
const LANGUAGE_KEY = "cbt-language";
window.TEXTS = window.TEXTS || {};

let currentLanguage = "en";

function storedLanguage() {
  try {
    return window.localStorage.getItem(LANGUAGE_KEY);
  } catch (trouble) {
    return null; // private window: nothing is remembered
  }
}

function firstLanguage() {
  const stored = storedLanguage();
  if (LANGUAGES.includes(stored)) {
    return stored;
  }
  const browser = (navigator.language || "en").slice(0, 2).toLowerCase();
  return LANGUAGES.includes(browser) ? browser : "en";
}

// 5. One text, in the current language (English if a key is missing there), with {values} filled in
function t(key, values) {
  const table = window.TEXTS[currentLanguage] || {};
  let text = key in table ? table[key] : (window.TEXTS.en || {})[key];
  if (text === undefined) {
    return key;
  }
  for (const name in values || {}) {
    text = text.split("{" + name + "}").join(String(values[name]));
  }
  return text;
}

// 3. The markers for names
function withNameSpans(text) {
  return text
    .split("{name}").join('<span class="persona-name"></span>')
    .split("{member}").join('<span class="stop-name"></span>');
}

// 2. Put every text of the page into the current language
function applyLanguage(language, remember) {
  currentLanguage = LANGUAGES.includes(language) ? language : "en";
  document.documentElement.lang = currentLanguage;
  if (remember) {
    try {
      window.localStorage.setItem(LANGUAGE_KEY, currentLanguage);
    } catch (trouble) {
      // not remembered
    }
  }
  for (const element of document.querySelectorAll("[data-t]")) {
    const text = t(element.dataset.t);
    if (text.includes("{name}") || text.includes("{member}")) {
      element.innerHTML = withNameSpans(text);
    } else {
      element.textContent = text;
    }
  }
  for (const element of document.querySelectorAll("[data-t-html]")) {
    element.innerHTML = withNameSpans(t(element.dataset.tHtml));
  }
  for (const element of document.querySelectorAll("[data-t-placeholder]")) {
    element.placeholder = t(element.dataset.tPlaceholder);
  }
  for (const element of document.querySelectorAll("[data-t-label]")) {
    element.setAttribute("aria-label", t(element.dataset.tLabel));
  }
  for (const button of document.querySelectorAll(".language")) {
    const isCurrent = button.lang === currentLanguage;
    button.classList.toggle("is-current", isCurrent);
    button.setAttribute("aria-pressed", String(isCurrent));
  }
  document.dispatchEvent(new CustomEvent("languagechange", { detail: currentLanguage }));
}

// The EN · TR · RU buttons
for (const button of document.querySelectorAll(".language")) {
  button.disabled = false;
  button.addEventListener("click", function () {
    applyLanguage(button.lang, true);
  });
}

applyLanguage(firstLanguage(), false);
