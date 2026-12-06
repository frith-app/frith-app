// The sign-in window lands here: tell the page that opened it, then close (or offer a way back).
(() => {
  "use strict";
  const q = new URLSearchParams(location.search);
  const ok = q.get("ok") === "1", error = q.get("error") || "", id = q.get("id") || "";
  try {
    const t = localStorage.getItem("frith.cache.v2") && JSON.parse(localStorage.getItem("frith.cache.v2"))?.settings?.display?.theme;
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  } catch {}
  document.getElementById("title").textContent = ok ? "You're connected." : "Not connected.";
  document.getElementById("text").textContent = ok ? "You can close this window and go back to your chat." : error;
  const back = document.getElementById("back");
  let told = false;
  try {
    if (window.opener && window.opener.location.origin === location.origin) {
      window.opener.postMessage({ type: "frith-connector-auth", id, ok, error }, location.origin);
      told = true;
    }
  } catch {}
  // a popup closes itself; a sign-in that happened in this window (no popups) needs the way back
  if (told) {
    const wait = ok ? 700 : 4000;
    setTimeout(() => window.close(), wait);
    setTimeout(() => { back.hidden = false; }, wait + 600);   // still open: the browser wouldn't close it
  } else back.hidden = false;
})();
