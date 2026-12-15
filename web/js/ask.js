// A question or a notice in a window of the site's own style (13 Dec 2026: «Мне не очень нравится всплывающее окно
// браузера»), instead of the browser's confirm() and alert(). Like «Turn on alerts?» and the note on a flag.
//   await ask("Supervise anyway?", "This participant speaks RU, which is not on your list.", "Supervise", "Cancel")
//     → true or false;  tell("Not saved", "…") → a notice with OK.
// It brings its own few styles (the colours of css/tokens.css), so it looks the same on every page.
(function () {
  const STYLE = `
.ask-dialog { max-width: 32em; padding: 24px 36px; border: 1px solid var(--line, #E2D8D4);
  border-top: 8px solid var(--turquoise, #3FA7A0); border-radius: 14px; background: var(--surface-raised, #fff);
  color: var(--ink, #2B2B2E); font-family: var(--font-sans, sans-serif); font-size: 17px; line-height: 1.5; }
.ask-dialog::backdrop { background: rgba(43, 43, 46, 0.45); }
.ask-dialog h2 { margin: 0 0 12px; font-family: var(--font-display, serif); font-size: 22px; }
.ask-dialog p { margin: 0 0 8px; }
.ask-buttons { display: flex; flex-wrap: wrap; gap: 16px; margin-top: 16px; }
.ask-yes { padding: 8px 24px; border: 0; border-radius: 10px; background: var(--teal, #0F3D3E); color: #fff;
  font: inherit; font-weight: 600; cursor: pointer; }
.ask-no { padding: 8px 24px; border: 1px solid var(--ink-muted, #6B6B70); border-radius: 10px; background: transparent;
  color: var(--ink-muted, #6B6B70); font: inherit; cursor: pointer; }`;

  function addStyle() {
    if (document.querySelector("style[data-ask]")) return;
    const style = document.createElement("style");
    style.dataset.ask = "1";
    style.textContent = STYLE;
    document.head.append(style);
  }

  function open(title, text, yesLabel, noLabel) {
    addStyle();
    return new Promise(function (resolve) {
      const dialog = document.createElement("dialog");
      dialog.className = "ask-dialog";
      const heading = document.createElement("h2");
      heading.textContent = title;
      dialog.append(heading);
      for (const line of String(text || "").split("\n")) {
        if (!line.trim()) continue;
        const p = document.createElement("p");
        p.textContent = line;
        dialog.append(p);
      }
      const buttons = document.createElement("div");
      buttons.className = "ask-buttons";
      const yes = document.createElement("button");
      yes.type = "button";
      yes.className = "ask-yes";
      yes.textContent = yesLabel || "OK";
      buttons.append(yes);
      let answer = false;
      if (noLabel) {
        const no = document.createElement("button");
        no.type = "button";
        no.className = "ask-no";
        no.textContent = noLabel;
        no.addEventListener("click", function () { dialog.close(); });
        buttons.append(no);
      }
      yes.addEventListener("click", function () { answer = true; dialog.close(); });
      dialog.append(buttons);
      dialog.addEventListener("close", function () { dialog.remove(); resolve(answer); });
      document.body.append(dialog);
      dialog.showModal();
      yes.focus();
    });
  }

  window.ask = function (title, text, yesLabel, noLabel) { return open(title, text, yesLabel || "Yes", noLabel || "Cancel"); };
  window.tell = function (title, text) { return open(title, text, "OK", ""); };
})();
