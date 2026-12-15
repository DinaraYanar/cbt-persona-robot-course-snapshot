// Alerts for a supervisor: a sound and a browser notification when something needs a person.
// Used on "my page" (home.html) and on the sessions page (team.html), for TEAM and ADMIN.
//
// Plan:
// 1. Only for those who supervise: ask the server who is logged in.
// 2. On or off: kept in this browser (localStorage). Turned on and off under Settings on "my page".
//    The first time in a browser a window asks whether to turn them on, and says why.
// 3. The sound: made here with the browser's own sound generator, no sound file.
//    Two notes for what is urgent, one soft note for someone waiting.
//    A browser plays sound only after a click on the page: any click turns it on.
// 4. The stream: the server sends alerts by itself (/api/team/alerts). It reaches a page
//    that is not on the screen at once, unlike a timer.
// 5. Each alert is heard once per browser tab, also when the person moves between the two pages.

const ON_KEY = "cbt-alerts-on";        // "1" or "0", in this browser (localStorage)
const ASKED_KEY = "cbt-alerts-asked";  // the first-time window was shown in this browser (localStorage)
const SEEN_KEY = "cbt-alerts-seen";    // what this tab has already heard (sessionStorage)

const soundHint = document.querySelector(".sound-hint");
const alertsRow = document.querySelector(".alerts-row");       // only on "my page"
const alertsState = document.querySelector(".alerts-state");
const alertsToggle = document.querySelector(".alerts-toggle");
let audio = null; // the sound generator; made after a click

// Browser storage can be missing or refuse (private window): then nothing is remembered, nothing breaks.
function store(kind) {
  try {
    return kind === "local" ? window.localStorage : window.sessionStorage;
  } catch (trouble) {
    return null;
  }
}

function remember(kind, key, value) {
  try {
    store(kind).setItem(key, value);
  } catch (trouble) {
    // not remembered
  }
}

function recall(kind, key) {
  try {
    return store(kind).getItem(key);
  } catch (trouble) {
    return null;
  }
}

function alertsOn() {
  return recall("local", ON_KEY) === "1";
}

function notificationsBlocked() {
  return !("Notification" in window) || Notification.permission === "denied";
}

// 3. The sound
function playTone(frequency, startsAt, length) {
  const oscillator = audio.createOscillator();
  const volume = audio.createGain();
  oscillator.type = "sine";
  oscillator.frequency.value = frequency;
  // a soft start and end, so it does not click
  volume.gain.setValueAtTime(0.0001, startsAt);
  volume.gain.exponentialRampToValueAtTime(0.3, startsAt + 0.02);
  volume.gain.exponentialRampToValueAtTime(0.0001, startsAt + length);
  oscillator.connect(volume);
  volume.connect(audio.destination);
  oscillator.start(startsAt);
  oscillator.stop(startsAt + length + 0.05);
}

function sound(urgent) {
  if (audio === null || audio.state !== "running") {
    return; // no click on this page yet: the browser does not allow sound
  }
  const now = audio.currentTime;
  if (urgent) {
    playTone(880, now, 0.25);
    playTone(660, now + 0.3, 0.35);
  } else {
    playTone(660, now, 0.3);
  }
}

// The sound can start only after a click on the page. Any click will do.
function unlockSound() {
  if (audio === null) {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) {
      return;
    }
    audio = new Context();
  }
  if (audio.state === "suspended") {
    audio.resume();
  }
  drawState();
}

document.addEventListener("click", function () {
  if (alertsOn()) {
    unlockSound();
  }
});

function hintWasShown() {
  try {
    return sessionStorage.getItem("cbt-sound-hint") === "shown";
  } catch (trouble) {
    return false;
  }
}

function rememberHint() {
  try {
    sessionStorage.setItem("cbt-sound-hint", "shown");
  } catch (trouble) {
    // storage off: the hint comes again on the next page, no harm
  }
}

// 2. On or off
function drawState() {
  const on = alertsOn();
  if (alertsState !== null) {
    alertsState.textContent = !on
      ? "Off"
      : notificationsBlocked()
        ? "On: sound only (notifications are blocked in this browser's settings for this site)"
        : "On: sound and notifications";
    alertsToggle.textContent = on ? "Turn off" : "Turn on";
  }
  // The hint matters only when alerts are on and this page has not had a click yet;
  // and it is shown once per browser session, not on every page (decision of 3 Dec)
  const wasShown = hintWasShown();
  soundHint.hidden = !on || (audio !== null && audio.state === "running") || wasShown;
  if (!soundHint.hidden) {
    rememberHint();
  }
}

