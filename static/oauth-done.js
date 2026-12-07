// The provider's sign-in lands here (via the server's callback). Everything happens in the one window:
// show how it went for a moment, then go straight back to the Connectors panel in the app.
(() => {
  "use strict";
  const q = new URLSearchParams(location.search);
  const ok = q.get("ok") === "1", error = q.get("error") || "", id = q.get("id") || "";
  try {
    const t = localStorage.getItem("shiel.cache.v2") && JSON.parse(localStorage.getItem("shiel.cache.v2"))?.settings?.display?.theme;
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  } catch {}
  document.getElementById("title").textContent = ok ? "Connected" : "Connection failed";
  document.getElementById("text").textContent = ok ? "Taking you back to Shiel…" : error;
  const back = document.getElementById("back");
  const dest = "/?" + new URLSearchParams({ cx_auth: ok ? "ok" : "error", cx_id: id, ...(error ? { cx_error: error } : {}) }) + "#connectors";
  back.href = dest;
  setTimeout(() => location.replace(dest), ok ? 600 : 3500);
  setTimeout(() => { back.hidden = false; }, ok ? 1500 : 0);   // the way back, if the redirect is slow or blocked
})();
