// Command palette and shortcut sheet (window.Palette).
//
//   Cmd/Ctrl+K   open the palette (again, or Esc, closes it)
//   ?            open it on the Keyboard shortcuts view, when focus is not in a field
//   Palette.open() / Palette.shortcuts() / Palette.close()
//
// One native <dialog class="dlg dlg-pick palette"> (the repo picker's card, dialog.css), opened and closed
// through Anim.openDialog / closeDialog. Focus stays in the search field; Arrow Up/Down move the highlighted row
// (a combobox: aria-activedescendant), Enter runs it, Esc and a click on the backdrop close, and focus returns to
// where it was. Rows act on click, never on a press.
//
// The palette never intercepts a key when another dialog is open, when the key was already handled
// (defaultPrevented), or inside the xterm terminal. It reads data from existing globals, nothing is fetched here
// except through them:
//   window.ChatApp.chats()          the chat list (app.js)
//   window.CodeView.snapshot()      { sessions, projects } as Code has them now; CodeView.load() fetches them first when
//                                   Code was never opened (code.js)
// Actions go through the app's own entry points: hash routes (window.nav), appShell.setMode, SidePanel.toggle,
// the sidebar and new-chat buttons, Api.setSettings for the theme.
//
// Phones: no shortcut key and no button, on purpose (there is no obvious home for one); the palette is
// reachable wherever a keyboard is.
(() => {
  "use strict";
  if (window.Palette) return;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const MAC = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");
  const MOD = MAC ? "⌘" : "Ctrl";
  const SHIFT = MAC ? "⇧" : "Shift";
  const ALT = MAC ? "⌥" : "Alt";
  const BACK = MAC ? "⌫" : "Backspace";
  const coarse = () => matchMedia("(pointer: coarse)").matches;
  const wide = () => matchMedia("(min-width: 861px)").matches;

  // ---------------------------------------------------------------- the shortcuts that exist
  // Every row below was checked against a keydown handler: sidepanel.js (Cmd+B, Cmd+.), app.js (Cmd+Shift+O, Esc,
  // composer keys), image.js (Cmd+Enter), archive.js (R, Delete), connectors.js and code.js (the "/" menu).
  // The rows marked "sibling" ship in other branches of the UX launch-readiness work (Code Esc to stop, Cmd+Shift+O
  // for a new Code session, Cmd+Enter / Cmd+Backspace to answer an approval, "@" file mentions); list them here so
  // the sheet is complete once those merge.
  const SHORTCUTS = [
    { group: "Everywhere", rows: [
      { keys: [MOD, "K"], what: "Command palette" },
      { keys: ["?"], what: "Keyboard shortcuts" },
      { keys: [MOD, "B"], what: "Show or hide the sidebar" },
      { keys: [MOD, "."], what: "Show or hide the side panel" },
      { keys: [MOD, SHIFT, "O"], what: "New chat" },
      { keys: ["Esc"], what: "Close a menu, dialog or page" },
    ] },
    { group: "Chat", rows: [
      { keys: ["Enter"], what: "Send" },
      { keys: [SHIFT, "Enter"], what: "New line" },
      { keys: [MOD, "Enter"], what: "Send now, interrupting a running reply" },
      { keys: [ALT, "Enter"], what: "Queue for after the reply" },
      { keys: [ALT, SHIFT, "Enter"], what: "Steer the running reply" },
      { keys: ["↑"], what: "Edit the last queued message (empty box)" },
      { keys: ["Esc"], what: "Stop the reply" },
      { keys: ["/"], what: "Commands and skills" },
    ] },
    { group: "Code", rows: [
      { keys: ["Enter"], what: "Send, or queue while it works" },
      { keys: [SHIFT, "Enter"], what: "New line" },
      { keys: ["/"], what: "Commands" },
      { keys: ["@"], what: "Mention a file", sibling: true },
      { keys: ["Esc"], what: "Stop the running turn", sibling: true },
      { keys: [MOD, SHIFT, "O"], what: "New session", sibling: true },
      { keys: [MOD, "Enter"], what: "Approve the pending request", sibling: true },
      { keys: [MOD, BACK], what: "Reject the pending request", sibling: true },
    ] },
    { group: "Image", rows: [
      { keys: [MOD, "Enter"], what: "Generate" },
    ] },
    { group: "Archive", rows: [
      { keys: ["R"], what: "Restore the selected items" },
      { keys: ["Delete"], what: "Delete the selected items" },
    ] },
  ];

  // ---------------------------------------------------------------- fuzzy filter
  // Every word of the query must match: as a run inside the text (best), or as letters in order.
  // Returns a score (higher is better) or -1.
  function scoreWord(w, t) {
    const at = t.indexOf(w);
    if (at >= 0) return 100 - Math.min(at, 60) + (at === 0 || /[\s\-_/.]/.test(t[at - 1]) ? 40 : 0);
    let i = 0, run = 0, best = 0, score = 0;
    for (let j = 0; j < t.length && i < w.length; j++) {
      if (t[j] === w[i]) { i++; run++; best = Math.max(best, run); score += 1 + (j === 0 || /[\s\-_/.]/.test(t[j - 1]) ? 3 : 0); }
      else run = 0;
    }
    return i === w.length ? score + best * 2 : -1;
  }
  function fuzzy(q, text) {
    if (!q) return 0;
    const t = String(text || "").toLowerCase();
    let total = 0;
    for (const w of q.toLowerCase().split(/\s+/).filter(Boolean)) {
      const s = scoreWord(w, t);
      if (s < 0) return -1;
      total += s;
    }
    return total;
  }

  const ago = (v) => {
    const t = typeof v === "number" ? v : Date.parse(v);
    if (!t) return "";
    const m = Math.floor((Date.now() - t) / 6e4);
    if (m < 1) return "now";
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h ago`;
    const d = Math.floor(h / 24);
    return d < 31 ? `${d}d ago` : new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric", year: d > 330 ? "numeric" : undefined });
  };
  const baseName = (p) => String(p || "").split("/").filter(Boolean).pop() || String(p || "");

  // ---------------------------------------------------------------- what the palette offers
  const modeAvailable = (m) => {
    const b = document.querySelector(`.modes [data-mode="${m}"]`);
    return !!b && !b.hidden && !b.closest("[hidden]");
  };
  const go = (route) => window.nav?.(route);
  const key = (...k) => k;

  function actions() {
    const mode = window.appShell?.mode;
    const out = [];
    const add = (label, run, o = {}) => out.push({ section: "Actions", label, run, ...o });
    add("New chat", () => document.getElementById("newChatSide")?.click(), { keys: key(MOD, SHIFT, "O"), words: "compose start" });
    if (modeAvailable("code")) add("New Code session", () => { window.appShell?.setMode?.("code"); window.CodeView?.newSession?.(); }, { words: "coding agent start" });
    for (const [m, label] of [["chat", "Chat"], ["image", "Image"], ["code", "Code"]])
      if (m !== mode && (m === "chat" || modeAvailable(m))) add(`Switch to ${label}`, () => window.appShell?.setMode?.(m), { words: "mode go open" });
    add("Show or hide sidebar", () => { if (wide()) document.getElementById("sidebarToggle")?.click(); else window.appShell?.openDrawer?.(); }, { keys: key(MOD, "B"), words: "toggle drawer chats list" });
    const panelOk = () => { const t = document.getElementById("panelToggle"); return (t && t.getAttribute("aria-hidden") !== "true") || document.getElementById("panelInfo")?.offsetParent; };
    if (panelOk()) add("Show or hide side panel", () => window.SidePanel?.toggle?.(), { keys: key(MOD, "."), words: "toggle inspector details" });
    add("Open Connectors", () => go("connectors"), { words: "apps tools mcp skills integrations" });
    add("Open Archive", () => go("archive"), { words: "archived restore" });
    add("Open Memory graph", () => go("memory"), { words: "remember profile" });
    add("Open Settings", () => go("settings"), { words: "preferences account options" });
    const dark = document.documentElement.dataset.resolvedTheme === "dark";
    add(dark ? "Switch to light theme" : "Switch to dark theme", () => {
      const api = window.Api;
      api?.setSettings?.({ display: { ...(api.settings?.display || {}), theme: dark ? "light" : "dark" } });
    }, { words: "appearance color mode night" });
    add("Keyboard shortcuts", () => showShortcuts(), { keys: key("?"), words: "keys help hotkeys", keepOpen: true });
    return out;
  }

  function chatItems() {
    const list = (window.ChatApp?.chats?.() || []).filter((c) => !(c.archived > 0))
      .sort((a, b) => (b.updated || b.created || 0) - (a.updated || a.created || 0));
    return list.map((c) => ({ section: "Recent chats", label: c.title || "New chat", meta: ago(c.updated || c.created), run: () => { go("c=" + c.id); } }));
  }

  function codeItems(snap) {
    const byPath = new Map((snap.projects || []).map((p) => [p.path, p]));
    const repoName = (path) => { const p = byPath.get(path); return p?.repo || p?.name || baseName(path); };
    const sessions = (snap.sessions || []).filter((s) => !(s.archived > 0))
      .sort((a, b) => (Date.parse(b.updatedAt) || 0) - (Date.parse(a.updatedAt) || 0))
      .map((s) => ({ section: "Recent Code sessions", label: s.title || "New session", meta: [repoName(s.project), ago(s.updatedAt)].filter(Boolean).join(" · "),
                     run: () => { window.appShell?.setMode?.("code"); window.CodeView?.open?.(s.id); } }));
    const repos = (snap.projects || []).map((p) => ({ section: "Repositories", label: `New session in ${p.repo || p.name || baseName(p.path)}`, meta: p.repo && p.name && p.name !== p.repo ? p.name : "",
                                                      words: p.path, run: () => { window.appShell?.setMode?.("code"); window.CodeView?.newSession?.(p.path); } }));
    return { sessions, repos };
  }

  // ---------------------------------------------------------------- the dialog
  let dlg = null, head = null, input = null, list = null, titleEl = null, back = null, keysView = null, foot = null;
  let items = [], active = -1, view = "list", prev = null, closing = false, snap = { sessions: [], projects: [] }, uid = 0;

  function build() {
    dlg = el("dialog", "dlg dlg-pick palette");
    dlg.setAttribute("aria-label", "Command palette");
    const card = el("div", "dlg-card pal-card");

    head = el("div", "pal-head");
    back = el("button", "btn-quiet small", "Back"); back.type = "button"; back.hidden = true;
    back.onclick = () => showList();
    titleEl = el("h2", "dlg-title pal-title"); titleEl.hidden = true;
    head.append(back, titleEl);

    const label = el("label", "field pal-field");
    input = el("input"); input.type = "text"; input.placeholder = "Search chats, sessions and actions";
    input.autocomplete = "off"; input.autocapitalize = "off"; input.spellcheck = false;
    input.setAttribute("role", "combobox"); input.setAttribute("aria-expanded", "true"); input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-label", "Search chats, sessions and actions");
    label.append(input);

    list = el("ul", "dlg-list pal-list"); list.id = "palList"; list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Results");
    input.setAttribute("aria-controls", list.id);

    keysView = el("div", "pal-keys-view"); keysView.hidden = true; keysView.tabIndex = -1;
    foot = el("p", "pal-foot");
    foot.append(...keycaps(["↑", "↓"]), " move ", ...keycaps(["Enter"]), " open ", ...keycaps(["Esc"]), " close");

    card.append(head, label, list, keysView, foot);
    dlg.append(card);

    input.addEventListener("input", paint);
    dlg.addEventListener("keydown", onKey);
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
    window.Dialog?.backdrop(dlg, () => close());
    list.addEventListener("click", (e) => {
      const li = e.target.closest?.(".pal-item"); if (!li) return;
      run(items[Number(li.dataset.i)]);
    });
    list.addEventListener("mousemove", (e) => {
      const li = e.target.closest?.(".pal-item");
      if (li && Number(li.dataset.i) !== active) setActive(Number(li.dataset.i), false);
    });
  }

  function keycaps(keys) { return keys.map((k) => { const c = el("kbd", "pal-key", k); return c; }); }

  function onKey(e) {
    if (e.isComposing) return;
    // Cmd/Ctrl+K again puts it away
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (view !== "list") return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!items.length) return;
      const n = items.length;
      setActive(active < 0 ? (e.key === "ArrowDown" ? 0 : n - 1) : (active + (e.key === "ArrowDown" ? 1 : n - 1)) % n, true);
    } else if (e.key === "Home" && document.activeElement === input && !input.value) { e.preventDefault(); setActive(0, true); }
    else if (e.key === "Enter") { e.preventDefault(); if (items[active]) run(items[active]); }
  }

  function setActive(i, scroll) {
    const rows = list.querySelectorAll(".pal-item");
    rows[active]?.setAttribute("aria-selected", "false");
    active = i;
    const row = rows[i];
    if (!row) { input.removeAttribute("aria-activedescendant"); return; }
    row.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", row.id);
    if (scroll) row.scrollIntoView({ block: "nearest" });
  }

  // nothing typed: the latest chats and sessions first, then every action; typing: the section with the best match first
  const CAP = { "Recent chats": 4, "Recent Code sessions": 3, "Repositories": 3, "Actions": 20 };
  function paint() {
    const q = input.value.trim();
    const pool = [...actions(), ...chatItems()];
    const code = codeItems(snap);
    pool.push(...code.sessions, ...code.repos);
    const bySection = new Map();
    for (const it of pool) {
      const s = fuzzy(q, `${it.label} ${it.meta || ""} ${it.words || ""}`);
      if (s < 0) continue;
      if (!bySection.has(it.section)) bySection.set(it.section, []);
      bySection.get(it.section).push({ ...it, score: s });
    }
    let order = Object.keys(CAP);
    if (q) {
      for (const rows of bySection.values()) rows.sort((a, b) => b.score - a.score);
      order = order.filter((n) => bySection.has(n)).sort((a, b) => bySection.get(b)[0].score - bySection.get(a)[0].score);
    }
    items = [];
    const nodes = [];
    for (const section of order) {
      const all = bySection.get(section);
      if (!all) continue;
      const rows = all.slice(0, q ? 8 : CAP[section]);
      const h = el("li", "pal-section", section); h.setAttribute("role", "presentation");
      nodes.push(h);
      for (const it of rows) {
        const i = items.length;
        const li = el("li", "pal-item"); li.id = `palItem${i}`; li.dataset.i = String(i); li.setAttribute("role", "option"); li.setAttribute("aria-selected", "false");
        const main = el("span", "pal-item-main");
        main.append(el("span", "dlg-item-name", it.label));
        if (it.meta) main.append(el("span", "pal-item-meta", it.meta));
        li.append(main);
        if (it.keys) { const k = el("span", "pal-item-keys"); k.setAttribute("aria-hidden", "true"); k.append(...keycaps(it.keys)); li.append(k); }
        items.push(it);
        nodes.push(li);
      }
    }
    if (!items.length) { const e = el("li", "pal-empty", q ? `Nothing matches “${q}”` : "Nothing to show"); e.setAttribute("role", "presentation"); nodes.push(e); }
    list.replaceChildren(...nodes);
    active = -1;
    input.removeAttribute("aria-activedescendant");
    if (items.length) setActive(0, false);
    list.scrollTop = 0;
  }

  function showList() {
    view = "list";
    head.hidden = true; back.hidden = true; titleEl.hidden = true; keysView.hidden = true;
    input.parentElement.hidden = false; list.hidden = false; foot.hidden = false;
    paint();
    if (!coarse()) input.focus();
  }

  function showShortcuts(direct) {
    view = "keys";
    titleEl.textContent = "Keyboard shortcuts";
    head.hidden = false; titleEl.hidden = false; back.hidden = !!direct;
    input.parentElement.hidden = true; list.hidden = true; foot.hidden = true; keysView.hidden = false;
    const groups = SHORTCUTS.map((g) => {
      const sec = el("section", "pal-keys-group");
      const h = el("h3", "pal-keys-head", g.group);
      const dl = el("dl", "pal-keys");
      for (const r of g.rows) {
        const dt = el("dt", "pal-keys-what", r.what);
        const dd = el("dd", "pal-keys-keys");
        dd.append(...keycaps(r.keys));
        dl.append(dt, dd);
      }
      sec.append(h, dl);
      return sec;
    });
    keysView.replaceChildren(...groups);
    keysView.scrollTop = 0;
    if (dlg?.open) keysView.focus({ preventScroll: true });
  }

  async function run(it) {
    if (!it) return;
    if (it.keepOpen) { it.run(); return; }
    close();
    // the menu goes first so focus is back where it was before the action moves it
    await closed;
    try { it.run(); } catch (e) { console.warn("palette action", e); }
  }

  let closed = Promise.resolve();
  function open(opts = {}) {
    if (dlg?.open && !closing) { if (opts.keys) showShortcuts(true); return; }
    if (!dlg) build();
    closing = false;
    prev = document.activeElement;
    input.value = "";
    snap = { sessions: [], projects: [] };
    document.body.append(dlg);
    if (opts.keys) showShortcuts(true); else showList();
    if (window.Anim) { Anim.guardDialog(dlg, "modal"); Anim.openDialog(dlg, "modal"); } else dlg.showModal();
    if (opts.keys) keysView.focus({ preventScroll: true });
    else if (!coarse()) input.focus(); else { dlg.tabIndex = -1; dlg.focus(); }
    // Code's sessions and repositories: what is already loaded now, the rest when it arrives
    const cv = window.CodeView;
    if (cv?.snapshot && modeAvailable("code")) {
      snap = cv.snapshot();
      cv.load().then((s) => { if (dlg.open && view === "list" && !closing) { snap = s; paint(); } }).catch(() => {});
    }
  }

  function close() {
    if (!dlg || !dlg.open || closing) return closed;
    closing = true;
    try { prev?.focus?.({ preventScroll: true }); } catch {}
    closed = (window.Anim ? Anim.closeDialog(dlg, "modal") : Promise.resolve(dlg.close())).then(() => { dlg.remove(); closing = false; });
    return closed;
  }

  function showShortcutsFromOutside() { open({ keys: true }); }

  // ---------------------------------------------------------------- opening keys
  const editable = (t) => !!t?.closest?.("input, textarea, select, [contenteditable=''], [contenteditable='true']");
  addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.isComposing) return;
    if (e.target?.closest?.(".xterm")) return;
    const other = document.querySelector("dialog[open]");
    if (other && other !== dlg) return;
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (dlg?.open) close(); else open();
    } else if (e.key === "?" && !e.metaKey && !e.ctrlKey && !e.altKey && !other && !editable(e.target)) {
      e.preventDefault();
      showShortcutsFromOutside();
    }
  });

  window.Palette = { open: () => open(), shortcuts: () => open({ keys: true }), close: () => close(), get isOpen() { return !!dlg?.open; } };
})();
