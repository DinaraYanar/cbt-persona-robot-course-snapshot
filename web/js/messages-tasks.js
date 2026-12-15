// Messages → Tasks (13 Dec 2026): tasks someone asks me to take, and the answers to my own requests (js/inbox-parts.js).
async function refresh() {
  if (Inbox.writing) return; // a reason is being written: do not wipe it
  let home;
  try {
    const response = await fetch("/api/team/home");
    if (response.status === 401) { window.location.href = "login.html"; return; }
    home = await response.json();
  } catch (trouble) {
    return;
  }
  drawOffers(home.task_offers || [], home.my_transfers || []);
  document.querySelector(".offers-block").hidden = false; // the page is about them: always shown
  document.querySelector(".offers-empty").hidden = (home.task_offers || []).length > 0;
  document.querySelector(".answers-empty").hidden = (home.my_transfers || []).length > 0;
}

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});

refresh();
setInterval(refresh, 10000);
