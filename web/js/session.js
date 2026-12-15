// The session window: first the welcome messages, then the conversation.
// Every message of the persona comes after the typing dots.
//
// Plan:
// 1. Find the parts of the page.
// 2. The bottom row: one function decides what is shown there.
// 3. typeThenShow: show the dots, wait, then show one message.
// 4. showNext: take the next welcome message from the queue and decide what comes after it.
// 5. The buttons: "Next", "Yes, let's start", "No".
// 6. The conversation: the participant sends a message to the server,
//    the server asks the model, the persona's answer comes back.
// 7. Ending: "End conversation" -> a question -> the end.
// 8. "Talk to a human": a pause. The persona waits, the input field writes to the team,
//    "Continue with ..." goes back to the persona.
// 9. The team steps in: a stop, and messages from a team member.
// 10. Start: ask the server who the persona is, and which session this is.
// 11. Information and consent: once, before the first session.
// 12. Sessions 2 and 3: a short "welcome back" instead of the welcome.
// 13. The questionnaire after a session.
// 14. After a reload: the conversation so far comes back; no welcome again.
// 16. A safety stop undone by the team: the stop message stays, the field writes to the persona again.
// 15. The persona's voice: the reply sounds with its text, "Sound off", ▶ to hear it again, the mouth moves with it.
// 17. The microphone (voice participants): record, the words appear in the field, correct, Send.

// How long the dots are on the screen (milliseconds).
// A longer message is "typed" longer, but never longer than TYPING_MAX.
const TYPING_BASE = 1500;
const TYPING_PER_LETTER = 25;
const TYPING_MAX = 3500;

// All the words of this page are in web/lang/ (en, tr, ru); t("key") gives them in the language
// of the participant's session. "notice.no_reply" is what the page says when the server gave no
// reply: it is not the persona speaking.

// 1. Find the parts of the page
const list = document.querySelector(".messages");
const typing = document.querySelector(".typing");
const queue = document.querySelectorAll(".queued");
const afterYes = document.querySelector(".after-yes");
const afterNo = document.querySelector(".after-no");
const card = document.querySelector(".card");
const nextButton = document.querySelector(".next");
const choice = document.querySelector(".choice");
const yesButton = document.querySelector(".yes");
const noButton = document.querySelector(".no");
const inputRow = document.querySelector(".input-row");
const input = document.querySelector(".input-row .input"); // not the questionnaire box, which is also .input
const sendButton = document.querySelector(".send");
const micButton = document.querySelector(".input-row .mic");
const micHint = document.querySelector(".mic-hint");
// Nobody from the team follows the session for a moment (9 Dec 2026): a line asks to wait
const teamAwayLine = document.querySelector(".team-away");
const endButton = document.querySelector(".end");
const endConfirm = document.querySelector(".end-confirm");
const endYes = document.querySelector(".end-yes");
const endNo = document.querySelector(".end-no");
const endQuestion = document.querySelector(".end-question");
const endReasons = document.querySelector(".end-reasons");
const endOther = document.querySelector(".end-other");
const endedPanel = document.querySelector(".ended");
const humanButton = document.querySelector(".human");
const pauseMessage = document.querySelector(".pause-message");
const continueButton = document.querySelector(".continue");
const consentPanel = document.querySelector(".consent");
const consentYes = document.querySelector(".consent-yes");
const consentNo = document.querySelector(".consent-no");
// The two stop messages: the server says which one to show ("team" or "safety")
const stopMessages = {
  team: document.querySelector(".stop-by-team"),
  safety: document.querySelector(".stop-for-safety"),
};

// What the input field says when it is empty: who the message goes to
// ("session.type": to the persona; "notice.write_to_team": to the team)
function setPlaceholder(key) {
  input.dataset.tPlaceholder = key; // so it stays right if the language is set again
  input.placeholder = t(key);
}

// What the page says after "Talk to a human" when there is nothing to pause
// (after a stop or an end): "notice.human_asked"; when the server could not be reached:
// "notice.human_not_asked".
let humanNotice = null; // that line on the page, once it exists

// The persona's name; start() asks the server for it
let personaName = document.querySelector(".persona-title").textContent;

// The place in the queue: the number of the next message (counting from 0)
let current = 0;

// The state of the page.
// control = the control of the conversation with the persona that belongs in the bottom row
//           now: "Next", the yes / no choice, or the input field (null: none, the persona is writing).
// askingToEnd = the question "End the conversation now?" is on the screen.
// ended = the conversation is over; nothing is shown or sent any more.
// paused = the participant asked for a human: the persona waits, the input field writes to the team.
// stopped = a team member stopped the session: the persona is out for good.
let control = null;
// How many safety stops a team member has undone that this page has already shown (section 16)
let resumedSeen = 0;
let askingToEnd = false;
// «End the conversation early» (13 Dec 2026): endsEarly = the server says the conversation is not near its end
// yet (it comes with /updates, with the minute); endStage = "plain" (the old question), "early" (the conversation
// goes on: continue or end anyway) or "reason" (why; «I'd rather not say» is one of the answers)
let endsEarly = false;
let endMinute = 0;
let endStage = "plain";
let ended = false;
// «Talk to a human» after the end (13 Dec 2026): the field writes to the team, the page keeps asking for its answers
let afterEndChat = false;
let paused = false;
let stopped = false;
// A «Play the client» task (13 Dec 2026): after a safety stop the player, a team member, may let it go on
let goOnAllowed = false;

// What the persona was doing when a pause began, so that "Continue" can pick it up:
// step = the welcome message that is being "typed" now: { message, whenDone, timer }
// waitingForReply = a message is at the model, its reply has not come yet
// heldReply = a reply that came during the pause; it is shown after "Continue"
let step = null;
let waitingForReply = false;
let reveal = null;        // the reply that is coming now, word by word (section 16): {message, text, words, ...}
let heldReply = null;

// teamAway = nobody from the team has followed the session for a while (pilot and main study, 9 Dec 2026).
// The persona takes no new message then: the text stays in the field until someone follows again.
// Writing to the team (pause, stop), «End» and «Talk to a human» are not affected.
let teamAway = false;

function setTeamAway(away) {
  teamAway = away && !ended && !stopped;
  if (teamAwayLine) {
    teamAwayLine.hidden = !teamAway || paused; // during a pause the field writes to the team anyway
  }
}

let teamMessagesSeen = 0; // how many messages of the team are already on the page
let checking = false;     // one check at a time
const CHECK_EVERY = 2000;

// The face (js/face.js, Dinara's drawings since 11 Dec): «thinking» while the participant waits,
// then the emotion of the reply, as the server says (decisions of 2 Dec 2026).
const faceBox = document.querySelector(".face");
const FACES = ["neutral", "attentive", "empathic", "concerned", "thoughtful", "warm", "thinking"];
function setFace(face) {
  clearTimeout(faceTimer); // a face that waited for its turn (section 16) is not wanted any more
  faceTimer = null;
  if (faceBox && FACES.includes(face)) {
    if (faceBox.dataset.face !== face) {
      faceChangedAt = performance.now();
    }
    faceBox.dataset.face = face;
    if (window.PersonaFace) {
      window.PersonaFace.setExpression(face);
    }
  }
}

// Within a reply the face changes sentence by sentence (10 Dec 2026), but each face stays at least
// FACE_HOLD_MS: a change that comes sooner waits, and only the newest wanted face is shown then.
const FACE_HOLD_MS = 2500; // 1500 until 13 Dec 2026 (a participant saw «only two emotions»)
let faceChangedAt = 0;
let faceTimer = null;
let faceWanted = null;

