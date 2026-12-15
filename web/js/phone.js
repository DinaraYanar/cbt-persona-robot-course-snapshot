// The session page on a phone (Dinara, 12 Dec 2026, after Binura's and Matilda's sessions on phones): laid out
// like a messenger's conversation. Only on a narrow screen (max-width 640px); on a computer nothing changes.
// 1. The bar at the top: the persona's name and «Talk to a human» stay in view; «End conversation», «Sound off»,
//    «Report a problem» and «Technical help» go into a menu behind «⋯» (its items press the real buttons).
// 2. The face: a small floating window, as in a video call. Drag it to another corner; a tap makes it bigger
//    or smaller. The corner and the size are remembered in this browser.
// 3. The role card: a floating panel under the bar. It is open while the person reads it; it folds after the
//    first message (session.js), and the «Role card» button above the input field opens it again.
(function () {
  const phone = window.matchMedia("(max-width: 640px)");
  const header = document.querySelector(".persona");
  const actions = document.querySelector(".persona-actions");
  const faceColumn = document.querySelector(".face-column");
  const card = document.querySelector(".card");
  const bottom = document.querySelector(".bottom");
  if (!header || !actions || !faceColumn || !card || !bottom) return;

  function say(key, fallback) {
    try {
      const text = t(key);
      return text && text !== key ? text : fallback;
    } catch (problem) {
      return fallback;
    }
  }

  function remember(key, value) {
    try { localStorage.setItem(key, value); } catch (problem) { /* not remembered: it still works */ }
  }

  function recall(key) {
    try { return localStorage.getItem(key); } catch (problem) { return null; }
  }

  // 1. The menu behind «⋯»
  const menuButton = document.createElement("button");
  menuButton.type = "button";
  menuButton.className = "quiet-button phone-menu-button";
  menuButton.textContent = "⋯";
  menuButton.setAttribute("aria-haspopup", "true");
  menuButton.setAttribute("aria-expanded", "false");
  menuButton.setAttribute("aria-label", say("session.menu", "More"));
  const menu = document.createElement("div");
  menu.className = "phone-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;
  actions.append(menuButton);
  header.append(menu);

  // The real buttons the menu presses; a hidden one (no voice: no «Sound off») is left out
  const MENU_ITEMS = [".persona-actions .sound", ".persona-actions .end", ".support-button.support-fixed", ".report-button.report-fixed"];

  function openMenu() {
    menu.replaceChildren();
    for (const selector of MENU_ITEMS) {
      const real = document.querySelector(selector);
      if (!real || real.hidden || real.disabled) continue;
      const item = document.createElement("button");
      item.type = "button";
      item.className = "phone-menu-item";
      item.setAttribute("role", "menuitem");
      item.textContent = real.textContent.trim();
      item.addEventListener("click", function () {
        closeMenu();
        real.click();
      });
      menu.append(item);
    }
    menu.hidden = false;
    menuButton.setAttribute("aria-expanded", "true");
  }

  function closeMenu() {
    menu.hidden = true;
    menuButton.setAttribute("aria-expanded", "false");
  }

  menuButton.addEventListener("click", function (event) {
    event.stopPropagation();
    if (menu.hidden) openMenu(); else closeMenu();
  });
  document.addEventListener("click", function (event) {
    if (!menu.hidden && !menu.contains(event.target)) closeMenu();
  });

  // 2. The face as a floating window
  const CORNERS = ["tr", "tl", "br", "bl"];
  let corner = CORNERS.includes(recall("cbt-face-corner")) ? recall("cbt-face-corner") : "tr";
  faceColumn.classList.toggle("pip-big", recall("cbt-face-big") === "yes");

  function area() {
    // between the bar at the top (and the card panel, if it is open) and the bottom with the input field
    const top = header.getBoundingClientRect().bottom + 8;
    const end = bottom.getBoundingClientRect().top - 8;
    return { top: top, end: Math.max(end, top + faceColumn.offsetHeight) };
  }

  function placeFace() {
    if (!phone.matches) {
      faceColumn.style.left = "";
      faceColumn.style.top = "";
      return;
    }
    const size = faceColumn.offsetWidth || 96;
    const room = area();
    faceColumn.style.left = (corner.endsWith("l") ? 8 : window.innerWidth - size - 8) + "px";
    faceColumn.style.top = (corner.startsWith("t") ? room.top : room.end - size) + "px";
    document.documentElement.style.setProperty("--phone-bar-bottom", header.getBoundingClientRect().bottom + "px");
  }

  let drag = null;
  faceColumn.addEventListener("pointerdown", function (event) {
    if (!phone.matches) return;
    drag = { x: event.clientX, y: event.clientY, left: faceColumn.offsetLeft, top: faceColumn.offsetTop, moved: false };
    faceColumn.setPointerCapture(event.pointerId);
  });
  faceColumn.addEventListener("pointermove", function (event) {
    if (!drag) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 6) drag.moved = true;
    if (drag.moved) {
      faceColumn.style.left = drag.left + dx + "px";
      faceColumn.style.top = drag.top + dy + "px";
    }
  });
  faceColumn.addEventListener("pointerup", function () {
    if (!drag) return;
    if (drag.moved) {
      // to the nearest corner
      const box = faceColumn.getBoundingClientRect();
      const room = area();
      const vertical = box.top + box.height / 2 < (room.top + room.end) / 2 ? "t" : "b";
      const side = box.left + box.width / 2 < window.innerWidth / 2 ? "l" : "r";
      corner = vertical + side;
      remember("cbt-face-corner", corner);
    } else {
      faceColumn.classList.toggle("pip-big");
      remember("cbt-face-big", faceColumn.classList.contains("pip-big") ? "yes" : "no");
    }
    drag = null;
    placeFace();
  });
  faceColumn.addEventListener("pointercancel", function () { drag = null; placeFace(); });

  // 3. The card: the button that opens it again
  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "quiet-button card-chip";
  chip.hidden = true;
  bottom.prepend(chip);

  function showChip() {
    const eyebrow = card.querySelector(".eyebrow");
    chip.textContent = eyebrow ? eyebrow.textContent.trim() : "Role card";
    // in the session's language, known only once the page has asked the server (later than this script)
    fold.textContent = say("session.card_fold", "Hide the card") + " ▴";
    menuButton.setAttribute("aria-label", say("session.menu", "More"));
    chip.hidden = !phone.matches || card.hidden || !card.classList.contains("closed");
    placeFace();
  }

  chip.addEventListener("click", function () {
    card.classList.remove("closed");
    card.scrollTop = 0;
  });

  // A plain button to fold it (12 Dec 2026: on an iPhone the tap on the title did not fold it); it stays at the
  // bottom of the open card. The title is a button for the phone's screen reader and Safari too.
  const fold = document.createElement("button");
  fold.type = "button";
  fold.className = "quiet-button card-fold";
  fold.textContent = say("session.card_fold", "Hide the card") + " ▴";
  fold.addEventListener("click", function (event) {
    event.stopPropagation();
    card.classList.add("closed");
  });
  card.append(fold);
  const title = card.querySelector(".eyebrow");
  if (title) {
    title.setAttribute("role", "button");
    title.setAttribute("tabindex", "0");
  }
  new MutationObserver(showChip).observe(card, { attributes: true, attributeFilter: ["class", "hidden"] });

  // Keep everything in place when the screen turns, the keyboard opens or the bottom changes
  window.addEventListener("resize", placeFace);
  if (window.ResizeObserver) {
    const watch = new ResizeObserver(placeFace);
    watch.observe(bottom);
    watch.observe(header);
  }
  phone.addEventListener("change", function () { closeMenu(); showChip(); });
  showChip();
  placeFace();
})();
