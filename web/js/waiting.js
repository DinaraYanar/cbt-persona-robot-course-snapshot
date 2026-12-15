// Waiting to be let in: used by the login page and «My sessions» (both open the same door, see
// _door in server/main.py). Asks the server every 2 seconds; when a team member has pressed
// «Supervise», the session page opens.

function waitToBeLetIn() {
  const timer = setInterval(async function () {
    try {
      const response = await fetch("/api/participant/status");
      const answer = await response.json();
      if (answer.state === "admitted") {
        clearInterval(timer); // stop asking
        window.location.href = "session.html";
      }
    } catch (problem) {
      // The connection dropped for a moment: keep waiting, the next try may work.
    }
  }, 2000);
}