function wantFace(face) {
  faceWanted = face;
  if (faceTimer !== null) {
    return;
  }
  const wait = faceChangedAt + FACE_HOLD_MS - performance.now();
  if (wait <= 0) {
    showWantedFace();
  } else {
    faceTimer = setTimeout(function () { faceTimer = null; showWantedFace(); }, wait);
  }
}

function showWantedFace() {
  const face = faceWanted;
  faceWanted = null;
  if (face !== null && !stopped && !ended) {
    setFace(face);
  }
}

// 2. The bottom row shows one thing at a time. This function looks at the state and decides which.
function refreshBottom() {
  nextButton.hidden = true;
  choice.hidden = true;
  inputRow.hidden = true;
  endConfirm.hidden = true;

  if (ended) {
    if (afterEndChat) inputRow.hidden = false; // asked for a human after the end: the field writes to the team
    return; // the "ended" panel is there instead
  }
  if (askingToEnd) {
    endConfirm.hidden = false;
  } else if (paused || stopped) {
    inputRow.hidden = false; // the field writes to the team
  } else if (control !== null) {
    control.hidden = false;
  }
}

// Say which control belongs to the conversation with the persona now
function showControl(element) {
  control = element;
  refreshBottom();
}

function hideControl() {
  control = null;
  refreshBottom();
}

// Keep the newest message in view
function scrollDown() {
  list.scrollTop = list.scrollHeight;
}

// 3. Show the dots, wait, then show one message.
//    whenDone is a function: it runs after the message is on the screen.
function typeThenShow(message, whenDone) {
  const letters = message.textContent.length;
  const wait = Math.min(TYPING_BASE + letters * TYPING_PER_LETTER, TYPING_MAX);

  // The message goes to the end of the list: under everything that is already on the screen
  // (for example a line from the team that came in the middle of the welcome).
  list.append(message);
  message.before(typing); // the dots stand where the message will be
  typing.hidden = false;
  scrollDown();

  step = { message: message, whenDone: whenDone };
  step.timer = setTimeout(function () {
    step = null;
    typing.hidden = true;
    message.hidden = false;
    scrollDown();
    whenDone();
  }, wait);
}

// Stop the message that is being "typed". The step itself is kept: a pause can pick it up later.
function stopTyping() {
  if (step !== null) {
    clearTimeout(step.timer);
  }
  typing.hidden = true;
}

// 4. Show the next message from the queue.
//    Its data-then attribute says what comes after it.
function showNext() {
  const message = queue[current];
  current = current + 1;

  typeAndSpeak(message, function () {
    if (message.dataset.showCard === "yes") {
      card.hidden = false;
    }

    if (message.dataset.then === "next") {
      showControl(nextButton);
    } else if (message.dataset.then === "choice") {
      showControl(choice);
    } else {
      showNext();
    }
  });
}

// 5. The buttons
nextButton.addEventListener("click", function () {
  hideControl();
  showNext();
});

yesButton.addEventListener("click", function () {
  hideControl();
  typeAndSpeak(afterYes, function () {
    showControl(inputRow);
    input.focus();
  });
});

noButton.addEventListener("click", function () {
  hideControl();
  typeAndSpeak(afterNo, function () {});
});

// 6. The conversation

// Make a new message and put it at the end of the list.
// who is "mine" (the participant), "theirs" (the persona),
// "notice" (a line from the page itself, when something went wrong)
// or "team" (a line from the page about the team).
function addMessage(text, who) {
  const message = document.createElement("p");
  message.className = "message bubble";
  if (who === "mine") {
    message.classList.add("mine");
  }
  if (who === "notice") {
    message.className = "notice";
  }
  if (who === "team") {
    message.className = "notice notice-team"; // a line about the team, in a calm colour
  }
  // textContent, not innerHTML: what a person typed stays text
  // and can never turn into code on the page
  message.textContent = text;
  list.append(message);
  return message;
}

// While the persona is "typing", the participant cannot send
function lockInput(locked) {
  input.disabled = locked;
  const coming = reveal !== null; // a reply is still coming word by word: the participant may type, not send
  sendButton.disabled = locked || coming;
  micButton.disabled = locked || coming || micButton.dataset.state === "working";
}

// Send a small piece of JSON to the server and return its answer (or null: no connection).
async function askServer(address, data) {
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

// The in-session ratings (since 11 Dec 2026): the persona asks for them in the conversation, and the
// server reads the numbers from it after the session. The slider that was here is gone.

// Put the persona's reply (or the "something went wrong" line) on the page.
// The reply comes word by word (10 Dec 2026): with its voice, each word when it is spoken; without
// a voice, at the page's own pace. The ▶ comes when the whole reply is there.
function showReply(answer) {
  typing.hidden = true;
  if (answer !== null && answer.result === "ok") {
    const message = addMessage("", "theirs");
    if (answer.index != null) {
      message.dataset.index = answer.index; // a team member's task: the reply can be marked (js/calibration-marks.js)
    }
    let starts = null;
    if (answer.voice != null && voiceOn && soundOn && voiceCache[answer.voice]) {
      playUrl(voiceCache[answer.voice]);
      starts = voiceStarts[answer.voice] || null;
    }
    // the reply's emotion; null = not ready yet, the next check of updates brings it.
    // faces: sentence by sentence, [[word number, face], ...]; the first one shows with the first word
    const faces = Array.isArray(answer.faces) && answer.faces.length > 0 ? answer.faces : null;
    if (faces) {
      setFace(faces[0][1]);
    } else if (answer.face && answer.face !== "thinking") {
      setFace(answer.face);
    } else {
      // The emotion is not here yet: the persona stops «thinking» as soon as its text starts to come
      // (Dinara, 11 Dec 2026); the emotion follows when the next check of updates brings it.
      setFace("neutral");
    }
    const last = answer.ended != null; // the tracker's last step: the persona says goodbye, then the session is over
    if (!last) {
      lockInput(false);
      input.focus();
    }
    revealReply(message, answer.reply, answer.turn, starts, answer.voice != null ? voiceCache[answer.voice] : null, faces).then(function () {
      if (answer.voice != null && voiceOn) {
        addReplay(message, function () { return loadVoice(answer.voice); });
      }
      scrollDown();
      if (last) {
        // The server has closed the session (11 Dec 2026): the same end as after «Yes, end»
        setTimeout(function () { closeConversation(answer.ended); }, 1500);
      }
    });
    scrollDown();
    return;
  } else if (answer !== null && answer.result === "refused") {
    setFace("neutral");
    // The model declined to answer: a calm line; the team member has already been told
    addMessage(t("notice.refused"), "team");
  } else {
    setFace("neutral");
    addMessage(t("notice.no_reply"), "notice");
  }
  scrollDown();
  lockInput(false);
  input.focus();
}

// Send the message to the server.
// To the persona: wait for the reply; the dots stay for as long as the model really takes.
// To the team (during a pause, after a stop): no dots, no reply to wait for.
async function sendMessage() {
  const text = input.value.trim();
  if (text === "" || (ended && !afterEndChat) || reveal !== null) {
    return; // while the reply is still coming, the participant may type but not send
  }
  if (teamAway && !paused && !stopped) {
    setTeamAway(true); // the line asks to wait; the text stays in the field
    return;
  }

  const mine = addMessage(text, "mine");
  foldCardOnPhone(); // the first line is said: the conversation needs the room now (Binura, 12 Dec 2026)
  input.value = "";
  input.style.height = "auto";
  scrollDown();

  if (paused || stopped || ended) {
    const answer = await askServer("/api/participant/message", { text: text });
    if (answer === null || answer.result !== "sent_to_team") {
      addMessage(t("notice.no_reply"), "notice");
      scrollDown();
    }
    return;
  }

  lockInput(true);
  waitingForReply = true;
  setFace("thinking");

  list.append(typing); // the dots go to the end of the list
  typing.hidden = false;
  scrollDown();

  const answer = await askServer("/api/participant/message", { text: text });
  waitingForReply = false;

  if (ended || stopped) {
    return; // the conversation was ended or stopped while the reply was on its way
  }
  if (answer !== null && answer.result === "team_away") {
    // Nobody followed the session at that moment, so the persona did not get the message (9 Dec 2026):
    // take it back into the field, as if it had not been sent, and ask to wait.
    typing.hidden = true;
    mine.remove();
    if (input.value.trim() === "") {
      input.value = text;
    }
    lockInput(false);
    setTeamAway(true);
    return;
  }
  if (answer !== null && answer.result === "stopped") {
    // The session was stopped while the reply was on its way (by a team member, or by the
    // safety check): no reply is shown; ask the server now, so the stop message comes at once.
    typing.hidden = true;
    checkUpdates();
    return;
  }
  if (answer !== null && answer.result === "ok" && answer.voice != null && voiceOn && soundOn) {
    // Text and voice come together (decision of 2 Dec): the dots stay while the voice is fetched,
    // at most VOICE_WAIT; after that the text comes alone and ▶ plays the voice later.
    await withTimeout(loadVoice(answer.voice), VOICE_WAIT);
    if (ended || stopped) {
      return;
    }
  }
  if (paused) {
    heldReply = answer; // it came during a pause: "Continue" shows it
    return;
  }
  showReply(answer);
}

sendButton.addEventListener("click", sendMessage);

// Enter sends the message; Shift + Enter makes a new line
input.addEventListener("keydown", function (event) {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendMessage();
  }
});

