// The width of the card column on the session page and on the GENERATE page.
// A thin grip stands between the chat and the card: drag it (or use the arrow keys on it)
// and the card gets wider or narrower; the chat takes the rest. The face keeps its width.
// The chosen width is kept in this browser.

(function () {
  const page = document.querySelector(".session");
  const grip = document.querySelector(".grip");
  const cardColumn = document.querySelector(".card-column");
  if (!page || !grip || !cardColumn) {
    return;
  }
  const KEY = "cbt-card-width";
  const MIN = 220;

  function widest() {
    // The chat keeps at least 360px; the card never takes more than half of the window
    const chat = document.querySelector(".chat").getBoundingClientRect().width;
    const card = cardColumn.getBoundingClientRect().width;
    return Math.max(MIN, Math.min(window.innerWidth / 2, card + chat - 360));
  }

  function setWidth(px, remember) {
    const width = Math.round(Math.max(MIN, Math.min(px, widest())));
    page.style.setProperty("--card-width", width + "px");
    grip.setAttribute("aria-valuenow", String(width));
    if (remember) {
      try {
        window.localStorage.setItem(KEY, String(width));
      } catch (trouble) {
        // not remembered: the width still works on this page
      }
    }
  }

  try {
    const kept = Number(window.localStorage.getItem(KEY));
    if (kept > 0) {
      setWidth(kept, false);
    }
  } catch (trouble) {
    // nothing kept
  }

  grip.addEventListener("pointerdown", function (event) {
    event.preventDefault();
    grip.setPointerCapture(event.pointerId);
    page.classList.add("resizing");
    const right = cardColumn.getBoundingClientRect().right;
    function move(e) {
      setWidth(right - e.clientX - grip.offsetWidth / 2, false);
    }
    function stop(e) {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", stop);
      grip.removeEventListener("pointercancel", stop);
      page.classList.remove("resizing");
      setWidth(cardColumn.getBoundingClientRect().width, true);
    }
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", stop);
    grip.addEventListener("pointercancel", stop);
  });

  // The keyboard: left makes the card wider (the grip moves left), right makes it narrower
  grip.addEventListener("keydown", function (event) {
    const now = cardColumn.getBoundingClientRect().width;
    if (event.key === "ArrowLeft") {
      setWidth(now + 24, true);
      event.preventDefault();
    } else if (event.key === "ArrowRight") {
      setWidth(now - 24, true);
      event.preventDefault();
    }
  });
})();