async function turnOn() {
  unlockSound(); // this runs inside a click, so the browser allows the sound from now on
  if ("Notification" in window && Notification.permission === "default") {
    try {
      await Notification.requestPermission(); // the browser asks the person once
    } catch (trouble) {
      // an old browser: sound only
    }
  }
  remember("local", ON_KEY, "1");
  drawState();
  sound(false); // a short sound, so the person knows what it will sound like
}

function turnOff() {
  remember("local", ON_KEY, "0");
  drawState();
}

if (alertsToggle !== null) {
  alertsToggle.addEventListener("click", function () {
    if (alertsOn()) {
      turnOff();
    } else {
      turnOn();
    }
  });
}

// The first time in this browser: a window that asks, and says why
function askOnce() {
  if (recall("local", ASKED_KEY) === "1" || alertsOn()) {
    return;
  }
  const dialog = document.createElement("dialog");
  dialog.className = "alerts-dialog";
  dialog.setAttribute("aria-labelledby", "alerts-dialog-title");

  const title = document.createElement("h2");
  title.id = "alerts-dialog-title";
  title.textContent = "Turn on alerts?";
  const why = document.createElement("p");
  why.textContent =
    "When you supervise sessions, the site can tell you at once when someone is waiting to come in, " +
    "asks for a human, or when the safety check stops a session: with a sound and a notification " +
    "on your screen, even when this page is in another tab or window.";
  const without = document.createElement("p");
  without.textContent = "Without alerts you see these only when you look at the sessions page.";
  const browser = document.createElement("p");
  browser.className = "dialog-note";
  browser.textContent =
    "The browser will ask whether this site may show notifications: please allow it. " +
    "You can change this later under Settings on your page.";

  const buttons = document.createElement("div");
  buttons.className = "form-buttons";
  const yes = document.createElement("button");
  yes.type = "button";
  yes.className = "admit";
  yes.textContent = "Turn on alerts";
  const no = document.createElement("button");
  no.type = "button";
  no.className = "quiet-button";
  no.textContent = "Not now";
  buttons.append(yes, no);

  dialog.append(title, why, without, browser, buttons);
  document.body.append(dialog);

  yes.addEventListener("click", async function () {
    dialog.close();
    await turnOn();
  });
  no.addEventListener("click", function () {
    dialog.close();
  });
  // However it closes (a button, or the Escape key), it is not shown again in this browser
  dialog.addEventListener("close", function () {
    remember("local", ASKED_KEY, "1");
    dialog.remove();
  });
  dialog.showModal();
  yes.focus();
}

// 4. One alert: a notification (also when another tab or program is in front)
function notify(item) {
  if ("Notification" in window && Notification.permission === "granted") {
    const notification = new Notification("CBT Persona Robot · Team", { body: item.text, tag: item.key });
    notification.onclick = function () {
      window.focus();
      if (location.pathname !== "/team.html") {
        location.href = "team.html"; // the sessions page, where the person can act
      }
      notification.close();
    };
  }
}

function listen() {
  const stream = new EventSource("/api/team/alerts");
  stream.onmessage = function (event) {
    let seen;
    try {
      seen = new Set(JSON.parse(recall("session", SEEN_KEY) || "[]"));
    } catch (trouble) {
      seen = new Set();
    }
    const fresh = JSON.parse(event.data).alerts.filter(function (item) {
      return !seen.has(item.key);
    });
    for (const item of fresh) {
      seen.add(item.key);
    }
    remember("session", SEEN_KEY, JSON.stringify(Array.from(seen)));
    if (!alertsOn() || fresh.length === 0) {
      return; // alerts are off: the badges on the page still show everything
    }
    // One notification for each alert, but one sound for the whole batch:
    // the urgent sound if any of them is urgent.
    fresh.forEach(notify);
    sound(fresh.some(function (item) {
      return item.urgent;
    }));
  };
  // If the connection breaks, the browser connects again by itself (retry: 3 s).
}

// 1. Only for those who supervise
async function startAlerts() {
  try {
    const response = await fetch("/api/team/me");
    if (!response.ok) {
      return;
    }
    const me = await response.json();
    if (me.role !== "TEAM" && me.role !== "ADMIN") {
      return; // raters do not supervise sessions
    }
  } catch (trouble) {
    return;
  }
  if (alertsRow !== null) {
    alertsRow.hidden = false;
  }
  drawState();
  listen();
  askOnce();
}

startAlerts();