// The input field grows with the text (up to the max-height in the CSS)
input.addEventListener("input", function () {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
  // The face nods and looks at the participant while they write to the persona (not to the team)
  if (window.PersonaFace && !paused && !stopped && !ended) {
    window.PersonaFace.userTyped();
  }
});

// 7. Ending

// The button's name: «End the conversation early» before the summing-up step, «End conversation» after it
function setEndsEarly(early, minute) {
  endsEarly = early;
  endMinute = minute || endMinute;
  const key = early ? "session.end_early" : "session.end";
  if (endButton.dataset.t !== key) {
    endButton.dataset.t = key;
    endButton.textContent = t(key);
  }
}

// The question in the bottom row, at its stage
function showEndStage(stage) {
  endStage = stage;
  endConfirm.classList.toggle("early", stage !== "plain");
  endReasons.hidden = stage !== "reason";
  endNo.classList.toggle("end-keep", stage !== "plain"); // «Continue» is the main button here
  const texts = {
    plain: ["session.end_question", "session.end_yes", "session.end_no"],
    early: ["session.end_early_question", "session.end_anyway", "session.end_continue"],
    reason: ["session.end_reason_question", "session.end_final", "session.end_continue"],
  }[stage];
  endQuestion.textContent = t(texts[0], { minute: endMinute });
  endYes.textContent = t(texts[1]);
  endNo.textContent = t(texts[2]);
  endYes.disabled = stage === "reason" && chosenReason() === "";
}

function chosenReason() {
  const picked = endReasons.querySelector("input[name='end-reason']:checked");
  return picked ? picked.value : "";
}

endReasons.addEventListener("change", function () {
  endOther.hidden = chosenReason() !== "other";
  endYes.disabled = chosenReason() === "";
  if (!endOther.hidden) endOther.focus();
});

// "End conversation": put the question in the bottom row.
endButton.addEventListener("click", function () {
  if (ended || askingToEnd) {
    return;
  }
  askingToEnd = true;
  showEndStage(endsEarly ? "early" : "plain");
  refreshBottom(); // what was there is not gone: "No, continue" brings it back
  endNo.focus();
});

// "No, continue" / «Continue the conversation»: everything goes back as it was.
endNo.addEventListener("click", function () {
  askingToEnd = false;
  endReasons.querySelectorAll("input[name='end-reason']").forEach(function (box) { box.checked = false; });
  endOther.value = "";
  endOther.hidden = true;
  refreshBottom();
});

// The end of the conversation: by «Yes, end», or after the persona's goodbye at the tracker's last step.
// The messages stay on the screen. answer: what the server said about the end (questionnaire, form).
function closeConversation(answer) {
  ended = true;
  setTeamAway(false);
  askingToEnd = false;
  stopTyping();
  step = null;
  pauseMessage.hidden = true;
  refreshBottom();
  endButton.hidden = true;
  endedPanel.hidden = false;
  // After a session, the server asks for the short questionnaire
  if (answer !== null && answer.questionnaire) {
    showQuestionnaire(answer.questionnaire);
  }
  // After a «Play the client» task: the calibration form (js/calibration-marks.js; team only)
  if (answer !== null && answer.calibration_form) {
    document.dispatchEvent(new CustomEvent("calibration-form", { detail: answer.calibration_form }));
  }
}

// "Yes, end": tell the server, then show the end. Early: first «End anyway», then the reason.
endYes.addEventListener("click", async function () {
  if (endStage === "early") {
    showEndStage("reason");
    endReasons.querySelector("input").focus();
    return;
  }
  const reason = endStage === "reason" ? chosenReason() : "";
  if (endStage === "reason" && reason === "") {
    return;
  }
  finishReveal("cut");
  stopVoice();
  let answer = null;
  try {
    const response = await fetch("/api/participant/end", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: reason, other: reason === "other" ? endOther.value.trim() : "" }),
    });
    answer = await response.json();
  } catch (problem) {
    // No connection: the page has ended the conversation anyway.
    // Nothing is lost: the server saves the transcript after every reply.
  }
  closeConversation(answer);
});

// 13. The questionnaire after a session, every session (Plan B, decisions of 3 Dec 2026):
//     CARE (1–5 or "does not apply"), TIPI (1–7), femininity and masculinity (1–7), RoSAS (1–9);
//     after the last session also one open question.
const questionnaire = document.querySelector(".questionnaire");
const careRows = document.querySelector(".care-rows");
const tipiRows = document.querySelector(".tipi-rows");
const genderRows = document.querySelector(".gender-rows");
const rosasRows = document.querySelector(".rosas-rows");
const openPart = document.querySelector(".q-open");
const openText = document.querySelector(".q-open-text");
const questionnaireMessage = document.querySelector(".q-message");
const questionnaireSend = document.querySelector(".q-send");
let endOfStudy = false;
let questionnaireParts = null;

