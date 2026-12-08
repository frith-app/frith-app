// The app shell (modes, routing, theme) and the chat view.
// Chats live on the server per account (see api.js); this file keeps a working copy.
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const els = {
    drawer: $("#drawer"), scrim: $("#scrim"), chatList: $("#chatList"), modes: $("#profileModes"), search: $("#chatSearch"), userLine: $("#userLine"),
    thread: $("#thread"), messages: $("#messages"), empty: $("#empty"), greeting: $("#greeting"), greetingSub: $("#greetingSub"),
    form: $("#composer"), input: $("#input"), send: $("#send"), stopReply: $("#stopReply"), queue: $("#chatQueue"), effortBtn: $("#effortBtn"),
    profilePill: $("#profilePill"), modelPill: $("#modelPill"), web: $("#webToggle"), file: $("#fileInput"), attachments: $("#attachments"),
    dot: $("#statusDot"), model: $("#modelName"),
    drawerStatus: $("#drawerStatus"), drawerDot: $("#drawerStatusDot"), drawerModel: $("#drawerModelName"), drawerOff: $("#drawerModelOff"),
    toast: $("#toast"), drop: $("#dropHint"),
  };
  // the title bar at the top of the thread (index.html #chatTitle): the chat's name, its profile, "Working"
  const bar = { head: $("#chatTitle"), name: $("#chatTitleName"), busy: $("#chatTitleBusy"), busyText: $("#chatTitleBusy .live-text"), profile: $("#chatTitleProfile") };
  const coarse = matchMedia("(pointer: coarse)").matches;
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);

  let list = [];                 // [{id, title, created, updated, pinned, archived, rev}]
  const docs = new Map();        // id -> full chat
  let current = null;            // open chat (may not be on the server yet)
  let pending = [];              // attachments in the composer
  const QUEUE_KEY = "shiel.chatQueues.v1";
  const queues = new Map();      // chatId -> [{id, text, files}]
  const queuePaused = new Set(); // chatIds whose queue is paused after stop/error
  const pendingSteers = new Map(); // chatId -> {id, text, files} waiting for active step boundary
  const followers = new Map();   // assistant message -> follower state
  const openSteps = new Set();   // step ids the user expanded
  let loraAvailable = false;
  let modelsList = [];
  let multiModel = false;
  let defaultModelId = "";
  let configModelName = "Shiel";
  let signedOut = false;
  let authMode = "local";

  const S = () => window.Api.settings;

  // ---------------------------------------------------------------- icons
  const icon = {
    copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    retry: '<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0113.7-5.6L20 8.5M20 4v4.5h-4.5M20 12a8 8 0 01-13.7 5.6L4 15.5M4 20v-4.5h4.5"/></svg>',
    edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
    chevron: '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>',
    left: '<svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>',
    x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>',
    photo: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M20.5 16l-5-5-8 8"/></svg>',
    film: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"/></svg>',
    page: '<svg viewBox="0 0 24 24"><path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4M10 12h5M10 16h5"/></svg>',
    warn: '<svg viewBox="0 0 24 24"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.01"/></svg>',
    trash: '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
    archive: '<svg viewBox="0 0 24 24"><path d="M4 5h16v4H4zM5.5 9v9a1.5 1.5 0 001.5 1.5h10a1.5 1.5 0 001.5-1.5V9M10 13h4"/></svg>',
    link: '<svg viewBox="0 0 24 24"><path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/></svg>',
    read: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/></svg>',
    pin: '<svg viewBox="0 0 24 24"><path d="M9 4h6l-1 5 3 3H7l3-3zM12 12v8"/></svg>',
    tool: '<svg viewBox="0 0 24 24"><path d="M14.5 6.5a4 4 0 00-5.3 5.3L4 17l3 3 5.2-5.2a4 4 0 005.3-5.3l-2.5 2.5-2.5-2.5z"/></svg>',
    memory: '<svg viewBox="0 0 24 24"><path d="M7 4h10v16l-5-3.5L7 20z"/></svg>',
    skill: '<svg viewBox="0 0 24 24"><path d="M5 4.5h9.5l4.5 4.5v10.5H5z"/><path d="M14.5 4.5V9H19M8.5 13l2 2 4-4.5"/></svg>',
    sendNow: '<svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg>',
    steer: '<svg viewBox="0 0 24 24"><path d="M9 10l6-6 6 6"/><path d="M4 20h7a4 4 0 004-4V4"/></svg>',
    up: '<svg viewBox="0 0 24 24"><path d="M18 15l-6-6-6 6"/></svg>',
    down: '<svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>',
  };

  // ---------------------------------------------------------------- profiles & models
  const profilesList = () => { const ps = S().profiles; return Array.isArray(ps) && ps.length ? ps : [{ id: "normal", name: "Normal", lora: 0 }]; };
  const profileById = (id) => { const ps = profilesList(); return ps.find((p) => p.id === id) || ps[0]; };
  const modelById = (id) => modelsList.find((m) => m.id === id) || modelsList.find((m) => m.id === defaultModelId) || modelsList[0] || null;
  function chosenModelId(chat) {
    if (chat?.model && (!modelsList.length || modelsList.some((m) => m.id === chat.model))) return chat.model;
    const def = S().defaults?.model;
    if (def && modelsList.some((m) => m.id === def)) return def;
    return defaultModelId || modelsList[0]?.id || "";
  }
  // The profile shown in the sidebar: its chats are listed, and new chats start in it.
  const modeId = () => profileById(S().defaults?.profile).id;
  // The profile a chat uses. A new chat takes the one picked next to the message box; older chats
  // (from before profiles) count as Unfiltered if their latest reply used it (as the server decides).
  function chatProfile(chat) {
    if (!chat?.messages?.length) return profileById(chat?.profile || S().defaults?.profile);
    let id = chat.profile;
    if (id == null) {
      const replies = chat.messages.filter((m) => m.role === "assistant" && !m.streaming);
      if (replies.at(-1)?.lora && profilesList().some((p) => p.id === "unfiltered")) id = "unfiltered";
    }
    return profileById(id);
  }

  // ================================================================ shell
  function applyDisplay() {
    const d = S().display || {};
    const root = document.documentElement;
    const theme = d.theme === "light" || d.theme === "dark" ? d.theme : "system";
    root.dataset.theme = theme;
    const dark = theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
    const was = root.dataset.resolvedTheme;
    root.dataset.resolvedTheme = dark ? "dark" : "light";
    // replies are always Inter
    root.dataset.font = "sans";
    root.dataset.size = ["xs", "s", "m", "l"].includes(d.size) ? d.size : "m";
    // technical details (reply speed) stay hidden unless turned on in Settings; off for new accounts
    root.dataset.details = d.techDetails === true ? "on" : "off";
    for (const m of document.querySelectorAll('meta[name="theme-color"]')) m.content = dark ? "#000000" : "#0A0A0B";   // the ground
    if (was && was !== root.dataset.resolvedTheme && current) renderThread(); // diagrams follow the theme
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyDisplay);

  // Focus rings are for the keyboard. A tap or click marks the page so CSS hides them; Tab, or any key
  // outside a text field, brings them back.
  addEventListener("pointerdown", () => document.documentElement.classList.add("by-pointer"), true);
  addEventListener("keydown", (e) => {
    if (e.key === "Tab" || !e.target.closest?.("input, textarea, [contenteditable]")) document.documentElement.classList.remove("by-pointer");
  }, true);

  // iOS also zooms into the small menus (thinking level, profile, image settings) when they open. maximum-scale
  // stops that there while pinch-to-zoom keeps working, as iOS ignores it for gestures. Elsewhere it would
  // turn pinch-to-zoom off, and nothing else zooms on focus, so iOS only.
  if (/iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)) {
    const vp = document.querySelector('meta[name="viewport"]');
    if (vp && !/maximum-scale/.test(vp.content)) vp.content += ", maximum-scale=1";
  }

  // The active mode's pill slides from one mode to the next. It sits under the active button; when the
  // strip's size changes (fonts load, the Code tab appears, a resize) it jumps there without sliding.
  const modesNav = $(".modes"), modePill = $(".modes .mode-pill");
  let pillPlaced = false;
  function placeModePill() {
    const b = modesNav?.querySelector('[data-mode][aria-current="true"]:not([hidden])');
    if (!modePill || !b || !b.offsetWidth) return;
    if (!pillPlaced) modePill.style.transition = "none";
    modePill.style.width = b.offsetWidth + "px";
    modePill.style.transform = `translateX(${b.offsetLeft}px)`;
    modePill.style.opacity = "1";
    modesNav.classList.add("ready");
    if (!pillPlaced) { modePill.getBoundingClientRect(); modePill.style.transition = ""; pillPlaced = true; }
  }
  if (modesNav && window.ResizeObserver) new ResizeObserver(() => { pillPlaced = false; placeModePill(); }).observe(modesNav);

  let mode = null;
  function setMode(m, { fromRoute = false } = {}) {
    m = m === "image" || m === "code" ? m : "chat";
    if (!fromRoute) {
      if (m === "image" && !location.hash.startsWith("#image")) nav("image");
      if (m === "code" && !location.hash.startsWith("#code")) { const sid = window.CodeView?.state().sid; nav(sid ? "code=" + sid : "code"); }
      if (m === "chat" && /^#(image|code|settings|archive|connectors)/.test(location.hash)) nav(current ? "c=" + current.id : "");
      return;
    }
    for (const b of document.querySelectorAll(".modes [data-mode]")) b.setAttribute("aria-current", String(b.dataset.mode === m));
    placeModePill();
    if (mode === m) return;
    mode = m;
    document.body.dataset.mode = m;
    $("#view-chat").hidden = m !== "chat";
    $("#view-image").hidden = m !== "image";
    $("#view-code").hidden = m !== "code";
    $("#drawerTitle").textContent = m === "code" ? "Sessions" : "Chats";
    $("#openDrawer").setAttribute("aria-label", m === "code" ? "Open session list" : "Open chat list");
    $("#newChatTop").setAttribute("aria-label", m === "code" ? "New session" : "New chat");
    window.Tooltip?.set($("#newChatTop"), m === "code" ? "New session" : "New chat");
    closeDrawer();
    openPillMenu?.close();
    window.dispatchEvent(new CustomEvent("modechange", { detail: { mode: m } }));
  }
  // ---------------------------------------------------------------- custom pill menus
  // Floating listbox popovers anchored to composer/control pills (replaces native <select>).
  // Mounted on document.body so horizontally scrolling mobile tool rows never clip them.
  let openPillMenu = null;
  // Besides plain options a menu may carry: `top` (a function returning a node shown under the heading, e.g. a
  // segmented control; its buttons carry data-pm-focus to join the arrow-key ring), `note` (a string or function: a
  // line of help under the list), `search` (show a filter box when there are more options than this).
  function createPillMenu(btn, { heading = "", options = [], value = "", onSelect = () => {}, top = null, note = null, search = 0 } = {}) {
    let opts = options;
    let cur = value;
    let disabled = false;
    let pop = null;
    const valEl = btn.querySelector(".menu-val");
    const checkSvg = '<svg class="pill-opt-check" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
    const plusSvg = '<svg class="pill-opt-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';

    function syncLabel() {
      const hit = opts.find((o) => !o.separator && !o.action && o.value === cur);
      if (valEl) valEl.textContent = hit ? (hit.shortLabel ?? hit.label) : (opts.find((o) => !o.separator && !o.action)?.label || "");
    }

    function place() {
      if (!pop) return;
      const r = btn.getBoundingClientRect();
      const pad = 8, gap = 6;
      const w = pop.offsetWidth, h = pop.offsetHeight;
      const spaceAbove = r.top - pad - gap;
      const spaceBelow = innerHeight - r.bottom - pad - gap;
      const up = spaceAbove >= h || spaceAbove >= spaceBelow;
      pop.dataset.dir = up ? "up" : "down";
      const top = up ? Math.max(pad, r.top - h - gap) : Math.min(innerHeight - h - pad, r.bottom + gap);
      const left = Math.max(pad, Math.min(r.left, innerWidth - w - pad));
      pop.style.top = Math.round(top) + "px";
      pop.style.left = Math.round(left) + "px";
    }

    function close({ restoreFocus = false } = {}) {
      if (!pop) return;
      pop.remove();
      pop = null;
      btn.setAttribute("aria-expanded", "false");
      if (openPillMenu === api) openPillMenu = null;
      removeEventListener("pointerdown", onOutside, true);
      removeEventListener("keydown", onKey, true);
      removeEventListener("resize", onEnv);
      removeEventListener("scroll", onScroll, true);
      if (restoreFocus) btn.focus({ preventScroll: true });
    }

    function onOutside(e) {
      if (!pop) return;
      if (pop.contains(e.target) || btn.contains(e.target)) return;
      close();
    }
    function onScroll(e) { if (pop && !pop.contains(e.target)) close(); }
    function onEnv() { close(); }
    function focusables() { return pop ? [...pop.querySelectorAll('.pill-opt:not([aria-disabled="true"]):not([hidden]), [data-pm-focus]')] : []; }
    function onKey(e) {
      if (!pop) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close({ restoreFocus: true }); return; }
      if (e.key === "Tab") { close(); return; }
      if (e.target?.classList?.contains("pill-menu-search") && !["ArrowDown", "ArrowUp"].includes(e.key)) return;
      const list = focusables();
      if (!list.length) return;
      const i = list.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); list[(i + 1 + list.length) % list.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
      else if (e.key === "Home") { e.preventDefault(); list[0]?.focus(); }
      else if (e.key === "End") { e.preventDefault(); list[list.length - 1]?.focus(); }
    }

    function open({ fromKey = false } = {}) {
      if (disabled || btn.disabled) return;
      if (openPillMenu && openPillMenu !== api) openPillMenu.close();
      if (pop) { close({ restoreFocus: fromKey }); return; }
      pop = el("div", "pop pill-menu");
      pop.setAttribute("role", "listbox");
      if (heading) {
        pop.setAttribute("aria-label", heading);
        pop.append(el("div", "pill-menu-head", heading));
      }
      let find = null;
      if (typeof top === "function") { const t = top({ close }); if (t) pop.append(t); }
      if (search && opts.filter((o) => !o.separator && !o.action).length > search) {
        find = el("input", "pill-menu-search");
        find.type = "search"; find.placeholder = "Search"; find.autocomplete = "off"; find.spellcheck = false;
        find.setAttribute("aria-label", "Search " + (heading || "options").toLowerCase());
        pop.append(find);
      }
      for (const item of opts) {
        if (item.separator) {
          const sep = el("div", "pill-sep");
          sep.setAttribute("role", "separator");
          pop.append(sep);
          continue;
        }
        const b = el("button", "pill-opt" + (item.spicy ? " spicy" : "") + (item.action ? " action" : ""));
        b.type = "button";
        b.setAttribute("role", "option");
        const selected = !item.action && item.value === cur;
        b.setAttribute("aria-selected", String(selected));
        if (item.disabled) b.setAttribute("aria-disabled", "true");
        if (item.action) b.insertAdjacentHTML("beforeend", plusSvg);
        const body = el("span", "pill-opt-body");
        const lbl = el("span", "pill-opt-label");
        if (item.spicy) lbl.append(el("span", "pill-opt-dot"));
        lbl.append(item.label);
        body.append(lbl);
        if (item.desc) body.append(el("span", "pill-opt-desc", item.desc));
        b.append(body);
        if (!item.action) b.insertAdjacentHTML("beforeend", checkSvg);
        b.addEventListener("click", () => {
          if (item.disabled) return;
          close({ restoreFocus: true });
          if (!item.action) { cur = item.value; syncLabel(); }
          onSelect(item.value, item);
        });
        b.dataset.q = (item.label + " " + (item.desc || "")).toLowerCase();
        pop.append(b);
      }
      const empty = el("div", "pill-menu-note", "No matches");
      empty.hidden = true;
      pop.append(empty);
      if (find) find.addEventListener("input", () => {
        const q = find.value.trim().toLowerCase();
        let n = 0;
        for (const b of pop.querySelectorAll(".pill-opt")) { const hit = !q || b.dataset.q.includes(q); b.hidden = !hit; if (hit) n++; }
        empty.hidden = n > 0;
      });
      const help = typeof note === "function" ? note() : note;
      if (help) pop.append(el("div", "pill-menu-note", help));
      document.body.append(pop);
      btn.setAttribute("aria-expanded", "true");
      openPillMenu = api;
      place();
      addEventListener("pointerdown", onOutside, true);
      addEventListener("keydown", onKey, true);
      addEventListener("resize", onEnv);
      addEventListener("scroll", onScroll, true);
      if (find) find.focus({ preventScroll: true });
      else if (fromKey) {
        const active = pop.querySelector('.pill-opt[aria-selected="true"]:not([aria-disabled="true"])') || focusables()[0];
        active?.focus({ preventScroll: true });
      }
    }

    btn.addEventListener("click", (e) => { e.preventDefault(); open(); });
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (!pop) open({ fromKey: true }); }
    });

    const api = {
      setValue(v) { cur = v; syncLabel(); },
      setOptions(next) { opts = next; syncLabel(); },
      setDisabled(flag) {
        disabled = !!flag;
        btn.classList.toggle("locked", disabled);
        btn.setAttribute("aria-disabled", String(disabled));
        if (disabled) close();
      },
      close,
      get value() { return cur; },
    };
    syncLabel();
    return api;
  }


  // chats whose next message takes the profile's memory and skills afresh ("Use in this chat now")
  const refreshNext = new Set();
  window.appShell = { setMode: (m) => setMode(m), get mode() { return mode; }, toast, openSettings: () => nav("settings"), openArchive: () => nav("archive"),
                      openDrawer: () => openDrawer(), closeDrawer: () => closeDrawer(), pillMenu: createPillMenu,
                      useMemoryNow: (chatId) => { if (chatId) refreshNext.add(chatId); },
                      proposalAnswered: (doc, pid) => proposalAnswered(doc, pid),
                      chatTitle: (id) => list.find((c) => c.id === id)?.title,
                      chatState: () => chatState(),
                      greeting: () => currentGreeting() };
  for (const b of document.querySelectorAll(".modes [data-mode]")) b.addEventListener("click", () => setMode(b.dataset.mode));

  function showSettings(on) {
    if (on || document.body.dataset.page === "settings") document.body.dataset.page = on ? "settings" : "";
    $("#view-settings").hidden = !on;
    if (on) { closeDrawer(); window.SettingsView?.open(); }
  }
  // the Archive page (archive.js): a full page in the work area, the sidebar stays
  function showArchive(on) {
    if (on) document.body.dataset.page = "archive";
    else if (document.body.dataset.page === "archive") document.body.dataset.page = "";
    $("#view-archive").hidden = !on;
    if (on) { closeDrawer(); window.Archive?.show(); } else window.Archive?.hide();
  }

  // the Connectors page (connectors.js): the same kind of page as Archive
  function showConnectors(on) {
    if (on) document.body.dataset.page = "connectors";
    else if (document.body.dataset.page === "connectors") document.body.dataset.page = "";
    $("#view-connectors").hidden = !on;
    if (on) { closeDrawer(); window.Connectors?.show(); } else window.Connectors?.hide();
  }

  // the Memory graph page (memory-graph.js): the same kind of page again
  function showMemory(on) {
    if (on) document.body.dataset.page = "memory";
    else if (document.body.dataset.page === "memory") document.body.dataset.page = "";
    $("#view-memory").hidden = !on;
    if (on) { closeDrawer(); window.MemoryGraph?.show(); } else window.MemoryGraph?.hide();
  }

  function route() {
    const h = location.hash;
    if (h === "#memory") { showSettings(false); showArchive(false); showConnectors(false); showMemory(true); if (!mode) setMode("chat", { fromRoute: true }); return; }
    showMemory(false);
    if (h === "#connectors") { showSettings(false); showArchive(false); showConnectors(true); if (!mode) setMode("chat", { fromRoute: true }); return; }
    showConnectors(false);
    if (h === "#archive") { showSettings(false); showArchive(true); if (!mode) setMode("chat", { fromRoute: true }); return; }
    showArchive(false);
    if (h === "#settings") { showSettings(true); return; }
    showSettings(false);
    if (h.startsWith("#image")) { setMode("image", { fromRoute: true }); return; }
    if (h.startsWith("#code")) { setMode("code", { fromRoute: true }); return; }
    setMode("chat", { fromRoute: true });
    autosize();
    const id = h.match(/^#c=([\w-]+)/)?.[1];
    if (id) { if (current?.id !== id) openChat(id); }
    else if (current) newChat({ keepHash: true });
  }
  addEventListener("hashchange", route);

  let toastTimer = null;
  function toast(text, { error = false, ms = 3500, action = null } = {}) {
    els.toast.textContent = text;
    if (action) {
      const b = el("button", "toast-action", action.label);
      b.type = "button";
      b.addEventListener("click", action.run);
      els.toast.append(b);
    }
    els.toast.classList.toggle("error", error);
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    if (ms !== Infinity) toastTimer = setTimeout(() => { els.toast.hidden = true; }, ms);
  }

  // ================================================================ server status
  // The strip's lit doorway (and the drawer's foot on phones): lit while the model answers,
  // dawn-animated while a reply is being written here, an outline (and "Offline") when down.
  let modelOnline = null;   // null: not known yet
  function paintStatus() {
    const off = modelOnline === false;
    const state = modelOnline == null ? " unknown" : off ? " off" : chatBusy(current) ? " live" : "";
    els.dot.className = "door" + state;
    els.dot.closest(".model")?.classList.toggle("off", off);
    const label = $("#modelOff");
    if (label) label.hidden = !off;
    if (els.drawerDot) els.drawerDot.className = "door sm" + state;
    if (els.drawerStatus) els.drawerStatus.classList.toggle("off", off);
    if (els.drawerOff) els.drawerOff.hidden = !off;
  }
  async function refreshConfig() {
    try {
      const c = await window.Api.req("GET", "/api/config");
      authMode = c.auth_mode || "local";
      modelOnline = !!c.online;
      paintStatus();
      const tip = c.online ? "Model is running" : "Model server is not responding";
      const name = c.model || "Shiel";
      configModelName = name;
      els.dot.title = tip;
      els.model.textContent = name;
      if (els.drawerDot) els.drawerDot.title = tip;
      if (els.drawerModel) els.drawerModel.textContent = name;
      loraAvailable = !!c.lora_available;
      modelsList = Array.isArray(c.models) ? c.models.filter((m) => m && m.id) : [];
      multiModel = !!c.multi_model || modelsList.length >= 2;
      defaultModelId = c.model_id || modelsList[0]?.id || "";
      paintControls();
      els.userLine.textContent = c.user || (c.host === "server" ? "This server" : "This Mac");
      els.userLine.title = c.user ? `Signed in as ${c.user}` : "";
    } catch (e) {
      modelOnline = false;
      paintStatus();
      if (e.signedOut) noteSignedOut();
    }
  }
  function noteSignedOut() {
    if (signedOut) return;
    signedOut = true;
    const go = () => {
      if (authMode === "builtin") location.href = `/login?next=${encodeURIComponent(location.pathname + location.hash)}`;
      else location.reload();
    };
    // stays up with its own button: a Home Screen app has no browser reload button
    toast("You've been signed out.", { error: true, ms: Infinity, action: { label: "Sign in again", run: go } });
  }
  addEventListener("shiel:signedout", noteSignedOut);
  try {
    const u = new URL(location.href);
    const authErr = u.searchParams.get("auth_error");
    if (authErr) {
      u.searchParams.delete("auth_error");
      history.replaceState(null, "", u.pathname + u.search + u.hash);
      setTimeout(() => toast(authErr, { error: true, ms: 7000 }), 150);
    }
  } catch {}

  // ================================================================ chat list
  function saveCache() {
    clearTimeout(saveCache.t);
    saveCache.t = setTimeout(() => {
      const recent = [...list].sort((a, b) => b.updated - a.updated).slice(0, 12);
      const d = {};
      for (const c of recent) if (docs.has(c.id)) d[c.id] = window.Api.clean(docs.get(c.id));
      for (const [id, c] of Object.entries(d)) c.rev = docs.get(id).rev;
      window.Api.writeCache({ list, docs: d });
    }, 400);
  }

  function upsertMeta(chat) {
    const meta = { id: chat.id, title: chat.title, created: chat.created, updated: chat.updated, pinned: !!chat.pinned, archived: chat.archived > 0 ? chat.archived : 0, rev: chat.rev || 0, profile: chat.profile || null };
    const i = list.findIndex((c) => c.id === chat.id);
    if (i >= 0) list[i] = meta; else list.push(meta);
    saveCache();
  }

  function renderList() {
    paintTitle();
    window.Activity?.view("chat", current?.rev !== undefined || current?.messages?.length ? "chat:" + current.id : null);
    const now = Date.now(), day = 864e5;
    const q = els.search.value.trim().toLowerCase();
    const groups = [["Pinned", []], ["Today", []], ["Previous 7 days", []], ["Older", []]];
    const mode = modeId(), separate = profilesList().length > 1;
    for (const c of [...list].sort((a, b) => b.updated - a.updated)) {
      if (c.archived) continue;      // put away: the Archive window lists it
      if (separate && profileById(c.profile).id !== mode) continue;
      if (q && !(c.title || "").toLowerCase().includes(q)) continue;
      const age = now - c.updated;
      groups[c.pinned ? 0 : age < day ? 1 : age < 7 * day ? 2 : 3][1].push(c);
    }
    els.chatList.innerHTML = "";
    for (const [label, items] of groups) {
      if (!items.length) continue;
      els.chatList.append(el("div", "chat-group", label));
      for (const c of items) els.chatList.append(chatRow(c));
    }
    if (!els.chatList.children.length) {
      els.chatList.append(el("p", "chat-none", q ? "No chats match." : separate ? `No ${profileById(mode).name} chats yet.` : "Your chats will appear here."));
    }
    chatSel.paint();
    dispatchEvent(new Event("archive:changed"));
  }

  // ---------------------------------------------------------------- selecting rows, the right-click menu
  const chatSel = window.RowSelect.create({
    container: els.chatList, row: ".chat-item",
    onMenu: (ids, at) => chatMenu(ids, at),
  });
  const chatsOf = (ids) => ids.map((id) => list.find((c) => c.id === id)).filter(Boolean);

  function chatMenu(ids, at) {
    const cs = chatsOf(ids), n = cs.length;
    if (!n) return;
    const one = cs[0], unpinned = cs.some((c) => !c.pinned);
    const unread = cs.some((c) => ["done", "error"].includes(window.Activity?.mark("chat:" + c.id)));
    const canSkill = n === 1 && window.Connectors?.draftSkillFromChat && (hasReply(docs.get(one.id)) ?? one.replied);
    window.ContextMenu.show(at, [
      n > 1 ? { heading: `${n} chats selected` } : null,
      n === 1 ? { label: "Rename", key: "R", icon: icon.edit, run: () => renameFromMenu(one) } : null,
      { label: unpinned ? "Pin" : "Unpin", key: "P", icon: icon.pin, run: () => mutateChats(ids, (d) => { d.pinned = unpinned; }) },
      { label: "Mark as read", key: "U", icon: icon.read, disabled: !unread, run: () => cs.forEach((c) => window.Activity?.markSeen("chat:" + c.id)) },
      n === 1 ? { label: "Copy link", key: "L", icon: icon.link, run: () => copyLink(one) } : null,
      canSkill ? { label: "Save as skill", key: "S", icon: icon.skill, run: () => window.Connectors.draftSkillFromChat(one.id) } : null,
      { separator: true },
      { label: n > 1 ? `Archive ${n} chats` : "Archive", key: "A", icon: icon.archive, run: () => setArchived(ids, true) },
      { label: n > 1 ? `Delete ${n} chats` : "Delete", key: "D", danger: true, icon: icon.trash, run: () => deleteChats(ids) },
    ], { label: n > 1 ? `${n} chats` : one.title || "Chat" });
  }
  function renameFromMenu(c) {
    // let the menu go first, so the field keeps the focus
    setTimeout(() => {
      const row = [...els.chatList.querySelectorAll(".chat-item")].find((r) => r.dataset.id === c.id);
      if (row) startRename(row, c);
    });
  }
  async function copyLink(c) {
    const url = location.origin + location.pathname + "#c=" + c.id;
    try { await navigator.clipboard.writeText(url); toast("Link copied."); }
    catch { toast("Couldn't copy the link.", { error: true }); }
  }
  async function mutateChats(ids, fn) { await Promise.all(ids.map((id) => mutateChat(id, fn))); }

  // Archive puts chats away without deleting them: the sidebar hides them, the Archive window lists them.
  async function setArchived(ids, on) {
    ids = ids.filter((id) => list.some((c) => c.id === id));
    if (!ids.length) return;
    const at = Date.now();
    chatSel.clear();
    const wasOpen = on && current && ids.includes(current.id);
    await mutateChats(ids, (d) => { if (on) d.archived = at; else delete d.archived; });
    if (wasOpen && current && ids.includes(current.id)) newChat();
    if (on) {
      const n = ids.length;
      toast(n === 1 ? "Chat archived." : `${n} chats archived.`, { action: { label: "Undo", run: () => setArchived(ids, false) } });
    }
  }

  const MORE_ICON = '<svg viewBox="0 0 24 24"><circle cx="6" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18" cy="12" r=".9"/></svg>';
  function closeRowTools() {
    for (const r of document.querySelectorAll(".chat-item.tools-open")) {
      r.classList.remove("tools-open");
      r.querySelector(".chat-more")?.setAttribute("aria-expanded", "false");
    }
  }
  // a tap anywhere else puts a row's tools away again
  addEventListener("pointerdown", (e) => { if (!e.target.closest?.(".chat-item.tools-open")) closeRowTools(); }, true);

  // true/false once the chat is loaded here: it has a reply that finished with words or steps
  function hasReply(d) {
    if (!d?.messages?.length) return undefined;
    return d.messages.some((m) => m.role === "assistant" && !m.streaming && (m.content || m.steps?.length));
  }

  function chatRow(c) {
    const row = el("div", "chat-item" + (current && c.id === current.id ? " active" : "") + (c.pinned ? " pinned" : ""));
    row.dataset.id = c.id;
    const a = el("a", null, c.title || "New chat");
    a.href = "#c=" + c.id;
    if (current && c.id === current.id) a.setAttribute("aria-current", "page");
    const tools = el("span", "chat-tools");
    const pin = btn(icon.pin, c.pinned ? `Unpin "${c.title}"` : `Pin "${c.title}"`, () => mutateChat(c.id, (d) => { d.pinned = !d.pinned; }), c.pinned ? "Unpin" : "Pin");
    pin.classList.toggle("on", !!c.pinned);
    const ren = btn(icon.edit, `Rename "${c.title}"`, () => startRename(row, c), "Rename");
    const arc = btn(icon.archive, `Archive "${c.title}"`, () => setArchived([c.id], true), "Archive");
    const del = btn(icon.trash, `Delete "${c.title}"`, () => deleteChat(c.id), "Delete");
    // write down how this chat's task was done, for next time (connectors.js); needs a finished reply
    const skill = hasReply(docs.get(c.id)) ?? c.replied
      ? btn(icon.skill, `Save "${c.title}" as a skill`, () => { closeRowTools(); window.Connectors?.draftSkillFromChat(c.id); }, "Save as skill")
      : null;
    // touch screens have no hover: a "more" button stays on each row and opens its tools in place
    const more = btn(MORE_ICON, `More for "${c.title}"`, () => {
      const r = more.getBoundingClientRect();
      chatMenu([c.id], { x: r.right - 200, y: r.bottom + 4 });
    }, "More");
    more.className = "chat-more";
    more.setAttribute("aria-haspopup", "menu");
    tools.append(pin, ren, ...(skill && window.Connectors?.draftSkillFromChat ? [skill] : []), arc, del, more);
    row.append(a, tools);
    const m = window.Activity?.mark("chat:" + c.id);
    if (m) row.append(actMark(m, "chat"));
    return row;
  }

  // running / needs your OK / finished-unseen mark on a sidebar row (code.js uses it too)
  function actMark(state, what) {
    const s = el("span", "act-mark");
    s.dataset.state = state;
    s.setAttribute("role", "img");
    s.title = `This ${what} ${window.Activity.LABEL[state]}`;
    s.setAttribute("aria-label", s.title);
    return s;
  }
  window.actMark = actMark;

  function startRename(row, c) {
    const input = el("input", "rename");
    input.value = c.title || ""; input.setAttribute("aria-label", "Chat name"); input.maxLength = 120;
    row.replaceChildren(input);
    input.focus(); input.select();
    let done = false;
    const finish = (save) => {
      if (done) return; done = true; input.classList.add("done");
      const t = input.value.trim();
      if (save && t && t !== c.title) mutateChat(c.id, (d) => { d.title = t; delete d.autoTitle; });
      else renderList();
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); });
    input.addEventListener("blur", () => finish(true));
  }

  // The title bar: the open chat's name (press it to rename, like the drawer's rename), its profile, and
  // whether a reply is being written. Repainted wherever the list, the open chat, or its running state changes.
  const titleBtn = el("button", "chat-title-btn", "New chat");
  titleBtn.type = "button";
  titleBtn.addEventListener("click", () => { if (current && !titleBtn.disabled) startRename(bar.name, current); });
  function paintTitle() {
    if (!bar.head) return;
    const active = !!current?.id;
    bar.head.hidden = !active;
    if (!active) {
      bar.head.classList.remove("scrolled");
      if (!titleBtn.isConnected) bar.name.replaceChildren(titleBtn);
      return;
    }
    if (bar.name.querySelector(".rename:not(.done)")) return;      // being renamed: leave the field alone
    if (!titleBtn.isConnected) bar.name.replaceChildren(titleBtn);   // back from a rename
    const named = (current.title || "").trim();
    const renamable = !!(current && !current._loading && !current._error && current.messages?.length);
    if (titleBtn.textContent !== (named || "New chat")) titleBtn.textContent = named || "New chat";
    titleBtn.classList.toggle("untitled", !named);
    titleBtn.disabled = !renamable;
    const prof = chatProfile(current);
    bar.profile.hidden = profilesList().length < 2;
    bar.profile.textContent = prof.name;
    bar.profile.classList.toggle("chat-title-unf", prof.id === "unfiltered");
    const busy = chatBusy(current);
    bar.busy.hidden = !busy;
    if (bar.busyText) {
      const nextText = (busy && lastMsg(current)?.swapStatus) || "Working";
      if (bar.busyText.textContent !== nextText) bar.busyText.textContent = nextText;
    }
    paintTitleEdge();
  }
  function paintTitleEdge() { bar.head.classList.toggle("scrolled", els.thread.scrollTop > 2); }
  els.thread.addEventListener("scroll", paintTitleEdge, { passive: true });

  async function loadDoc(id) {
    if (docs.has(id) && docs.get(id)._loaded) return docs.get(id);
    const d = await window.Api.getChat(id);
    d._loaded = true;
    adopt(d);
    return docs.get(id);
  }

  // The memory steps (in any version of a chat) that offered any of the proposals pids.
  const stepRows = (st) => (st?.proposal ? [st.proposal] : st?.proposals || []);
  function proposalSteps(o, pids, out = []) {
    if (Array.isArray(o)) for (const x of o) proposalSteps(x, pids, out);
    else if (o && typeof o === "object") {
      for (const st of Array.isArray(o.steps) ? o.steps : []) if (stepRows(st).some((p) => pids.includes(p?.id))) out.push(st);
      for (const [k, v] of Object.entries(o)) if (k !== "steps" && v && typeof v === "object") proposalSteps(v, pids, out);
    }
    return out;
  }

  // Notes under a reply were answered (learning.js): the server wrote the answers into the steps that offered
  // them (doc: the saved chat). If ours is the copy just before, carry on from the server's revision; otherwise
  // take the server's copy. Either way the change is made to our step objects too (a reply this page just
  // streamed keeps its own message object through adopt).
  function proposalAnswered(doc, pid) {
    const pids = [].concat(pid);
    const local = doc && docs.get(doc.id);
    const theirs = doc ? proposalSteps(doc.messages, pids) : [];
    if (!local?._loaded || !theirs.length) return;
    const inPlace = local.rev === doc.rev - 1;
    if (inPlace) local.rev = doc.rev;
    else adopt(doc);
    for (const st of proposalSteps(local.messages, pids)) {
      const t = theirs.find((x) => x.id === st.id);
      if (!t) continue;
      if (t.proposals) st.proposals = t.proposals;
      else { st.decided = t.decided; st.summary = t.summary; }
    }
    if (local !== current) return;
    if (!inPlace) { renderThread(); followAll(current); updateBusy(); return; }
    current.messages.forEach((m, i) => {
      if (m.role !== "assistant" || !proposalSteps([m], pids).length) return;
      const w = [...els.messages.children].find((x) => x.dataset.id === m.id);
      if (w?._parts) updateAssistant(w, m, i === current.messages.length - 1);
    });
  }

  // Replaces our copy of a chat with the server's, keeping the same object (others hold references).
  function adopt(serverDoc) {
    const local = docs.get(serverDoc.id);
    // a reply this page is streaming stays the same object (its follower writes into it)
    if (local) {
      const live = new Map(local.messages.filter((m) => followers.has(m)).map((m) => [m.id, m]));
      if (live.size) serverDoc.messages = serverDoc.messages.map((m) => {
        const mine = live.get(m.id);
        return mine && (!m.jobId || m.jobId === mine.jobId) ? mine : m;
      });
    }
    if (local) {
      for (const k of Object.keys(local)) if (k !== "_loaded") delete local[k];
      Object.assign(local, serverDoc, { _loaded: true });
    } else docs.set(serverDoc.id, Object.assign(serverDoc, { _loaded: true }));
    const c = docs.get(serverDoc.id);
    upsertMeta(c);
    return c;
  }

  // Applies a change to a chat and saves it; if another device changed it first, applies it to theirs.
  async function mutateChat(id, fn) {
    try {
      let chat = await loadDoc(id);
      for (let attempt = 0; attempt < 2; attempt++) {
        fn(chat);
        if (attempt === 0) { upsertMeta(chat); renderList(); }
        const r = await window.Api.putChat(chat);
        if (r.ok) { upsertMeta(chat); renderList(); return; }
        chat = adopt(r.conflict);
        if (chat === current) { renderThread(); followAll(chat); updateBusy(); }
      }
      throw new Error("This chat keeps changing on another device. Try again.");
    } catch (e) { toast(e.message, { error: true }); refreshList(); }
  }

  const deleteChat = (id) => deleteChats([id]);
  async function deleteChats(ids, { confirm = true } = {}) {
    const cs = chatsOf(ids);
    if (!cs.length) return;
    const what = cs.length === 1 ? `"${cs[0].title || "this chat"}"` : `${cs.length} chats`;
    if (confirm && !await Dialog.confirm(`Delete ${what}? This can't be undone.`, { ok: "Delete", danger: true })) return;
    chatSel.clear();
    for (const { id } of cs) {
      try { await window.Api.deleteChat(id); }
      catch (e) { toast(e.message, { error: true }); break; }
      list = list.filter((x) => x.id !== id);
      docs.delete(id);
      queues.delete(id); queuePaused.delete(id); pendingSteers.delete(id);
      if (current?.id === id) newChat();
    }
    saveQueues();
    saveCache(); renderList();
  }

  // for the Archive window (archive.js)
  window.ChatList = {
    archived: () => list.filter((c) => c.archived > 0),
    setArchived,
    remove: (ids) => deleteChats(ids, { confirm: false }),
    refresh: () => refreshList(),
  };

  let refreshing = null;
  async function refreshList() {
    if (refreshing) return refreshing;
    refreshing = (async () => {
      try {
        const server = await window.Api.listChats();
        const ids = new Set(server.map((c) => c.id));
        // chats only this page knows about (not saved yet) stay
        const localOnly = list.filter((c) => !ids.has(c.id) && current?.id === c.id && !current.rev);
        list = [...server, ...localOnly];
        for (const id of [...docs.keys()]) if (!ids.has(id) && !(current?.id === id && !current.rev)) docs.delete(id);
        // pull chats that changed elsewhere
        for (const meta of server) {
          const d = docs.get(meta.id);
          if (!d || (d.rev || 0) >= meta.rev) continue;
          if (d.messages.some((m) => followers.has(m))) continue; // we're streaming it ourselves
          if (d === current || d._loaded) {
            const fresh = await window.Api.getChat(meta.id);
            adopt(fresh);
            if (d === current) { renderThread(); followAll(current); updateBusy(); }
          }
        }
        if (current && current.rev && !ids.has(current.id)) { toast("This chat was deleted on another device."); newChat(); }
        // the server names a new chat after its first reply: show that name in the tab too
        const named = current && server.find((c) => c.id === current.id);
        if (named?.title && current.autoTitle && named.title !== current.title) {
          current.title = named.title; delete current.autoTitle;
        }
        renderList(); saveCache();
      } catch (e) { if (e.signedOut) noteSignedOut(); }
      finally { refreshing = null; }
    })();
    return refreshing;
  }

  // ================================================================ opening chats
  async function openChat(id) {
    const cached = docs.get(id);
    current = cached || { id, title: list.find((c) => c.id === id)?.title || "", messages: [], _loading: true };
    followMode(current);
    renderThread(); renderList(); closeDrawer(); updateBusy();
    scrollToBottom(true);
    try {
      const d = await loadDoc(id);
      if (location.hash !== "#c=" + id) return;
      current = d;
      followMode(d);
      document.title = "Shiel";
      renderThread(); renderList(); updateBusy(); scrollToBottom(true);
      followAll(d);
      applyJump();
    } catch (e) {
      if (jump?.id === id) jump = null;
      if (e.status === 404) { toast("That chat doesn't exist anymore."); newChat(); }
      else if (!cached) { current._error = e.message; renderThread(); }
    }
  }

  // Opens a chat at one message (a link from "Looked through earlier chats"). path: the version
  // switches that show it, [{id, n}], outermost first, when it is in an earlier version of an edited
  // message or reply; those are switched to, as if picked with the arrows.
  let jump = null;
  function openChatAt(id, msg, path) {
    jump = { id, msg, path: Array.isArray(path) ? path : [] };
    if (current?.id === id && !current._loading) applyJump();
    else nav("c=" + id);
  }
  function applyJump() {
    const j = jump;
    if (!j || current?.id !== j.id) return;
    jump = null;
    let switched = false, blocked = false;
    for (const step of j.path) {
      const m = current.messages.find((x) => x.id === step.id);
      if (!m || (m.n || 1) === step.n) continue;
      if (chatBusy(current)) { blocked = true; break; }
      if (m.role === "user") switchUserVersion(m, step.n); else switchVersion(m, step.n);
      switched = (m.n || 1) === step.n || switched;
    }
    const node = j.msg && [...els.messages.children].find((n) => n.dataset.id === j.msg);
    if (node) {
      node.scrollIntoView({ block: "center" });
      node.classList.add("jump-hit");
      node.tabIndex = -1;
      node.focus({ preventScroll: true });
      setTimeout(() => node.classList.remove("jump-hit"), 2400);
    }
    if (blocked) toast("That part is in an earlier version of this chat. Switch with the arrows once Shiel finishes replying.");
    else if (switched) toast("Showing the earlier version of this chat where that came up.");
  }

  // An open chat belongs to one profile: the sidebar switches to it, so the list shows its neighbours.
  function followMode(chat) {
    if (!chat?.messages?.length) return;
    const id = chatProfile(chat).id;
    if (id !== modeId()) setDefault({ profile: id });
  }

  function switchMode(id) {
    if (id === modeId()) return;
    greetingSeed = Math.random(); greetingSeed2 = Math.random();   // a new profile, a new greeting
    setDefault({ profile: id });
    if (current?.messages?.length && chatProfile(current).id !== id) newChat();
    else if (!current?.messages?.length) updateGreeting();
  }

  function paintModes() {
    const ps = profilesList(), mode = modeId();
    els.modes.hidden = ps.length < 2;
    const sig = ps.map((p) => `${p.id}:${p.name}:${p.lora > 0 && loraAvailable}`).join("|") + "@" + mode;
    if (els.modes.dataset.sig === sig) return;
    const hadFocus = els.modes.contains(document.activeElement);
    els.modes.dataset.sig = sig;
    els.modes.replaceChildren(...ps.map((p) => {
      const b = el("button", "mode-btn", p.name);
      b.type = "button"; b.dataset.id = p.id;
      b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(p.id === mode));
      b.tabIndex = p.id === mode ? 0 : -1;
      b.onclick = () => switchMode(p.id);
      return b;
    }));
    const on = els.modes.querySelector('[aria-checked="true"]');
    if (hadFocus) on?.focus();
  }
  els.modes.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const ps = profilesList();
    const i = ps.findIndex((p) => p.id === modeId());
    switchMode(ps[(i + step + ps.length) % ps.length].id);
    els.modes.querySelector('[aria-checked="true"]')?.focus();  // keep the keyboard here, not in the new chat's message box
  });

  function newChat({ keepHash = false } = {}) {
    current = null;
    greetingSeed = Math.random(); greetingSeed2 = Math.random();
    document.title = "Shiel";
    if (!keepHash && location.hash && !location.hash.startsWith("#image")) history.replaceState(null, "", location.pathname);
    renderThread(); renderList(); closeDrawer(); updateBusy();
    if (!coarse) els.input.focus({ preventScroll: true });
  }

  // ================================================================ thread rendering
  function renderThread() {
    els.messages.innerHTML = "";
    const msgs = current?.messages || [];
    els.empty.hidden = msgs.length > 0 || !!current?._loading || !!current?._error;
    if (!msgs.length) updateGreeting();
    if (current?._loading && !msgs.length) els.messages.append(el("p", "note center", "Opening chat…"));
    if (current?._error) els.messages.append(el("p", "error center", current._error));
    msgs.forEach((m, i) => els.messages.append(safeRender(m, i)));
    paintControls();
  }

  function safeRender(m, i) {
    try { return renderMessage(m, i); }
    catch (e) {
      console.error(e);
      const node = el("div", "msg " + (m.role || ""));
      node.append(el("div", "body plain", m.text || m.content || ""));
      return node;
    }
  }

  // Re-renders the open chat from message i on (a switch to another version of message i changes
  // only it and what follows it), leaving the messages above, and anything open in them, alone.
  function renderFrom(i) {
    const msgs = current.messages, kids = els.messages.children;
    while (kids.length > i) kids[kids.length - 1].remove();
    for (let k = i; k < msgs.length; k++) els.messages.append(safeRender(msgs[k], k));
  }

  let greetingSeed = Math.random(), greetingSeed2 = Math.random();
  const currentGreeting = () => ({
    title: els.greeting.textContent || "",
    sub: els.greetingSub.textContent || "",
  });
  function emitGreeting() {
    window.dispatchEvent(new CustomEvent("shiel:greeting", { detail: currentGreeting() }));
  }
  function updateGreeting() {
    const name = (S().profile?.name || "").trim().split(/\s+/)[0];
    const h = new Date().getHours();
    const timed = h >= 5 && h < 12
      ? (n) => (n ? `Good morning, ${n}` : "Good morning")
      : h >= 12 && h < 18
        ? (n) => (n ? `Good afternoon, ${n}` : "Good afternoon")
        : h >= 18 && h < 23
          ? (n) => (n ? `Good evening, ${n}` : "Good evening")
          : null;
    const pool = timed
      ? [timed, (n) => (n ? `What are you working on, ${n}?` : "What are you working on?")]
      : [(n) => (n ? `What are you working on, ${n}?` : "What are you working on?")];
    const pick = pool[Math.floor(greetingSeed * pool.length) % pool.length];
    els.greeting.textContent = pick(name);
    els.greetingSub.textContent = subline(name, h);
    emitGreeting();
    loadGreetingMemories();
  }

  // A line the model writes from the profile's memories (server: greeting_line). It is asked for once per
  // profile and new chat; until it arrives, and when there is none, the day-and-time line stands.
  const greetLines = new Map();     // profile id -> { seed, line }
  function loadGreetingMemories() {
    const prof = profileById(modeId());
    if (!prof.memory || !window.Api?.greetingLine) return;
    const got = greetLines.get(prof.id);
    if (got && got.seed === greetingSeed2) return;
    greetLines.set(prof.id, { seed: greetingSeed2, line: got?.line || "" });
    window.Api.greetingLine(prof.id).then((line) => {
      greetLines.set(prof.id, { seed: greetingSeed2, line });
      if (line && modeId() === prof.id) paintGreetingSub();
    }).catch(() => {});
  }
  function paintGreetingSub() {
    const name = (S().profile?.name || "").trim().split(/\s+/)[0];
    els.greetingSub.textContent = subline(name, new Date().getHours());
    emitGreeting();
  }

  // The quiet line under the greeting: tied to the day and hour, and to the name when there is one.
  function subline(name, h) {
    const d = new Date(), day = d.getDay();
    const dayName = d.toLocaleDateString(undefined, { weekday: "long" });
    const n = name ? `, ${name}` : "";
    const pool = [`Happy ${dayName}${n}. Ask anything, or pick up where you left off.`];
    if (day === 1) pool.push(`A fresh week${n}. What's first on the list?`);
    else if (day === 5) pool.push(`Almost the weekend${n}. Let's wrap up what matters.`);
    else if (day === 0 || day === 6) pool.push(`A calm ${dayName}${n}. Take your time with it.`);
    else pool.push(`Midweek${n}. What can I take off your plate?`);
    if (h >= 5 && h < 12) pool.push(`Early start${n}? Let's make it count.`);
    else if (h >= 18 || h < 5) pool.push(h >= 23 || h < 5 ? `Burning the midnight oil${n}? I'm here.` : `Winding down${n}? One more thing to sort out?`);
    const prof = profileById(modeId());
    if (profilesList().length > 1) pool.push(`${prof.name} mode${n}. What do you need?`);
    const made = greetLines.get(prof.id)?.line;
    if (made) return made;
    return pool[Math.floor(greetingSeed * 1000) % pool.length];
  }

  function renderMessage(m, i) {
    const wrap = el("div", "msg " + m.role);
    wrap.dataset.id = m.id || "";
    // a chat brought in from another app (importer.py) says so above its first message
    if (i === 0 && current?.import?.label) {
      const when = current.import.at ? new Date(current.import.at).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";
      wrap.append(el("p", "import-note", `Imported from ${current.import.label}${when ? ` on ${when}` : ""}. Tool steps show what ran there; nothing runs again here.`));
    }
    if (m.role === "user") {
      if (m.files?.length) wrap.append(window.Media.messageFiles(m.files));
      if (m.images?.length) {   // chats saved before files moved to the server
        const imgs = el("div", "msg-files");
        for (const src of m.images) { const b = el("span", "mf-img"); const im = new Image(); im.src = src; im.alt = "Attached image"; b.append(im); imgs.append(b); }
        wrap.append(imgs);
      }
      if (m.text) {
        const bubble = el("div", "bubble");
        const slash = /^\/[A-Za-z0-9][\w.:-]*/.exec(m.text);   // a /skill or /app the user picked
        if (slash) bubble.append(el("span", "slash-tok", slash[0]), m.text.slice(slash[0].length));
        else bubble.textContent = m.text;
        wrap.append(bubble);
      }
      const a = el("div", "actions user-actions");
      // an edited message: its earlier versions, each with the replies that followed it
      if (hasVersions(m)) a.append(versionSwitcher(m, "Your message", (n, label) => switchUserVersion(m, n, label)));
      a.append(btn(icon.copy, "Copy message", (b) => copy(m.text || "", b), "Copy"));
      if (!chatBusy(current)) a.append(btn(icon.edit, "Edit message", () => editMessage(wrap, m), "Edit"));
      wrap.append(a);
      return wrap;
    }
    fillAssistant(wrap, m, i === current.messages.length - 1);
    return wrap;
  }

  function fillAssistant(wrap, m, isLast) {
    wrap.innerHTML = "";
    wrap._len = -1;
    wrap._think = null;
    const parts = {
      thinking: el("div", "slot-thinking"), steps: el("div", "slot-steps"), results: el("div", "slot-results"),
      body: el("div", "body" + (m.streaming ? " pending" : "")), status: el("div", "slot-status"),
      learn: el("div", "slot-learn"), foot: el("div", "slot-foot"),
    };
    wrap._parts = parts;
    wrap.append(parts.thinking, parts.steps, parts.results, parts.body, parts.status, parts.learn, parts.foot);
    updateAssistant(wrap, m, isLast, true);
  }

  // Updates only what changed, so expanded sections, scroll positions and selections survive streaming.
  function updateAssistant(wrap, m, isLast, full = false) {
    const p = wrap._parts;
    // thinking: its row stands alone, or leads the run of steps that follows (renderSteps moves it there)
    let d = wrap._think;
    if (m.reasoning) {
      if (!d) {
        d = wrap._think = el("details", "thinking");
        // one quiet row: the doorway (lit while thinking), what happened, a chevron
        d.innerHTML = `<summary><span class="door sm" aria-hidden="true"></span><span class="think-label"></span>${icon.chevron}</summary>`;
        d.append(el("div", "thoughts"));
        d.ontoggle = () => { m.thinkingOpen = d.open; };
        if (m.thinkingOpen) d.open = true;
        p.thinking.append(d);
      }
      d.className = "thinking" + (m.thinkingLive ? " live" : "");
      d.querySelector("summary .door").className = "door sm" + (m.thinkingLive ? " live" : " off");
      const secs = m.thinkMs ? Math.max(1, Math.round(m.thinkMs / 1000)) : 0;
      const lab = d.querySelector(".think-label");
      lab.className = "think-label" + (m.thinkingLive ? " live-text" : "");
      lab.textContent = m.thinkingLive ? "Thinking…" : secs ? `Thought for ${secs}s` : "Thoughts";
      const t = d.querySelector(".thoughts");
      if (t.textContent.length !== m.reasoning.trim().length) t.textContent = m.reasoning.trim();
    } else if (d) { d.remove(); d = wrap._think = null; }

    // steps and their media
    const sig = JSON.stringify([d ? [!!m.thinkingLive, m.thinkMs] : 0, (m.steps || []).map((s) => [s.id, s.running, s.ok, !!s.media, s.image?.id, s.progress, s.download, s.task, !!s.approval, s.decision, s.decided, s.summary, s.proposals?.map((r) => r.decided)])]);
    if (full || sig !== wrap._stepSig) {
      wrap._stepSig = sig;
      const scrolled = d?.querySelector(".thoughts").scrollTop;   // moving the row would lose the reader's place
      const box = m.steps?.length ? renderSteps(m.steps, m, d, d?.parentNode === p.thinking) : null;
      p.steps.replaceChildren(...(box ? [box] : []));
      if (d) {
        if (!box?.contains(d)) p.thinking.append(d);
        d.querySelector(".thoughts").scrollTop = scrolled;
      }
      p.results.replaceChildren(...renderResults(m.steps || []));
    }

    // body
    if (full || (m.content || "").length !== wrap._len) {
      wrap._len = (m.content || "").length;
      p.body.innerHTML = window.renderMarkdown(m.content || "", { images: imagesOf(m) });
      window.enhanceMarkdown(p.body, { final: !m.streaming });
    }
    p.body.className = "body" + (m.streaming ? " pending" : "");

    // status
    p.status.replaceChildren();
    if (m.reconnecting) p.status.append(el("p", "note", m.reconnecting));
    else if (m.swapStatus && m.streaming && !m.content && !m.reasoning && !(m.steps?.length)) p.status.append(el("p", "note", m.swapStatus));
    if (m.error) {
      // what happened, and (on the latest reply) a way to try again
      const e = el("div", "error");
      e.setAttribute("role", "alert");
      e.append(el("span", "error-text", m.error));
      if (isLast && !m.streaming && current?.messages.includes(m)) {
        const again = el("button", "btn-retry", "Try again");
        again.type = "button";
        again.onclick = () => regenerate();
        e.append(again);
      }
      p.status.append(e);
    }
    if (m.truncated && !m.streaming) p.status.append(el("p", "note", "The reply hit the length limit and stopped. Ask Shiel to continue."));

    // what it asked to remember or forget, waiting for your OK (learning.js)
    const learnSig = m.streaming ? "" : (m.steps || []).map((s) => stepRows(s).map((r) => r.id).join(",")).join(",");
    if (full || learnSig !== wrap._learnSig) {
      wrap._learnSig = learnSig;
      if (learnSig.replace(/,/g, "") && window.Learning) window.Learning.mount(p.learn, m, current);
      else p.learn.replaceChildren();
    }

    // footer: sources + actions
    if (full || !m.streaming) {
      p.foot.replaceChildren();
      if (!m.streaming) {
        const chips = window.Media.sourceChips(sourcesOf(m));
        if (chips) p.foot.append(chips);
        p.foot.append(actionsFor(m, isLast));
      }
    }
  }

  // image URL -> signed proxy address, for pictures this reply's tools returned
  function imagesOf(m) {
    const map = new Map();
    const key = window.Embeds.urlKey;
    for (const st of m.steps || []) for (const it of st.media || []) {
      if (it.image && it.image_p) map.set(key(it.image), it.image_p);
      if (it.thumbnail && it.thumbnail_p) map.set(key(it.thumbnail), it.thumbnail_p);
    }
    return map;
  }

  function sourcesOf(m) {
    const out = [];
    const linked = new Set([...(m.content || "").matchAll(/\]\((https?:\/\/[^)\s]+)\)/g)].map((x) => x[1]));
    for (const st of m.steps || []) {
      if (st.ok === false) continue;
      if (st.name === "fetch_url") out.push(...(st.sources || []));
      if (st.name === "web_search") out.push(...(st.sources || []).filter((s) => linked.has(s.url)));
    }
    return out;
  }

  function actionsFor(m, isLast) {
    const a = el("div", "actions");
    if (hasVersions(m)) a.append(versionSwitcher(m, "Reply", (n, label) => switchVersion(m, n, label)));
    if (m.content) a.append(btn(icon.copy, "Copy reply", (b) => copy(m.content, b), "Copy"));
    if (isLast) a.append(btn(icon.retry, "Regenerate", regenerate));
    // the finished chat's last reply: write down how this was done, for next time (connectors.js)
    // (connectors.js loads after this file, so it's looked up on click: the first paint may come before it)
    if (isLast && (m.content || m.steps?.length) && current?.messages.includes(m)) {
      const chatId = current.id;
      const s = btn(icon.skill, "", () => window.Connectors?.draftSkillFromChat(chatId));
      s.classList.add("act-label");
      s.removeAttribute("aria-label");   // named by its text
      s.removeAttribute("data-tooltip");
      s.append(el("span", null, "Save as skill"));
      a.append(s);
    }
    if (m.lora) a.append(el("span", "tag", "Unfiltered"));
    if (m.stopped) a.append(el("span", "stat", "Stopped"));
    if (m.steered) a.append(el("span", "stat", "Steered"));
    // the speed is a technical detail: shown only with Settings > Appearance > Show technical details
    // (CSS hides it otherwise); last, so hiding it never moves the others
    if (m.tps) {
      const sp = el("span", "stat speed", `${m.tps.toFixed(0)} tok/s`);
      sp.title = "How fast this reply was written, in tokens (word pieces) per second";
      a.append(sp);
    }
    return a;
  }

  // Versions of a message (m.alts, m.n): regenerated replies, or edits of a user message.
  function hasVersions(m) { return Array.isArray(m.alts) && m.alts.length > 0; }
  // "‹ 2 / 3 ›". pick(n, label) shows version n; label is the button used, so focus can go back to it.
  function versionSwitcher(m, what, pick) {
    const n = m.n || 1, nums = [n, ...m.alts.map((x) => x.n)].sort((x, y) => x - y);
    const pos = nums.indexOf(n), total = nums.length;
    const v = el("span", "versions");
    v.setAttribute("role", "group");
    v.setAttribute("aria-label", `${what}, version ${pos + 1} of ${total}`);   // read out when focus lands in it
    const prev = btn(icon.left, "Previous version", () => pick(nums[pos - 1], "Previous version"), "Previous");
    const next = btn(icon.chevron, "Next version", () => pick(nums[pos + 1], "Next version"), "Next");
    prev.disabled = pos === 0; next.disabled = pos === total - 1;
    const num = el("span", "vnum", `${pos + 1} / ${total}`);
    num.setAttribute("aria-hidden", "true");   // the group's label says it in words
    v.append(prev, num, next);
    // replies from different models (imported side-by-side answers): say whose this one is
    if (m.model && m.alts.some((x) => x.model && x.model !== m.model)) {
      v.append(el("span", "vmodel", m.model));
      v.setAttribute("aria-label", `${what} from ${m.model}, version ${pos + 1} of ${total}`);
    }
    return v;
  }
  // After a switch re-renders a message, the keyboard stays on its switcher (the same arrow if it can
  // still go that way, else the other one).
  function refocusSwitcher(node, label) {
    if (!label || !node) return;
    const bs = [...node.querySelectorAll(".versions button")];
    (bs.find((b) => b.getAttribute("aria-label") === label && !b.disabled) || bs.find((b) => !b.disabled))?.focus();
  }

  const host = (u) => window.Media.host(u) || u;
  // The model's image tools that show as an ordinary step row: [while running, done, failed]
  const IMAGE_LABELS = {
    image_queue: (a) => a.action === "cancel" ? ["Canceling images…", "Canceled images", "Couldn't cancel"]
      : ["Checking the image queue…", "Checked the image queue", "Couldn't check the image queue"],
    image_settings: (a, st) => a.set ? ["Changing image settings…", st.summary === "no change" ? "Image settings unchanged" : "Changed image settings", "Couldn't change image settings"]
      : ["Reading image settings…", "Image settings", "Couldn't read image settings"],
    remove_lora: (a) => [`Removing ${a.name || "a LoRA"}…`, `Removed ${a.name || "a LoRA"}`, "Couldn't remove the LoRA"],
    list_loras: () => ["Listing LoRAs…", "Listed LoRAs", "Couldn't list LoRAs"],
    civitai_search: (a) => [`Searching Civitai for “${a.query || ""}”…`, `Searched Civitai for “${a.query || ""}”`, "Couldn't search Civitai"],
    add_lora: (a, st) => [st.download && window.loraDownloadText ? window.loraDownloadText(st.download) : "Adding a LoRA…",
      "Added a LoRA", "Couldn't add the LoRA"],
    danbooru_prompt: () => ["Writing Danbooru tags…", "Wrote Danbooru tags", "Couldn't write the tags"],
    queue_images: (a, st) => [st.download && window.loraDownloadText ? window.loraDownloadText(st.download)
      : st.task ? `Writing tags for task ${st.task} of ${a.tasks?.length || st.task}…` : "Queueing images…",
      "Queued images", "Couldn't queue the images"],
  };

  const IMAGE_STEPS = new Set(["generate_image", "queue_images", "danbooru_prompt"]);
  // Runs of ordinary steps fold into one row ("Thought for 4s, searched the web 3 times, read 2 pages");
  // a chevron opens them. Image cards stand on their own and end a run.
  const pl = (n, one, many) => window.StepGroup.plural(n, one, many);
  const STEP_CATS = {
    think: (rs) => rs[0].label,
    search: (rs, a) => `${a ? "Searching" : "Searched"} the web${rs.length > 1 ? ` ${rs.length} times` : ""}`,
    page: (rs, a) => `${a ? "Reading" : "Read"} ${pl(rs.length, "page")}`,
    doc: (rs, a) => `${a ? "Reading" : "Read"} ${pl(rs.length, "document")}`,
    memory: (rs, a) => `${a ? "Updating" : "Updated"} memory`,
    chats: (rs, a) => `${a ? "Looking through" : "Looked through"} earlier chats`,
    imgtool: (rs, a) => `${a ? "Using" : "Used"} ${pl(rs.length, "image tool")}`,
    connector: (rs, a) => `${a ? "Using" : "Used"} ${pl(rs.length, "connector tool")}`,
    other: (rs, a) => `${a ? "Using" : "Used"} ${pl(rs.length, "tool")}`,
    compact: (rs, a) => `${a ? "Summarizing" : "Summarized"} earlier messages`,
  };
  function stepCat(st) {
    if (st.name === "web_search") return "search";
    if (st.name === "fetch_url") return "page";
    if (st.name === "read_file") return "doc";
    if (["remember", "forget", "review_memories"].includes(st.name)) return "memory";
    if (st.name === "search_chat") return "chats";
    if (st.name === "compact_context") return "compact";
    if (IMAGE_LABELS[st.name]) return "imgtool";
    if (window.Connectors?.isStep(st.name)) return "connector";
    return "other";
  }
  // think: the reply's thinking row, if it has one; thinkAlone: it stood on its own until now
  function renderSteps(steps, m, think, thinkAlone) {
    const box = el("div", "steps");
    let run = [];
    const flush = () => {
      if (!run.length) return;
      const key = run[0].id;
      if (think) {
        const secs = m.thinkMs ? Math.max(1, Math.round(m.thinkMs / 1000)) : 0;
        if (think.open && thinkAlone) openSteps.add("g:" + key);   // someone is reading it: don't fold it away
        run.unshift({ node: think, cat: "think", aside: true, running: !!m.thinkingLive,
                      label: m.thinkingLive ? "Thinking" : secs ? `Thought for ${secs}s` : "Thought" });
        think = null;
      }
      box.append(...window.StepGroup.build(run, { key, cats: STEP_CATS, open: openSteps }));
      run = [];
    };
    for (const st of steps) {
      if (IMAGE_STEPS.has(st.name) && window.renderImageStep) {
        try { const node = window.renderImageStep(st); if (node) { flush(); think = null; box.append(node); continue; } } catch (e) { console.error(e); }
      }
      const d = el("details", "step" + (st.running ? " live" : "") + (st.ok === false ? " failed" : ""));
      if (openSteps.has(st.id)) d.open = true;
      d.ontoggle = () => { if (d._auto) { d._auto = false; return; } if (d.open) openSteps.add(st.id); else openSteps.delete(st.id); };
      const sum = el("summary");
      const label = el("span", "step-label");
      const kind = st.args?.type;
      let ico = icon.page;
      if (st.name === "web_search") {
        ico = kind === "images" ? icon.photo : kind === "videos" ? icon.film : icon.search;
        const what = kind === "images" ? "photos of" : kind === "videos" ? "videos of" : "";
        const verb = st.running ? "Searching" : st.ok === false ? "Couldn't search" : "Searched";
        label.textContent = `${verb} ${what} “${st.args?.query || ""}”`.replace("  ", " ");
      } else if (st.name === "fetch_url") {
        label.textContent = `${st.running ? "Reading" : st.ok === false ? "Couldn't open" : "Read"} ${host(st.args?.url || "")}`;
      } else if (st.name === "read_file") {
        label.textContent = `${st.running ? "Reading" : "Read"} ${st.summary || "your document"}`;
      } else if (st.name === "search_vault") {
        ico = icon.search;
        label.textContent = st.running ? "Searching Obsidian" : st.ok === false ? "Couldn't search Obsidian" : "Searched Obsidian";
      } else if (st.name === "read_vault_note") {
        label.textContent = st.running ? "Reading Obsidian note" : st.ok === false ? "Couldn't read Obsidian note" : "Read Obsidian note";
      } else if (st.name === "remember" || st.name === "forget") {
        ico = icon.memory;
        const verb = st.name === "remember" ? ["Remembering", "Remembered", "Couldn't remember"] : ["Forgetting", "Forgot", "Couldn't forget"];
        const what = st.summary || st.args?.text || "";
        // queued for your OK (the card under the reply asks), then what you answered (the edited words, if changed)
        if (st.pending) verb[1] = st.name === "remember"
          ? { approved: "Remembered", dismissed: "Not saved" }[st.decided] || "Asked you before remembering"
          : { approved: "Forgot", dismissed: "Kept" }[st.decided] || "Asked you before forgetting";
        label.textContent = st.running ? `${verb[0]}…` : st.ok === false ? verb[2] : `${verb[1]}: ${what}`;
      } else if (st.name === "review_memories") {
        ico = icon.memory;
        const rows = st.proposals || [];
        label.textContent = st.running ? "Reviewing memory…" : st.ok === false ? "Couldn't review memory"
          : !rows.length ? "Reviewed memory: nothing to change"
          : rows.every((r) => r.decided) && window.Learning
            ? window.Learning.summary(rows.map((r) => ({ kind: r.kind, status: r.decided }))).replace(/\.$/, "")
            : `Asked you about ${rows.length} memory change${rows.length === 1 ? "" : "s"}`;
      } else if (st.name === "search_chat") {
        ico = icon.search;
        const reading = !!st.args?.chat_id;
        label.textContent = st.running ? (reading ? "Reading an earlier chat…" : "Looking through earlier chats…")
          : st.ok === false ? (reading ? "Couldn't open that earlier chat" : "Couldn't look through earlier chats")
          : reading ? "Read an earlier chat" : "Looked through earlier chats";
      } else if (st.name === "compact_context") {   // older turns folded into a summary (server compaction.py)
        ico = '<svg viewBox="0 0 24 24"><path d="M4 14h6v6M20 10h-6V4M10 14l-6 6M14 10l6-6"/></svg>';
        label.textContent = st.running ? "Summarizing earlier messages…"
          : st.ok === false ? "Couldn't summarize earlier messages" : "Summarized earlier messages";
      } else if (IMAGE_LABELS[st.name]) {
        ico = icon.photo;
        const [going, done, failed] = IMAGE_LABELS[st.name](st.args || {}, st);
        label.textContent = st.running ? going : st.ok === false ? failed : done;
      } else if (window.Connectors?.isStep(st.name)) {
        const r = window.Connectors.stepLabel(st);
        ico = r.icon || icon.tool; label.textContent = r.label;
      } else { ico = icon.tool; label.textContent = st.name.replace(/_/g, " "); }
      // running: the lit doorway in the icon's place, and the label being worked on
      sum.innerHTML = st.ok === false ? icon.warn : st.running ? '<span class="door sm live" aria-hidden="true"></span>' : ico;
      if (st.running) label.classList.add("live-text");
      sum.append(label);
      const quiet = ["read_file", "remember", "forget", "review_memories"].includes(st.name);
      if (st.ok === false) {
        // the reason gets its own line and wraps; a summary next to the label would push it off screen
        sum.append(el("span", "step-error", st.error || "Failed."));
      } else {
        const meta = el("span", "step-meta", st.running || quiet ? "" : (st.summary || ""));
        if (meta.textContent) sum.append(meta);
      }
      d.append(sum);
      const extra = window.Connectors?.isStep(st.name) ? window.Connectors.stepBody(st, m) : null;
      if (extra) { d.append(extra); if (st.approval) { d.open = true; d._auto = true; } }   // opened for the question only
      if (st.name === "search_chat" && st.chats?.length) {
        // each chat it found or read, as a link that opens it (at the message, in the right version)
        const ul = el("ul", "sources chat-hits");
        for (const c of st.chats) {
          const li = el("li");
          const a = el("a", null, c.title || "Untitled chat");
          a.href = "#c=" + encodeURIComponent(c.id);
          a.onclick = (e) => { if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; e.preventDefault(); openChatAt(c.id, c.msg, c.path); };
          li.append(a, el("span", null, c.path?.length ? `${c.date} · an earlier version` : c.date || ""));
          ul.append(li);
        }
        d.append(ul);
      } else if (st.name === "compact_context" && st.text) {
        const t = el("div", "step-text");   // what the model now remembers of the turns above
        t.innerHTML = window.renderMarkdown(st.text);
        d.append(t);
      } else if (st.sources?.length) {
        const ul = el("ul", "sources");
        for (const src of st.sources) {
          const li = el("li");
          const a = el("a", null, src.title || src.url);
          a.href = /^https?:/i.test(src.url) ? src.url : "#";
          a.target = "_blank"; a.rel = "noopener noreferrer";
          li.append(a, el("span", null, host(src.url)));
          ul.append(li);
        }
        d.append(ul);
      } else if (!extra) sum.classList.add("bare");
      run.push({ node: d, id: st.id, cat: stepCat(st), running: !!st.running, failed: st.ok === false, waiting: !!st.approval,
                 what: st.args?.query || (st.args?.url ? host(st.args.url) : "") || st.summary || "",
                 icon: st.ok === false ? icon.warn : ico });
    }
    flush();
    return box;
  }

  // All photos from a reply's searches in one grid, all videos in one row.
  function renderResults(steps) {
    const photos = [], videos = [], seenP = new Set(), seenV = new Set();
    for (const st of steps) for (const it of st.media || []) {
      if (it.type === "image" && it.image && !seenP.has(it.image)) { seenP.add(it.image); photos.push(it); }
      if (it.type === "video" && it.url && !seenV.has(it.url)) { seenV.add(it.url); videos.push(it); }
    }
    const out = [];
    if (photos.length) out.push(window.Media.gallery(photos));
    if (videos.length) out.push(window.Media.videoRow(videos));
    return out;
  }

  function btn(svg, label, fn, tooltip = label) {
    const b = el("button");
    b.type = "button"; b.innerHTML = svg;
    if (label) b.setAttribute("aria-label", label);
    if (tooltip) b.dataset.tooltip = tooltip;
    b.onclick = (e) => { e.preventDefault(); fn(b); };
    return b;
  }

  async function copy(text, b) {
    try { await navigator.clipboard.writeText(text); }
    catch {
      const ta = document.createElement("textarea");
      ta.value = text; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
    }
    if (b) {
      const old = b.innerHTML;
      b.innerHTML = b.dataset.copy !== undefined ? icon.check + "Copied" : icon.check;
      setTimeout(() => { b.innerHTML = old; }, 1400);
    }
  }
  els.messages.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (b) copy(b.closest(".code").querySelector("code").textContent, b);
  });

  // ---------------------------------------------------------------- scrolling
  let stick = true;
  els.thread.addEventListener("scroll", () => {
    const t = els.thread;
    stick = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
  }, { passive: true });
  function scrollToBottom(force) { if (force || stick) els.thread.scrollTop = els.thread.scrollHeight; }

  // ================================================================ sending & queue
  const lastMsg = (chat) => chat?.messages[chat.messages.length - 1];
  const chatBusy = (chat) => { const m = lastMsg(chat); return !!(m && m.role === "assistant" && m.streaming); };
  const midSessionMode = () => {
    const v = S().defaults?.midSession;
    return v === "steer" || v === "interrupt" ? v : "queue";
  };
  const hasDraft = () => !!(els.input.value.trim() || pending.some((a) => a.state === "ready"));
  const queueOf = (chat) => (chat?.id && queues.get(chat.id)) || [];
  function ensureQueue(chat) {
    let q = queues.get(chat.id);
    if (!q) { q = []; queues.set(chat.id, q); }
    return q;
  }
  function loadQueues() {
    try {
      const raw = JSON.parse(localStorage.getItem(QUEUE_KEY) || "{}");
      if (!raw || typeof raw !== "object") return;
      for (const [cid, arr] of Object.entries(raw)) {
        if (Array.isArray(arr) && arr.length) {
          queues.set(cid, arr.filter((x) => x && (typeof x.text === "string" || Array.isArray(x.files))));
        }
      }
    } catch {}
  }
  function saveQueues() {
    try {
      const out = {};
      for (const [cid, arr] of queues.entries()) if (arr.length) out[cid] = arr;
      if (Object.keys(out).length) localStorage.setItem(QUEUE_KEY, JSON.stringify(out));
      else localStorage.removeItem(QUEUE_KEY);
    } catch {}
  }
  function formatFilesSummary(files) {
    if (!files?.length) return "";
    if (files.length === 1) return files[0].name || "1 attachment";
    return `${files.length} attachments`;
  }

  function renderQueue() {
    if (!els.queue) return;
    const chat = current;
    const cid = chat?.id;
    const q = cid ? queueOf(chat) : [];
    const steerItem = cid ? pendingSteers.get(cid) : null;
    if (!q.length && !steerItem) {
      els.queue.hidden = true;
      els.queue.classList.remove("is-paused", "is-steering");
      els.queue.replaceChildren();
      return;
    }
    const paused = !!cid && queuePaused.has(cid) && !steerItem;
    const busy = chatBusy(chat);
    els.queue.hidden = false;
    els.queue.classList.toggle("is-paused", paused);
    els.queue.classList.toggle("is-steering", !!steerItem);

    const head = el("div", "cq-head");
    const status = el("div", "cq-status");
    const dot = el("span", "cq-dot"); dot.setAttribute("aria-hidden", "true");
    const statusText = steerItem
      ? "Steering after current step…"
      : paused
        ? (q.length === 1 ? "Paused · 1 message" : `Paused · ${q.length} messages`)
        : (q.length === 1 ? "Up next" : `Queued · ${q.length}`);
    status.append(dot, el("span", null, statusText));
    const headActs = el("div", "cq-head-acts");
    if (paused && !busy && q.length) {
      const resume = el("button", "btn-quiet small cq-head-btn", "Resume");
      resume.type = "button";
      resume.onclick = () => resumeQueue(chat);
      headActs.append(resume);
    }
    if (!steerItem && (q.length > 1 || paused)) {
      const clear = el("button", "btn-quiet small cq-head-btn", "Clear");
      clear.type = "button";
      clear.onclick = () => clearQueue(chat);
      headActs.append(clear);
    }
    head.append(status, headActs);

    const listEl = el("div", "cq-list");
    listEl.setAttribute("role", "list");

    if (steerItem) {
      const row = el("div", "cq-item");
      row.setAttribute("role", "listitem");
      row.append(el("span", "cq-num", "→"));
      const tx = el("div", "cq-text");
      const preview = (steerItem.text || "").replace(/\s+/g, " ").trim() || formatFilesSummary(steerItem.files);
      tx.append(el("div", "cq-preview", preview));
      if ((steerItem.text || "").trim() && steerItem.files?.length) tx.append(el("div", "cq-meta", formatFilesSummary(steerItem.files)));
      row.append(tx);
      listEl.append(row);
    }

    q.forEach((item, idx) => {
      const row = el("div", "cq-item");
      row.setAttribute("role", "listitem");
      row.dataset.qid = item.id;
      row.append(el("span", "cq-num", String(idx + 1)));

      const tx = el("div", "cq-text");
      const cleanText = (item.text || "").replace(/\s+/g, " ").trim();
      tx.append(el("div", "cq-preview", cleanText || formatFilesSummary(item.files) || "Message"));
      if (cleanText && item.files?.length) tx.append(el("div", "cq-meta", formatFilesSummary(item.files)));

      const tools = el("div", "cq-tools");
      if (busy) {
        const sb = btn(icon.steer, "Steer active reply with this message", () => steerQueuedItem(chat, item.id), "Steer");
        sb.classList.add("cq-btn");
        tools.append(sb);
      }
      const nowBtn = btn(icon.sendNow, busy ? "Interrupt and send now" : "Send now", () => sendQueuedNow(chat, item.id), "Send now");
      nowBtn.classList.add("cq-btn");
      const editBtn = btn(icon.edit, "Edit queued message", () => editQueuedItem(chat, item.id), "Edit");
      editBtn.classList.add("cq-btn");
      tools.append(nowBtn, editBtn);

      if (q.length > 1) {
        const upBtn = btn(icon.up, "Move message up", () => moveQueuedItem(chat, item.id, -1), "Move up");
        upBtn.classList.add("cq-btn"); upBtn.disabled = idx === 0;
        const dnBtn = btn(icon.down, "Move message down", () => moveQueuedItem(chat, item.id, 1), "Move down");
        dnBtn.classList.add("cq-btn"); dnBtn.disabled = idx === q.length - 1;
        tools.append(upBtn, dnBtn);
      }

      const rmBtn = btn(icon.trash, "Remove queued message", () => removeQueuedItem(chat, item.id), "Remove");
      rmBtn.classList.add("cq-btn", "danger");
      tools.append(rmBtn);

      const more = btn(MORE_ICON, "Queued message actions", () => {
        const r = more.getBoundingClientRect();
        openQueueMenu(chat, item, idx, q.length, { x: r.right - 200, y: r.bottom + 4 });
      }, "Actions");
      more.classList.add("cq-btn", "cq-more");
      more.setAttribute("aria-haspopup", "menu");
      tools.append(more);

      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        openQueueMenu(chat, item, idx, q.length, { x: e.clientX, y: e.clientY });
      });

      row.append(tx, tools);
      listEl.append(row);
    });

    els.queue.replaceChildren(head, listEl);
  }

  function openQueueMenu(chat, item, idx, total, at) {
    const busy = chatBusy(chat);
    window.ContextMenu.show(at, [
      busy ? { label: "Steer reply", icon: icon.steer, run: () => steerQueuedItem(chat, item.id) } : null,
      { label: busy ? "Interrupt & send now" : "Send now", icon: icon.sendNow, run: () => sendQueuedNow(chat, item.id) },
      { label: "Edit", icon: icon.edit, run: () => editQueuedItem(chat, item.id) },
      total > 1 ? { label: "Move up", icon: icon.up, disabled: idx === 0, run: () => moveQueuedItem(chat, item.id, -1) } : null,
      total > 1 ? { label: "Move down", icon: icon.down, disabled: idx === total - 1, run: () => moveQueuedItem(chat, item.id, 1) } : null,
      { separator: true },
      { label: "Remove", icon: icon.trash, danger: true, run: () => removeQueuedItem(chat, item.id) },
    ], { label: "Queued message" });
  }

  function popQueuedItem(chat, qid) {
    const q = queues.get(chat?.id);
    if (!q) return null;
    const i = q.findIndex((x) => x.id === qid);
    if (i < 0) return null;
    const [item] = q.splice(i, 1);
    if (!q.length) { queues.delete(chat.id); queuePaused.delete(chat.id); }
    saveQueues();
    if (current === chat) renderQueue();
    return item;
  }

  function removeQueuedItem(chat, qid) { popQueuedItem(chat, qid); }

  function moveQueuedItem(chat, qid, delta) {
    const q = queues.get(chat?.id);
    if (!q) return;
    const i = q.findIndex((x) => x.id === qid);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= q.length) return;
    [q[i], q[j]] = [q[j], q[i]];
    saveQueues();
    if (current === chat) renderQueue();
  }

  function clearQueue(chat) {
    if (!chat?.id) return;
    queues.delete(chat.id);
    queuePaused.delete(chat.id);
    saveQueues();
    if (current === chat) renderQueue();
  }

  async function resumeQueue(chat) {
    if (!chat?.id || chatBusy(chat)) return;
    queuePaused.delete(chat.id);
    const q = queues.get(chat.id);
    if (!q?.length) { renderQueue(); return; }
    const next = q.shift();
    if (!q.length) queues.delete(chat.id);
    saveQueues();
    if (current === chat) renderQueue();
    await dispatchMessage(chat, next, { silentConflict: true });
  }

  async function editQueuedItem(chat, qid) {
    if ((els.input.value.trim() || pending.length) && !await Dialog.confirm("Replace your current draft with this queued message?", { ok: "Replace" })) return;
    const item = popQueuedItem(chat, qid);
    if (!item) return;
    restoreDraft(item);
  }

  async function sendQueuedNow(chat, qid) {
    const item = popQueuedItem(chat, qid);
    if (!item) return;
    queuePaused.delete(chat.id);
    if (chatBusy(chat)) await interruptWithItem(chat, item);
    else await dispatchMessage(chat, item, { silentConflict: true });
  }

  async function steerQueuedItem(chat, qid) {
    const item = popQueuedItem(chat, qid);
    if (!item) return;
    queuePaused.delete(chat.id);
    await steerWithItem(chat, item);
  }

  function params(chat) {
    const d = S().defaults || {};
    const p = { reasoning_effort: d.effort || "high" };
    if (p.reasoning_effort === "off") Object.assign(p, { temperature: 0.7, top_p: 0.8, presence_penalty: 1.5 });
    // the server sets the strength from the chat's profile; this says the adapter is loaded
    if (loraAvailable) p.lora = [{ id: 0, scale: chatProfile(chat).lora > 0 ? 1.0 : 0.0 }];
    const chosenModel = chosenModelId(chat);
    if (chosenModel && (multiModel || chat?.model)) p.model = chosenModel;
    return p;
  }

  function takeComposerDraft() {
    if (pending.some((a) => a.state === "uploading")) { toast("Wait for the attachments to finish uploading."); return null; }
    const text = els.input.value.trim();
    const ready = pending.filter((a) => a.state === "ready");
    if (!text && !ready.length) return null;
    const files = ready.map((a) => (a.kind === "video"
      ? { id: a.frames[0].id, kind: "video", name: a.name, duration: a.duration, frames: a.frames }
      : window.Api.fileRef(a.file)));
    for (const a of pending) if (a.preview?.startsWith("blob:")) URL.revokeObjectURL(a.preview);
    pending = []; renderAttachments();
    els.input.value = ""; autosize(); updateSend();
    return { id: uid(), text, files };
  }

  function restoreDraft(item) {
    for (const a of pending) if (a.preview?.startsWith("blob:")) URL.revokeObjectURL(a.preview);
    pending = (item.files || []).map((f) => {
      if (f.kind === "video") return { key: uid(), kind: "video", name: f.name, duration: f.duration, state: "ready", frames: f.frames, preview: f.frames?.[0] ? window.Api.fileUrl(f.frames[0].id) : "" };
      if (f.kind === "image") return { key: uid(), kind: "image", name: f.name, state: "ready", file: f, preview: window.Api.fileUrl(f.id) };
      return { key: uid(), kind: "document", name: f.name, state: "ready", file: f };
    });
    els.input.value = item.text || "";
    renderAttachments(); autosize(); updateSend();
    els.input.focus({ preventScroll: true });
    els.input.setSelectionRange(els.input.value.length, els.input.value.length);
  }

  function ensureChatForDraft(item) {
    if (current) return current;
    const now = Date.now();
    const title = (item.text || item.files?.[0]?.name || "New chat").replace(/\s+/g, " ").slice(0, 60);
    current = { id: uid(), title, autoTitle: true, created: now, updated: now, messages: [], rev: 0, _loaded: true,
                profile: profileById(S().defaults?.profile).id };
    const chosenModel = chosenModelId(null);
    if (chosenModel && multiModel) current.model = chosenModel;
    docs.set(current.id, current);
    upsertMeta(current);
    history.replaceState(null, "", "#c=" + current.id);
    return current;
  }

  async function dispatchMessage(chat, item, { silentConflict = false } = {}) {
    await reply(chat, (c) => {
      c.messages.push({ id: uid(), role: "user", text: item.text || "", files: item.files || [] });
      return newAssistant(c);
    }, { silentConflict });
  }

  function enqueueItem(chat, item) {
    ensureQueue(chat).push(item);
    saveQueues();
    if (current === chat) renderQueue();
  }

  async function interruptWithItem(chat, item) {
    const m = lastMsg(chat);
    if (m && m.role === "assistant" && m.streaming) {
      if (!m.jobId && m._startPromise) {
        m.cancelRequested = true;
        try { await m._startPromise; } catch {}
      } else {
        await stop(m, { keepQueue: true });
      }
    }
    await dispatchMessage(chat, item, { silentConflict: true });
  }

  async function steerWithItem(chat, item) {
    const m = lastMsg(chat);
    if (!m || m.role !== "assistant" || !m.streaming) {
      await dispatchMessage(chat, item, { silentConflict: true });
      return;
    }
    if (pendingSteers.has(chat.id)) {
      ensureQueue(chat).unshift(item);
      saveQueues();
      if (current === chat) renderQueue();
      return;
    }
    pendingSteers.set(chat.id, item);
    if (current === chat) renderQueue();
    if (!m.jobId) {
      m.steerRequested = true;
      return;
    }
    try {
      await fetch(`/api/jobs/${m.jobId}/steer`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", redirect: "manual" });
    } catch {}
  }

  async function submit({ mode: overrideMode = null } = {}) {
    if (!hasDraft()) {
      if (chatBusy(current) && !overrideMode) stop(lastMsg(current));
      return;
    }
    const item = takeComposerDraft();
    if (!item) return;
    if (!chatBusy(current)) {
      const chat = ensureChatForDraft(item);
      if (overrideMode === "queue" && queuePaused.has(chat.id) && queueOf(chat).length) {
        enqueueItem(chat, item);
        return;
      }
      await dispatchMessage(chat, item);
      return;
    }
    const action = overrideMode || midSessionMode();
    if (action === "interrupt") await interruptWithItem(current, item);
    else if (action === "steer") await steerWithItem(current, item);
    else enqueueItem(current, item);
  }

  function newAssistant(chat) {
    const m = { id: uid(), role: "assistant", content: "", reasoning: "", streaming: true, lora: loraAvailable && chatProfile(chat).lora > 0 };
    chat.messages.push(m);
    return m;
  }

  // prepare(chat) adds the messages for this turn and returns the assistant placeholder.
  // If another device changed the chat meanwhile, prepare runs again on the newer copy.
  async function reply(chat, prepare, { silentConflict = false } = {}) {
    let m = prepare(chat);
    chat.updated = Date.now();
    upsertMeta(chat);
    if (current === chat) { renderThread(); scrollToBottom(true); updateBusy(); }
    renderList();
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const startP = window.Api.startJob(chat, m.id, S().defaults?.web !== false, params(chat), { refreshCtx: refreshNext.has(chat.id) });
        m._startPromise = startP;
        const r = await startP;
        delete m._startPromise;
        if (r.conflict) {
          adopt(r.conflict);
          if (!silentConflict) toast("This chat changed on another device; your message was added to the latest version.");
          m = prepare(chat);
          if (current === chat) renderThread();
          continue;
        }
        m.jobId = r.id;
        refreshNext.delete(chat.id);
        if (r.profile) chat.profile = r.profile;
        upsertMeta(chat); renderList();
        if (m.cancelRequested) {
          delete m.cancelRequested;
          await stop(m, { keepQueue: true });
          return;
        }
        if (m.steerRequested) {
          delete m.steerRequested;
          fetch(`/api/jobs/${m.jobId}/steer`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", redirect: "manual" }).catch(() => {});
        }
        follow(chat, m);
        return;
      } catch (err) {
        delete m._startPromise;
        m.streaming = false; m.error = err.message;
        if (err.signedOut) noteSignedOut();
        if (queueOf(chat).length && S().defaults?.pauseQueueOnStop !== false) queuePaused.add(chat.id);
        paintMsg(chat, m, true);
        if (current === chat) updateBusy();
        refreshConfig();
        return;
      }
    }
    m.streaming = false; m.error = "This chat keeps changing on another device. Try again.";
    paintMsg(chat, m, true);
    if (current === chat) updateBusy();
  }

  function regenerate() {
    const chat = current;
    if (!chat || chatBusy(chat)) return;
    const last = lastMsg(chat);
    reply(chat, (c) => {
      const m = lastMsg(c);
      if (m?.role === "assistant") {
        if (m.content || m.steps?.length) {
          const snap = { n: m.n || 1 };
          for (const k of ["content", "reasoning", "steps", "thinkMs", "tps", "lora", "stopped", "steered", "error", "jobId", "truncated", "model"]) if (m[k] !== undefined) snap[k] = m[k];
          m.alts = [...(m.alts || []), snap];
          m.n = Math.max(...m.alts.map((x) => x.n)) + 1;
        }
        for (const k of ["content", "reasoning", "steps", "thinkMs", "tps", "stopped", "steered", "error", "jobId", "truncated", "thinkingOpen", "model"]) delete m[k];
        Object.assign(m, { content: "", reasoning: "", streaming: true, lora: loraAvailable && chatProfile(chat).lora > 0 });
        return m;
      }
      return newAssistant(c);
    });
    void last;
  }

  function switchVersion(m, n, label) {
    const i = (m.alts || []).findIndex((x) => x.n === n);
    if (i < 0 || m.streaming) return;
    const keys = ["content", "reasoning", "steps", "thinkMs", "tps", "lora", "stopped", "steered", "error", "jobId", "truncated", "model"];
    const cur = { n: m.n || 1 };
    for (const k of keys) if (m[k] !== undefined) cur[k] = m[k];
    const next = m.alts[i];
    for (const k of keys) delete m[k];
    Object.assign(m, next);
    m.alts = [...m.alts.slice(0, i), cur, ...m.alts.slice(i + 1)];
    paintMsg(current, m, true);
    refocusSwitcher(els.messages.children[current.messages.indexOf(m)], label);
    const chat = current;
    mutateLocal(chat);
  }

  // ---------------------------------------------------------------- edited messages
  // Editing a user message keeps what it replaced. The message gets alts: [{n, text, files, at, edited,
  // tail}], one per earlier version, where tail is the messages that followed that version (which may
  // hold edited messages of their own). chat.messages is always the path on screen, so the server
  // reads it as before; switching versions swaps the version and its tail in and out.
  const USER_KEYS = ["text", "files", "images", "at", "edited"];
  function userVersion(m, tail) {
    const v = { n: m.n || 1 };
    for (const k of USER_KEYS) if (m[k] !== undefined) v[k] = m[k];
    v.tail = tail;
    return v;
  }
  const BUSY_TEXT = "Shiel is still writing a reply. Wait for it to finish, or stop it, then try again.";

  function switchUserVersion(m, n, label) {
    const chat = current;
    if (!chat) return;
    if (chatBusy(chat)) { toast(BUSY_TEXT); return; }
    if (els.messages.querySelector(".edit-box")) { toast("Send or cancel the message you're editing first."); return; }
    const i = chat.messages.indexOf(m), j = (m.alts || []).findIndex((x) => x.n === n);
    if (i < 0 || j < 0) return;
    const shown = userVersion(m, chat.messages.slice(i + 1));
    const next = m.alts[j];
    for (const k of USER_KEYS) delete m[k];
    for (const k of USER_KEYS) if (next[k] !== undefined) m[k] = next[k];
    m.n = next.n;
    m.alts = [...m.alts.slice(0, j), shown, ...m.alts.slice(j + 1)];
    chat.messages.splice(i + 1, chat.messages.length, ...(Array.isArray(next.tail) ? next.tail : []));
    renderFrom(i);
    refocusSwitcher(els.messages.children[i], label);
    followAll(chat); updateBusy();   // a reply in that version may still have been in progress
    mutateLocal(chat);
  }

  // Saves a change already made to the open chat (no re-apply on conflict: the server copy wins).
  async function mutateLocal(chat) {
    try {
      const r = await window.Api.putChat(chat);
      if (r.conflict) {
        adopt(r.conflict);
        if (chat === current) {
          renderThread(); followAll(chat); updateBusy();
          toast("This chat was just updated, so it now shows the latest copy. Try again if you need to.");
        }
      }
      upsertMeta(chat);
    } catch (e) { toast(e.message, { error: true }); }
  }

  function editMessage(wrap, m) {
    if (chatBusy(current)) { toast(BUSY_TEXT); return; }
    const chat = current;
    const ed = el("div", "edit-box");
    const ta = el("textarea");
    ta.value = m.text || ""; ta.setAttribute("aria-label", "Edit message"); ta.rows = 2;
    const row = el("div", "edit-actions");
    const cancel = el("button", "btn-quiet", "Cancel"); cancel.type = "button";
    const save = el("button", "btn-primary", "Send"); save.type = "button";
    row.append(el("span", "edit-hint", "Sends this as a new version. The earlier one and its replies are kept: switch back with the arrows under this message."), cancel, save);
    ed.append(ta, row);
    const bubble = wrap.querySelector(".bubble"), acts = wrap.querySelector(".user-actions");
    if (bubble) bubble.replaceWith(ed); else wrap.insertBefore(ed, acts);
    acts.hidden = true;
    const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, innerHeight * 0.5) + "px"; };
    ta.addEventListener("input", grow); grow(); ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
    cancel.onclick = () => renderThread();
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Escape") renderThread();
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !coarse && S().display?.enterSends !== false) { e.preventDefault(); save.click(); }
    });
    save.onclick = () => {
      const text = ta.value.trim();
      if (!text && !m.files?.length) return;
      if (chatBusy(chat)) { toast(BUSY_TEXT); return; }   // a reply started meanwhile (another device)
      const id = m.id;
      reply(chat, (c) => {
        const i = c.messages.findIndex((x) => x.id === id);
        if (i < 0) { c.messages.push({ id: uid(), role: "user", text, files: m.files || [] }); return newAssistant(c); }
        // the version on screen and the replies after it are kept as an earlier version
        const old = c.messages[i];
        const alts = [...(hasVersions(old) ? old.alts : []), userVersion(old, c.messages.slice(i + 1))];
        const fresh = { ...old, text, edited: true, alts, n: Math.max(...alts.map((x) => x.n || 1)) + 1 };
        delete fresh.at;  // the server stamps the time it is sent again
        c.messages.splice(i, c.messages.length, fresh);
        return newAssistant(c);
      });
    };
  }

  function paintMsg(chat, m, full = false) {
    if (current !== chat) return;
    const idx = chat.messages.indexOf(m);
    const node = els.messages.children[idx];
    if (!node) return;
    if (full || !node._parts) fillAssistant(node, m, idx === chat.messages.length - 1);
    else updateAssistant(node, m, idx === chat.messages.length - 1);
    scrollToBottom();
  }

  function apply(chat, m, ev) {
    if (!ev.done && typeof ev.status === "string" && ev.status) {
      if (!m.content && !m.reasoning && !(m.steps?.length)) {
        m.swapStatus = ev.status;
        if (current === chat) paintTitle();
      }
    }
    if (ev.r) {
      if (m.swapStatus) { delete m.swapStatus; if (current === chat) paintTitle(); }
      m.reasoning = (m.reasoning || "") + ev.r;
      if (!m.content) m.thinkingLive = true;
    }
    if (ev.c) {
      if (m.swapStatus) { delete m.swapStatus; if (current === chat) paintTitle(); }
      m.thinkingLive = false;
      m.content = (m.content || "") + ev.c;
    }
    if (ev.think_ms) { m.thinkMs = ev.think_ms; m.thinkingLive = false; }
    if (ev.tps) m.tps = ev.tps;
    if (ev.truncated) m.truncated = true;
    if (ev.tool) {
      if (m.swapStatus) { delete m.swapStatus; if (current === chat) paintTitle(); }
      (m.steps ||= []).push({ ...ev.tool, running: true });
      m.thinkingLive = false;
    }
    if (ev.tool_progress) {
      const st = (m.steps || []).find((x) => x.id === ev.tool_progress.id);
      if (st) Object.assign(st, ev.tool_progress);
    }
    if (ev.tool_done) {
      const st = (m.steps || []).find((x) => x.id === ev.tool_done.id);
      if (st) { Object.assign(st, ev.tool_done); delete st.running; }
      // The model changed the image settings: Image mode picks them up from here
      if (ev.tool_done.image_settings && window.Api?.setSettings) window.Api.setSettings({ image: ev.tool_done.image_settings });
      if (st && ["remove_lora", "add_lora"].includes(st.name) && ev.tool_done.ok) window.refreshImageLoras?.();
    }
    if (ev.done) {
      delete m.swapStatus;
      m.streaming = false; m.thinkingLive = false;
      if (ev.status === "cancelled") m.stopped = true;
      if (ev.status === "steered") m.steered = true;
      if (ev.status === "error") m.error = ev.error || "The model stopped with an error.";
      if (ev.rev) chat.rev = ev.rev;
    }
  }

  const sleep = (ms, f) => new Promise((res) => { const t = setTimeout(res, ms); f.wake = () => { clearTimeout(t); res(); }; });

  function followAll(chat) { for (const m of chat.messages) if (m.role === "assistant" && m.streaming && m.jobId) follow(chat, m); }

  async function follow(chat, m) {
    if (followers.has(m) || !m.jobId) return;
    const f = { stopped: false, fetchCtl: null, wake: null };
    followers.set(m, f);
    m.seen = 0;
    // a reply resumed from the server: start from its events, not the stale stored text
    const resumed = !!(m.content || m.reasoning || m.steps?.length);
    let raf = 0, failures = 0;
    const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paintMsg(chat, m); }); };
    if (resumed) { m.content = ""; m.reasoning = ""; m.steps = []; }

    while (m.streaming && !f.stopped) {
      f.fetchCtl = new AbortController();
      try {
        const r = await fetch(`/api/jobs/${m.jobId}/events?from=${m.seen || 0}`, { signal: f.fetchCtl.signal, cache: "no-store", redirect: "manual" });
        if (r.type === "opaqueredirect" || r.status === 401 || r.status === 403) {
          noteSignedOut();
          m.reconnecting = "You've been signed out. Sign in again to reconnect — the reply continues running on the server.";
          schedule();
          break;
        }
        if (r.status === 404) {
          apply(chat, m, { done: true, status: "error", error: "This reply was lost. Regenerate to write it again." });
          break;
        }
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const reader = r.body.getReader();
        const dec = new TextDecoder();
        let buf = "", id = null;
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          if (failures || m.reconnecting) { failures = 0; m.reconnecting = null; schedule(); }
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n")) >= 0) {
            const line = buf.slice(0, i).trimEnd();
            buf = buf.slice(i + 1);
            if (line.startsWith("id:")) id = parseInt(line.slice(3), 10);
            else if (line.startsWith("data:")) {
              let ev; try { ev = JSON.parse(line.slice(5)); } catch { continue; }
              apply(chat, m, ev);
              m.seen = (id ?? m.seen) + 1;
              schedule();
            }
          }
        }
        if (m.streaming) throw new Error("stream ended early");
      } catch (err) {
        if (f.stopped) break;
        if (err.name === "AbortError") continue;  // woken by reconnectAll(): retry now
        failures++;
        m.reconnecting = failures > 3
          ? "Can't reach the server. Still retrying — the reply continues running on the server."
          : "Reconnecting…";
        schedule();
        await sleep(Math.min(1000 * 2 ** (failures - 1), 15000), f);
      }
    }
    followers.delete(m);
    if (raf) cancelAnimationFrame(raf);
    if (!m.reconnecting?.startsWith("You've been signed out")) m.reconnecting = null;
    delete m.thinkingOpen; delete m.seen; delete m.swapStatus;
    chat.updated = Date.now();
    upsertMeta(chat); renderList();
    paintMsg(chat, m, true);
    if (current === chat) { updateBusy(); renderUserActions(); }
    if (m.error) refreshConfig();
    // the server names new chats right after the first reply
    if (chat.autoTitle && !m.error) setTimeout(() => refreshList(), 4000);
    if (!f.stopped) {
      if (m.stopped) {
        if (pendingSteers.has(chat.id)) {
          const s = pendingSteers.get(chat.id);
          pendingSteers.delete(chat.id);
          ensureQueue(chat).unshift(s);
          saveQueues();
        }
        if (queueOf(chat).length && S().defaults?.pauseQueueOnStop !== false) queuePaused.add(chat.id);
        if (current === chat) renderQueue();
      } else if (pendingSteers.has(chat.id)) {
        const steerItem = pendingSteers.get(chat.id);
        pendingSteers.delete(chat.id);
        if (current === chat) renderQueue();
        dispatchMessage(chat, steerItem, { silentConflict: true });
      } else if (queueOf(chat).length) {
        if (m.error && S().defaults?.pauseQueueOnStop !== false) {
          queuePaused.add(chat.id);
          if (current === chat) renderQueue();
        } else if (!queuePaused.has(chat.id)) {
          const q = queues.get(chat.id);
          const next = q.shift();
          if (!q.length) queues.delete(chat.id);
          saveQueues();
          if (current === chat) renderQueue();
          dispatchMessage(chat, next, { silentConflict: true });
        }
      }
    }
  }

  // edit buttons appear only when nothing is being written
  function renderUserActions() {
    if (!current) return;
    current.messages.forEach((m, i) => {
      if (m.role !== "user") return;
      const node = els.messages.children[i];
      const acts = node?.querySelector(".user-actions");
      if (acts && !acts.querySelector('[aria-label="Edit message"]')) acts.append(btn(icon.edit, "Edit message", () => editMessage(node, m), "Edit"));
    });
  }

  async function stop(m, { keepQueue = false } = {}) {
    if (!m) return;
    const chat = current?.messages.includes(m) ? current : null;
    if (!keepQueue && chat) {
      if (pendingSteers.has(chat.id)) {
        const s = pendingSteers.get(chat.id);
        pendingSteers.delete(chat.id);
        ensureQueue(chat).unshift(s);
        saveQueues();
      }
      if (queueOf(chat).length && S().defaults?.pauseQueueOnStop !== false) queuePaused.add(chat.id);
      renderQueue();
    }
    if (!m.jobId) { m.cancelRequested = true; return; }  // sent once the reply has an id
    const f = followers.get(m);
    if (keepQueue) {
      if (f) { f.stopped = true; f.fetchCtl?.abort(); f.wake?.(); }
      m.streaming = false; m.stopped = true;
      if (chat) paintMsg(chat, m, true);
      try { await fetch(`/api/jobs/${m.jobId}/cancel`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", redirect: "manual" }); } catch {}
      return;
    }
    try {
      const r = await fetch(`/api/jobs/${m.jobId}/cancel`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", redirect: "manual" });
      if (r.ok) return;  // the follower receives the "cancelled" event and finishes
    } catch {}
    if (f) { f.stopped = true; f.fetchCtl?.abort(); f.wake?.(); }
    m.streaming = false; m.stopped = true;
    paintMsg(current, m, true); updateBusy();
  }

  // Phones suspend background tabs and drop their connections; reconnect at once on return.
  function reconnectAll() { for (const f of followers.values()) { f.fetchCtl?.abort(); f.wake?.(); } }
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { reconnectAll(); refreshList(); } });
  addEventListener("online", () => { reconnectAll(); refreshList(); });
  addEventListener("pageshow", (e) => { if (e.persisted) reconnectAll(); });

  // The on-screen keyboard, like a native app: the top bar and the page stay where they are, and the
  // message box rides up with the keyboard while the thread above it gives way.
  // Android already does this (interactive-widget=resizes-content in the viewport meta). iOS keeps the
  // layout the full screen height and slides the whole page up instead, so there the app sizes itself
  // to the part above the keyboard, in step with it, and keeps the page from being pushed.
  const vv = window.visualViewport;
  if (vv) {
    const root = document.documentElement;
    const shell = document.querySelector(".shell");
    const isIOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    const still = matchMedia("(prefers-reduced-motion: reduce)");
    const inComposer = (el) => !!el?.matches?.(".composer textarea, .composer input[type=text]");
    const isField = (el) => !!el?.matches?.("textarea, select, [contenteditable]:not([contenteditable=false]), input:not([type=checkbox], [type=radio], [type=button], [type=submit], [type=reset], [type=file], [type=range], [type=color])");
    const orient = () => (screen.orientation?.type ? (screen.orientation.type.startsWith("landscape") ? "L" : "P") : (innerWidth > innerHeight ? "L" : "P"));
    // The app's height with no keyboard up, per orientation. Not innerHeight: on iOS (a Home Screen web
    // app, and Safari tabs on some versions) innerHeight shrinks along with the keyboard, so measured
    // against it the keyboard seemed to vanish halfway up and the message box dropped back behind it.
    // Taken from the shell whenever nothing sizes it and no field is in use.
    const fullH = {};
    const full = () => fullH[orient()] || innerHeight;
    // how tall the keyboard was last time, per screen width, so the box can start rising with it
    const gapKey = () => "shiel.kbgap." + innerWidth + orient();
    let target = null;     // the height the app is heading to (null: the full screen)
    let typing = false;    // a text field has focus, so an on-screen keyboard may be up (iOS)
    let hold = 0;          // until then, keep a height set ahead of the keyboard: its first readings lag
    let closing = 0;       // and after the box lets go, don't follow the keyboard's last readings back up
    let frame = 0;
    const remember = () => {
      if (target != null || typing || performance.now() < closing) return;
      const h = Math.round(shell.getBoundingClientRect().height);
      if (h > 0) fullH[orient()] = h;
    };

    // the open view's thread keeps its bottom where it is while the app grows or shrinks
    // (and while the message box's padding eases, see .kb-open .composer)
    const thread = () => document.querySelector(".main > .view:not([hidden]) .thread");
    let anchor = null;   // { sc, fromBottom }
    function apply(h) {
      if (h == null) root.style.removeProperty("--app-h"); else root.style.setProperty("--app-h", h + "px");
      if (anchor) { const { sc, fromBottom } = anchor; sc.scrollTop = sc.scrollHeight - sc.clientHeight - fromBottom; }
    }
    function goTo(h) {
      h = h == null ? null : Math.round(h);
      if (h === target) return;
      const to = h ?? full();
      target = h;
      root.classList.toggle("kb-open", h != null);
      if (window.scrollY) window.scrollTo(0, 0);
      cancelAnimationFrame(frame);
      const sc = thread();
      if (!anchor || anchor.sc !== sc) anchor = sc ? { sc, fromBottom: Math.max(0, sc.scrollHeight - sc.scrollTop - sc.clientHeight) } : null;
      const from = shell.getBoundingClientRect().height;
      const done = () => { anchor = null; };
      if (still.matches || Math.abs(to - from) < 4 || document.hidden) { apply(h); done(); return; }
      const t0 = performance.now(), dur = 300;
      const step = (now) => {
        const p = Math.max(0, Math.min(1, (now - t0) / dur)), e = 1 - Math.pow(1 - p, 3);   // eases out, like the keyboard
        apply(p < 1 ? from + (to - from) * e : h);
        if (now - t0 < dur + 80) frame = requestAnimationFrame(step);   // a few more frames: the padding settles too
        else done();
      };
      frame = requestAnimationFrame(step);
    }
    const fitViewport = () => {
      if (window.scrollY) window.scrollTo(0, 0);
      if (!isIOS) {   // Android resizes the page itself; this only covers browsers that don't
        if (innerHeight - vv.height > 80) goTo(vv.height); else goTo(null);
        return;
      }
      // iOS: no field in use, no keyboard. Letting go is focusout's job, so the readings of a keyboard
      // on its way down can't pull the box back up.
      if (!typing) { remember(); return; }
      const gap = full() - vv.height;
      if (gap > 80) { hold = 0; try { localStorage.setItem(gapKey(), String(Math.round(gap))); } catch {} goTo(vv.height); }
      else if (performance.now() > hold) goTo(null);   // a hardware keyboard (an iPad's): the full height
    };
    vv.addEventListener("resize", fitViewport);
    vv.addEventListener("scroll", fitViewport);

    if (isIOS) {
      remember();
      addEventListener("resize", fitViewport);   // turning the phone: learn that orientation's height
      // iOS may still scroll the page to the box as the keyboard comes up (the visual viewport doesn't
      // report that one): put it back at once, or the whole app jumps up and down
      addEventListener("scroll", () => { if (window.scrollY) window.scrollTo(0, 0); }, { passive: true });
      document.addEventListener("focusin", (e) => {
        if (!isField(e.target)) return;
        typing = true; closing = 0;
        if (!inComposer(e.target)) return;
        // iOS scrolls the page to show a field the keyboard would cover. Hidden for that moment, the
        // message box isn't scrolled to; it's lifted above the keyboard here instead.
        const t = e.target;
        t.style.opacity = "0";
        setTimeout(() => { t.style.opacity = ""; }, 0);
        if (target == null) {
          const gap = +localStorage.getItem(gapKey()) || 0;
          // no keyboard after all (a hardware one on an iPad): back to the full height
          if (gap > 80) { hold = performance.now() + 900; goTo(full() - gap); setTimeout(fitViewport, 950); }
        }
      });
      document.addEventListener("focusout", (e) => {
        if (!isField(e.target)) return;
        // going down: follow the keyboard right away rather than when iOS reports it gone
        setTimeout(() => {
          if (isField(document.activeElement)) return;   // on to another field: the keyboard stays up
          typing = false; hold = 0; closing = performance.now() + 700; goTo(null);
        }, 0);
      });
    }
  }
  addEventListener("focus", () => refreshList());

  // The side panel (panel-chat.js) follows which chat and profile are open and whether a reply is running.
  let lastChatState = "";
  function chatState() { return { id: current?.id || null, profile: chatProfile(current).id, busy: chatBusy(current) }; }
  function emitChatState() {
    const d = chatState(), key = `${d.id}|${d.profile}|${d.busy}|${current?.messages?.length || 0}`;
    if (key === lastChatState) return;
    lastChatState = key;
    window.dispatchEvent(new CustomEvent("shiel:chatstate", { detail: d }));
  }
  function updateBusy() {
    emitChatState();
    paintTitle();
    updateSend();
    renderQueue();
    paintStatus();
  }
  function updateSend() {
    const b = chatBusy(current);
    const draft = hasDraft();
    const uploading = pending.some((a) => a.state === "uploading");
    const action = midSessionMode();
    const showSplit = b && draft;
    if (els.stopReply) els.stopReply.hidden = !showSplit;
    els.send.classList.toggle("busy", b && !draft);
    if (b && !draft) {
      els.send.setAttribute("aria-label", "Stop");
      window.Tooltip?.set(els.send, "Stop");
    } else if (showSplit) {
      const tip = action === "interrupt" ? "Interrupt" : action === "steer" ? "Steer" : "Queue";
      const aria = action === "interrupt" ? "Interrupt and send" : action === "steer" ? "Steer reply" : "Queue message";
      els.send.setAttribute("aria-label", aria);
      window.Tooltip?.set(els.send, tip);
    } else {
      els.send.setAttribute("aria-label", "Send");
      window.Tooltip?.set(els.send, "Send");
    }
    els.send.disabled = b ? (draft && uploading) : (uploading || !draft);
  }

  // ================================================================ composer
  function autosize() {
    els.input.style.height = "auto";
    // hidden (Settings or Image open) it measures 0 and would stay collapsed; route() sizes it again on return
    if (!els.input.scrollHeight) return;
    els.input.style.height = Math.min(els.input.scrollHeight, innerHeight * 0.4) + "px";
  }
  els.input.addEventListener("input", () => { autosize(); updateSend(); });
  els.input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    const mod = e.metaKey || e.ctrlKey;
    if (e.key === "Enter") {
      if (!e.shiftKey && !e.altKey && !mod && !coarse && S().display?.enterSends !== false) {
        e.preventDefault(); submit();
      } else if (mod && !e.shiftKey && !e.altKey) {
        e.preventDefault(); submit({ mode: chatBusy(current) ? "interrupt" : null });
      } else if (e.altKey && !e.shiftKey && !mod) {
        e.preventDefault(); submit({ mode: "queue" });
      } else if (e.altKey && e.shiftKey && !mod) {
        e.preventDefault(); submit({ mode: chatBusy(current) ? "steer" : null });
      }
    } else if (e.key === "ArrowUp" && !e.shiftKey && !e.altKey && !mod && S().defaults?.upArrowEditsQueue !== false) {
      if (!els.input.value && !pending.length && els.input.selectionStart === 0 && els.input.selectionEnd === 0) {
        const q = current ? queueOf(current) : [];
        if (q.length) { e.preventDefault(); editQueuedItem(current, q[q.length - 1].id); }
      }
    }
  });
  if (els.stopReply) els.stopReply.addEventListener("click", () => { if (chatBusy(current)) stop(lastMsg(current)); });
  els.form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });

  const setDefault = (patch) => window.Api.setSettings({ defaults: { ...S().defaults, ...patch } });
  const EFFORT_OPTIONS = [
    { value: "off", label: "Off", desc: "Fastest, no thinking" },
    { value: "low", label: "Low", desc: "Brief thinking" },
    { value: "high", label: "High", desc: "Thorough thinking" },
    { value: "xhigh", label: "Max", desc: "Deepest thinking" },
  ];
  const effortMenu = createPillMenu(els.effortBtn, {
    heading: "Thinking",
    options: EFFORT_OPTIONS,
    value: "high",
    onSelect: (v) => setDefault({ effort: v }),
  });
  const profileMenu = createPillMenu(els.profilePill, {
    heading: "Profile",
    options: [],
    value: "normal",
    onSelect: (v) => setDefault({ profile: v }),
  });
  const modelMenu = createPillMenu(els.modelPill, {
    heading: "Model",
    options: [],
    value: "",
    search: 6,
    onSelect: (v) => {
      if (current) current.model = v;
      setDefault({ model: v });
      paintControls();
    },
  });

  function paintControls() {
    emitChatState();
    paintTitle();
    const d = S().defaults || {};
    effortMenu.setValue(d.effort || "high");
    els.web.setAttribute("aria-pressed", String(d.web !== false));
    paintModes();
    // profile: chosen for a new chat; an open chat shows its own, fixed
    const ps = profilesList();
    els.profilePill.hidden = ps.length < 2;
    const sig = ps.map((p) => `${p.id}:${p.name}:${p.lora > 0 && loraAvailable}`).join("|");
    if (els.profilePill.dataset.sig !== sig) {
      profileMenu.setOptions(ps.map((p) => ({
        value: p.id,
        label: p.name,
      })));
      els.profilePill.dataset.sig = sig;
    }
    const locked = !!current?.messages?.length;
    const prof = chatProfile(current);
    profileMenu.setValue(prof.id);
    profileMenu.setDisabled(locked);
    // model: hidden on single-model hosts; selectable for new or active chats
    els.modelPill.hidden = modelsList.length < 2;
    if (modelsList.length >= 2) {
      const msig = modelsList.map((m) => `${m.id}:${m.name || m.id}:${m.state || ""}:${!!m.vision}:${!!m.lora}:${!!m.pinned}`).join("|");
      if (els.modelPill.dataset.sig !== msig) {
        modelMenu.setOptions(modelsList.map((m) => {
          const desc = [m.state || "unloaded", m.vision ? "vision" : "", m.lora ? "lora" : "", m.pinned ? "pinned" : ""].filter(Boolean).join(" · ");
          return { value: m.id, label: m.name || m.id, desc };
        }));
        els.modelPill.dataset.sig = msig;
      }
      const mid = chosenModelId(current);
      const active = modelById(mid);
      const mState = active?.state || "unloaded";
      modelMenu.setValue(mid);
      els.modelPill.dataset.state = mState;
      els.modelPill.classList.toggle("loaded", mState === "loaded");
      els.modelPill.classList.toggle("sleeping", mState === "sleeping");
      const topName = active?.name || mid || configModelName;
      if (topName) {
        els.model.textContent = topName;
        if (els.drawerModel) els.drawerModel.textContent = topName;
      }
    } else {
      els.model.textContent = configModelName;
      if (els.drawerModel) els.drawerModel.textContent = configModelName;
      delete els.modelPill.dataset.state;
      els.modelPill.classList.remove("loaded", "sleeping");
    }
    rowEnds();
  }
  // On phones a composer's pill row scrolls sideways and fades at the right while it continues;
  // .at-end lifts the fade. Chat's row and Code's (code.js builds the same .composer .tools).
  const rowSeen = new WeakSet();
  const rowWatch = window.ResizeObserver ? new ResizeObserver(() => rowEnds()) : null;
  function rowEnds() {
    for (const t of document.querySelectorAll(".composer .tools")) {
      if (rowWatch && !rowSeen.has(t)) { rowSeen.add(t); rowWatch.observe(t); for (const c of t.children) rowWatch.observe(c); }
      t.classList.toggle("scrolled", t.scrollLeft > 2);
      t.classList.toggle("at-end", t.scrollWidth - t.clientWidth - t.scrollLeft < 2);
    }
  }
  addEventListener("scroll", (e) => { if (e.target.matches?.(".composer .tools")) rowEnds(); }, true);
  addEventListener("modechange", () => requestAnimationFrame(rowEnds));
  document.fonts?.ready.then(rowEnds);
  els.web.addEventListener("click", () => setDefault({ web: S().defaults?.web === false }));

  // ---------------------------------------------------------------- attachments
  els.file.addEventListener("change", () => { addFiles([...els.file.files]); els.file.value = ""; });
  els.input.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length) return;
    e.preventDefault();
    addFiles(files);
  });
  let dragDepth = 0;
  addEventListener("dragenter", (e) => { if (mode === "chat" && e.dataTransfer?.types?.includes("Files")) { dragDepth++; els.drop.hidden = false; } });
  addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; els.drop.hidden = true; } });
  addEventListener("dragover", (e) => { if (mode === "chat" && e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
  addEventListener("drop", (e) => {
    dragDepth = 0; els.drop.hidden = true;
    if (mode !== "chat" || !e.dataTransfer?.files?.length) return;
    e.preventDefault();
    addFiles([...e.dataTransfer.files]);
  });

  function kindOf(f) {
    if (f.type.startsWith("image/") || /\.(heic|heif|avif|webp|png|jpe?g|gif)$/i.test(f.name)) return "image";
    if (f.type.startsWith("video/") || /\.(mov|mp4|m4v|webm)$/i.test(f.name)) return "video";
    if (f.type.startsWith("audio/")) return "audio";
    return "document";
  }

  function addFiles(files) {
    for (const f of files) {
      const kind = kindOf(f);
      const a = { key: uid(), kind, name: f.name || (kind === "image" ? "Pasted image.jpg" : "file"), state: "uploading" };
      if (kind === "audio") { a.kind = "document"; a.state = "error"; a.error = "Audio isn't supported yet"; }
      pending.push(a);
      if (a.state === "uploading") process(a, f);
    }
    renderAttachments(); updateSend();
  }

  async function process(a, file) {
    const done = (patch) => { Object.assign(a, patch); if (pending.includes(a)) { renderAttachments(); updateSend(); } };
    try {
      if (a.kind === "image") {
        let blob = null;
        try { blob = await downscale(file, 1536); } catch {}
        if (blob) { a.preview = URL.createObjectURL(blob); renderAttachments(); }
        const info = await window.Api.upload(blob || file, a.name);
        if (!pending.includes(a)) return;
        done({ state: "ready", file: info });
      } else if (a.kind === "video") {
        a.progress = "Reading video…"; renderAttachments();
        const { frames, duration } = await sampleFrames(file);
        a.duration = duration;
        a.preview = URL.createObjectURL(frames[0].blob); renderAttachments();
        const out = [];
        for (const [i, fr] of frames.entries()) {
          if (!pending.includes(a)) return;
          a.progress = `Uploading frame ${i + 1} of ${frames.length}`; renderAttachments();
          const info = await window.Api.upload(fr.blob, `${a.name} @${fr.t.toFixed(1)}s.jpg`, { "X-Video-Frame": String(fr.t) });
          out.push({ id: info.id, t: fr.t });
        }
        done({ state: "ready", frames: out });
      } else {
        const info = await window.Api.upload(file, a.name);
        done({ state: "ready", file: info });
      }
    } catch (e) {
      done({ state: "error", error: e.message || "Couldn't upload this file" });
    }
  }

  async function downscale(file, max) {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    return await new Promise((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error("encode failed"))), "image/jpeg", 0.86));
  }

  // The model can't take video, so it gets still frames spread over the clip.
  async function sampleFrames(file) {
    const url = URL.createObjectURL(file);
    const v = document.createElement("video");
    v.muted = true; v.playsInline = true; v.preload = "auto"; v.src = url;
    const wait = (ev, ms = 15000) => new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error("This video couldn't be read in the browser")), ms);
      v.addEventListener(ev, () => { clearTimeout(t); res(); }, { once: true });
      v.addEventListener("error", () => { clearTimeout(t); rej(new Error("This video format can't be read in the browser")); }, { once: true });
    });
    try {
      await wait("loadeddata");
      const duration = v.duration;
      if (!isFinite(duration) || duration <= 0) throw new Error("This video has no length");
      // about one frame per second for short clips, one per ~8 s for long ones, 8 at most
      const n = Math.min(8, Math.max(Math.min(4, Math.ceil(duration)), Math.ceil(duration / 8)));
      const times = n === 1 ? [Math.min(0.5, duration / 2)] : Array.from({ length: n }, (_, i) => +(duration * (i + 0.5) / n).toFixed(2));
      const side = 896, k = Math.min(1, side / Math.max(v.videoWidth, v.videoHeight));
      const c = document.createElement("canvas");
      c.width = Math.round(v.videoWidth * k); c.height = Math.round(v.videoHeight * k);
      const ctx = c.getContext("2d");
      const frames = [];
      for (const t of times) {
        v.currentTime = t;
        await wait("seeked");
        ctx.drawImage(v, 0, 0, c.width, c.height);
        const blob = await new Promise((res) => c.toBlob(res, "image/jpeg", 0.82));
        if (blob) frames.push({ blob, t });
      }
      if (!frames.length) throw new Error("No frames could be read from this video");
      return { frames, duration };
    } finally { URL.revokeObjectURL(url); }
  }

  function renderAttachments() {
    els.attachments.hidden = !pending.length;
    els.attachments.replaceChildren(...pending.map((a) => window.Media.attachmentChip(a, () => {
      if (a.preview) URL.revokeObjectURL(a.preview);
      pending = pending.filter((x) => x !== a);
      renderAttachments(); updateSend();
    })));
  }

  // ================================================================ drawer
  function openDrawer() { els.drawer.classList.add("open"); els.scrim.hidden = false; }
  function closeDrawer() { els.drawer.classList.remove("open"); els.scrim.hidden = true; }
  $("#openDrawer").onclick = openDrawer;
  $("#closeDrawer").onclick = closeDrawer;
  els.scrim.onclick = closeDrawer;

  // Swipe right on the main view to reveal the sidebar, or left on the sidebar or dimmed page
  // to close it. Leave browser edge navigation and gestures on interactive controls alone.
  (function sidebarSwipe() {
    const narrow = matchMedia("(max-width: 860px)");
    const EDGE = 28;
    let g = null;   // the gesture in progress
    let dragFrame = 0;
    const width = () => els.drawer.getBoundingClientRect().width || 1;
    const movingPage = [$(".topbar"), $(".main"), els.scrim];
    const movePage = (shown, w) => {
      movingPage.forEach((el) => { el.style.transform = `translate3d(${shown * w}px, 0, 0)`; });
      els.scrim.style.opacity = shown;
    };
    const paint = (shown, w) => {
      els.drawer.style.transform = `translate3d(${(shown - 1) * w}px, 0, 0)`;
      movePage(shown, w);
    };
    const usable = () => narrow.matches && getComputedStyle(els.drawer).display !== "none"
      && !document.querySelector("dialog[open], .img-lightbox:not([hidden])");
    addEventListener("touchstart", (e) => {
      g = null;
      if (e.touches.length !== 1 || !usable()) return;
      const t = e.touches[0], open = els.drawer.classList.contains("open");
      if (settling) return;   // let it land first
      if (!open && (!$(".main").contains(e.target)
          || e.target.closest("button, a, input, textarea, select, [contenteditable], [role=slider], .scroll-x, pre, table")
          || (!window.nav?.standalone && t.clientX <= EDGE))) return;
      if (open && !els.drawer.contains(e.target) && e.target !== els.scrim) return;
      g = { x0: t.clientX, y0: t.clientY, open, dx: 0, t0: e.timeStamp, live: false };
    }, { passive: true });
    addEventListener("touchmove", (e) => {
      if (!g) return;
      const t = e.touches[0], dx = t.clientX - g.x0, dy = t.clientY - g.y0;
      if (!g.live) {
        if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
        // vertical first, or the wrong way: it's a scroll, not ours
        if (Math.abs(dy) > Math.abs(dx) || (g.open ? dx > 0 : dx < 0)) { g = null; return; }
        g.live = true; g.w = width();
        els.drawer.style.transition = "none";
        els.scrim.hidden = false;
        movingPage.forEach((el) => { el.style.transition = "none"; });
      }
      e.preventDefault();
      g.dx = dx;
      const shown = g.open ? Math.min(1, Math.max(0, 1 + dx / g.w)) : Math.min(1, Math.max(0, dx / g.w));
      g.shown = shown;
      if (!dragFrame) dragFrame = requestAnimationFrame(() => {
        dragFrame = 0;
        if (g?.live) paint(g.shown, g.w);
      });
    }, { passive: false });
    const end = (e) => {
      if (!g) return;
      const gg = g; g = null;
      cancelAnimationFrame(dragFrame); dragFrame = 0;
      if (!gg.live) return;
      const v = gg.dx / Math.max(1, e.timeStamp - gg.t0);   // px per ms
      const open = e.type === "touchcancel" ? gg.open
        : gg.open ? !(v < -0.4 || gg.shown < 0.6) : (v > 0.4 || gg.shown > 0.4);
      settle(open, gg.shown ?? (gg.open ? 1 : 0), gg.w);
      // put the keyboard away only once the sidebar has settled: dropping it mid-drag resizes the
      // whole app (see fitViewport) under the finger
      if (open && document.activeElement?.matches?.("input, textarea, [contenteditable]"))
        setTimeout(() => { if (els.drawer.classList.contains("open")) document.activeElement?.blur?.(); }, 240);
    };
    // The rest of the way, frame by frame like the drag itself. Handing over to the CSS transition
    // instead made iOS skip drawing the sidebar for the whole slide in Code mode: the page dimmed,
    // and the sidebar only showed up once it was all the way out.
    let settling = 0;
    const still = matchMedia("(prefers-reduced-motion: reduce)");
    function settle(open, from, w) {
      cancelAnimationFrame(settling);
      const to = open ? 1 : 0;
      const dur = still.matches ? 0 : 70 + 120 * Math.abs(to - from);
      const t0 = performance.now();
      const step = (now) => {
        const p = dur ? Math.max(0, Math.min(1, (now - t0) / dur)) : 1;
        // Move promptly, then ease into the final position.
        const eased = 1 - Math.pow(1 - p, 3);
        const shown = from + (to - from) * eased;
        paint(shown, w);
        if (p < 1) { settling = requestAnimationFrame(step); return; }
        settling = 0;
        open ? openDrawer() : closeDrawer();
        els.drawer.style.transform = ""; els.scrim.style.opacity = "";
        movingPage.forEach((el) => { el.style.transform = ""; });
        els.drawer.getBoundingClientRect();   // land on the class's position with transitions still off
        els.drawer.style.transition = "";
        movingPage.forEach((el) => { el.style.transition = ""; });
      };
      settling = requestAnimationFrame(step);
    }
    addEventListener("touchend", end);
    addEventListener("touchcancel", end);
  })();
  $("#newChatTop").onclick = () => { if (mode === "code" && window.CodeView) { window.CodeView.newSession(); return; } setMode("chat"); newChat(); };
  $("#newChatSide").onclick = () => { if (location.hash.startsWith("#image") || location.hash === "#settings") nav(""); newChat(); };
  els.search.addEventListener("input", renderList);
  addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const hadDrawer = els.drawer.classList.contains("open");
      closeDrawer();
      if (!e.defaultPrevented && !hadDrawer && mode === "chat" && chatBusy(current)
          && !document.querySelector("dialog[open], .ctx-menu, .pop, .edit-box")) {
        e.preventDefault();
        stop(lastMsg(current));
      }
    }
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); nav(""); newChat(); }
  });

  // ================================================================ start
  window.ChatApp = {
    async deleteAll() {
      await window.Api.deleteAllChats();
      list = []; docs.clear(); saveCache();
      newChat();
    },
    refresh: refreshList,
  };

  async function start() {
    loadQueues();
    applyDisplay();
    paintControls();
    // instant first paint from the local copy
    const cache = window.Api.readCache();
    list = Array.isArray(cache.list) ? cache.list : [];
    for (const [id, d] of Object.entries(cache.docs || {})) docs.set(id, d);
    renderList();
    route();
    if (!current) renderThread();
    else updateGreeting();
    updateBusy(); autosize();

    window.Api.onSettings(() => { applyDisplay(); paintControls(); renderList(); updateGreeting(); updateSend(); });
    window.Activity?.on(() => { if (!els.chatList.querySelector(".rename")) renderList(); });   // not mid-rename
    refreshConfig();
    setInterval(refreshConfig, 60000);
    try { await window.Api.loadSettings(); followMode(current); }
    catch (e) { if (e.signedOut) noteSignedOut(); }

    // chats that only existed in this browser move to the account, once
    try {
      const n = await window.Api.importLocalChats();
      if (n) toast(`Moved ${n} chat${n === 1 ? "" : "s"} from this browser to your account.`);
    } catch (e) { console.warn("import", e); }

    await refreshList();
    if (current?.id && current.rev !== undefined && !current._loaded) openChat(current.id);
    else if (current) followAll(current);
    setInterval(() => { if (document.visibilityState === "visible") refreshList(); }, 60000);
  }
  start();
})();
