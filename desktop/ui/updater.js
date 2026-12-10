// Shiel Desktop updates: a small non-modal notice when a newer version is ready, and a rollback notice when
// the last update did not start cleanly. All logic lives in the app (src-tauri/src/updater.rs); this only
// shows state and sends clicks. Silent when updates are off (local builds) or there is nothing to say.
(() => {
  "use strict";

  const POLL_MS = 10 * 60 * 1000;
  let note = null;
  let busy = false;
  let shownKey = "";

  async function uapi(method, path, body) {
    const init = { method, cache: "no-store", headers: {} };
    if (method !== "GET") init.headers["x-shiel-update"] = "1";
    if (body !== undefined) {
      init.body = JSON.stringify(body);
      init.headers["Content-Type"] = "application/json";
    }
    const r = await fetch(path, init);
    let data = null;
    try { data = await r.json(); } catch {}
    if (!r.ok) throw Object.assign(new Error(data?.error || `Update request failed (${r.status})`), { status: r.status });
    return data;
  }

  const tell = (msg, error) => window.appShell?.toast?.(msg, error ? { error: true } : undefined);

  function btn(label, onclick, primary) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "upd-btn" + (primary ? " primary" : "");
    b.textContent = label;
    b.addEventListener("click", onclick);
    return b;
  }

  function hide() {
    if (!note) return;
    const n = note;
    shownKey = "";
    if (window.Anim) Anim.leave(n, "pop", { then: () => { n.hidden = true; } });
    else n.hidden = true;
  }

  function show(key, title, body, buttons) {
    if (!note) {
      note = document.createElement("div");
      note.className = "upd-note";
      note.setAttribute("role", "status");
      note.hidden = true;
      document.body.append(note);
    }
    if (shownKey === key && !note.hidden) return;
    shownKey = key;
    const t = document.createElement("div");
    t.className = "upd-title";
    t.textContent = title;
    const b = document.createElement("div");
    b.className = "upd-body";
    b.textContent = body || "";
    const a = document.createElement("div");
    a.className = "upd-actions";
    a.append(...buttons);
    note.replaceChildren(t, b, a);
    note.hidden = false;
    window.Anim?.enter(note, "pop");
  }

  async function act(fn, failMsg) {
    if (busy) return;
    busy = true;
    try { await fn(); }
    catch (e) { tell(e.message || failMsg, true); }
    finally { busy = false; }
  }

  function renderUpdate(u) {
    const buttons = [];
    const go = btn("Update and restart", () => act(async () => {
      go.disabled = true;
      go.textContent = "Updating…";
      try { await uapi("POST", "/_desktop/update/install"); }
      catch (e) { go.disabled = false; go.textContent = "Update and restart"; throw e; }
    }), true);
    buttons.push(
      go,
      btn("Later", hide),
      btn("Skip this version", () => act(async () => {
        await uapi("POST", "/_desktop/update/skip", { version: u.version });
        hide();
      })),
    );
    show(`u:${u.version}`, `Update available: version ${u.version}`, u.notes || "", buttons);
  }

  function renderRollback(r) {
    show(
      `r:${r.new_version}`,
      "Shiel didn't start cleanly after the last update",
      `You can download version ${r.previous_version} again and install it over this one.`,
      [
        btn(`Download version ${r.previous_version}`, () => act(async () => {
          await uapi("POST", "/_desktop/update/rollback/open");
        }), true),
        btn("Skip this version", () => act(async () => {
          await uapi("POST", "/_desktop/update/skip", { version: r.new_version });
          await uapi("POST", "/_desktop/update/rollback/dismiss");
          hide();
        })),
        btn("Dismiss", () => act(async () => {
          await uapi("POST", "/_desktop/update/rollback/dismiss");
          hide();
        })),
      ],
    );
  }

  async function refresh() {
    let s;
    try { s = await uapi("GET", "/_desktop/update/status"); } catch { return; }
    if (!s || !s.enabled && !s.rollback) { if (note && !note.hidden) hide(); return; }
    if (s.installing) return;
    if (s.rollback) renderRollback(s.rollback);
    else if (s.available) renderUpdate(s.available);
    else if (note && !note.hidden) hide();
  }

  // Menu hook: window.ShielDesktop?.checkForUpdates?.() style entry for a tray or app menu item.
  window.ShielUpdater = {
    async checkNow() {
      try {
        const r = await uapi("POST", "/_desktop/update/check");
        if (r.available) await refresh();
        else tell("Shiel is up to date.");
      } catch (e) { tell(e.message, true); }
    },
    refresh,
  };

  setTimeout(refresh, 35 * 1000);
  setInterval(refresh, POLL_MS);
  window.addEventListener("focus", refresh);
})();