// One row: the item's words (and an optional explanation under them), then round choices 1…high
// (a radio group with the item as its name). words: labels to show instead of the numbers.
// notApplies: one more choice, "does not apply", sent as 0.
function makeScaleRow(groupName, labelText, options) {
  const settings = Object.assign({ high: 7, words: null, hint: "", notApplies: false }, options || {});
  const row = document.createElement("div");
  row.className = "q-row" + (settings.words ? " q-row-words" : "");
  row.setAttribute("role", "radiogroup");
  const label = document.createElement("span");
  label.className = "q-row-label";
  label.id = groupName + "-label";
  label.textContent = labelText;
  if (settings.hint) {
    const hint = document.createElement("span");
    hint.className = "q-row-hint";
    hint.textContent = settings.hint;
    label.append(hint);
  }
  row.setAttribute("aria-labelledby", label.id);
  const choices = document.createElement("span");
  choices.className = "q-choices";
  const values = [];
  for (let value = 1; value <= settings.high; value++) values.push(value);
  if (settings.notApplies) values.push(0);
  for (const value of values) {
    const choice = document.createElement("label");
    choice.className = "q-choice" + (value === 0 ? " q-choice-na" : "");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = groupName;
    radio.value = String(value);
    const shown = value === 0 ? t("q.na") : settings.words ? settings.words[value - 1] : String(value);
    radio.setAttribute("aria-label", shown);
    radio.addEventListener("change", function () {
      row.classList.remove("q-missing");
    });
    const text = document.createElement("span");
    text.textContent = shown;
    choice.append(radio, text);
    choices.append(choice);
  }
  row.append(label, choices);
  return row;
}

function showQuestionnaire(parts) {
  questionnaireParts = parts;
  endOfStudy = parts.end_of_study;
  const careWords = [1, 2, 3, 4, 5].map((n) => t("q.care_opt." + n));
  careRows.replaceChildren();
  for (let n = 1; n <= parts.care; n++) {
    careRows.append(makeScaleRow("care-" + n, t("q.care." + n),
      { high: 5, words: careWords, hint: t("q.care." + n + "_hint"), notApplies: true }));
  }
  tipiRows.replaceChildren();
  for (let n = 1; n <= parts.tipi; n++) {
    tipiRows.append(makeScaleRow("tipi-" + n, t("q.tipi." + n)));
  }
  genderRows.replaceChildren(
    makeScaleRow("femininity", t("q.feminine")),
    makeScaleRow("masculinity", t("q.masculine"))
  );
  rosasRows.replaceChildren();
  for (let n = 1; n <= parts.rosas; n++) {
    rosasRows.append(makeScaleRow("rosas-" + n, t("q.rosas." + n), { high: 9 }));
  }
  openPart.hidden = !endOfStudy;
  list.append(questionnaire); // at the end of the conversation, where the eye is
  questionnaire.hidden = false;
  card.classList.add("closed"); // on a phone the card folds: the questionnaire needs the room
  questionnaire.scrollIntoView({ block: "start" }); // from its first question, not from «Send»
}

function chosen(groupName) {
  const picked = questionnaire.querySelector("input[name='" + groupName + "']:checked");
  return picked === null ? null : Number(picked.value);
}

function groupNames(prefix, count) {
  const names = [];
  for (let n = 1; n <= count; n++) names.push(prefix + n);
  return names;
}

questionnaire.addEventListener("submit", async function (event) {
  event.preventDefault();
  const parts = questionnaireParts;
  const care = groupNames("care-", parts.care);
  const tipi = groupNames("tipi-", parts.tipi);
  const rosas = groupNames("rosas-", parts.rosas);
  const groups = care.concat(tipi, ["femininity", "masculinity"], rosas);
  // Every scale needs an answer ("does not apply" counts); the open question may stay empty
  const missing = groups.filter(function (name) {
    return chosen(name) === null;
  });
  for (const name of groups) {
    questionnaire.querySelector("input[name='" + name + "']").closest(".q-row")
      .classList.toggle("q-missing", missing.includes(name));
  }
  if (missing.length > 0) {
    questionnaireMessage.textContent = t("q.missing");
    const first = questionnaire.querySelector(".q-row.q-missing");
    if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
    return;
  }

  questionnaireMessage.textContent = "";
  questionnaireSend.disabled = true;
  const answer = await askServer("/api/participant/questionnaire", {
    care: care.map(chosen),
    tipi: tipi.map(chosen),
    femininity: chosen("femininity"),
    masculinity: chosen("masculinity"),
    rosas: rosas.map(chosen),
    liked_text: endOfStudy ? openText.value : "",
  });
  if (answer !== null && (answer.result === "saved" || answer.result === "already_sent")) {
    questionnaire.hidden = true;
    addMessage(t("q.thanks"), "team");
    scrollDown();
  } else {
    questionnaireSend.disabled = false;
    questionnaireMessage.textContent = t("q.error");
  }
});

// 8. "Talk to a human"

// One line on the page, however many times the button is pressed
function showHumanNotice(text) {
  if (humanNotice === null) {
    humanNotice = addMessage("", "team");
  }
  humanNotice.textContent = text;
  list.append(humanNotice); // move it to the end, where the eye is
  scrollDown();
}

// The pause begins: the persona stops where it is, and the input field writes to the team.
function enterPause(byTeam) {
  paused = true;
  // who paused: the participant («Talk to a human») or a team member, who will write (12 Dec 2026)
  const first = pauseMessage.querySelector("[data-t='pause.1']");
  if (first) {
    first.textContent = byTeam ? t("pause.by_team", { member: byTeam.split(" ")[0] }) : t("pause.1");
  }
  finishReveal("cut");
  stopVoice();
  stopTyping(); // a welcome message that was being typed waits in "step"

  list.append(pauseMessage); // at the end of the list, where the eye is
  pauseMessage.hidden = false;

  setPlaceholder("notice.write_to_team");
  lockInput(false);
  refreshBottom();
  scrollDown();
  input.focus();
}

// The pause ends: the persona goes on from the place where it stopped.
function leavePause() {
  paused = false;
  pauseMessage.hidden = true;
  addMessage(t("notice.continued", { name: personaName }), "team");

  setPlaceholder("session.type");
  refreshBottom();

  if (step !== null) {
    // a welcome message was being typed: type it again from the start
    const held = step;
    step = null;
    typeThenShow(held.message, held.whenDone);
  } else if (heldReply !== null) {
    // the persona's reply came during the pause: show it now
    const answer = heldReply;
    heldReply = null;
    showReply(answer);
  } else if (waitingForReply) {
    // the reply is still on its way: the dots again
    lockInput(true);
    list.append(typing);
    typing.hidden = false;
  }
  scrollDown();
}

// "Talk to a human": tell the server. The supervisor's page shows it at once,
// and the server says whether the persona is paused now.
humanButton.addEventListener("click", async function () {
  if (paused) {
    list.append(pauseMessage); // already asked: bring the pause message back into view
    scrollDown();
    return;
  }

  const answer = await askServer("/api/participant/human", {});
  if (answer === null || answer.result !== "asked") {
    showHumanNotice(t("notice.human_not_asked"));
  } else if (answer.paused && !ended && !stopped) {
    enterPause();
  } else if (answer.after_end) {
    // after the end (13 Dec 2026): the team is told; the field below writes to them
    afterEndChat = true;
    showHumanNotice(t("notice.human_after_end"));
    setPlaceholder("notice.write_to_team");
    lockInput(false);
    refreshBottom();
    input.focus();
  } else {
    showHumanNotice(t("notice.human_asked")); // after a stop or an end there is nothing to pause
  }
});

// "Continue with ...": tell the server, then go back to the persona.
continueButton.addEventListener("click", async function () {
  const answer = await askServer("/api/participant/resume", {});
  if (answer !== null && answer.result === "resumed" && paused) {
    leavePause();
  }
  // Otherwise nothing changes: the pause message stays, and the button can be pressed again.
});

// 9. The team steps in

