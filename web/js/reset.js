// «Forgot your password?» (Dinara, 13 Dec 2026; server/password_reset.py).
// Without ?token: ask for the address; the answer is always the same («if this address belongs to an account …»).
// With the token from the letter: check it, then the new password twice; then «Done», or «This link does not work».
const token = new URLSearchParams(location.search).get("token") || "";
const steps = { ask: document.querySelector(".step-ask"), fresh: document.querySelector(".step-new"),
  done: document.querySelector(".step-done"), expired: document.querySelector(".step-expired") };

function show(name) {
  for (const key in steps) steps[key].hidden = key !== name;
}

async function postJson(address, body) {
  try {
    const response = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await response.json();
  } catch (trouble) {
    return { result: "no_connection" };
  }
}

document.querySelector(".ask-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const field = document.querySelector("#reset-email");
  const error = document.querySelector(".ask-error");
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(field.value.trim())) {
    error.textContent = "This does not look like an e-mail address.";
    error.hidden = false;
    return;
  }
  error.hidden = true;
  const answer = await postJson("/api/team/password/forgot", { email: field.value.trim() });
  if (answer.result === "no_connection") {
    error.textContent = "No connection. Please try again.";
    error.hidden = false;
    return;
  }
  document.querySelector(".ask-form").hidden = true;
  document.querySelector(".ask-sent").hidden = false;
});

const NEW_ERRORS = { weak_password: "At least 8 characters, please.", passwords_differ: "The two passwords are not the same.",
  no_connection: "No connection. Please try again." };

document.querySelector(".new-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const error = document.querySelector(".new-error");
  const answer = await postJson("/api/team/password/reset", { token: token,
    password: document.querySelector("#new-password").value, confirm: document.querySelector("#new-password2").value });
  if (answer.result === "changed") { show("done"); return; }
  if (answer.result === "expired") { show("expired"); return; }
  error.textContent = NEW_ERRORS[answer.result] || "That did not work (" + answer.result + ").";
  error.hidden = false;
});

async function start() {
  if (!token) { show("ask"); return; }
  try {
    const response = await fetch("/api/team/password/reset?token=" + encodeURIComponent(token));
    const answer = await response.json();
    show(answer.result === "ok" ? "fresh" : "expired");
  } catch (trouble) {
    show("expired");
  }
}
start();
