// The eye in every password field: one press shows the password while you type, the next hides it again.
// Used on the login page (the team's password) and on "my page" (changing the password).
// The button is a real button (keyboard, screen readers) and says what it will do.

(function () {
  const EYE_OPEN =
    '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" ' +
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M1.5 12s3.8-7 10.5-7 10.5 7 10.5 7-3.8 7-10.5 7S1.5 12 1.5 12z"/><circle cx="12" cy="12" r="3.2"/></svg>';
  const EYE_SHUT = EYE_OPEN.replace("</svg>", '<path d="M3 3l18 18"/></svg>');

  // The words: from the page's languages when it has them (login page), else English
  function say(key, english) {
    if (typeof t === "function") {
      const text = t(key);
      if (text && text !== key) {
        return text;
      }
    }
    return english;
  }

  function addEye(input) {
    const wrap = document.createElement("span");
    wrap.className = "password-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.append(input);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "password-eye";
    wrap.append(button);

    function draw() {
      const shown = input.type === "text";
      button.innerHTML = shown ? EYE_SHUT : EYE_OPEN;
      button.setAttribute("aria-pressed", String(shown));
      button.setAttribute("aria-label", shown
        ? say("login.hide_password", "Hide the password")
        : say("login.show_password", "Show the password"));
    }

    button.addEventListener("click", function () {
      input.type = input.type === "password" ? "text" : "password";
      draw();
      input.focus();
    });
    // A form that is sent or closed hides the password again
    const form = input.form;
    if (form) {
      form.addEventListener("submit", function () {
        input.type = "password";
        draw();
      });
      form.addEventListener("reset", function () {
        input.type = "password";
        draw();
      });
    }
    document.addEventListener("languagechange", draw);
    draw();
  }

  for (const input of document.querySelectorAll('input[type="password"]')) {
    addEye(input);
  }
})();