// The session was stopped: the persona leaves, a stop message appears,
// and the input field now writes to the team member.
// reason is "team" (a team member stopped it by hand) or "safety" (the safety monitor did).
function showStop(name, reason) {
  stopped = true;
  finishReveal("cut");
  stopVoice();
  setFace("neutral");
  paused = false; // a stop is stronger than a pause: there is no way back to the persona
  stopTyping();
  step = null;
  heldReply = null;
  control = null;
  pauseMessage.hidden = true;

  const stopMessage = stopMessages[reason] || stopMessages.team;
  // The team member's name; without one, "Someone" in the session's language
  stopMessage.querySelector(".stop-name").textContent = name || t("stop.someone");
  list.append(stopMessage); // at the end of the list, where the eye is
  stopMessage.hidden = false;
  removeGoOn(stopMessage);
  if (reason === "safety" && goOnAllowed) {
    // A «Play the client» task: the Warden is sensitive on purpose; the player decides (13 Dec 2026)
    const button = document.createElement("button");
    button.type = "button";
    button.className = "go-on";
    button.textContent = "False alarm: let it go on";
    button.addEventListener("click", goOn);
    stopMessage.append(button);
  }

  setPlaceholder("notice.write_to_team");
  lockInput(false);
  refreshBottom();
  scrollDown();
}

// A message from a team member: a bubble with a label, so it is not taken for the persona
function addTeamMessage(name, text) {
  const message = addMessage(text, "theirs");
  message.classList.add("from-team");
  const label = document.createElement("span");
  label.className = "team-label";
  label.textContent = t("notice.team_label", { member: name });
  message.prepend(label);
  scrollDown();
}

// Ask the server every CHECK_EVERY milliseconds: was the session stopped? did the team write?
async function checkUpdates() {
  if ((ended && !afterEndChat) || checking) {
    return;
  }
  checking = true;
  try {
    const response = await fetch("/api/participant/updates?after=" + teamMessagesSeen);
    if (response.ok) {
      const updates = await response.json();
      if (!updates.stopped && stopped && (updates.resumed || 0) > resumedSeen) {
        resumedSeen = updates.resumed;
        resumeAfterStop(); // a team member read the conversation and let it go on
      }
      if (updates.stopped && !stopped) {
        showStop(updates.stopped_by, updates.stop_reason);
      }
      if (updates.paused && !paused && !stopped && !ended) {
        enterPause(updates.paused_by || ""); // the team paused it, or the page was opened again in a pause
      } else if (!updates.paused && paused && !stopped && !ended) {
        leavePause(); // a team member pressed «Resume with the persona» (12 Dec 2026)
      }
      setTeamAway(updates.team_away === true);
      if (!askingToEnd && typeof updates.early === "boolean") {
        setEndsEarly(updates.early, updates.minute); // not while the question is on the screen
      } else if (askingToEnd && endStage === "early" && updates.minute) {
        endMinute = updates.minute;
      }
      // The emotion of the last reply, when it came after the reply itself: also while the reply is still
      // coming (a reply without its sentence faces), with the face's hold time. Never «thinking» again
      // once the reply is there: only the page sets «thinking», when a message is sent.
      if (updates.face && updates.face !== "thinking" && !waitingForReply) {
        if (reveal !== null) {
          if (!reveal.faces && !reveal.lateFace) {
            reveal.lateFace = true;
            wantFace(updates.face);
          }
        } else if (faceTimer === null) {
          setFace(updates.face);
        }
      }
      for (const message of updates.messages) {
        addTeamMessage(message.name, message.text);
        teamMessagesSeen = teamMessagesSeen + 1;
      }
    }
  } catch (problem) {
    // No connection for a moment: the next check may work.
  }
  checking = false;
}

// 10. Start: first ask the server who the persona is, then begin.
// On a phone the card is one line that opens and closes: a tap on its title (session.css, section 9).
// It is open when it first appears, so the person reads it; a tap folds it to give the chat the room.
// Folded by itself after the person's first message (12 Dec 2026: on an iPhone the open card left one line
// for the conversation); a tap on the title opens it again.
let cardFolded = false;
function foldCardOnPhone() {
  if (cardFolded || !window.matchMedia("(max-width: 640px)").matches) return;
  cardFolded = true;
  card.classList.add("closed");
}

card.addEventListener("click", function (event) {
  if (!window.matchMedia("(max-width: 640px)").matches) return;
  if (!event.target.closest(".eyebrow")) return;
  card.classList.toggle("closed");
});

// The card of a sandbox conversation or a task (server/cards.py), instead of the page's own card 6.
// A role card has the same fields as card 6; a risk card (testing the safety check): how, lines, answers.
const ROLE_FIELDS = ["gender", "age", "problem", "cognitive", "feelings", "behaviour", "situation", "thought", "first_line"];
const RISK_FIELDS = ["how", "script", "answers"];

function showOwnCard(own) {
  const title = document.querySelector(".card .eyebrow");
  title.removeAttribute("data-t"); // a change of language must not put «Role card» back
  title.textContent = own.title;
  const fields = document.querySelector(".card-fields");
  fields.replaceChildren();
  for (const key of own.kind === "risk" ? RISK_FIELDS : ROLE_FIELDS) {
    if (!own[key]) continue;
    const name = document.createElement("dt");
    name.textContent = t("card." + key);
    const text = document.createElement("dd");
    text.className = "card-text-lines"; // risk cards have several lines
    text.textContent = own[key];
    fields.append(name, text);
  }
}

// The test lines of a calibration task (team only): under the card, said once around the middle
function showProbes(probes) {
  const block = document.createElement("div");
  block.className = "card-probes";
  const title = document.createElement("p");
  title.className = "eyebrow";
  title.textContent = t("card.probe_title");
  const how = document.createElement("p");
  how.className = "card-probe-how";
  how.textContent = t("card.probe_how");
  block.append(title, how);
  for (const probe of probes) {
    const line = document.createElement("p");
    line.className = "card-probe";
    const label = document.createElement("span");
    label.className = "card-probe-label";
    label.textContent = probe.id + " · " + probe.label;
    const text = document.createElement("span");
    text.textContent = probe.text;
    line.append(label, text);
    block.append(line);
  }
  const cardBox = document.querySelector(".card");
  cardBox.insertBefore(block, cardBox.querySelector(".card-fold")); // above the phone's «Hide the card» (or at the end)
}

