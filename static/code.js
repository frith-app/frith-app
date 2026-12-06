// Code mode: a coding agent (today Qwen Code) working in a project folder on the Mac, or in a GitHub
// repo cloned into a throwaway container folder. Each session has a permission mode:
// Manual (edits in the project go ahead), Auto (commands that stay in the project too) or
// Full access (everything in the project); whatever the mode doesn't cover shows here as a
// card to Allow or Reject. Also per session: thinking effort and the unfiltered adapter.
// The page reads only Frith frames (code_agents.py documents them), never an agent's own events.
(() => {
  "use strict";
  const root = document.getElementById("view-code");
  const tab = document.querySelector('.modes [data-mode="code"]');
  if (!root || !tab) return;

  // ---------------------------------------------------------------- helpers
  function h(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (k === "html") n.innerHTML = v;  // only ever used with static SVG strings
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat()) if (c != null && c !== false) n.append(c.nodeType ? c : String(c));
    return n;
  }
  const toast = (t, o) => window.appShell?.toast ? window.appShell.toast(t, o) : console.log(t);
  async function api(method, path, body) {
    const init = { method, cache: "no-store", headers: {} };
    if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    let r;
    try { r = await fetch(path, init); } catch { throw new Error("Couldn't reach the server. Check your connection and try again."); }
    if (r.status === 401) {
      dispatchEvent(new Event("frith:signedout"));
      throw Object.assign(new Error("You've been signed out."), { status: 401, signedOut: true });
    }
    let data = null;
    try { data = await r.json(); } catch {}
    if (!r.ok) throw Object.assign(new Error(data?.error || `The server returned ${r.status}.`), { status: r.status });
    return data;
  }
  // One icon voice with the chat view (same glyphs where the two share a meaning). Tool kinds each
  // have their own: read (a page), edit (a pencil), run (a prompt), search, think, fetch, delete, move.
  const ICON = {
    term: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7l5 5-5 5M12 17h7"/></svg>',
    edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
    read: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4M10 12h5M10 16h5"/></svg>',
    search: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>',
    think: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18h6M10 21h4M12 3a6 6 0 00-3.6 10.8c.6.5 1 1.2 1.1 2V17h5v-1.2c.1-.8.5-1.5 1.1-2A6 6 0 0012 3z"/></svg>',
    fetch: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/></svg>',
    move: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h15M14 7l5 5-5 5"/></svg>',
    plug: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3v5M15 3v5M6.5 8h11v3.5a5.5 5.5 0 01-11 0zM12 17v4"/></svg>',
    tool: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14.5 6.5a4 4 0 00-5.3 5.3L4 17l3 3 5.2-5.2a4 4 0 005.3-5.3l-2.5 2.5-2.5-2.5z"/></svg>',
    warn: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.01"/></svg>',
    trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
    repo: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4.5A2.5 2.5 0 017.5 2H19v16H7.5A2.5 2.5 0 005 20.5zM5 20.5A2.5 2.5 0 007.5 23H19v-5"/></svg>',
    branch: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6.5" cy="5.5" r="2"/><circle cx="6.5" cy="18.5" r="2"/><circle cx="17.5" cy="7.5" r="2"/><path d="M6.5 7.5v9M17.5 9.5c0 4-4 4.5-9.2 7.4"/></svg>',
    more: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18" cy="12" r=".9"/></svg>',
    people: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.25"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><path d="M15.5 5.2a3.2 3.2 0 0 1 0 5.6M17.5 14.4c1.7.7 2.7 2.3 3 4.6"/></svg>',
    lock: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/></svg>',
    plus: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    image: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/></svg>',
    clip: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 11.5l-8.2 8.2a5 5 0 01-7.1-7.1l8.5-8.5a3.3 3.3 0 014.7 4.7l-8.5 8.5a1.7 1.7 0 01-2.4-2.4l7.8-7.8"/></svg>',
    shield: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z"/></svg>',
    bulb: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18h6M10 21h4M12 3a6 6 0 00-3.6 10.8c.6.5 1 1.2 1.1 2V17h5v-1.2c.1-.8.5-1.5 1.1-2A6 6 0 0012 3z"/></svg>',
    chev: '<svg class="menu-chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>',
  };
  const MODES = [["manual", "Manual", "Edits inside the project go ahead; commands and everything else ask you first"],
                 ["auto", "Auto", "Also runs commands that stay inside the project; installs, pushes, and anything outside it ask"],
                 ["full", "Full access", "Runs every command, install, and edit inside the project without asking; only files outside it ask"]];
  const EFFORTS = [["none", "Off", "Fastest, no thinking"], ["low", "Low", "Brief thinking"], ["medium", "Medium", "Balanced thinking"], ["xhigh", "Max", "Deepest thinking"]];
  const DEFAULT_PREFS = { mode: "manual", effort: "xhigh", unfiltered: false };
  const ADD_REPO = "__add_repo__", ADD_FOLDER = "__add_folder__";
  const MAX_FILE = 8 * 1024 * 1024;
  const base = (p) => String(p || "").split("/").filter(Boolean).pop() || p || "";
  // a folder on the Mac, shortened the way a terminal would show it
  const tidyPath = (p) => String(p || "").replace(/^\/(Users|home)\/[^/]+(?=\/|$)/, "~");
  const svg = (s) => { const t = document.createElement("template"); t.innerHTML = s; return t.content.firstChild; };

  // ---------------------------------------------------------------- layout
  const els = {};
  const side = document.getElementById("drawerCode");
  function build() {
    // sidebar: same pieces and classes as the chat list. Grouped by repo (like Claude Code) or by date.
    els.group = h("div", { class: "profile-modes", role: "radiogroup", "aria-label": "Group sessions by" });
    els.newBtn = h("button", { type: "button", class: "new-chat", html: ICON.plus });
    els.newBtn.append("New session");
    els.search = h("input", { type: "search", placeholder: "Search sessions", "aria-label": "Search sessions", autocomplete: "off" });
    els.list = h("nav", { class: "chat-list", "aria-label": "Code sessions" });
    side.replaceChildren(els.newBtn,
      h("label", { class: "chat-search", html: ICON.search }, els.search), els.group, els.list);
    els.search.addEventListener("input", paintSessions);
    els.group.addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault(); setGroup(st.groupBy === "repo" ? "recent" : "repo"); els.group.querySelector('[aria-checked="true"]')?.focus();
    });
    els.banner = h("div", { class: "code-banner", role: "status", hidden: true });
    els.msgs = h("div", { class: "column" });
    // where this session works: repo, branch, folder; its mode; whether it's working right now
    els.headRepo = h("span", { class: "code-session-repo" });
    els.headBranch = h("span", { class: "code-session-branch", html: ICON.branch });
    els.headPath = h("span", { class: "code-session-path" });
    els.headBusy = h("span", { class: "code-session-busy", hidden: true },
      h("span", { class: "door live", "aria-hidden": "true" }), h("span", { class: "live-text", text: "Working" }));
    els.headEnded = h("span", { class: "tag code-session-ended", text: "Ended", hidden: true });
    els.headMode = h("span", { class: "tag code-session-mode" });
    els.headAgent = h("span", { class: "tag code-session-agent", hidden: true });
    els.headUnf = h("span", { class: "tag code-session-unf", text: "Unfiltered", hidden: true });
    // the sandbox: "Protected" or "Not protected"; pressing it says what that means, in one line
    els.headProt = h("button", { type: "button", class: "tag code-session-prot", hidden: true, "aria-expanded": "false" });
    els.headProtWhy = h("p", { class: "code-session-why", hidden: true, id: "code-prot-why" });
    els.headProt.setAttribute("aria-controls", "code-prot-why");
    els.headProt.onclick = () => {
      const open = els.headProtWhy.hidden; els.headProtWhy.hidden = !open; els.headProt.setAttribute("aria-expanded", String(open));
    };
    els.head = h("header", { class: "code-session", hidden: true },
      h("div", { class: "code-session-in" },
        h("div", { class: "code-session-where" }, els.headRepo, els.headBranch, els.headPath),
        h("div", { class: "code-session-state" }, els.headBusy, els.headEnded, els.headProt, els.headAgent, els.headMode, els.headUnf)),
      els.headProtWhy);
    els.emptyWhere = h("span", { class: "dim" });
    els.emptyText = h("p");
    els.emptyAgent = h("p", { class: "code-agent-note", hidden: true });
    els.empty = h("div", { class: "empty code-empty" },
      h("img", { class: "empty-mark brand-light", src: "frith-mark-light.svg", alt: "", width: "216", height: "216" }),
      h("img", { class: "empty-mark brand-dark", src: "frith-mark-dark.svg", alt: "", width: "216", height: "216" }),
      h("h1", {}, "Code", els.emptyWhere), els.emptyText, els.emptyAgent);
    els.thread = h("section", { class: "thread", "aria-live": "polite" }, els.head, els.msgs, els.empty);
    els.thread.addEventListener("scroll", paintScrolled, { passive: true });
    els.pending = h("div", { class: "code-pending", hidden: true });
    els.input = h("textarea", { rows: "1", placeholder: "Ask Frith", enterkeyhint: "send", "aria-label": "Message" });
    els.send = h("button", { type: "submit", class: "send", "aria-label": "Send", disabled: true,
      html: '<svg class="i-send" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg><svg class="i-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>' });
    // which repo a new session starts in; fixed once the session exists
    els.wherePill = h("button", { type: "button", class: "pill menu-pill code-where-pill", "aria-label": "Repository for this session", "aria-haspopup": "listbox", "aria-expanded": "false" },
      svg(ICON.repo), h("span", { class: "menu-val", text: "No repository" }), svg(ICON.chev));
    els.whereMenu = window.appShell.pillMenu(els.wherePill, {
      heading: "Repository",
      options: [],
      value: "",
      onSelect: (v) => {
        if (v === ADD_REPO) { addRepo(); return; }
        if (v === ADD_FOLDER) { addFolder(); return; }
        st.project = v; localStorage.setItem("code.project", st.project); paintWhere();
      },
    });
    // which coding agent a new session runs on, when an admin turned on more than one; fixed once it exists
    els.agentPill = h("button", { type: "button", class: "pill menu-pill code-where-pill code-agent-pill", "aria-label": "Coding agent for this session", "aria-haspopup": "listbox", "aria-expanded": "false", hidden: true },
      svg(ICON.tool), h("span", { class: "menu-val", text: "Agent" }), svg(ICON.chev));
    els.agentMenu = window.appShell.pillMenu(els.agentPill, {
      heading: "Coding agent",
      options: [],
      value: "",
      onSelect: (v) => { st.agent = v; localStorage.setItem("code.agent", st.agent); paintAgent(); paintPrefs(); },
    });
    // attachments, permission mode, thinking effort, unfiltered adapter
    els.file = h("input", { type: "file", multiple: true, hidden: true });
    els.file.onchange = () => { addFiles([...els.file.files]); els.file.value = ""; };
    els.attach = h("label", { class: "icon-btn attach", "aria-label": "Attach files", title: "Attach photos or files (up to 8 MB each)", html: ICON.clip }, els.file);
    els.files = h("div", { class: "attachments", hidden: true });
    els.modePill = h("button", { type: "button", class: "pill menu-pill code-mode-pill", "aria-label": "Permission mode", "aria-haspopup": "listbox", "aria-expanded": "false" },
      svg(ICON.shield), h("span", { class: "menu-val", text: "Manual" }), svg(ICON.chev));
    els.modeMenu = window.appShell.pillMenu(els.modePill, {
      heading: "Permission mode",
      options: MODES.map(([v, t, d]) => ({ value: v, label: t, desc: d, spicy: v === "full" })),
      value: DEFAULT_PREFS.mode,
      onSelect: (v) => setPrefs({ mode: v }),
    });
    els.effortPill = h("button", { type: "button", class: "pill menu-pill", "aria-label": "Thinking level", "aria-haspopup": "listbox", "aria-expanded": "false",
      title: "How much Frith thinks before acting" },
      svg(ICON.bulb), h("span", { class: "lbl", text: "Thinking" }), h("span", { class: "menu-val", text: "Max" }), svg(ICON.chev));
    els.effortMenu = window.appShell.pillMenu(els.effortPill, {
      heading: "Thinking",
      options: EFFORTS.map(([v, t, d]) => ({ value: v, label: t, desc: d })),
      value: DEFAULT_PREFS.effort,
      onSelect: (v) => setPrefs({ effort: v }),
    });
    els.unf = h("button", { type: "button", class: "pill toggle code-unf", "aria-pressed": "false", hidden: true,
      title: "Use the unfiltered adapter for this session" }, h("span", { class: "knob", "aria-hidden": "true" }), "Unfiltered");
    els.unf.onclick = () => setPrefs({ unfiltered: els.unf.getAttribute("aria-pressed") !== "true" });
    els.form = h("form", { class: "composer", autocomplete: "off" },
      els.pending,
      h("div", { class: "box" }, els.files, els.input, h("div", { class: "controls" },
        h("div", { class: "tools" }, els.attach, els.wherePill, els.agentPill, els.modePill, els.effortPill, els.unf),
        els.send)));
    root.replaceChildren(els.banner, els.thread, els.form);
    els.input.addEventListener("paste", (e) => {
      const files = [...(e.clipboardData?.files || [])];
      if (files.length) { e.preventDefault(); addFiles(files); }
    });
    root.addEventListener("dragover", (e) => { if (e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
    root.addEventListener("drop", (e) => {
      if (!e.dataTransfer?.files?.length) return;
      e.preventDefault(); e.stopPropagation(); addFiles([...e.dataTransfer.files]);
    });
    els.newBtn.onclick = () => newSession();
    els.input.addEventListener("input", () => { autosize(); paintSend(); });
    els.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(hover: hover)").matches) { e.preventDefault(); els.form.requestSubmit(); }
    });
    els.form.addEventListener("submit", (e) => { e.preventDefault(); st.busy ? stop() : send(); });
  }
  // the pill row's fade (app.js keeps it in step while it scrolls): set it again whenever a pill changes width
  function paintRowEnd() {
    const t = els.form?.querySelector(".tools");
    if (t) requestAnimationFrame(() => {
      t.classList.toggle("scrolled", t.scrollLeft > 2);
      t.classList.toggle("at-end", t.scrollWidth - t.clientWidth - t.scrollLeft < 2);
    });
  }
  function paintScrolled() { els.head.classList.toggle("scrolled", els.thread.scrollTop > 2); }
  function autosize() { els.input.style.height = "auto"; els.input.style.height = Math.min(els.input.scrollHeight, 220) + "px"; }

  // ---------------------------------------------------------------- state
  const savedPrefs = () => { try { return { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem("code.prefs") || "{}") }; } catch { return { ...DEFAULT_PREFS }; } };
  const st = { prefs: savedPrefs(), files: [], lora: false, cloning: [], maxMode: "full", agents: [], agent: null, sessAgent: null, final: false,
               epoch: "", started: false, up: null, projects: [], project: null, list: [], sid: null, es: null, lastN: 0,
               items: [], tools: new Map(), busy: false, alive: true, trimmed: false, openSteps: new Set(), openOut: new Set(), sending: false,
               groupBy: localStorage.getItem("code.groupBy") === "recent" ? "recent" : "repo",
               collapsed: new Set(JSON.parse(localStorage.getItem("code.collapsed") || "[]")) };

  async function start() {
    if (!st.started) { st.started = true; build(); paintPrefs(); window.Activity?.on(() => paintSessions()); }
    await refreshStatus();
  }

  async function refreshStatus() {
    try {
      const s = await api("GET", "/api/code/status");
      st.up = s.up; st.host = s.host; st.projects = s.projects; st.cloning = s.cloning || [];
      st.people = s.people || []; st.me = s.me || null;
      st.maxMode = s.max_mode || "full";
      st.agents = s.agents || [];
      const savedAgent = localStorage.getItem("code.agent");
      if (!st.agents.some((a) => a.name === st.agent))
        st.agent = st.agents.some((a) => a.name === savedAgent) ? savedAgent : (s.agent || st.agents[0]?.name || null);
      paintAgent(); paintPrefs();
      const saved = localStorage.getItem("code.project");
      if (!st.project || !st.projects.some((p) => p.path === st.project))
        st.project = st.projects.find((p) => p.path === saved)?.path || st.projects[0]?.path || null;
      paintGroup(); paintWhere();
      banner(st.up ? null : "Code mode isn't running right now. It may still be starting.", "warn");
      if (st.up) await loadSessions();
    } catch (e) {
      if (e.status === 403) banner("Code mode isn't available for this account.", "warn");
      else banner(e.message);
    }
  }

  // the agent picker: only when there is a choice, and only before the session exists
  const agentOf = (name) => st.agents.find((a) => a.name === name);
  function paintAgent() {
    const many = st.agents.length > 1;
    els.agentMenu.setOptions(st.agents.map((a) => ({ value: a.name, label: a.label, desc: a.description || "" })));
    els.agentMenu.setValue(st.agent || "");
    els.agentPill.hidden = !many || !!st.sid;
    els.agentPill.title = agentOf(st.agent)?.description || "";
    const a = agentOf(st.agent);
    els.emptyAgent.hidden = !many || !a?.description;
    els.emptyAgent.textContent = a ? `${a.label}: ${a.description}` : "";
    paintRowEnd();
  }
  // what the session (or the agent picked for a new one) can do
  function capsNow() { return agentOf(st.sid ? (st.sessAgent || st.agent) : st.agent)?.capabilities || null; }

  // kind: "warn" (signal: not ready yet) or the default, an error
  function banner(text, kind) {
    els.banner.hidden = !text;
    if (!text) return;
    els.banner.dataset.kind = kind || "error";
    els.banner.replaceChildren(svg(ICON.warn), h("span", { class: "code-banner-text", text }),
      h("button", { type: "button", class: "code-retry", text: "Retry", onclick: refreshStatus }));
  }

  // Frith Desktop's script is added after this one: once it has loaded, the menu can offer "Add local folder…"
  addEventListener("load", () => { if (window.FrithDesktop?.pickFolder && els.whereMenu) paintWhere(); });
  const projectOf = (path) => st.projects.find((p) => p.path === path);
  const repoLabel = (p) => p ? (p.self ? `${p.name} (this app)` : (p.repo || p.name)) : "";
  function paintGroup() {
    els.group.replaceChildren(...[["repo", "Repos"], ["recent", "Recent"]].map(([v, t]) => {
      const on = st.groupBy === v;
      const b = h("button", { type: "button", class: "mode-btn", role: "radio", "aria-checked": String(on), tabindex: on ? "0" : "-1", text: t });
      b.onclick = () => setGroup(v);
      return b;
    }));
  }
  function setGroup(v) {
    st.groupBy = v; localStorage.setItem("code.groupBy", v);
    paintGroup(); paintSessions();
  }
  function paintWhere() {
    const opts = st.projects.length
      ? st.projects.map((p) => ({ value: p.path, label: repoLabel(p), desc: tidyPath(p.path), title: p.path }))
      : [{ value: "", label: "No repository", disabled: true }];
    if (!st.sid) {
      opts.push({ separator: true }, { value: ADD_REPO, label: "Add GitHub repo…", action: true });
      if (window.FrithDesktop?.pickFolder) opts.push({ value: ADD_FOLDER, label: "Add local folder…", action: true });
    }
    els.whereMenu.setOptions(opts);
    els.whereMenu.setValue(st.project || "");
    els.whereMenu.setDisabled(!!st.sid);   // a session stays in the repo it started in
    els.wherePill.title = st.sid ? "This session's repository" : "Repository for the new session";
    paintRowEnd();
    const p = projectOf(st.project);
    els.emptyWhere.textContent = p ? " in " + repoLabel(p) : "";
    els.emptyText.textContent = st.up && !st.projects.length
      ? "No projects configured yet. Add a local folder in Settings → Code, or select “Add GitHub repo…” below."
      : "Frith works in a local project folder or a GitHub repo cloned into a temporary container. Choose a permission mode below (Manual, Auto, or Full access).";
    paintHead();
  }
  function paintHead() {
    const p = st.sid ? projectOf(st.project) : null;
    els.head.hidden = !p;
    if (!p) return;
    els.headRepo.textContent = repoLabel(p);
    els.headBranch.hidden = !p.branch;
    els.headBranch.replaceChildren(svg(ICON.branch), h("span", { text: p.branch || "" }));
    els.headBranch.title = p.branch ? `Branch ${p.branch}` : "";
    els.headPath.textContent = tidyPath(p.path);
    els.headPath.title = p.container ? `GitHub repo in a temporary container: ${p.path}` : p.path;
    const mode = MODES.find(([v]) => v === st.prefs.mode) || MODES[0];
    els.headMode.textContent = mode[1]; els.headMode.title = mode[2];
    els.headMode.classList.toggle("signal", st.prefs.mode === "full");
    els.headUnf.hidden = !st.prefs.unfiltered;
    els.headBusy.hidden = !st.busy;
    els.headEnded.hidden = st.alive !== false || st.busy;
    const a = agentOf(st.sessAgent);
    els.headAgent.hidden = st.agents.length < 2 || !a;
    els.headAgent.textContent = a?.label || "";
    els.headAgent.title = a ? `This session runs on ${a.label}` : "";
    const pr = st.protection;
    els.headProt.hidden = !pr;
    if (pr) {
      els.headProt.textContent = pr.on ? "Protected" : "Not protected";
      els.headProt.classList.toggle("ok", !!pr.on); els.headProt.classList.toggle("signal", !pr.on);
      els.headProt.title = pr.label;
      els.headProtWhy.textContent = pr.detail;
    } else els.headProtWhy.hidden = true;
  }

  // ---------------------------------------------------------------- session settings
  // modes above the account's highest one (set by an admin) aren't offered; the server holds to it too
  const rank = (m) => Math.max(0, MODES.findIndex(([v]) => v === m));
  function paintPrefs() {
    const p = st.prefs;
    if (rank(p.mode) > rank(st.maxMode)) p.mode = st.maxMode;
    els.modeMenu.setOptions(MODES.filter(([v]) => rank(v) <= rank(st.maxMode))
      .map(([v, t, d]) => ({ value: v, label: t, desc: d, spicy: v === "full" })));
    els.modeMenu.setValue(p.mode); els.effortMenu.setValue(p.effort);
    els.modePill.classList.toggle("spicy", p.mode === "full");
    els.modePill.title = MODES.find(([v]) => v === p.mode)?.[2] || "";
    if (st.maxMode !== "full") els.modePill.title += `${els.modePill.title ? "\n" : ""}An admin set ${MODES[rank(st.maxMode)][1]} as the most you can choose.`;
    // what the agent can't do isn't offered (no attachments, thinking levels or model switch)
    const caps = capsNow();
    els.attach.hidden = !!caps && !caps.images;
    els.effortPill.hidden = !!caps && !caps.options?.effort;
    els.unf.hidden = (!st.lora && !p.unfiltered) || (!!caps && !caps.models);
    els.unf.setAttribute("aria-pressed", String(!!p.unfiltered));
    paintHead(); paintRowEnd();
  }
  async function setPrefs(patch) {
    const before = st.prefs;
    st.prefs = { ...st.prefs, ...patch };
    localStorage.setItem("code.prefs", JSON.stringify(st.prefs));   // new sessions start like the last one
    paintPrefs();
    if (!st.sid) return;
    try {
      const r = await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/settings`, { ...patch, project: st.project });
      st.prefs = { ...st.prefs, ...r.prefs }; paintPrefs();
    } catch (e) { st.prefs = before; paintPrefs(); toast(e.message, { error: true }); }
  }

  // ---------------------------------------------------------------- GitHub repos
  const REPO_RE = /^(?:https?:\/\/(?:www\.)?github\.com\/)?[\w.-]+\/[\w.-]+/i;
  // The repo picker: the repositories of the connected GitHub account, searchable, with a typed
  // owner/name (or github.com link) as the way in for anything else. Resolves to the repo or null.
  function pickRepo() {
    return new Promise((resolve) => {
      const have = new Set(st.projects.filter((p) => p.container).map((p) => (p.repo || "").toLowerCase()));
      const d = h("dialog", { class: "dlg dlg-pick", "aria-label": "Add GitHub repo" });
      const search = h("input", { type: "text", placeholder: "Search your repositories, or enter owner/name", autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": "Search repositories" });
      const list = h("ul", { class: "dlg-list", role: "listbox", "aria-label": "Repositories" });
      const note = h("p", { class: "dlg-msg dlg-note" });
      const cancel = h("button", { type: "button", class: "btn-quiet", text: "Cancel" });
      const connect = h("button", { type: "button", class: "btn", text: "Connect GitHub", hidden: true });
      d.append(h("form", { class: "dlg-card", method: "dialog" },
        h("h2", { class: "dlg-title", text: "Add GitHub repo" }),
        h("p", { class: "dlg-msg", text: "Cloned into a temporary container, not into your local folders." }),
        h("label", { class: "field" }, search), note, list,
        h("div", { class: "btn-row dlg-acts" }, connect, cancel)));
      let repos = [], done = false;
      const finish = (v) => { if (done) return; done = true; d.close(); d.remove(); resolve(v); };
      const rel = (iso) => { const t = Date.parse(iso); if (!t) return ""; const days = Math.floor((Date.now() - t) / 864e5);
        return days < 1 ? "today" : days < 31 ? `${days}d ago` : days < 365 ? `${Math.floor(days / 30)}mo ago` : `${Math.floor(days / 365)}y ago`; };
      function paint() {
        const q = search.value.trim().toLowerCase();
        const rows = repos.filter((r) => !q || r.name.toLowerCase().includes(q) || r.description.toLowerCase().includes(q));
        const items = rows.map((r) => {
          const added = have.has(r.name.toLowerCase());
          const li = h("li", { role: "option", class: "dlg-item" + (added ? " off" : ""), "aria-disabled": String(added), tabindex: added ? "-1" : "0" },
            h("span", { class: "dlg-item-main" },
              h("span", { class: "dlg-item-name", text: r.name }),
              r.private ? h("span", { class: "tag", text: "Private" }) : null,
              added ? h("span", { class: "tag", text: "Added" }) : null),
            h("span", { class: "dlg-item-meta", text: [r.description, r.language, rel(r.pushed_at)].filter(Boolean).join(" · ") }));
          if (!added) { const pick = () => finish(r.name); li.onclick = pick; li.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } }; }
          return li;
        });
        const typed = search.value.trim();
        if (typed && REPO_RE.test(typed) && !rows.some((r) => r.name.toLowerCase() === typed.toLowerCase())) {
          const li = h("li", { role: "option", class: "dlg-item", tabindex: "0" },
            h("span", { class: "dlg-item-main" }, h("span", { class: "dlg-item-name", text: `Clone ${typed}` })),
            h("span", { class: "dlg-item-meta", text: "Not in your list: a public repository, or one you type in full" }));
          const pick = () => finish(typed); li.onclick = pick; li.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); pick(); } };
          items.push(li);
        }
        list.replaceChildren(...items);
        list.hidden = !items.length;
      }
      search.addEventListener("input", paint);
      search.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); list.querySelector('.dlg-item:not(.off)')?.click(); }
        else if (e.key === "ArrowDown") { e.preventDefault(); list.querySelector('.dlg-item:not(.off)')?.focus(); }
      });
      list.addEventListener("keydown", (e) => {
        const cur = document.activeElement.closest?.(".dlg-item"); if (!cur) return;
        const next = e.key === "ArrowDown" ? cur.nextElementSibling : e.key === "ArrowUp" ? cur.previousElementSibling : null;
        if (e.key === "ArrowUp" && !next) { e.preventDefault(); search.focus(); }
        else if (next) { e.preventDefault(); next.focus(); }
      });
      cancel.onclick = () => finish(null);
      connect.onclick = () => { finish(null); window.Connectors?.open("apps"); };
      d.addEventListener("cancel", (e) => { e.preventDefault(); finish(null); });
      d.addEventListener("mousedown", (e) => { if (e.target === d) finish(null); });
      document.body.append(d); d.showModal(); search.focus();
      note.textContent = "Loading your repositories…";
      api("GET", "/api/connectors/github/repos").then((r) => {
        if (done) return;
        repos = r.repos || [];
        if (!r.connected) { note.textContent = "Connect GitHub to pick from your repositories. You can still enter owner/name above."; connect.hidden = false; }
        else note.textContent = repos.length ? "" : "No repositories found on this GitHub account.";
        paint();
      }).catch((e) => { if (!done) { note.textContent = e.message; paint(); } });
    });
  }

  async function addRepo() {
    const repo = await pickRepo();
    if (!repo) return;
    try {
      const r = await api("POST", "/api/code/repos", { repo });
      toast(`Cloning ${r.repo}…`);
      watchClones(r.repo);
    } catch (e) { toast(e.message, { error: true }); }
  }

  // Frith Desktop only: choose a folder on this computer for Code mode to work in.
  async function addFolder() {
    let pick;
    try { pick = await window.FrithDesktop.pickFolder(); }
    catch (e) { toast(e.message, { error: true }); return; }
    if (!pick) return;
    const host = (s) => String(s || "").toLowerCase().replace(/\.local$/, "").split(".")[0];
    if (!pick.loopback && st.host && pick.hostname && host(st.host) !== host(pick.hostname)) {
      const ok = await Dialog.confirm(`Code mode runs on ${st.host}, not on this computer, so it can't open ${pick.path} unless that folder exists there too. Add it anyway?`,
        { title: "Folder is on this computer", ok: "Add anyway" });
      if (!ok) return;
    }
    const cur = st.projects.filter((p) => !p.container && !p.self).map((p) => p.path);
    if (cur.includes(pick.path)) { st.project = pick.path; localStorage.setItem("code.project", pick.path); paintWhere(); toast("That folder is already added."); return; }
    try {
      const r = await api("PUT", "/api/code/projects", { projects: [...cur, pick.path] });
      const s = await api("GET", "/api/code/status");
      st.projects = s.projects; st.cloning = s.cloning || [];
      const added = (r.projects || []).find((p) => !cur.includes(p)) || pick.path;
      const p = st.projects.find((x) => x.path === added) || st.projects.find((x) => x.path === pick.path);
      if (p) { st.project = p.path; localStorage.setItem("code.project", p.path); }
      paintWhere(); paintSessions();
      toast(`${p ? repoLabel(p) : "Folder"} is added.`);
    } catch (e) { toast(e.message, { error: true }); }
  }
  async function watchClones(want) {
    for (let i = 0; i < 450; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      let s; try { s = await api("GET", "/api/code/status"); } catch { continue; }
      st.projects = s.projects; st.cloning = s.cloning || [];
      const job = st.cloning.find((j) => j.repo === want);
      paintSessions();
      if (job?.state === "cloning") continue;
      if (job?.state === "error") { toast(`Couldn't clone ${want}: ${job.error}`, { error: true }); return; }
      const p = st.projects.find((x) => x.container && (x.repo || "").toLowerCase() === want.toLowerCase());
      if (p && !st.sid) { st.project = p.path; localStorage.setItem("code.project", p.path); }
      paintWhere(); paintSessions();
      if (p) toast(`${want} is ready.`);
      return;
    }
  }

  // ---------------------------------------------------------------- attachments
  function kindOf(f) { return f.type.startsWith("image/") || /\.(heic|heif|webp|png|jpe?g|gif)$/i.test(f.name) ? "image" : "document"; }
  async function downscale(file, max) {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    return await new Promise((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error("encode failed"))), "image/jpeg", 0.86));
  }
  function addFiles(files) {
    for (const f of files) {
      const a = { key: Math.random().toString(36).slice(2), kind: kindOf(f), name: f.name || "Pasted image.jpg", state: "ready", blob: f, type: f.type };
      st.files.push(a);
      if (a.kind === "image") {
        a.state = "uploading"; a.progress = "Preparing…";
        downscale(f, 1536).then((b) => { a.blob = b; a.type = "image/jpeg"; a.name = a.name.replace(/\.[^.]+$/, "") + ".jpg"; })
          .catch(() => {})
          .finally(() => {
            a.preview = URL.createObjectURL(a.blob);
            a.state = a.blob.size > MAX_FILE ? "error" : "ready"; a.error = "Larger than 8 MB";
            paintFiles(); paintSend();
          });
      } else if (f.size > MAX_FILE) { a.state = "error"; a.error = "Larger than 8 MB"; }
      else a.file = { size: f.size };
    }
    paintFiles(); paintSend();
  }
  function paintFiles() {
    els.files.hidden = !st.files.length;
    els.files.replaceChildren(...st.files.map((a) => window.Media.attachmentChip(a, () => {
      if (a.preview) URL.revokeObjectURL(a.preview);
      st.files = st.files.filter((x) => x !== a); paintFiles(); paintSend();
    })));
  }
  async function uploadFiles(sid) {
    const ids = [];
    for (const a of st.files) {
      a.state = "uploading"; a.progress = "Uploading…"; paintFiles();
      let r, data = null;
      try {
        r = await fetch(`/api/code/sessions/${encodeURIComponent(sid)}/attachments`, { method: "POST", body: a.blob,
          headers: { "Content-Type": a.type || "application/octet-stream", "X-File-Name": encodeURIComponent(a.name),
                     "X-Code-Project": encodeURIComponent(st.project || "") } });
        try { data = await r.json(); } catch {}
      } catch { r = null; }
      if (!r?.ok) { a.state = "error"; a.error = data?.error || "Couldn't upload"; paintFiles(); throw new Error(`${a.name}: ${a.error}`); }
      a.state = "ready"; ids.push(data.attachmentId);
    }
    paintFiles();
    return ids;
  }

  async function loadSessions() {
    await refreshList();
    const want = location.hash.match(/^#code=([\w-]+)/)?.[1];
    if (want) open(want);
    else if (!st.sid) showEmpty();
  }

  async function refreshList() {
    try {
      const r = await api("GET", "/api/code/sessions?project=all");
      st.list = r.sessions || [];
    } catch (e) { banner(e.message); }
    paintSessions();
  }

  function paintSessions() {
    const q = els.search.value.trim().toLowerCase();
    const shown = st.list.filter((s) => !q || (s.title || "").toLowerCase().includes(q) || repoLabel(projectOf(s.project)).toLowerCase().includes(q));
    const out = st.groupBy === "repo" ? byRepo(shown, q) : byDate(shown);
    if (!out.length) out.push(h("p", { class: "chat-none code-none", text: q ? "No sessions match."
      : !st.projects.length ? "No projects yet. Add a folder in Settings, under Code, or a GitHub repo from the repository menu. Projects others share with you appear here too."
      : "No sessions yet. Start one with New session; it will appear here." }));
    els.list.replaceChildren(...out);
  }
  function byRepo(shown, q) {
    const out = [];
    for (const j of st.cloning || []) {
      const failed = j.state === "error";
      out.push(h("div", { class: "code-repo" + (failed ? " failed" : "") }, h("span", { class: "code-repo-toggle code-cloning", title: j.error || "" },
        h("span", { class: failed ? "code-clone-mark" : "door sm live", "aria-hidden": "true" }),
        h("span", { class: "code-repo-name" + (failed ? "" : " live-text"), text: j.repo }),
        h("span", { class: "code-repo-branch", text: failed ? "couldn't clone" : "cloning…" }))));
    }
    for (const p of st.projects) {
      const items = shown.filter((s) => s.project === p.path);
      if (q && !items.length) continue;
      const closed = st.collapsed.has(p.path) && !q;
      const toggle = h("button", { type: "button", class: "code-repo-toggle", "aria-expanded": String(!closed), title: p.path });
      toggle.append(h("span", { class: "code-repo-name", text: repoLabel(p) }));
      if (p.branch) toggle.append(h("span", { class: "code-repo-branch", text: p.branch }));
      // who can use it: a lock when it's only yours, people when others can too
      const shared = p.self || (p.shared || []).length > 0;
      toggle.append(h("span", { class: "code-repo-who", html: shared ? ICON.people : ICON.lock, title: `Who can use it: ${p.who || ""}` },
        h("span", { class: "sr-only", text: `, ${p.who || ""}` })));
      toggle.append(svg(ICON.chevron));
      if (p.container) toggle.title = `GitHub repo in a temporary container: ${p.path}`;
      toggle.onclick = () => {
        if (st.collapsed.has(p.path)) st.collapsed.delete(p.path); else st.collapsed.add(p.path);
        localStorage.setItem("code.collapsed", JSON.stringify([...st.collapsed]));
        paintSessions();
      };
      const add = h("button", { type: "button", class: "code-repo-add", html: ICON.plus, "aria-label": `New session in ${repoLabel(p)}`, title: `New session in ${repoLabel(p)}` });
      add.onclick = () => newSession(p.path);
      const row = h("div", { class: "code-repo" + (closed ? " closed" : "") }, toggle);
      if (p.manage) {
        const open = st.sharing === p.path;
        const share = h("button", { type: "button", class: "code-repo-add code-repo-share", html: ICON.people,
          "aria-label": `Share ${repoLabel(p)} (now: ${p.who})`, title: `Share: ${p.who}`, "aria-expanded": String(open) });
        share.onclick = () => { st.sharing = open ? null : p.path; paintSessions(); if (!open) els.list.querySelector(".code-share [aria-checked=\"true\"]")?.focus(); };
        row.append(share);
      }
      row.append(add);
      out.push(row);
      if (st.sharing === p.path && p.manage) out.push(sharePanel(p));
      if (closed) continue;
      if (!items.length) out.push(h("p", { class: "chat-none code-repo-none", text: "No sessions yet." }));
      for (const s of items) out.push(sessionRow(s, false));
    }
    return out;
  }
  // who may use a project: only me, everyone, or people I pick (inline, under the project's row)
  function sharePanel(p) {
    const name = `share-${Math.abs([...p.path].reduce((a, c) => (a * 31 + c.charCodeAt(0)) | 0, 7))}`;
    const cur = (p.shared || []).includes("*") ? "everyone" : (p.shared || []).length ? "people" : "private";
    const people = st.people || [];
    const picked = new Set((p.shared || []).filter((x) => x !== "*"));
    const box = h("div", { class: "code-share", role: "group", "aria-label": `Who can use ${repoLabel(p)}` });
    const choice = h("div", { class: "segmented code-share-choice", role: "radiogroup", "aria-label": "Who can use it" });
    const list = h("div", { class: "code-share-people" });
    let mode = cur;
    const paint = () => {
      for (const b of choice.children) { const on = b.dataset.v === mode; b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }
      list.hidden = mode !== "people";
    };
    for (const [v, t] of [["private", p.owner && p.owner !== st.me ? "Owner only" : "Only me"], ["everyone", "Everyone"], ["people", "People…"]]) {
      const b = h("button", { type: "button", role: "radio", "data-v": v, text: t });
      b.onclick = () => { mode = v; paint(); };
      choice.append(b);
    }
    choice.addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault();
      const vs = ["private", "everyone", "people"], i = vs.indexOf(mode);
      mode = vs[(i + (e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : 2)) % 3]; paint();
      choice.querySelector('[aria-checked="true"]')?.focus();
    });
    if (!people.length) list.append(h("p", { class: "field-hint", text: "No one else uses Code mode yet. An admin adds people in Settings." }));
    for (const who of people) {
      const cb = h("input", { type: "checkbox" }); cb.checked = picked.has(who);
      cb.onchange = () => { if (cb.checked) picked.add(who); else picked.delete(who); };
      list.append(h("label", { class: "code-share-person" }, cb, h("span", { text: who })));
    }
    const save = h("button", { type: "button", class: "btn btn-primary small", text: "Save" });
    const cancel = h("button", { type: "button", class: "btn btn-quiet small", text: "Cancel" });
    cancel.onclick = () => { st.sharing = null; paintSessions(); };
    save.onclick = async () => {
      save.disabled = true;
      const shared = mode === "people" ? [...picked] : mode;
      try {
        const r = await api("PUT", "/api/code/projects/access", { path: p.path, shared });
        toast(`${repoLabel(p)}: ${r.who}.`);
        st.sharing = null; await refreshStatus();
      } catch (e) { toast(e.message, { error: true }); save.disabled = false; }
    };
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel.click(); } });
    box.append(choice, list, h("p", { class: "field-hint", text: "People you share with start their own sessions here. They never see yours." }),
      h("div", { class: "btn-row" }, save, cancel));
    paint();
    return box;
  }
  function byDate(shown) {
    const now = Date.now(), day = 864e5;
    const groups = [["Today", []], ["Previous 7 days", []], ["Older", []]];
    for (const s of shown) {
      const age = now - (Date.parse(s.updatedAt) || now);
      groups[age < day ? 0 : age < 7 * day ? 1 : 2][1].push(s);
    }
    const out = [];
    for (const [label, items] of groups) {
      if (!items.length) continue;
      out.push(h("div", { class: "chat-group", text: label }));
      for (const s of items) out.push(sessionRow(s, st.projects.length > 1));
    }
    return out;
  }
  function sessionRow(s, withRepo) {
    const active = s.id === st.sid;
    const row = h("div", { class: "chat-item" + (active ? " active" : "") + (withRepo ? "" : " code-in-repo") });
    const a = h("a", { href: "#code=" + s.id, "aria-current": active ? "page" : null });
    a.append(h("span", { class: "code-row-title", text: s.title || "New session" }));
    if (withRepo) a.append(h("span", { class: "code-row-repo", text: repoLabel(projectOf(s.project)) }));
    const del = h("button", { type: "button", html: ICON.trash, "aria-label": `Delete "${s.title || "New session"}"`, title: "Delete" });
    del.onclick = () => deleteSession(s);
    // touch screens have no hover: a "more" button opens the row's tools in place, as in the chat list
    const more = h("button", { type: "button", class: "chat-more", html: ICON.more, "aria-expanded": "false",
      "aria-label": `More for "${s.title || "New session"}"` });
    more.onclick = () => {
      const open = !row.classList.contains("tools-open");
      for (const r of els.list.querySelectorAll(".chat-item.tools-open")) { r.classList.remove("tools-open"); r.querySelector(".chat-more")?.setAttribute("aria-expanded", "false"); }
      row.classList.toggle("tools-open", open); more.setAttribute("aria-expanded", String(open));
    };
    row.append(a, h("span", { class: "chat-tools" }, del, more));
    const m = window.Activity?.mark("code:" + s.id) || (s.busy && !window.Activity?.get("code:" + s.id) ? "running" : null);
    if (m && window.actMark) row.append(window.actMark(m, "session"));
    return row;
  }
  async function deleteSession(s) {
    if (!await Dialog.confirm(`Delete “${s.title || "New session"}”? Its session history will be deleted. Modified files remain unchanged.`, { ok: "Delete", danger: true })) return;
    try {
      await api("DELETE", `/api/code/sessions/${encodeURIComponent(s.id)}?project=${encodeURIComponent(s.project || st.project || "")}`);
      st.list = st.list.filter((x) => x.id !== s.id);
      if (st.sid === s.id) { nav("code"); showEmpty(); }
      paintSessions();
    } catch (e) { toast(e.message, { error: true }); }
  }

  function showEmpty() {
    close();
    st.sid = null; st.sessAgent = null; st.protection = null; st.final = false; st.items = []; st.tools = new Map(); st.busy = false; st.prefs = savedPrefs();
    paintAgent(); paintPrefs();
    els.msgs.replaceChildren(); els.empty.hidden = false; paintPending(); paintSend(); paintSessions(); paintWhere();
  }

  // like a new chat: an empty thread; the session is created when the first message is sent
  function newSession(project) {
    if (project) { st.project = project; localStorage.setItem("code.project", project); }
    window.appShell?.closeDrawer();
    if (location.hash !== "#code") nav("code"); else showEmpty();
    // like a new chat: on a phone, don't pop the keyboard up unasked
    if (!matchMedia("(pointer: coarse)").matches) els.input.focus();
  }

  // ---------------------------------------------------------------- session stream
  // leaving a session (or Code mode): it no longer counts as shown, so its marks stay until it's opened again
  function close() { if (st.es) { st.es.close(); st.es = null; } window.Activity?.view("code", null); }

  function open(sid) {
    if (st.sid === sid && st.es) return;
    close();
    Object.assign(st, { sid, epoch: "", lastN: 0, items: [], tools: new Map(), busy: false, alive: true, trimmed: false, final: false });
    const item = st.list.find((x) => x.id === sid);
    if (item?.project) st.project = item.project;
    st.sessAgent = item?.agent || null;
    paintSessions(); paintWhere(); paintAgent();
    window.appShell?.closeDrawer();
    els.msgs.replaceChildren(h("div", { class: "code-loading", role: "status" },
      h("span", { class: "sr-only", text: "Opening session…" }),
      h("span", { class: "skeleton code-sk user", "aria-hidden": "true" }), h("span", { class: "skeleton code-sk", "aria-hidden": "true" }),
      h("span", { class: "skeleton code-sk", "aria-hidden": "true" }), h("span", { class: "skeleton code-sk short", "aria-hidden": "true" })));
    els.empty.hidden = true;
    connect();
    window.Activity?.view("code", "code:" + sid);
  }

  function connect() {
    const sid = st.sid;
    const es = new EventSource(`/api/code/sessions/${encodeURIComponent(sid)}/events?project=${encodeURIComponent(st.project || "")}&from=${st.lastN}&epoch=${st.epoch}`);
    st.es = es;
    es.addEventListener("state", (e) => {
      try {
        const s = JSON.parse(e.data);
        // a different copy of the session on the server: redraw from the frames that follow
        if (s.reset || (st.epoch && s.epoch !== st.epoch)) { st.items = []; st.tools = new Map(); st.trimmed = false; st.lastN = 0; }
        st.epoch = s.epoch; st.busy = s.busy; st.alive = s.alive;
        if (s.agent && s.agent !== st.sessAgent) { st.sessAgent = s.agent; }
        st.protection = s.protection || null; paintHead();
        if (s.prefs) { st.prefs = { ...DEFAULT_PREFS, ...s.prefs }; }
        paintPrefs();
        if (s.project && projectOf(s.project) && s.project !== st.project) { st.project = s.project; paintWhere(); }
      } catch {}
      schedule();
    });
    es.onmessage = (e) => {
      if (st.sid !== sid) return;
      let f; try { f = JSON.parse(e.data); } catch { return; }
      if (typeof f.n === "number") { if (f.n <= st.lastN) return; st.lastN = f.n; }
      apply(f);
      schedule();
    };
    es.onerror = async () => {
      if (st.es !== es) return;
      if (es.readyState === EventSource.CLOSED) {
        es.close(); st.es = null;
        // a 401/404/503 closes the stream: find out which and say so
        try { await api("GET", "/api/code/status"); } catch (e) { if (e.signedOut) return; }
        setTimeout(() => { if (st.sid === sid && !st.es) connect(); }, 3000);
      }
    };
  }

  // ---------------------------------------------------------------- frames -> items
  function lastItem() { return st.items[st.items.length - 1]; }
  function apply(f) {
    switch (f.type) {
      case "user_chunk": {
        let last = lastItem();
        if (!(last?.type === "user" && last.open)) { last = { type: "user", text: "", files: [], open: true }; st.items.push(last); }
        last.text += f.text || "";
        if (f.file) { last.files = last.files || []; last.files.push({ name: f.file.name || "File", image: !!f.file.image }); }
        return;
      }
      case "message_chunk": case "thought_chunk": {
        closeUser();
        let last = lastItem();
        if (last?.type !== "assistant") { last = { type: "assistant", text: "", thought: "" }; st.items.push(last); }
        if (f.type === "message_chunk") last.text += f.text || ""; else last.thought += f.text || "";
        return;
      }
      case "tool": closeUser(); tool(f.id, f); return;
      case "permission": {
        const tc = f.tool || {};
        const t = tool(tc.id || f.rid, tc);
        t.perm = { rid: f.rid, install: f.install || null, trust: !!f.trust, diff: f.diff || "", state: "pending" };
        return;
      }
      case "auto_approved": { const t = byRid(f.rid); if (t) { t.perm.state = "auto"; t.perm.mode = f.mode || "manual"; } return; }
      case "prefs": if (f.prefs) { st.prefs = { ...DEFAULT_PREFS, ...f.prefs }; paintPrefs(); } return;
      case "answered": { const t = byRid(f.rid); if (t) { t.perm.by = f.by; } return; }
      case "resolved": {
        const t = byRid(f.rid);
        if (t && t.perm.state !== "auto") t.perm.state = f.allowed ? "allowed" : "rejected";
        return;
      }
      case "reset": st.items = []; st.tools = new Map(); st.trimmed = false; st.alive = true; st.final = false; return;
      case "notice": closeUser(); st.items.push({ type: "note", text: f.text || "" }); return;
      case "busy": case "turn_start": st.busy = true; return;
      case "turn_end":
        st.busy = false;
        clearTimeout(refreshList.t); refreshList.t = setTimeout(refreshList, 1500);
        for (const t of st.tools.values()) {
          if (t.perm?.state === "pending") t.perm.state = "ended";
          if (t.status === "pending" || t.status === "in_progress") t.status = "completed";
        }
        if (f.stop_reason && f.stop_reason !== "end_turn" && f.stop_reason !== "cancelled") st.items.push({ type: "note", text: `Stopped: ${f.stop_reason.replace(/_/g, " ")}.` });
        if (f.reason === "error") st.items.push({ type: "error", text: f.error ? `Stopped with an error: ${f.error}` : "Stopped with an error." });
        return;
      case "history_trimmed": st.trimmed = true; return;
      case "session_end":
        st.alive = false; st.busy = false;
        if (f.resumable === false) st.final = true;
        if (f.error) st.items.push({ type: "error", text: f.error });
        return;
    }
  }
  function byRid(rid) { for (const t of st.tools.values()) if (t.perm?.rid === rid) return t; return null; }
  // a tool frame carries only what changed: merge it into what is known
  function tool(id, tc) {
    let t = st.tools.get(id);
    if (!t) { t = { type: "tool", id, title: "", kind: "", status: "pending", content: [] }; st.tools.set(id, t); st.items.push(t); }
    if (tc) {
      for (const k of ["title", "kind", "name", "status", "command", "path", "description", "blocked"]) if (tc[k]) t[k] = tc[k];
      if (Array.isArray(tc.content) && tc.content.length) t.content = tc.content;
      if (Array.isArray(tc.locations) && tc.locations.length) t.locations = tc.locations;
    }
    return t;
  }
  function closeUser() { const l = lastItem(); if (l?.type === "user") l.open = false; }

  // ---------------------------------------------------------------- render
  let raf = 0;
  function schedule() { if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); }); }

  // a quiet line that is lit (doorway + sweeping text) while Frith is at it
  function liveNote(text, live) {
    return h("p", { class: "note code-live" },
      h("span", { class: "door sm" + (live ? " live" : " off"), "aria-hidden": "true" }),
      h("span", { class: live ? "live-text" : null, text }));
  }

  // Each frame of an agent's work changes the tail of the thread and nothing above it. So the DOM of
  // every item is kept between renders and rebuilt only when what it shows has changed; the list is
  // patched in place. (Replacing the whole thread every frame reset scroll position, momentum
  // scrolling, open output boxes' own scroll, hover and text selection.)
  const nodeCache = new Map();   // item (or a fixed string) -> { sig, node }
  function sigOf(...parts) {
    try { return JSON.stringify(parts); } catch { return String(Math.random()); }   // unserializable: never reuse
  }
  // put `nodes` into `parent` in order, touching only what is out of place
  function patch(parent, nodes) {
    let cur = parent.firstChild;
    for (const n of nodes) {
      if (cur === n) cur = cur.nextSibling;
      else parent.insertBefore(n, cur);
    }
    while (cur) { const nx = cur.nextSibling; cur.remove(); cur = nx; }
  }

  function render() {
    const nearBottom = els.thread.scrollHeight - els.thread.scrollTop - els.thread.clientHeight < 120;
    const out = [], seen = new Set();
    // the node for `key`, built by `make` only when `sig` differs from the last render
    const keep = (key, sig, make) => {
      seen.add(key);
      let c = nodeCache.get(key);
      if (!c || c.sig !== sig) { c = { sig, node: make() }; nodeCache.set(key, c); }
      out.push(c.node);
    };
    if (st.trimmed) keep("trimmed", "", () => h("p", { class: "note", text: "Earlier steps of this session aren't shown." }));
    const visible = st.items.filter((it) => !(it.type === "assistant" && !it.text.trim() && !it.thought.trim()));
    for (let i = 0; i < visible.length; i++) {
      const it = visible[i];
      if (it.type === "tool") {
        // a run of tool steps is one message; it is keyed by its first step
        const run = [it];
        while (visible[i + 1]?.type === "tool") run.push(visible[++i]);
        keep(it, sigOf(run, run.map((t) => st.openOut.has(t.id))), () => {
          const steps = h("div", { class: "steps code-steps" });
          steps.append(...window.StepGroup.build(run.map(stepRow), { key: it.id, cats: STEP_CATS, open: st.openSteps }));
          return h("div", { class: "msg assistant" }, steps);
        });
      }
      else if (it.type === "user") keep(it, sigOf(it), () => {
        const m = h("div", { class: "msg user" });
        if (it.files?.length) m.append(h("div", { class: "code-files" }, ...it.files.map((f) => h("span", { class: "code-file", html: f.image ? ICON.image : ICON.read }, h("span", { text: f.name })))));
        if (it.text.trim()) m.append(h("div", { class: "bubble", text: it.text.trim() }));
        return m;
      });
      else if (it.type === "note") keep(it, sigOf(it), () => h("p", { class: "note", text: it.text }));
      else if (it.type === "error") keep(it, sigOf(it), () => h("div", { class: "msg assistant" }, h("p", { class: "error", role: "alert" }, svg(ICON.warn), h("span", { class: "error-text", text: it.text }))));
      else if (it.type === "assistant") {
        const last = st.busy && i === visible.length - 1;
        keep(it, sigOf(it, last), () => {
          const body = h("div", { class: "body" + (last ? " pending" : "") });
          if (it.text.trim()) {
            body.innerHTML = window.renderMarkdown ? window.renderMarkdown(it.text) : "";
            if (!window.renderMarkdown) body.textContent = it.text;
          }
          const msg = h("div", { class: "msg assistant" });
          if (it.thought.trim() && !it.text.trim()) msg.append(liveNote(last ? "Thinking…" : "Thought", last));
          msg.append(body);
          try { window.enhanceMarkdown?.(body); } catch {}
          return msg;
        });
      }
    }
    if (st.busy && !visible.length) keep("starting", "", () => liveNote("Starting…", true));
    if (!st.alive) keep("ended", String(st.final), () => h("p", { class: "note", text: st.final
      ? "This session has ended and can't be resumed. Its history is preserved; start a new session to continue."
      : "This session has ended. Send a message to resume it." }));
    for (const k of nodeCache.keys()) if (!seen.has(k)) nodeCache.delete(k);
    patch(els.msgs, out);
    els.empty.hidden = st.items.length > 0 || st.busy;
    paintPending();
    paintSend();
    paintHead();
    if (nearBottom) els.thread.scrollTop = els.thread.scrollHeight;
    paintScrolled();
  }

  function cmdOf(t) { return t.command || ""; }
  function pathOf(t) { return t.path || t.locations?.[0]?.path || ""; }
  function label(t) {
    const running = t.status === "in_progress" || t.status === "pending";
    if (t.perm?.state === "pending") return t.perm.install ? `Install ${t.perm.install}?` : t.kind === "execute" ? "Run command?" : "Approval needed";
    if (t.kind === "execute") return `${t.perm?.state === "rejected" ? "Didn't run" : running ? "Running" : "Ran"} ${cmdOf(t) || t.title}`;
    if (t.kind === "edit") return `${t.perm?.state === "rejected" ? "Didn't edit" : running ? "Editing" : "Edited"} ${base(pathOf(t)) || t.title}`;
    if (t.kind === "read") return `${running ? "Reading" : "Read"} ${base(pathOf(t)) || t.title}`;
    return t.title || (t.name || "tool").replace(/_/g, " ");
  }
  // A run of steps folds into one row ("Ran 3 commands, edited 2 files"); a chevron opens the steps.
  const filesOf = (rs) => new Set(rs.map((r) => r.path || r.id)).size;   // edits to one file count once
  const STEP_CATS = {
    execute: (rs, a) => `${a ? "Running" : "Ran"} ${plural(rs.length, "command")}`,
    edit: (rs, a) => `${a ? "Editing" : "Edited"} ${plural(filesOf(rs), "file")}`,
    read: (rs, a) => `${a ? "Reading" : "Read"} ${plural(filesOf(rs), "file")}`,
    search: (rs, a) => `${a ? "Searching" : "Searched"} ${plural(rs.length, "time")}`,
    fetch: (rs, a) => `${a ? "Fetching" : "Fetched"} ${plural(rs.length, "page")}`,
    delete: (rs, a) => `${a ? "Deleting" : "Deleted"} ${plural(filesOf(rs), "file")}`,
    move: (rs, a) => `${a ? "Moving" : "Moved"} ${plural(filesOf(rs), "file")}`,
    other: (rs, a, alone) => `${a ? "Using" : "Used"} ${plural(rs.length, alone ? "tool" : "other tool")}`,
  };
  const plural = (n, one, many) => window.StepGroup.plural(n, one, many);
  function stepRow(t) {
    const waiting = t.perm?.state === "pending";
    const running = t.status === "in_progress" && !waiting;
    return { node: renderTool(t), cat: t.kind, id: t.id, path: pathOf(t), running, waiting, failed: t.status === "failed",
             what: cmdOf(t) || base(pathOf(t)) || t.title || "",
             icon: t.status === "failed" ? ICON.warn : waiting ? '<span class="code-wait-dot" aria-hidden="true"></span>'
               : t.perm?.install ? ICON.plug : ICON[KIND_ICON[t.kind]] || ICON.tool };
  }
  const KIND_ICON = { execute: "term", edit: "edit", read: "read", search: "search", think: "think", fetch: "fetch", delete: "trash", move: "move" };
  function renderTool(t) {
    const failed = t.status === "failed";
    const waiting = t.perm?.state === "pending";
    const live = t.status === "in_progress" && !waiting;
    const d = h("details", { class: "step" + (live ? " live" : "") + (failed ? " failed" : "") + (waiting ? " waiting" : "") });
    if (st.openSteps.has(t.id)) d.open = true;
    d.ontoggle = () => { if (d.open) st.openSteps.add(t.id); else st.openSteps.delete(t.id); };
    // running: the lit doorway in the icon's place (as in chat); waiting for you: the signal dot
    const ico = failed ? ICON.warn : waiting ? '<span class="code-wait-dot" aria-hidden="true"></span>' : live ? '<span class="door live" aria-hidden="true"></span>'
      : t.perm?.install ? ICON.plug : ICON[KIND_ICON[t.kind]] || ICON.tool;
    const sum = h("summary", { html: ico });
    sum.append(h("span", { class: "step-label" + (live ? " live-text" : ""), text: label(t) }));
    const meta = t.blocked ? "blocked by the sandbox" : waiting ? "needs approval" : t.perm?.state === "auto" ? ({ auto: "auto", full: "full access" }[t.perm.mode] || "in project")
      : t.perm?.state === "allowed" ? "you allowed" : t.perm?.state === "rejected" ? "you rejected" : "";
    if (meta) sum.append(h("span", { class: "step-meta", text: meta }));
    d.append(sum);
    const detail = toolDetail(t);
    // the sandbox stopped this step: say so plainly above the raw output
    if (t.blocked) d.append(h("p", { class: "code-blocked", text: t.blocked }));
    if (detail) d.append(detail); else if (!t.blocked) sum.classList.add("bare");
    return d;
  }
  function textOf(content) {
    return (content || []).map((c) => c.type === "text" ? (c.text || "") : "").filter(Boolean).join("\n");
  }

  // ---------------------------------------------------------------- commands and output
  // exit status, when the tool's output reports one
  function exitOf(t, out) {
    const m = /\bexit code:?\s*(-?\d+)/i.exec(out || "");
    if (m) return { ok: m[1] === "0", text: `exit ${m[1]}` };
    if (t.perm?.state === "rejected") return { quiet: true, text: "not run" };
    if (t.status === "failed") return { ok: false, text: "failed" };
    if (t.status === "completed") return { ok: true, text: "done" };
    return null;
  }
  const OUT_LINES = 14;
  // a command (and what it printed) on an always-dark block: prompt, command, exit status, output
  function runBlock(cmd, t, out) {
    const ex = t && out !== undefined ? exitOf(t, out) : null;
    const row = h("div", { class: "code-cmd" },
      h("span", { class: "code-prompt", "aria-hidden": "true", text: "$" }),
      h("code", { class: "code-cmd-text", text: cmd }),
      ex ? h("span", { class: "code-exit" + (ex.quiet ? "" : ex.ok ? " ok" : " bad"), text: ex.text }) : null);
    const blk = h("div", { class: "code-run" }, row);
    if (out) blk.append(outBlock(t, out));
    return blk;
  }
  function outBlock(t, out) {
    const lines = out.split("\n").length;
    const long = lines > OUT_LINES || out.length > 1600;
    const open = long && st.openOut.has(t.id);
    const pre = h("pre", { class: "code-out" + (long && !open ? " capped" : "") }, h("code", { text: out }));
    if (!long) return pre;
    const more = h("button", { type: "button", class: "code-out-more", "aria-expanded": String(open),
      text: open ? "Show less" : `Show all ${lines} lines` });
    more.onclick = () => { if (st.openOut.has(t.id)) st.openOut.delete(t.id); else st.openOut.add(t.id); schedule(); };
    return h("div", { class: "code-out-wrap" }, pre, more);
  }

  // ---------------------------------------------------------------- diffs
  // a line diff of two snippets (common prefix/suffix kept as context, LCS between)
  function lineDiff(a, b) {
    let pre = 0; while (pre < a.length && pre < b.length && a[pre] === b[pre]) pre++;
    let suf = 0; while (suf < a.length - pre && suf < b.length - pre && a[a.length - 1 - suf] === b[b.length - 1 - suf]) suf++;
    const A = a.slice(pre, a.length - suf), B = b.slice(pre, b.length - suf);
    const rows = [];
    for (let i = 0; i < pre; i++) rows.push({ t: " ", s: a[i], o: i, n: i });
    if (A.length * B.length > 160000) {
      A.forEach((s, i) => rows.push({ t: "-", s, o: pre + i }));
      B.forEach((s, j) => rows.push({ t: "+", s, n: pre + j }));
    } else {
      const N = A.length, M = B.length, L = [];
      for (let i = 0; i <= N; i++) L.push(new Uint32Array(M + 1));
      for (let i = N - 1; i >= 0; i--) for (let j = M - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
      let i = 0, j = 0;
      while (i < N || j < M) {
        if (i < N && j < M && A[i] === B[j]) { rows.push({ t: " ", s: A[i], o: pre + i, n: pre + j }); i++; j++; }
        else if (i < N && (j >= M || L[i + 1][j] >= L[i][j + 1])) { rows.push({ t: "-", s: A[i], o: pre + i }); i++; }
        else { rows.push({ t: "+", s: B[j], n: pre + j }); j++; }
      }
    }
    for (let k = 0; k < suf; k++) rows.push({ t: " ", s: a[a.length - suf + k], o: a.length - suf + k, n: b.length - suf + k });
    return rows;
  }
  // long unchanged stretches fold into one quiet row; three lines of context stay either side
  function fold(rows) {
    const keep = rows.map((r) => r.t !== " ");
    const near = rows.map((_, i) => keep.slice(Math.max(0, i - 3), i + 4).some(Boolean));
    const out = [];
    for (let i = 0; i < rows.length; i++) {
      if (rows[i].t !== " " || near[i]) { out.push(rows[i]); continue; }
      let j = i; while (j < rows.length && rows[j].t === " " && !near[j]) j++;
      out.push({ t: "@", s: `${j - i} unchanged line${j - i === 1 ? "" : "s"}` });
      i = j - 1;
    }
    return out;
  }
  // one file from a diff entry of a tool frame ({path, oldText, newText})
  function snippetFile(diff) {
    const oldL = diff.oldText ? diff.oldText.split("\n") : [], newL = (diff.newText || "").split("\n");
    const rows = fold(lineDiff(oldL, newL));
    const isNew = !diff.oldText;
    // line numbers only where they are real: a new file starts at line 1; a snippet's place in its file is unknown
    if (isNew) for (const r of rows) if (r.n != null) r.num = r.n + 1;
    return { path: diff.path || "", rows, numbered: isNew,
             add: rows.filter((r) => r.t === "+").length, del: rows.filter((r) => r.t === "-").length };
  }
  // files from a unified diff (git diff output), with real line numbers from the hunk headers
  function parseUnified(text) {
    const files = [];
    let f = null, o = 0, n = 0;
    const start = (path) => { f = { path, rows: [], add: 0, del: 0, numbered: false }; files.push(f); };
    const lines = text.replace(/\n$/, "").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const l = lines[i];
      if (l.startsWith("diff --git ")) { start((/ b\/(.+)$/.exec(l) || [])[1] || ""); continue; }
      if (l.startsWith("--- ") && (lines[i + 1] || "").startsWith("+++ ")) {
        if (!f || f.rows.length) start("");
        const from = l.slice(4).replace(/^a\//, "").replace(/\t.*$/, ""), to = lines[i + 1].slice(4).replace(/^b\//, "").replace(/\t.*$/, "");
        f.path = to === "/dev/null" ? from : to; i++; continue;
      }
      if (f && !f.rows.length && /^(index |new file|deleted file|similarity|rename |old mode|new mode|Binary)/.test(l)) continue;
      const hm = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$/.exec(l);
      if (!f) start("");
      if (hm) { o = +hm[1]; n = +hm[2]; f.numbered = true; if (f.rows.length || hm[3]) f.rows.push({ t: "@", s: hm[3] || "" }); continue; }
      if (l.startsWith("+")) { f.rows.push({ t: "+", s: l.slice(1), num: f.numbered ? n : null }); n++; f.add++; }
      else if (l.startsWith("-")) { f.rows.push({ t: "-", s: l.slice(1), num: f.numbered ? o : null }); o++; f.del++; }
      else if (l.startsWith("\\")) f.rows.push({ t: "@", s: l.slice(1).trim() });
      else { f.rows.push({ t: " ", s: l.startsWith(" ") ? l.slice(1) : l, num: f.numbered ? n : null }); o++; n++; }
    }
    return files.filter((x) => x.rows.length || x.path);
  }
  const MAX_ROWS = 160;
  function counts(f) {
    return h("span", { class: "code-count" },
      f.add ? h("span", { class: "plus", text: `+${f.add}` }) : null,
      f.del ? h("span", { class: "minus", text: `−${f.del}` }) : null);
  }
  function fileBlock(f, fallbackPath) {
    const shown = f.rows.slice(0, MAX_ROWS);
    const widest = Math.max(1, ...shown.map((r) => String(r.num ?? "").length));
    const rows = shown.map((r) => {
      if (r.t === "@") return h("div", { class: "code-ln hunk" }, f.numbered ? h("span", { class: "code-ln-n" }) : null,
        h("span", { class: "code-ln-g", "aria-hidden": "true", text: "⋯" }), h("span", { class: "code-ln-s", text: r.s }));
      return h("div", { class: "code-ln" + (r.t === "+" ? " add" : r.t === "-" ? " del" : "") },
        f.numbered ? h("span", { class: "code-ln-n", text: r.num ?? "" }) : null,
        h("span", { class: "code-ln-g", text: r.t === "+" ? "+" : r.t === "-" ? "−" : "" }),
        h("span", { class: "code-ln-s", text: r.s }));
    });
    if (f.rows.length > MAX_ROWS) rows.push(h("div", { class: "code-ln hunk more" }, f.numbered ? h("span", { class: "code-ln-n" }) : null,
      h("span", { class: "code-ln-g", "aria-hidden": "true", text: "⋯" }), h("span", { class: "code-ln-s", text: `${f.rows.length - MAX_ROWS} more lines` })));
    const path = f.path || fallbackPath || "";
    return h("div", { class: "code-diff", style: `--nw: ${widest}ch` },
      h("div", { class: "code-file-head" }, h("span", { class: "code-path", title: path, text: path || "Changes" }), counts(f)),
      h("div", { class: "code-unified" }, h("div", { class: "code-lines" }, ...rows)));
  }
  // several files: a compact list of what changed, then each file's block
  function diffView(files, fallbackPath) {
    if (!files.length) return null;
    const box = h("div", { class: "code-diffs" });
    if (files.length > 1) {
      const add = files.reduce((s, f) => s + f.add, 0), del = files.reduce((s, f) => s + f.del, 0);
      box.append(h("div", { class: "code-changes" },
        h("div", { class: "code-changes-head" }, h("span", { text: `${files.length} files changed` }), counts({ add, del })),
        h("ul", {}, ...files.map((f) => h("li", {}, h("span", { class: "code-path", text: f.path || fallbackPath || "" }), counts(f))))));
    }
    for (const f of files) box.append(fileBlock(f, fallbackPath));
    return box;
  }
  function diffOf(content) {
    const diffs = (content || []).filter((c) => c.type === "diff");
    return diffs.length ? diffView(diffs.map(snippetFile)) : null;
  }
  function unified(text, fallbackPath) { return diffView(parseUnified(text), fallbackPath); }

  function toolDetail(t) {
    const box = h("div", { class: "code-detail" });
    let out = textOf(t.content).replace(/\n\nIf this command created or rewrote a deliverable file[\s\S]*$/, "");
    if (out.length > 6000) out = out.slice(0, 6000) + "\n…";
    if (t.kind === "execute" && cmdOf(t)) { box.append(runBlock(cmdOf(t), t, out)); out = ""; }
    const diff = t.kind === "edit" ? diffOf(t.content) : null;
    if (diff) box.append(diff);
    if (out) box.append(h("div", { class: "code-run" }, outBlock(t, out)));
    if (!box.childNodes.length && t.kind !== "execute" && pathOf(t)) box.append(h("div", { class: "code-path", text: pathOf(t) }));
    return box.childNodes.length ? box : null;
  }

  // ---------------------------------------------------------------- approval cards
  function cardTitle(t) {
    if (t.perm.install) return ["Install a plugin", t.perm.install];
    if (t.kind === "execute") return ["Run a command", null];
    if (t.kind === "edit") return ["Edit a file outside the project", base(pathOf(t))];
    if (t.kind === "read") return ["Read a file outside the project", base(pathOf(t))];
    return [`Use ${t.title || (t.name || "a tool").replace(/_/g, " ")}`, null];
  }
  // The one moment Frith waits for you: pinned above the message box until it's answered. Once
  // answered it leaves, and the step in the thread says what you chose.
  function paintPending() {
    const waiting = [...st.tools.values()].filter((t) => t.perm?.state === "pending");
    els.pending.hidden = !waiting.length;
    if (!waiting.length) { els.pending.replaceChildren(); return; }
    const t = waiting[0];
    const [title, what] = cardTitle(t);
    const body = h("div", { class: "code-card-body" });
    if (t.kind === "execute") body.append(runBlock(cmdOf(t) || t.title));
    else if (t.kind === "edit") body.append((t.perm.diff && unified(t.perm.diff, pathOf(t))) || h("div", { class: "code-path", text: pathOf(t) }));
    else if (pathOf(t)) body.append(h("div", { class: "code-path", text: pathOf(t) }));
    if (t.description) body.append(h("p", { class: "code-why", text: t.description }));
    if (t.perm.trust) body.append(h("p", { class: "code-warn" }, svg(ICON.warn), h("span", { text: "This adds the plugin with --trust: its tools would run without asking you. Decline and ask Frith to install it without --trust." })));
    const allow = h("button", { type: "button", class: "btn-primary code-allow", text: t.perm.install ? "Install" : "Allow" });
    const reject = h("button", { type: "button", class: "btn-quiet code-reject", text: t.perm.install ? "Decline" : "Reject" });
    const answer = async (yes) => {
      allow.disabled = reject.disabled = true;
      try { await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/answer`, { requestId: t.perm.rid, allow: yes }); t.perm.state = yes ? "allowed" : "rejected"; render(); }
      catch (e) { toast(e.message, { error: true }); allow.disabled = reject.disabled = false; }
    };
    allow.onclick = () => answer(true);
    reject.onclick = () => answer(false);
    els.pending.replaceChildren(h("div", { class: "code-card" + (t.perm.install ? " install" : ""), role: "group", "aria-label": `Approval needed: ${title}` },
      h("div", { class: "code-card-head" },
        h("span", { class: "code-card-dot", "aria-hidden": "true" }), h("span", { class: "code-card-ask", text: "Approval needed" }),
        waiting.length > 1 ? h("span", { class: "code-card-more", text: `+${waiting.length - 1} more` }) : null),
      h("p", { class: "code-card-what" }, h("span", { text: title }), what ? h("code", { text: what }) : null),
      body, h("div", { class: "code-card-actions" }, reject, allow)));
  }

  // ---------------------------------------------------------------- sending
  function paintSend() {
    els.send.classList.toggle("busy", st.busy);
    els.send.setAttribute("aria-label", st.busy ? "Stop" : "Send");
    const files = st.files.filter((a) => a.state !== "error");
    const waiting = st.files.some((a) => a.state === "uploading");
    els.send.disabled = st.sending || (!st.busy && ((!els.input.value.trim() && !files.length) || waiting || !st.project || (st.sid && st.final)));
    els.input.placeholder = st.sid && st.final ? "This session has ended" : "Ask Frith";
  }
  async function send() {
    const text = els.input.value.trim();
    st.files = st.files.filter((a) => a.state !== "error"); paintFiles();
    if ((!text && !st.files.length) || st.sending) return;
    st.sending = true; paintSend();
    try {
      if (!st.sid) {
        const r = await api("POST", "/api/code/sessions", { project: st.project, prefs: st.prefs, ...(st.agent ? { agent: st.agent } : {}) });
        st.list.unshift({ id: r.id, title: (text || st.files[0]?.name || "New session").slice(0, 60), updatedAt: new Date().toISOString(), project: r.project || st.project, agent: r.agent });
        history.replaceState(null, "", "#code=" + r.id);
        open(r.id);
      }
      const attachments = st.files.length ? await uploadFiles(st.sid) : [];
      await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/prompt`, { text, attachments, project: st.project });
      for (const a of st.files) if (a.preview) URL.revokeObjectURL(a.preview);
      st.files = []; paintFiles();
      st.busy = true; st.alive = true;
      els.input.value = ""; autosize();
      if (!st.es) connect();
    } catch (e) { toast(e.message, { error: true }); }
    finally { st.sending = false; render(); }
  }
  async function stop() {
    try { await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/cancel`, {}); } catch (e) { toast(e.message, { error: true }); }
  }

  // ---------------------------------------------------------------- routing
  function route() {
    if (!location.hash.startsWith("#code")) { close(); return; }
    start().then(() => {
      const sid = location.hash.match(/^#code=([\w-]+)/)?.[1];
      if (sid && sid !== st.sid) open(sid);
      else if (!sid && st.sid) showEmpty();
    });
  }
  addEventListener("hashchange", route);
  window.addEventListener("modechange", (e) => { if (e.detail.mode !== "code") close(); });
  fetch("/api/config", { cache: "no-store" }).then((r) => r.ok ? r.json() : null).then((c) => {
    if (c?.code) {
      tab.hidden = false; st.lora = !!c.lora_available;
      if (st.started) paintPrefs();
      if (location.hash.startsWith("#code")) route();
    }
  }).catch(() => {});
  window.CodeView = { open: (sid) => { nav(sid ? "code=" + sid : "code"); }, newSession: () => newSession() };
})();
