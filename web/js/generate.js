// The page of a GENERATE task: a team member plays the client, the model answers,
// and at the end the conversation is saved and the task is marked as done.
//
// Plan:
// 1. Find the parts of the page.
// 2. The bottom row: one function decides what is shown there.
// 3. The messages: add one, lock the input while the model answers.
// 4. sendMessage: send what the client says, show the model's reply.
// 5. Ending: "End conversation" -> a question -> saved.
// 6. Start: ask the server for my task (the next one, or the one I am in the middle of).

// What the page says when the server gave no reply. It is not the model speaking.
const NO_REPLY_NOTICE = "Something went wrong, and your message was not answered. You can send it again.";

// 1. Find the parts of the page
const list = document.querySelector(".messages");
const typing = document.querySelector(".typing");
const startNote = document.querySelector(".start-note");
const taskTitle = document.querySelector(".task-title");
const taskPlace = document.querySelector(".task-place");
const cardText = document.querySelector(".card-text");
const taskLine = document.querySelector(".task-line");
const inputRow = document.querySelector(".input-row");
const input = document.querySelector(".input");
const sendButton = document.querySelector(".send");
const endButton = document.querySelector(".end");
const endConfirm = document.querySelector(".end-confirm");
const endYes = document.querySelector(".end-yes");
const endNo = document.querySelector(".end-no");
const endedPanel = document.querySelector(".ended");
const nextTask = document.querySelector(".next-task");

// The state of the page
let open = false;         // a task is open: the input field can be used
let askingToEnd = false;  // the question "End this conversation?" is on the screen
let ended = false;        // the conversation is saved; nothing is sent any more

// 2. The bottom row shows one thing at a time
function refreshBottom() {
  inputRow.hidden = true;
  endConfirm.hidden = true;
  endedPanel.hidden = true;

  if (ended) {
    endedPanel.hidden = false;
  } else if (askingToEnd) {
    endConfirm.hidden = false;
  } else if (open) {
    inputRow.hidden = false;
  }
}

// Keep the newest message in view
function scrollDown() {
  list.scrollTop = list.scrollHeight;
}

// 3. Make a new message and put it at the end of the list.
// who is "mine" (the team member, as the client), "theirs" (the model) or "notice" (the page itself).
function addMessage(text, who) {
  const message = document.createElement("p");
  message.className = "message bubble";
  if (who === "mine") {
    message.classList.add("mine");
  }
  if (who === "notice") {
    message.className = "notice";
  }
  message.textContent = text; // what was typed stays text and never turns into code on the page
  list.append(message);
  return message;
}

function lockInput(locked) {
  input.disabled = locked;
  sendButton.disabled = locked;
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

// 4. Send what the client says and wait for the model's reply
async function sendMessage() {
  const text = input.value.trim();
  if (text === "" || ended || !open) {
    return;
  }

  startNote.hidden = true;
  addMessage(text, "mine");
  input.value = "";
  input.style.height = "auto";
  lockInput(true);

  list.append(typing); // the dots go to the end of the list
  typing.hidden = false;
  scrollDown();

  const answer = await askServer("/api/team/task/message", { text: text });
  typing.hidden = true;

  if (answer !== null && answer.result === "ok") {
    addMessage(answer.reply, "theirs");
    endButton.hidden = false; // now there is something to save
  } else {
    addMessage(NO_REPLY_NOTICE, "notice");
  }
  scrollDown();
  lockInput(false);
  input.focus();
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
  if (window.PersonaFace) {
    window.PersonaFace.userTyped(); // the face nods while the client writes, as on the session page
  }
});

// 5. Ending
endButton.addEventListener("click", function () {
  if (ended || input.disabled) {
    return; // not while the model is answering
  }
  askingToEnd = true;
  refreshBottom();
  endNo.focus();
});

endNo.addEventListener("click", function () {
  askingToEnd = false;
  refreshBottom();
});

// "Yes, end": the server saves the transcript and marks the task as done
endYes.addEventListener("click", async function () {
  const answer = await askServer("/api/team/task/end", {});
  askingToEnd = false;
  if (answer !== null && answer.result === "ended") {
    ended = true;
    endButton.hidden = true;
    nextTask.hidden = !answer.more; // "Next task" only if there is one
    nextTask.href = answer.next_page || "generate.html";
  } else {
    addMessage("The conversation could not be saved just now. Please try again.", "notice");
    scrollDown();
  }
  refreshBottom();
});

// 6. Start: ask the server for my task
async function start() {
  const response = await fetch("/api/team/task/start", { method: "POST" }).catch(function () {
    return null;
  });

  if (response === null) {
    addMessage("No connection to the server.", "notice");
    return;
  }
  if (response.status === 401) {
    window.location.href = "login.html"; // not logged in
    return;
  }

  const task = await response.json();
  if (task.result !== "ok") {
    // no_task: everything is done. other_page: the next task is not a conversation. error: it could not open.
    const reasons = {
      no_task: "You have no open task.",
      other_page: "Your next task is not a conversation. Please open it from your page.",
      not_yet: "This task cannot be opened yet: it " + task.when + ".",
    };
    addMessage(reasons[task.result] || "This task could not be opened. Please tell the project lead.", "notice");
    return;
  }

  const place = "Task " + task.number + " of " + task.total;
  if (task.persona) {
    // A conversation with a persona: the face and the name, as the participant would see them.
    // The task is named above the card instead.
    document.querySelector(".session").classList.remove("no-face");
    document.querySelector(".face-column").hidden = false;
    if (task.avatar && window.PersonaFace) {
      window.PersonaFace.start(document.querySelector(".face-canvas"), task.avatar);
    }
    taskTitle.textContent = task.persona;
    taskPlace.textContent = "artificial intelligence";
    taskLine.textContent = task.label + " · " + place;
    taskLine.hidden = false;
  } else {
    // REF and TRAINING: no persona, no face
    taskTitle.textContent = task.label;
    taskPlace.textContent = place;
  }
  cardText.textContent = task.card === "" ? "This task has no card." : task.card;

  // A task that was left in the middle comes back with what was said so far
  for (const turn of task.turns) {
    addMessage(turn.text, turn.who === "me" ? "mine" : "theirs");
  }
  startNote.hidden = task.turns.length > 0;
  endButton.hidden = task.turns.length === 0;

  open = true;
  refreshBottom();
  scrollDown();
  input.focus();
}

start();