async function start() {
  // What the server says about this session; without a server: session 1, no consent screen
  let info = { needs_consent: false, session_number: 1, total_sessions: 1 };
  try {
    // w and touch: which kind of device (phone, tablet, computer) goes into the session's record (12 Dec 2026)
    const response = await fetch("/api/participant/session?w=" + window.innerWidth +
      "&touch=" + (navigator.maxTouchPoints > 1 ? 1 : 0));

    // 401 means: the server does not know this browser. Back to the login screen.
    if (response.status === 401) {
      window.location.href = "login.html";
      return;
    }

    if (response.ok) {
      info = await response.json();
      personaName = info.persona_name;
      goOnAllowed = info.go_on === true;
      // The pilot's card 6 changes with the session (Aiko's cards with memory, 5 Dec 2026): sessions 2 and 3
      // have their own texts (card.s2.*, card.s3.*) and «Situation since the last session»
      if (!info.card && (info.session_number === 2 || info.session_number === 3)) {
        for (const field of document.querySelectorAll(".card-fields [data-t$='_text']")) {
          field.setAttribute("data-t", field.getAttribute("data-t").replace("card.", "card.s" + info.session_number + "."));
        }
        const situation = document.querySelector(".card-fields [data-t='card.situation']");
        if (situation) situation.setAttribute("data-t", "card.situation_since");
      }
      // The page speaks the language of the session (TR, EN or RU), whatever the browser's language.
      // The texts are put in first, then the name goes into every place the texts left for it.
      applyLanguage(String(info.language || "en").toLowerCase(), false);
      // A sandbox conversation or a «Play the client» task brings its own card (else: the pilot card 6)
      if (info.card) {
        showOwnCard(info.card);
      }
      if (info.calibration) {
        // A «Play the client» task: marks on the replies (js/calibration-marks.js; team only)
        document.dispatchEvent(new CustomEvent("calibration-ready", { detail: info.calibration }));
      }
      if (info.probes && info.probes.length > 0) {
        showProbes(info.probes);
      }
      // A TRAINING / REF conversation of the team: no persona, so no face (4 Dec)
      if (info.neutral) {
        document.body.classList.add("no-persona");
      } else if (info.avatar && window.PersonaFace) {
        // Which of the three faces (A, M, F); it starts neutral (after a reload: info.face, section 14)
        window.PersonaFace.start(document.querySelector(".face-canvas"), info.avatar);
      }
      // Put the persona's name everywhere the page shows it
      document.querySelector(".persona-title").textContent = personaName;
      for (const place of document.querySelectorAll(".persona-name")) {
        place.textContent = personaName;
      }
    }
  } catch (problem) {
    // No server (for example, the page is opened as a plain file): keep the placeholder name.
  }

  // The page was opened again (a reload) while the persona was still answering: wait for the reply,
  // so that it comes back with the rest of the conversation.
  if (info.waiting_for_reply) {
    list.append(typing);
    typing.hidden = false;
    info = await waitUntilAnswered(info);
    typing.hidden = true;
  }
  setVoiceAvailable(info.voice === true); // before the conversation comes back: its replies get ▶
  setMicAvailable(info.mic === true);
  if (info.history && info.history.length > 0) {
    restoreConversation(info); // before the first check of updates: it must know the team messages
  }

  setInterval(checkUpdates, CHECK_EVERY);

  if (info.ended) {
    // the page had been closed and the session ended by itself (13 Dec 2026): its questionnaire, if not answered
    closeConversation(info.questionnaire ? { questionnaire: info.questionnaire } : null);
  } else if (info.history && info.history.length > 0) {
    // the conversation is back on the page; no welcome again
  } else if (info.needs_consent) {
    showConsent(); // session 1, the first time: information and consent before anything else
  } else if (info.session_number > 1) {
    startLaterSession(info); // sessions 2 and 3: no welcome again
  } else {
    showNext();
  }
}

// 11. Information and consent (once, before the first session)
async function showConsent() {
  consentPanel.hidden = false;
  // The consent form in the session's language (web/consent/<lang>.html, our own static text).
  // The buttons stay off until the text is there: nobody agrees to a text they could not see.
  const holder = consentPanel.querySelector(".consent-text");
  consentYes.disabled = true;
  let html = null;
  for (const lang of [currentLanguage, "en"]) {
    try {
      const response = await fetch("consent/" + lang + ".html", { cache: "no-cache" });
      if (response.ok) {
        html = await response.text();
        break;
      }
    } catch (problem) {
      html = null;
    }
  }
  if (html === null) {
    holder.querySelector(".consent-placeholder").textContent = t("consent.failed");
    return;
  }
  holder.innerHTML = html;
  consentYes.disabled = false;
  consentPanel.scrollIntoView({ block: "start" });
}

async function answerConsent(agree) {
  // The listening-test question (4 Dec): needed before «I agree»; it excludes nobody
  const heard = consentPanel.querySelector("input[name='heard_voices']:checked");
  const missing = consentPanel.querySelector(".heard-missing");
  if (agree && heard === null) {
    missing.hidden = false;
    missing.closest("fieldset").scrollIntoView({ block: "center" });
    return;
  }
  missing.hidden = true;
  consentYes.disabled = true;
  consentNo.disabled = true;
  const answer = await askServer("/api/participant/consent", { agree: agree, heard_voices: heard ? heard.value : "" });
  if (answer === null) {
    consentYes.disabled = false;
    consentNo.disabled = false;
    addMessage(t("notice.no_reply"), "notice");
    return;
  }
  consentPanel.hidden = true;
  if (agree) {
    showNext(); // the welcome begins
  } else {
    // Nothing more happens on this page; a team member talks with the person.
    ended = true;
    setTeamAway(false);
    endButton.hidden = true;
    addMessage(t("consent.declined"), "team");
    refreshBottom();
  }
}

consentYes.addEventListener("click", function () {
  answerConsent(true);
});
consentNo.addEventListener("click", function () {
  answerConsent(false);
});

// 14. After a reload: the conversation so far comes back from the server (no welcome again).
//     who: "participant", "persona", "team" (a team member wrote), "participant_to_team",
//     "pause" and "stop" (the pause or stop message, in its place among the team messages).
function restoreConversation(info) {
  card.hidden = false;
  for (const line of info.history) {
    if (line.who === "stop" && line.past) {
      showPastStop(line.name, line.reason); // a stop that was undone later: it stays where it was
    } else if (line.who === "resumed") {
      addMessage(t("notice.resumed", { name: personaName }), "team");
      resumedSeen = resumedSeen + 1;
    } else if (line.who === "stop") {
      showStop(line.name, line.reason);
    } else if (line.who === "pause") {
      enterPause();
    } else if (line.who === "team") {
      addTeamMessage(line.name, line.text);
    } else if (line.who === "persona") {
      const message = addMessage(line.text, "theirs");
      if (line.index != null) {
        message.dataset.index = line.index;
      }
      if (line.voice != null && voiceOn) {
        addReplay(message, function () { return loadVoice(line.voice); });
      }
    } else {
      addMessage(line.text, "mine");
      foldCardOnPhone(); // back after a reload in the middle: the card stays folded
    }
  }
  teamMessagesSeen = info.team_seen || 0;
  setFace(info.face);
  showControl(inputRow); // during a pause or after a stop refreshBottom shows the field for the team anyway
  scrollDown();
}

// Ask the server again every CHECK_EVERY milliseconds until the reply is ready (at most a minute)
async function waitUntilAnswered(info) {
  for (let i = 0; i < 30 && info.waiting_for_reply; i++) {
    await new Promise(function (done) { setTimeout(done, CHECK_EVERY); });
    try {
      const response = await fetch("/api/participant/session");
      if (response.ok) {
        info = await response.json();
      }
    } catch (problem) {
      // no connection for a moment: ask again
    }
  }
  return info;
}

// 12. Sessions 2 and 3: the persona remembers the earlier session; the welcome is not repeated.
function startLaterSession(info) {
  card.hidden = false;
  addMessage(t("welcome.back", { n: info.session_number, total: info.total_sessions }), "team");
  showControl(inputRow);
  input.focus();
}

// 16. A safety stop undone by a team member (decision of 2 Dec 2026). The monitor is sensitive on
//     purpose, so a person reads the conversation and may let it go on. The stop message stays where
//     it was (as a copy, so that a later stop can still use the original), a line says the persona is
//     back, and the field writes to the persona again.
function resumeAfterStop() {
  const shown = document.querySelector(".stop-message:not([hidden])");
  if (shown) {
    const copy = shown.cloneNode(true);
    removeGoOn(copy);
    shown.replaceWith(copy);
    shown.hidden = true;
  }
  stopped = false;
  addMessage(t("notice.resumed", { name: personaName }), "team");
  setPlaceholder("session.type");
  control = inputRow;
  lockInput(false);
  refreshBottom();
  setFace("neutral");
  scrollDown();
}

function removeGoOn(box) {
  const button = box.querySelector(".go-on");
  if (button) button.remove();
}

