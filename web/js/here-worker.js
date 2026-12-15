// «I am here» every 3 seconds from a worker (13 Dec 2026): a browser slows the timers of a tab that has been hidden
// for 5 minutes to once a minute, but not a dedicated worker's. With 30 s before a session counts as unwatched,
// the Sessions pages tell the server from here. Same origin: the team's cookie goes with it.
function here() {
  fetch("/api/team/here", { credentials: "same-origin" }).catch(function () {
    // no connection: the page itself shows it
  });
}
here();
setInterval(here, 3000);
