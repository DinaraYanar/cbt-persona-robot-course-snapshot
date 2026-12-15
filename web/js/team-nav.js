// The menu of the team pages (decision of 3 Dec 2026): the same links in the same order on every page,
// shown by role, with the number of open problems. Loaded first on every team page (<body class="team-page">).
//
// Each link keeps its old class (sessions-link, ...): home.js still shows and hides them the old way.
// The role is remembered for this browser session, so the links do not appear and vanish on every page.

(function () {
  const LINKS = [
    { href: "home.html", label: "My page", className: "home-link", show: "all" },
    // One inbox (13 Dec 2026): Problems and Support are its sub-tabs; the number is what waits for this person
    { href: "messages.html", label: "Messages", className: "messages-link", show: "all" },
    { href: "team.html", label: "Sessions", className: "sessions-link", show: "supervise" },
    { href: "participants.html", label: "Participants", className: "participants-link", show: "supervise" },
    { href: "study-plan.html", label: "Study plan", className: "plan-link", show: "plan" }, // lead, coordinator (11 Dec 2026)
    { href: "tasks-mine.html", label: "Tasks", className: "tasks-link", show: "all" }, // My tasks first (13 Dec 2026)
    { href: "sandbox.html", label: "Sandbox", className: "sandbox-link", show: "supervise" },
    // One item for both kinds of notes (11 Dec 2026): Ratings (CTRS) and Calibration are its sub-tabs
    { href: "notes.html", label: "Transcript notes", className: "notes-link", show: "transcript_notes" },
    { href: "progress.html", label: "Progress", className: "progress-link", show: "progress" },
    { href: "export.html", label: "Data export", className: "export-link", show: "export" },
    { href: "applications.html", label: "Applications", className: "apps-link", show: "admin" },
    // Everyone in the team, and what can be done for each (14 Dec 2026): the lead and those who assign tasks
    { href: "people.html", label: "Team", className: "people-link", show: "people" },
  ];
  const ROLE_KEY = "cbt-team-me"; // {role, display_name, may_supervise} of this browser session

  const nav = document.querySelector(".top-links");
  if (nav === null) {
    return;
  }
  const here = location.pathname.split("/").pop() || "home.html";
  // A page that is a sub-tab of another (11 Dec 2026): Schedule and Availability are part of Sessions
  const PART_OF = { "schedule.html": "team.html", "availability.html": "team.html", "calendar.html": "team.html",
    "requests.html": "team.html", "flags.html": "team.html", "calibration.html": "notes.html",
    "messages-tasks.html": "messages.html", "messages-supervise.html": "messages.html", "problems.html": "messages.html",
    "support.html": "messages.html", "tasks.html": "tasks-mine.html" };
  const current = PART_OF[here] || here;

  function remembered() {
    try {
      return JSON.parse(sessionStorage.getItem(ROLE_KEY) || "null");
    } catch (trouble) {
      return null;
    }
  }

  function remember(me) {
    try {
      sessionStorage.setItem(ROLE_KEY, JSON.stringify(me));
    } catch (trouble) {
      // private window or storage off: the links simply wait for the server
    }
  }

  function allowed(link, me) {
    if (link.show === "all") return true;
    if (me === null) return false;
    if (link.show === "admin") return me.role === "ADMIN";
    if (link.show === "notes") return me.rating_notes === true;
    if (link.show === "transcript_notes") return me.rating_notes === true || me.may_supervise === true;
    if (link.show === "plan") return me.may_plan === true;
    if (link.show === "people") return me.may_people === true;
    if (link.show === "export") return me.may_export === true; // lead and coordinator (5 Dec)
    if (link.show === "progress") return me.may_progress === true; // lead, coordinator, reference rater (5 Dec) // lead, coordinator, CTRS trainers (5 Dec)
    return me.may_supervise === true;
  }

  // 1. The links, at once (from the remembered role, if there is one)
  const anchors = {};
  nav.replaceChildren();
  for (const link of LINKS) {
    const a = document.createElement("a");
    a.className = "pill " + link.className + (link.href === current ? " pill-current" : "");
    a.href = link.href;
    a.textContent = link.label;
    if (link.href === current) {
      a.setAttribute("aria-current", "page");
    }
    if (link.href === "messages.html") {
      const count = document.createElement("span");
      count.className = "nav-count";
      count.hidden = true;
      a.append(count);
    }
    anchors[link.href] = a;
    nav.append(a);
  }

  function draw(me) {
    for (const link of LINKS) {
      // the page that is open is always shown (someone who opened it by its address sees where they are)
      anchors[link.href].hidden = !(allowed(link, me) || link.href === current);
    }
    // «Transcript notes» opens the sub-tab this person may see: Ratings (CTRS), else Calibration
    anchors["notes.html"].href = me !== null && me.rating_notes !== true ? "calibration.html" : "notes.html";
    // Sub-tabs for some readers only (data-needs): hidden for the others
    for (const element of document.querySelectorAll("[data-needs]")) {
      const needs = element.getAttribute("data-needs");
      element.hidden = me === null ? false
        : needs === "rating_notes" ? me.rating_notes !== true : needs === "supervise" ? me.may_supervise !== true
        : needs === "admin" ? me.role !== "ADMIN" : false;
    }
    const who = document.querySelector(".site-top .team-who");
    if (me !== null) {
      let line = who;
      if (line === null) {
        line = document.createElement("span");
        line.className = "team-who";
        const right = document.querySelector(".site-top .top-right");
        if (right !== null) right.prepend(line);
      }
      line.textContent = me.display_name + " · " + me.role;
    }
  }

  draw(remembered());

  // Schedule: one sub-tab, two views (13 Dec 2026). The view open now is remembered; «Schedule» opens it next time.
  const VIEW_KEY = "cbt-schedule-view";
  try {
    if (here === "schedule.html") localStorage.setItem(VIEW_KEY, "list");
    if (here === "calendar.html") localStorage.setItem(VIEW_KEY, "calendar");
    if (localStorage.getItem(VIEW_KEY) === "calendar") {
      for (const link of document.querySelectorAll("a.schedule-subtab")) link.href = "calendar.html";
    }
  } catch (trouble) {
    // storage off: «Schedule» opens the list
  }

  // 2. The server says who this is (and the browser session remembers it for the next page)
  async function check() {
    try {
      const response = await fetch("/api/team/me");
      if (!response.ok) return;
      const me = await response.json();
      const keep = { role: me.role, display_name: me.display_name, may_supervise: me.may_supervise,
                     rating_notes: me.rating_notes, may_export: me.may_export,
                     may_progress: me.may_progress, may_plan: me.may_plan, may_people: me.may_people };
      remember(keep);
      draw(keep);
      countMessages();
    } catch (trouble) {
      // no connection: the page itself says so
    }
  }

  // 3. The number of things that wait for this person next to «Messages», every minute (13 Dec 2026)
  async function countMessages() {
    const count = anchors["messages.html"].querySelector(".nav-count");
    try {
      const response = await fetch("/api/team/messages");
      if (!response.ok) return;
      const open = (await response.json()).count;
      count.textContent = String(open);
      count.hidden = open === 0;
      const tab = document.querySelector(".inbox-tab-count");
      if (tab) tab.textContent = open ? "(" + open + ")" : "";
    } catch (trouble) {
      // try again next time
    }
  }

  // Log out: forget the remembered role too (the next person at this computer may be someone else)
  document.addEventListener("click", function (event) {
    if (event.target.closest(".logout")) {
      try {
        sessionStorage.removeItem(ROLE_KEY);
      } catch (trouble) {
        // nothing to forget
      }
    }
  }, true);

  check();
  setInterval(function () {
    const me = remembered();
    if (me !== null) countMessages();
  }, 60000);
})();