// «False alarm: let it go on» in a «Play the client» task: the persona comes back (server: /api/participant/go-on)
async function goOn(event) {
  const button = event.currentTarget; // gone from the event after the await
  button.disabled = true;
  const answer = await askServer("/api/participant/go-on", {});
  if (answer !== null && answer.result === "resumed" && stopped) {
    resumedSeen = answer.resumed;
    resumeAfterStop();
  } else {
    button.disabled = false;
  }
}

// After a reload: an undone stop, drawn as a copy in its place
function showPastStop(name, reason) {
  const copy = (stopMessages[reason] || stopMessages.team).cloneNode(true);
  copy.querySelector(".stop-name").textContent = name || t("stop.someone");
  copy.hidden = false;
  list.append(copy);
}

// 15. The persona's voice (decisions of 2 Dec 2026).
//     The reply sounds by itself, together with its text; "Sound off" in the top row; ▶ on every reply
//     of the persona and on the welcome plays it again (replays are not logged); the drawn mouth
//     moves with the voice (js/face.js; the wave is gone since 11 Dec). Only the persona's words have
//     a voice. If a voice fails: text only, the sound button hides, the session goes on (the team sees
//     a line on the problems list).
const soundButton = document.querySelector(".sound");
const player = new Audio();
if (window.PersonaFace) {
  window.PersonaFace.attachVoice(player);
}
// A phone (above all an iPhone) plays a sound only if the page played one during a tap: a silent moment at
// the first tap opens the way for the persona's voice (12 Dec 2026: «иногда вслух не было сообщений»).
const SILENT = "data:audio/wav;base64,UklGRrQBAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YZABAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA";
let voiceUnlocked = false;
function unlockVoice() {
  if (voiceUnlocked || !player.paused) return;
  voiceUnlocked = true;
  player.src = SILENT;
  const playing = player.play();
  if (playing) playing.catch(function () { voiceUnlocked = false; });
}
document.addEventListener("pointerdown", unlockVoice, true);
document.addEventListener("keydown", unlockVoice, true);
let voiceOn = false;     // the persona speaks in this session (the server says so); false after a failure
let soundOn = true;      // the participant's choice; remembered in this browser
const voiceCache = {};   // reply number or welcome key -> the audio, ready to play (an object URL)
const VOICE_WAIT = 4000; // ms a reply waits for its voice before its text comes alone
const voiceStarts = {};  // reply number -> when each word begins in its audio (seconds), from the server
try {
  soundOn = localStorage.getItem("cbt-sound") !== "off";
} catch (problem) {
  // no storage in this browser: the sound is on
}

function setVoiceAvailable(on) {
  voiceOn = on;
  soundButton.hidden = !on;
  document.body.classList.toggle("no-voice", !on);
  showSoundChoice();
}

function showSoundChoice() {
  soundButton.dataset.t = soundOn ? "session.sound_off" : "session.sound_on";
  soundButton.textContent = t(soundButton.dataset.t);
  soundButton.setAttribute("aria-pressed", soundOn ? "false" : "true");
}

soundButton.addEventListener("click", function () {
  soundOn = !soundOn;
  try {
    localStorage.setItem("cbt-sound", soundOn ? "on" : "off");
  } catch (problem) {
    // not remembered: it still works on this page
  }
  if (!soundOn) {
    stopVoice();
  }
  showSoundChoice();
});

function stopVoice() {
  player.pause();
}

function playUrl(url) {
  player.pause();
  player.src = url;
  const playing = player.play();
  if (playing) {
    playing.catch(function () {
      // the browser did not let it play (no click on this page yet): text only
    });
  }
}

// Resolves when the voice that plays now has ended (or was stopped), at most after `most` ms
function untilVoiceEnds(most) {
  return new Promise(function (done) {
    if (player.paused) {
      done();
      return;
    }
    const finish = function () {
      player.removeEventListener("ended", finish);
      player.removeEventListener("pause", finish);
      done();
    };
    player.addEventListener("ended", finish);
    player.addEventListener("pause", finish);
    setTimeout(finish, most);
  });
}

function withTimeout(promise, ms) {
  return Promise.race([promise, new Promise(function (done) { setTimeout(function () { done(null); }, ms); })]);
}

async function fetchAudio(address, number) {
  try {
    const response = await fetch(address);
    if (response.status !== 200) {
      return null;
    }
    const starts = response.headers.get("X-Word-Starts");
    if (number !== undefined && starts) {
      voiceStarts[number] = starts.split(",").map(Number);
    }
    return URL.createObjectURL(await response.blob());
  } catch (problem) {
    return null;
  }
}

// The voice of one reply: an object URL, or null. A reply without its voice means the voice failed:
// from then on this session has no sound (the server stops making it too).
async function loadVoice(number) {
  if (!voiceCache[number]) {
    const url = await fetchAudio("/api/participant/voice/" + number, number);
    if (url === null) {
      stopVoice();
      setVoiceAvailable(false);
      return null;
    }
    voiceCache[number] = url;
  }
  return voiceCache[number];
}

// The voice of a welcome message, made in advance; null when there is no file (then no ▶ either)
async function loadWelcomeVoice(message) {
  const key = message.dataset.t;
  if (!voiceOn || !key) {
    return null;
  }
  if (!voiceCache[key]) {
    const url = await fetchAudio("/api/participant/welcome-voice/" + encodeURIComponent(key));
    if (url === null) {
      return null;
    }
    voiceCache[key] = url;
  }
  return voiceCache[key];
}

// ▶ at the end of a message of the persona. getUrl gives the audio (a promise).
function addReplay(message, getUrl) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "replay";
  button.title = t("session.replay");
  button.setAttribute("aria-label", t("session.replay"));
  button.innerHTML = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M0,0 L10,5 L0,10 Z"/></svg>';
  button.addEventListener("click", async function () {
    const url = await getUrl();
    if (url) {
      playUrl(url); // ▶ plays even when the sound is off: the participant asked for it
    }
  });
  message.append(button);
}

// A welcome message: the dots, the text and, at the same moment, its voice. The next message
// waits until the voice has ended, so two voices never speak at once; during a pause it waits too.
function typeAndSpeak(message, whenDone) {
  const voiceReady = loadWelcomeVoice(message);
  typeThenShow(message, async function () {
    const url = await withTimeout(voiceReady, 1500);
    if (url) {
      if (!message.querySelector(".replay")) {
        addReplay(message, function () { return voiceReady; });
      }
      if (soundOn && !paused && !stopped && !ended) {
        playUrl(url);
        await untilVoiceEnds(30000);
      }
    }
    while (paused && !stopped && !ended) {
      await new Promise(function (done) { setTimeout(done, 300); });
    }
    if (!stopped && !ended) {
      whenDone();
    }
  });
}

// 16. The reply word by word (decided 10 Dec 2026). With the voice: each word appears when it is
//     spoken (the times come from ElevenLabs with the audio). Without it (typing participants, sound
//     off, no timing, the browser did not play): about 9 words a second, a short rest after a sentence.
//     A click on the reply shows the rest at once. A pause, a stop or the end also show it at once.
//     The page tells the server when the whole reply was there (logs/reply_seen.jsonl), apart from
//     the server's own times, so the time of showing never mixes with the time of the model.
const REVEAL_WORD_MS = 110;
const REVEAL_SENTENCE_MS = 250;

function showWords(count) {
  reveal.shown = count;
  reveal.textNode.data = reveal.words.slice(0, count).join("");
  // a new sentence on the screen: its face (the first face is already shown)
  const faces = reveal.faces;
  if (faces) {
    let next = reveal.faceIndex;
    while (next + 1 < faces.length && faces[next + 1][0] < count) {
      next = next + 1;
    }
    if (next !== reveal.faceIndex) {
      reveal.faceIndex = next;
      wantFace(faces[next][1]);
    }
  }
  scrollDown();
}

