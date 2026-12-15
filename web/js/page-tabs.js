// Sub-tabs inside one page (Dinara, 13 Dec 2026: «в study plan и остальных тоже лучше сделать подвкладки»; Progress
// «как в transcript notes»). A bar <div class="subtabs local-tabs"> holds <button class="subtab" data-tab="x"> (and
// may hold plain links to other pages); every element with data-panel="x" belongs to that tab. Only the chosen tab's
// panels are shown (the class «tab-off», so a page's own «hidden» keeps working). A tab whose panels are all hidden
// (nothing for this person, or nothing yet) hides its button. The choice is kept in the address (#x).
(function () {
  const bar = document.querySelector(".subtabs.local-tabs");
  if (bar === null) return;
  const buttons = Array.from(bar.querySelectorAll("button.subtab[data-tab]"));
  const panels = Array.from(document.querySelectorAll("[data-panel]"));
  let current = null;
  let preferred = null;   // the tab asked for (the address, else the first one): opened as soon as it has something
  let clicked = false;    // after a click, the person's choice stays

  function panelsOf(name) {
    return panels.filter(function (panel) { return panel.dataset.panel === name; });
  }

  function usable(button) {
    // a tab with at least one panel that the page shows (its own «hidden» off)
    return !button.dataset.needsData || panelsOf(button.dataset.tab).some(function (panel) { return !panel.hidden; });
  }

  function show(name, keep) {
    current = name;
    for (const button of buttons) {
      const on = button.dataset.tab === name;
      button.classList.toggle("pill-current", on);
      button.setAttribute("aria-selected", on ? "true" : "false");
    }
    for (const panel of panels) panel.classList.toggle("tab-off", panel.dataset.panel !== name);
    if (!keep) history.replaceState(null, "", "#" + name);
  }

  function tidy() {
    for (const button of buttons) {
      const hide = !usable(button);
      if (button.hidden !== hide) button.hidden = hide; // only a real change (the watcher sees every write)
    }
    const wish = buttons.find(function (button) { return button.dataset.tab === preferred; });
    if (!clicked && wish && !wish.hidden && current !== preferred) {
      show(preferred, true);
      return;
    }
    const here = buttons.find(function (button) { return button.dataset.tab === current; });
    if (here === undefined || here.hidden) {
      const first = buttons.find(function (button) { return !button.hidden; });
      if (first) show(first.dataset.tab, true);
    }
  }

  for (const button of buttons) {
    button.type = "button";
    button.setAttribute("role", "tab");
    button.addEventListener("click", function () { clicked = true; show(button.dataset.tab); });
  }
  const wanted = location.hash.slice(1);
  const start = buttons.find(function (button) { return button.dataset.tab === wanted; }) || buttons[0];
  preferred = start.dataset.tab;
  show(start.dataset.tab, true);
  // the page fills itself from the server: watch its panels appear and vanish
  new MutationObserver(tidy).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
  tidy();
})();
