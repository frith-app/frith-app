// The offline page (offline.html, served by sw.js when a page can't load): try again now and then, and
// load the page that was asked for once the server answers.
(() => {
  "use strict";
  const btn = document.getElementById("offlineRetry");
  const sub = document.getElementById("offlineSub");
  let busy = false;
  async function retry(byHand) {
    if (busy) return;
    busy = true;
    if (byHand) { btn.disabled = true; btn.textContent = "Trying…"; }
    try {
      // any answer at all (a sign-in redirect too) means the server is back
      await fetch("/manifest.webmanifest", { cache: "no-store", credentials: "same-origin", redirect: "manual" });
      location.reload();
      return;
    } catch {
      if (byHand) sub.textContent = "Still can't reach it. Shiel opens as soon as it answers.";
    }
    busy = false;
    btn.disabled = false; btn.textContent = "Try again";
  }
  btn.addEventListener("click", () => retry(true));
  addEventListener("online", () => retry(false));
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") retry(false); });
  setInterval(() => { if (document.visibilityState === "visible") retry(false); }, 10000);
})();
