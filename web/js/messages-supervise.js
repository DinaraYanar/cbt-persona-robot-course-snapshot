// Messages → Supervise (13 Dec 2026): booked sessions without a supervisor and times participants asked for, in my
// languages (js/inbox-parts.js; the same as on My page before).
async function refresh() {
  if (Inbox.writing) return;
  let home;
  try {
    const response = await fetch("/api/team/home");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    home = await response.json();
  } catch (trouble) {
    return;
  }
  if (!home.can_supervise) { window.location.href = "messages.html"; return; }
  const slots = home.need_supervisor || [];
  const asked = home.time_requests || [];
  drawVolunteer(slots);
  drawRequests(asked, home.may_decline_requests === true);
  document.querySelector(".supervise-empty").hidden = slots.length + asked.length > 0;
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 10000);
