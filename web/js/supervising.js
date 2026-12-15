// The Sessions sub-tabs (11 Dec 2026): while one is open, the team member's sessions stay supervised. The page tells
// the server so every 3 seconds, from a worker (js/here-worker.js, 13 Dec 2026: a hidden tab's own timers are slowed
// to once a minute, longer than the 30 s before a session counts as unwatched); without workers, from the page.
// For someone who may not supervise the server answers 403 and nothing happens.
(function () {
  try {
    new Worker("js/here-worker.js");
    return;
  } catch (trouble) {
    // no workers here: the page asks itself
  }
  const EVERY = 3000;
  function here() {
    fetch("/api/team/here").catch(function () {});
  }
  here();
  setInterval(here, EVERY);
})();
