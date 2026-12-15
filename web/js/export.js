// The «Data export» tab (decision of 5 Dec 2026): links to files the server makes at each click.
// Only for the project lead and the coordinator; anyone else is sent to My page.

(async function () {
  try {
    const response = await fetch("/api/team/me");
    if (response.status === 401) {
      window.location.href = "login.html";
      return;
    }
    const me = await response.json();
    if (!me.may_export) window.location.href = "home.html";
  } catch (trouble) {
    // no connection: the links still say what they are
  }
})();

document.querySelector(".logout").addEventListener("click", async function () {
  await fetch("/api/team/logout", { method: "POST" });
  window.location.href = "login.html";
});
