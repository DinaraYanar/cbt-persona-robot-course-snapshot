// The «i» next to a heading (Dinara, 11 Dec 2026): what this part of the page is for, in two or three lines.
// A heading with data-info="..." gets a small round «i» button after its text. The explanation shows
// when the pointer is over the button, when the button has the keyboard focus, and after a tap (phones).
// Escape or a tap elsewhere hides it. Inside a <summary> the button does not open or close the fold.
(function () {
  "use strict";

  let open = null; // the explanation that was opened with a tap or a click

  function close() {
    if (open !== null) {
      open.button.setAttribute("aria-expanded", "false");
      open.tip.hidden = true;
      open = null;
    }
  }

  function add(heading, number) {
    const text = heading.getAttribute("data-info");
    if (!text || heading.querySelector(".info-button")) return;
    const wrap = document.createElement("span");
    wrap.className = "info";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "info-button";
    button.textContent = "i";
    const name = (heading.firstChild && heading.firstChild.textContent || heading.textContent).trim();
    button.setAttribute("aria-label", "About: " + name);
    button.setAttribute("aria-expanded", "false");
    const tip = document.createElement("span");
    tip.className = "info-tip";
    tip.id = "info-tip-" + number;
    tip.setAttribute("role", "tooltip");
    tip.textContent = text;
    tip.hidden = true;
    button.setAttribute("aria-describedby", tip.id);
    wrap.append(button, tip);
    heading.append(wrap);

    const item = { button: button, tip: tip };
    const show = function () { tip.hidden = false; };
    const hide = function () { if (open !== item) tip.hidden = true; };
    wrap.addEventListener("mouseenter", show);
    wrap.addEventListener("mouseleave", hide);
    button.addEventListener("focus", show);
    button.addEventListener("blur", hide);
    button.addEventListener("click", function (event) {
      event.preventDefault();   // inside a <summary>: do not open or close the fold
      event.stopPropagation();
      if (open === item) {
        close();
        return;
      }
      close();
      open = item;
      button.setAttribute("aria-expanded", "true");
      tip.hidden = false;
    });
  }

  function start() {
    document.querySelectorAll("[data-info]").forEach(add);
  }

  document.addEventListener("click", function (event) {
    if (open !== null && !open.button.parentNode.contains(event.target)) close();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") close();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