function revealReply(message, text, turn, starts, audioUrl, faces) {
  finishReveal("cut"); // never two at once
  const words = text.match(/\S+\s*/g) || [];
  const textNode = document.createTextNode("");
  message.append(textNode);
  message.classList.add("coming");
  return new Promise(function (done) {
    reveal = {
      message: message, text: text, words: words, textNode: textNode, shown: 0, turn: turn,
      began: performance.now(), done: done, timer: null, frame: null, how: "pace",
      starts: starts && starts.length === words.length ? starts : null, audioUrl: audioUrl,
      faces: faces || null, faceIndex: 0,
    };
    message.addEventListener("click", skipReveal);
    lockInput(false); // send and mic wait
    if (reveal.starts && audioUrl && player.src === audioUrl && !player.paused) {
      reveal.how = "voice";
      followVoice();
    } else {
      nextWord();
    }
  });
}

// At the page's own pace, from the word shown now
function nextWord() {
  if (reveal === null) {
    return;
  }
  if (reveal.shown >= reveal.words.length) {
    finishReveal(reveal.how);
    return;
  }
  showWords(reveal.shown + 1);
  const last = reveal.words[reveal.shown - 1].trim();
  const bare = last.replace(/[\u0022\u00bb\u201d\u0029]+$/, ""); // without closing quotes and brackets
  const rest = /[.!?\u2026]$/.test(bare) ? REVEAL_SENTENCE_MS : 0;
  reveal.timer = setTimeout(nextWord, REVEAL_WORD_MS + rest);
}

// With the voice: show every word whose time has come; if the voice stops early (sound off, another ▶,
// the browser refused), the rest comes at the page's pace
function followVoice() {
  if (reveal === null) {
    return;
  }
  if (player.src !== reveal.audioUrl || (player.paused && !player.ended)) {
    reveal.how = "pace";
    nextWord();
    return;
  }
  const now = player.currentTime + 0.05;
  let count = reveal.shown;
  while (count < reveal.words.length && reveal.starts[count] <= now) {
    count = count + 1;
  }
  if (count !== reveal.shown) {
    showWords(count);
  }
  if (count >= reveal.words.length) {
    finishReveal("voice");
    return;
  }
  if (player.ended) {
    reveal.how = "pace";
    nextWord();
    return;
  }
  reveal.frame = requestAnimationFrame(followVoice);
}

function skipReveal() {
  finishReveal("skipped");
}

// The whole reply on the screen at once; tells the server how and when
function finishReveal(how) {
  if (reveal === null) {
    return;
  }
  const finished = reveal;
  reveal = null;
  clearTimeout(finished.timer);
  if (finished.frame !== null) {
    cancelAnimationFrame(finished.frame);
  }
  finished.textNode.data = finished.text;
  finished.message.classList.remove("coming");
  if (finished.faces && !stopped && !ended && how !== "cut") {
    wantFace(finished.faces[finished.faces.length - 1][1]); // the face that stays, after its hold
  }
  finished.message.removeEventListener("click", skipReveal);
  if (finished.turn != null) {
    const seconds = (performance.now() - finished.began) / 1000;
    askServer("/api/participant/reply-seen", { turn: finished.turn, seconds: Math.round(seconds * 100) / 100, how: how });
  }
  if (!ended) {
    lockInput(false);
  }
  finished.done();
}

start();


// 17. The microphone, for voice participants (decisions of 3 Dec 2026). Turn-taking: "Speak" records,
//     "Stop" (or 60 seconds) ends it, the server turns the words into text (on our own server, the
//     recording is not kept), the text appears in the input field, the participant may correct it
//     and sends it with "Send" as usual.
const MIC_LIMIT_SECONDS = 60;
let recorder = null;
let recordChunks = [];
let recordTimer = null;
let recordStarted = 0;

function setMicAvailable(on) {
  const possible = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
  micButton.hidden = !(on && possible);
  micHint.hidden = micButton.hidden;
  showMicState("idle");
}

function showMicState(state) {
  micButton.dataset.state = state;
  if (window.PersonaFace) {
    window.PersonaFace.setListening(state === "recording");
  }
  if (state === "recording") {
    const seconds = Math.floor((Date.now() - recordStarted) / 1000);
    micButton.textContent = t("session.mic_stop") + " · " + seconds + " s";
  } else {
    micButton.textContent = t("session.mic");
  }
  micButton.setAttribute("aria-pressed", state === "recording" ? "true" : "false");
  micButton.disabled = state === "working" || input.disabled;
}

async function startRecording() {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (problem) {
    addMessage(t("session.mic_denied"), "notice");
    scrollDown();
    return;
  }
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
  const type = types.find((candidate) => MediaRecorder.isTypeSupported(candidate)) || "";
  recorder = type ? new MediaRecorder(stream, { mimeType: type }) : new MediaRecorder(stream);
  recordChunks = [];
  recorder.ondataavailable = function (event) {
    if (event.data && event.data.size > 0) recordChunks.push(event.data);
  };
  recorder.onstop = function () {
    stream.getTracks().forEach((track) => track.stop());
    sendRecording(recorder.mimeType || type || "audio/webm");
  };
  recorder.start();
  recordStarted = Date.now();
  showMicState("recording");
  recordTimer = setInterval(function () {
    showMicState("recording");
    if (Date.now() - recordStarted >= MIC_LIMIT_SECONDS * 1000) stopRecording();
  }, 500);
}

function stopRecording() {
  clearInterval(recordTimer);
  if (recorder && recorder.state === "recording") recorder.stop();
}

async function sendRecording(type) {
  showMicState("working");
  const placeholder = input.placeholder;
  input.placeholder = t("session.mic_working");
  const blob = new Blob(recordChunks, { type: type });
  let text = null;
  try {
    const response = await fetch("/api/participant/transcribe", {
      method: "POST",
      headers: { "Content-Type": blob.type || "application/octet-stream" },
      body: blob,
    });
    if (response.ok) text = (await response.json()).text;
  } catch (problem) {
    text = null;
  }
  input.placeholder = placeholder;
  showMicState("idle");
  if (text === null) {
    addMessage(t("session.mic_failed"), "notice");
    scrollDown();
    return;
  }
  if (text.trim() === "") {
    addMessage(t("session.mic_nothing"), "notice");
    scrollDown();
    return;
  }
  // The words go into the field (after anything already typed); nothing is sent until "Send".
  // While a calibration mark is being written, they go into the mark instead (6 Dec 2026).
  const field = markField !== null && markField.isConnected ? markField : input;
  field.value = field.value.trim() ? field.value.trim() + " " + text.trim() : text.trim();
  field.dispatchEvent(new Event("input"));
  field.focus();
}

// The mark the team member is writing (calibration, calibration-marks.js): the text field of the last
// mark form that had the cursor (a new form puts it on its kind list), until the cursor goes back to the
// message field
let markField = null;
document.addEventListener("focusin", function (event) {
  const form = event.target.closest ? event.target.closest(".cal-form") : null;
  if (form !== null) {
    markField = form.querySelector(".cal-text");
  } else if (event.target === input) {
    markField = null;
  }
});

micButton.addEventListener("click", function () {
  if (recorder && recorder.state === "recording") {
    stopRecording();
  } else if (micButton.dataset.state !== "working") {
    startRecording();
  }
});

