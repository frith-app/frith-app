// "Browse…" buttons next to path fields: they open the operating system's own file or folder
// chooser (on the computer running Shiel) and fill the field with what was chosen.
//
// The chooser opens on the Shiel computer, so the server offers it only to a browser running on
// that same computer (GET answers { available }). From anywhere else the buttons stay hidden and
// the path is typed as before.
//
//   Browse.attach(input, { kind: "folder" | "file", title })  -> the button (hidden until available)
//   Browse.pick({ kind, title, start })                      -> the chosen path, or null
//   Browse.available()                                       -> Promise<boolean>
(() => {
  "use strict";

  const state = { base: "/api/system/browse", ready: null };

  function available() {
    if (!state.ready) {
      state.ready = fetch(state.base, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : { available: false }))
        .then((d) => !!d.available)
        .catch(() => false);
    }
    return state.ready;
  }

  async function pick({ kind = "folder", title = "", start = "" } = {}) {
    let r;
    try {
      r = await fetch(state.base, {
        method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, title, start }),
      });
    } catch { throw new Error("Couldn't reach the server. Check your connection and try again."); }
    let data = null;
    try { data = await r.json(); } catch {}
    if (!r.ok) throw new Error(data?.error || `The server returned ${r.status}.`);
    return data?.path || null;
  }

  function notify(msg) {
    if (window.appShell?.toast) window.appShell.toast(msg, { error: true });
    else if (window.Dialog?.alert) window.Dialog.alert(msg);
  }

  function attach(input, { kind = "folder", title = "" } = {}) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-quiet browse-btn";
    btn.textContent = "Browse…";
    btn.hidden = true;
    const what = kind === "file" ? "file" : "folder";
    const label = input.getAttribute("aria-label") || title || what;
    btn.setAttribute("aria-label", `Browse for ${label.replace(/^(choose|browse for)\s+/i, "").toLowerCase()}`);
    available().then((ok) => { btn.hidden = !ok; });
    btn.addEventListener("click", async () => {
      if (btn.disabled || input.readOnly || input.disabled) return;
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      try {
        const path = await pick({ kind, title: title || (kind === "file" ? "Choose a file" : "Choose a folder"), start: input.value });
        if (path) {
          input.value = path;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
          input.focus();
        }
      } catch (e) { notify(e.message || "Couldn't open the file chooser."); }
      finally { btn.disabled = input.readOnly || input.disabled; btn.removeAttribute("aria-busy"); }
    });
    return btn;
  }

  window.Browse = {
    available, pick, attach,
    // the setup wizard has its own server: point the buttons at it before any are made
    useBase(base) { state.base = base; state.ready = null; },
  };
})();
