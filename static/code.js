// Code mode: Qwen Code (qwen serve) working in a project folder on the Mac, or in a GitHub
// repo cloned into a throwaway container folder. Each session has a permission mode:
// Manual (edits in the project go ahead), Auto (commands that stay in the project too) or
// Full access (everything in the project); whatever the mode doesn't cover shows here as a
// card to Allow or Reject. Also per session: thinking effort and the uncensored adapter.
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
    let data = null;
    try { data = await r.json(); } catch {}
    if (!r.ok) throw Object.assign(new Error(data?.error || `The server returned ${r.status}.`), { status: r.status });
    return data;
  }
  const ICON = {
    term: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7l5 5-5 5M12 17h7"/></svg>',
    edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z"/></svg>',
    read: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2V9z"/><path d="M14 3v6h6"/></svg>',
    search: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>',
    plug: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 01-12 0zM12 17v5"/></svg>',
    tool: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14.7 6.3a4 4 0 00-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 005.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z"/></svg>',
    warn: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l10 18H2zM12 10v5M12 18h.01"/></svg>',
    trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12M9 7V4h6v3"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
    repo: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4.5A2.5 2.5 0 017.5 2H19v16H7.5A2.5 2.5 0 005 20.5zM5 20.5A2.5 2.5 0 007.5 23H19v-5"/></svg>',
    plus: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    image: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/></svg>',
    clip: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 11.5l-8.2 8.2a5 5 0 01-7.1-7.1l8.5-8.5a3.3 3.3 0 014.7 4.7l-8.5 8.5a1.7 1.7 0 01-2.4-2.4l7.8-7.8"/></svg>',
    shield: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z"/></svg>',
    bulb: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18h6M10 21h4M12 3a6 6 0 00-3.6 10.8c.6.5 1 1.2 1.1 2V17h5v-1.2c.1-.8.5-1.5 1.1-2A6 6 0 0012 3z"/></svg>',
  };
  const MODES = [["manual", "Manual", "Edits inside the project go ahead; commands and everything else ask you first"],
                 ["auto", "Auto", "Also runs commands that stay inside the project; installs, pushes and anything outside it ask"],
                 ["full", "Full access", "Runs every command, install and edit inside the project without asking; only files outside it ask"]];
  const EFFORTS = [["none", "Off"], ["low", "Low"], ["medium", "Medium"], ["xhigh", "High"]];
  const DEFAULT_PREFS = { mode: "manual", effort: "xhigh", uncensored: false };
  const ADD_REPO = "__add_repo__";
  const MAX_FILE = 8 * 1024 * 1024;
  const base = (p) => String(p || "").split("/").filter(Boolean).pop() || p || "";
  // a select as wide as its current choice, so the pills around it stay small on a phone
  const measure = document.createElement("canvas").getContext("2d");
  function fitSelect(sel) {
    if (!sel.isConnected) return;
    const cs = getComputedStyle(sel);
    measure.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    const pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
    sel.style.width = Math.ceil(measure.measureText(sel.selectedOptions[0]?.textContent || "").width + pad + 1) + "px";
  }
  const fitAll = () => { for (const s of [els.where, els.mode, els.effort]) if (s) fitSelect(s); };
  document.fonts?.ready.then(fitAll);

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
    side.replaceChildren(els.group, els.newBtn,
      h("label", { class: "chat-search", html: ICON.search }, els.search), els.list);
    els.search.addEventListener("input", paintSessions);
    els.group.addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault(); setGroup(st.groupBy === "repo" ? "recent" : "repo"); els.group.querySelector('[aria-checked="true"]')?.focus();
    });
    els.banner = h("div", { class: "code-banner", hidden: true });
    els.msgs = h("div", { class: "column" });
    els.empty = h("div", { class: "empty code-empty" },
      h("h1", { text: "Code" }),
      h("p", { text: "Qwen Code works in a project folder on your Mac, or in a GitHub repo it clones into a throwaway container there. Pick how much it may do on its own next to the message box: Manual, Auto or Full access." }));
    els.thread = h("section", { class: "thread", "aria-live": "polite" }, els.msgs, els.empty);
    els.pending = h("div", { class: "code-pending", hidden: true });
    els.input = h("textarea", { rows: "1", placeholder: "Ask Qwen Code", enterkeyhint: "send", "aria-label": "Message" });
    els.send = h("button", { type: "submit", class: "send", "aria-label": "Send", disabled: true,
      html: '<svg class="i-send" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg><svg class="i-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>' });
    // which repo a new session starts in; fixed once the session exists
    els.where = h("select", { class: "code-where", "aria-label": "Repository for this session" });
    els.where.onchange = () => {
      if (els.where.value === ADD_REPO) { els.where.value = st.project || ""; addRepo(); return; }
      st.project = els.where.value; localStorage.setItem("code.project", st.project); fitSelect(els.where);
    };
    // attachments, permission mode, thinking effort, uncensored adapter
    els.file = h("input", { type: "file", multiple: true, hidden: true });
    els.file.onchange = () => { addFiles([...els.file.files]); els.file.value = ""; };
    els.attach = h("label", { class: "icon-btn attach", "aria-label": "Attach files", title: "Attach photos or files (up to 8 MB each)", html: ICON.clip }, els.file);
    els.files = h("div", { class: "attachments", hidden: true });
    els.mode = h("select", { "aria-label": "Permission mode" }, ...MODES.map(([v, t, d]) => h("option", { value: v, text: t, title: d })));
    els.modePill = h("label", { class: "pill code-mode-pill", html: ICON.shield }, els.mode);
    els.mode.onchange = () => setPrefs({ mode: els.mode.value });
    els.effort = h("select", { "aria-label": "Thinking level" }, ...EFFORTS.map(([v, t]) => h("option", { value: v, text: t })));
    els.effortPill = h("label", { class: "pill", title: "How much Qwen thinks before acting", html: ICON.bulb }, h("span", { class: "lbl", text: "Thinking" }), els.effort);
    els.effort.onchange = () => setPrefs({ effort: els.effort.value });
    els.unc = h("button", { type: "button", class: "pill toggle code-unc", "aria-pressed": "false", hidden: true,
      title: "Use the uncensored adapter for this session" }, h("span", { class: "knob", "aria-hidden": "true" }), "Uncensored");
    els.unc.onclick = () => setPrefs({ uncensored: els.unc.getAttribute("aria-pressed") !== "true" });
    els.form = h("form", { class: "composer", autocomplete: "off" },
      els.pending,
      h("div", { class: "box" }, els.files, els.input, h("div", { class: "controls" },
        els.attach, h("label", { class: "pill code-where-pill", html: ICON.repo }, els.where), els.modePill, els.effortPill, els.unc, els.send)));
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
  function autosize() { els.input.style.height = "auto"; els.input.style.height = Math.min(els.input.scrollHeight, 220) + "px"; }

  // ---------------------------------------------------------------- state
  const savedPrefs = () => { try { return { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem("code.prefs") || "{}") }; } catch { return { ...DEFAULT_PREFS }; } };
  const st = { prefs: savedPrefs(), files: [], lora: false, cloning: [],
               epoch: "", started: false, up: null, projects: [], project: null, list: [], sid: null, es: null, lastN: 0,
               items: [], tools: new Map(), busy: false, alive: true, trimmed: false, openSteps: new Set(), sending: false,
               groupBy: localStorage.getItem("code.groupBy") === "recent" ? "recent" : "repo",
               collapsed: new Set(JSON.parse(localStorage.getItem("code.collapsed") || "[]")) };

  async function start() {
    if (!st.started) { st.started = true; build(); paintPrefs(); window.Activity?.on(() => paintSessions()); }
    await refreshStatus();
  }

  async function refreshStatus() {
    try {
      const s = await api("GET", "/api/code/status");
      st.up = s.up; st.projects = s.projects; st.cloning = s.cloning || [];
      const saved = localStorage.getItem("code.project");
      if (!st.project || !st.projects.some((p) => p.path === st.project))
        st.project = st.projects.find((p) => p.path === saved)?.path || st.projects[0]?.path || null;
      paintGroup(); paintWhere();
      banner(st.up ? null : "Code mode isn't running right now. It may still be starting.");
      if (st.up) await loadSessions();
    } catch (e) {
      banner(e.status === 403 ? "Code mode isn't available for this account." : e.message);
    }
  }

  function banner(text) {
    els.banner.hidden = !text;
    if (!text) return;
    els.banner.replaceChildren(h("span", { text }), h("button", { type: "button", class: "code-retry", text: "Retry", onclick: refreshStatus }));
  }

  const projectOf = (path) => st.projects.find((p) => p.path === path);
  const repoLabel = (p) => p ? (p.repo || p.name) : "";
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
    els.where.replaceChildren(...st.projects.map((p) => h("option", { value: p.path, text: repoLabel(p), title: p.path })),
      ...(st.sid ? [] : [h("option", { value: ADD_REPO, text: "Add GitHub repo…" })]));
    els.where.value = st.project || "";
    els.where.disabled = !!st.sid;   // a session stays in the repo it started in
    els.where.title = st.sid ? "This session's repository" : "Repository for the new session";
    fitSelect(els.where);
  }

  // ---------------------------------------------------------------- session settings
  function paintPrefs() {
    const p = st.prefs;
    els.mode.value = p.mode; els.effort.value = p.effort;
    els.modePill.classList.toggle("spicy", p.mode === "full");
    els.modePill.title = MODES.find(([v]) => v === p.mode)?.[2] || "";
    els.unc.hidden = !st.lora && !p.uncensored;
    els.unc.setAttribute("aria-pressed", String(!!p.uncensored));
    els.unc.classList.toggle("spicy", !!p.uncensored);
    fitSelect(els.mode); fitSelect(els.effort);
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
  async function addRepo() {
    const repo = prompt("GitHub repository to work on (owner/name or its github.com link). It's cloned into a throwaway container on the Mac, not into your folders.");
    if (!repo || !repo.trim()) return;
    try {
      const r = await api("POST", "/api/code/repos", { repo: repo.trim() });
      toast(`Cloning ${r.repo}…`);
      watchClones(r.repo);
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
    if (!out.length) out.push(h("p", { class: "chat-none", text: q ? "No sessions match." : "Your Code sessions will appear here." }));
    els.list.replaceChildren(...out);
  }
  function byRepo(shown, q) {
    const out = [];
    for (const j of st.cloning || []) {
      out.push(h("div", { class: "code-repo" }, h("span", { class: "code-repo-toggle code-cloning", title: j.error || "" },
        h("span", { class: "code-repo-name", text: j.repo }), h("span", { class: "code-repo-branch", text: j.state === "error" ? "couldn't clone" : "cloning…" }))));
    }
    for (const p of st.projects) {
      const items = shown.filter((s) => s.project === p.path);
      if (q && !items.length) continue;
      const closed = st.collapsed.has(p.path) && !q;
      const toggle = h("button", { type: "button", class: "code-repo-toggle", "aria-expanded": String(!closed), title: p.path, html: ICON.chevron });
      toggle.append(h("span", { class: "code-repo-name", text: repoLabel(p) }));
      if (p.branch) toggle.append(h("span", { class: "code-repo-branch", text: p.branch }));
      if (p.container) toggle.title = `GitHub repo in a container on the Mac: ${p.path}`;
      toggle.onclick = () => {
        if (st.collapsed.has(p.path)) st.collapsed.delete(p.path); else st.collapsed.add(p.path);
        localStorage.setItem("code.collapsed", JSON.stringify([...st.collapsed]));
        paintSessions();
      };
      const add = h("button", { type: "button", class: "code-repo-add", html: ICON.plus, "aria-label": `New session in ${repoLabel(p)}`, title: `New session in ${repoLabel(p)}` });
      add.onclick = () => newSession(p.path);
      out.push(h("div", { class: "code-repo" + (closed ? " closed" : "") }, toggle, add));
      if (closed) continue;
      if (!items.length) out.push(h("p", { class: "chat-none code-repo-none", text: "No sessions yet." }));
      for (const s of items) out.push(sessionRow(s, false));
    }
    return out;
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
    row.append(a, h("span", { class: "chat-tools" }, del));
    const m = window.Activity?.mark("code:" + s.id) || (s.busy && !window.Activity?.get("code:" + s.id) ? "running" : null);
    if (m && window.actMark) row.append(window.actMark(m, "session"));
    return row;
  }
  async function deleteSession(s) {
    if (!confirm(`Delete “${s.title || "New session"}”? Its history on the Mac is deleted too. Files Qwen changed stay as they are.`)) return;
    try {
      await api("DELETE", `/api/code/sessions/${encodeURIComponent(s.id)}?project=${encodeURIComponent(s.project || st.project || "")}`);
      st.list = st.list.filter((x) => x.id !== s.id);
      if (st.sid === s.id) { location.hash = "code"; showEmpty(); }
      paintSessions();
    } catch (e) { toast(e.message, { error: true }); }
  }

  function showEmpty() {
    close();
    st.sid = null; st.items = []; st.tools = new Map(); st.busy = false; st.prefs = savedPrefs(); paintPrefs();
    els.msgs.replaceChildren(); els.empty.hidden = false; paintPending(); paintSend(); paintSessions(); paintWhere();
  }

  // like a new chat: an empty thread; the session is created when the first message is sent
  function newSession(project) {
    if (project) { st.project = project; localStorage.setItem("code.project", project); }
    window.appShell?.closeDrawer();
    if (location.hash !== "#code") location.hash = "code"; else showEmpty();
    els.input.focus();
  }

  // ---------------------------------------------------------------- session stream
  // leaving a session (or Code mode): it no longer counts as shown, so its marks stay until it's opened again
  function close() { if (st.es) { st.es.close(); st.es = null; } window.Activity?.view("code", null); }

  function open(sid) {
    if (st.sid === sid && st.es) return;
    close();
    Object.assign(st, { sid, epoch: "", lastN: 0, items: [], tools: new Map(), busy: false, alive: true, trimmed: false });
    const item = st.list.find((x) => x.id === sid);
    if (item?.project) st.project = item.project;
    paintSessions(); paintWhere();
    window.appShell?.closeDrawer();
    els.msgs.replaceChildren(h("p", { class: "note code-loading", text: "Opening session…" }));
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
        if (s.prefs) { st.prefs = { ...DEFAULT_PREFS, ...s.prefs }; paintPrefs(); }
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
        // a 404/503 closes the stream: find out which and say so
        try { await api("GET", "/api/code/status"); } catch {}
        setTimeout(() => { if (st.sid === sid && !st.es) connect(); }, 3000);
      }
    };
  }

  // ---------------------------------------------------------------- frames -> items
  function lastItem() { return st.items[st.items.length - 1]; }
  function apply(f) {
    const d = f.data || {};
    switch (f.type) {
      case "session_update": return applyUpdate(d.update || d);
      case "permission_request": {
        const tc = d.toolCall || {};
        const t = tool(tc.toolCallId || d.requestId, tc);
        t.perm = { rid: d.requestId, install: f.install || null, trust: !!f.trust, diff: f.diff || "", state: "pending", toolCall: tc };
        return;
      }
      case "auto_approved": { const t = byRid(f.requestId); if (t) { t.perm.state = "auto"; t.perm.mode = f.mode || "manual"; } return; }
      case "prefs": if (f.prefs) { st.prefs = { ...DEFAULT_PREFS, ...f.prefs }; paintPrefs(); } return;
      case "answered": { const t = byRid(f.requestId); if (t) { t.perm.by = f.by; } return; }
      case "permission_resolved": {
        const t = byRid(d.requestId);
        if (t && t.perm.state !== "auto") t.perm.state = String(d.outcome?.optionId || "").startsWith("proceed") ? "allowed" : "rejected";
        return;
      }
      case "reset": st.items = []; st.tools = new Map(); st.trimmed = false; st.alive = true; return;
      case "busy": st.busy = true; return;
      case "turn_complete": case "turn_cancelled": case "turn_error":
        st.busy = false;
        clearTimeout(refreshList.t); refreshList.t = setTimeout(refreshList, 1500);
        for (const t of st.tools.values()) {
          if (t.perm?.state === "pending") t.perm.state = "ended";
          if (t.status === "pending" || t.status === "in_progress") t.status = "completed";
        }
        if (d.stopReason && d.stopReason !== "end_turn" && d.stopReason !== "cancelled") st.items.push({ type: "note", text: `Stopped: ${d.stopReason.replace(/_/g, " ")}.` });
        return;
      case "pending_prompt_started": st.busy = true; return;
      case "history_trimmed": st.trimmed = true; return;
      case "session_died": case "session_closed": case "session_ended": st.alive = false; st.busy = false; return;
    }
  }
  function byRid(rid) { for (const t of st.tools.values()) if (t.perm?.rid === rid) return t; return null; }
  function tool(id, tc) {
    let t = st.tools.get(id);
    if (!t) { t = { type: "tool", id, title: "", kind: "", status: "pending", input: {}, content: [] }; st.tools.set(id, t); st.items.push(t); }
    if (tc) {
      if (tc.title) t.title = tc.title;
      if (tc.kind) t.kind = tc.kind;
      if (tc._meta?.toolName) t.name = tc._meta.toolName;
      if (tc.rawInput && Object.keys(tc.rawInput).length) t.input = tc.rawInput;
      if (tc.status) t.status = tc.status;
      if (Array.isArray(tc.content) && tc.content.length) t.content = tc.content;
      if (Array.isArray(tc.locations) && tc.locations.length) t.locations = tc.locations;
      const life = tc._meta?.toolLifecycle;
      if (life?.phase === "ended") t.status = life.executionStatus === "success" || life.outcome === "success" ? "completed" : "failed";
    }
    return t;
  }
  function applyUpdate(u) {
    const text = u.content?.type === "text" ? u.content.text || "" : "";
    switch (u.sessionUpdate) {
      case "user_message_chunk": {
        let last = lastItem();
        if (!(last?.type === "user" && last.open)) { last = { type: "user", text: "", files: [], open: true }; st.items.push(last); }
        last.text += text;
        const c = u.content || {};
        if (c.type && c.type !== "text") {
          const name = c.name || c.attachmentId || base(c.uri || c.resource?.uri || "") || (c.type === "image" ? "Image" : "File");
          last.files = last.files || [];
          last.files.push({ name, image: c.type === "image" || String(c.mimeType || "").startsWith("image/") });
        }
        return;
      }
      case "agent_message_chunk": case "agent_thought_chunk": {
        closeUser();
        let last = lastItem();
        if (last?.type !== "assistant") { last = { type: "assistant", text: "", thought: "" }; st.items.push(last); }
        if (u.sessionUpdate === "agent_message_chunk") last.text += text; else last.thought += text;
        return;
      }
      case "tool_call": case "tool_call_update": closeUser(); tool(u.toolCallId, u); return;
    }
  }
  function closeUser() { const l = lastItem(); if (l?.type === "user") l.open = false; }

  // ---------------------------------------------------------------- render
  let raf = 0;
  function schedule() { if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); }); }

  function render() {
    const nearBottom = els.thread.scrollHeight - els.thread.scrollTop - els.thread.clientHeight < 120;
    const out = [];
    if (st.trimmed) out.push(h("p", { class: "note", text: "Earlier steps of this session aren't shown." }));
    let steps = null;
    const visible = st.items.filter((it) => !(it.type === "assistant" && !it.text.trim() && !it.thought.trim()));
    visible.forEach((it, i) => {
      if (it.type === "tool") {
        if (!steps) { steps = h("div", { class: "steps code-steps" }); out.push(h("div", { class: "msg assistant" }, steps)); }
        steps.append(renderTool(it));
        return;
      }
      steps = null;
      if (it.type === "user") {
        const m = h("div", { class: "msg user" });
        if (it.files?.length) m.append(h("div", { class: "code-files" }, ...it.files.map((f) => h("span", { class: "code-file", html: f.image ? ICON.image : ICON.read }, f.name))));
        if (it.text.trim()) m.append(h("div", { class: "bubble", text: it.text.trim() }));
        out.push(m);
      }
      else if (it.type === "note") out.push(h("p", { class: "note", text: it.text }));
      else if (it.type === "assistant") {
        const body = h("div", { class: "body" + (st.busy && i === visible.length - 1 ? " pending" : "") });
        if (it.text.trim()) {
          body.innerHTML = window.renderMarkdown ? window.renderMarkdown(it.text) : "";
          if (!window.renderMarkdown) body.textContent = it.text;
        }
        const msg = h("div", { class: "msg assistant" });
        if (it.thought.trim() && !it.text.trim()) msg.append(h("p", { class: "note", text: "Thinking…" }));
        msg.append(body);
        out.push(msg);
        try { window.enhanceMarkdown?.(body); } catch {}
      }
    });
    if (st.busy && !visible.length) out.push(h("p", { class: "note", text: "Starting…" }));
    if (!st.alive) out.push(h("p", { class: "note", text: "This session has ended on the Mac. Send a message to pick it up again." }));
    els.msgs.replaceChildren(...out);
    els.empty.hidden = st.items.length > 0 || st.busy;
    paintPending();
    paintSend();
    if (nearBottom) els.thread.scrollTop = els.thread.scrollHeight;
  }

  function cmdOf(t) { return t.input?.command || ""; }
  function pathOf(t) { return t.input?.file_path || t.input?.path || t.locations?.[0]?.path || ""; }
  function label(t) {
    const running = t.status === "in_progress" || t.status === "pending";
    if (t.perm?.state === "pending") return t.perm.install ? `Wants to install ${t.perm.install}` : t.kind === "execute" ? "Wants to run a command" : "Waiting for your OK";
    if (t.kind === "execute") return `${t.perm?.state === "rejected" ? "Didn't run" : running ? "Running" : "Ran"} ${cmdOf(t) || t.title}`;
    if (t.kind === "edit") return `${t.perm?.state === "rejected" ? "Didn't edit" : running ? "Editing" : "Edited"} ${base(pathOf(t)) || t.title}`;
    if (t.kind === "read") return `${running ? "Reading" : "Read"} ${base(pathOf(t)) || t.title}`;
    return t.title || (t.name || "tool").replace(/_/g, " ");
  }
  function renderTool(t) {
    const failed = t.status === "failed";
    const d = h("details", { class: "step" + ((t.status === "in_progress") ? " live" : "") + (failed ? " failed" : "") + (t.perm?.state === "pending" ? " waiting" : "") });
    if (st.openSteps.has(t.id)) d.open = true;
    d.ontoggle = () => { if (d.open) st.openSteps.add(t.id); else st.openSteps.delete(t.id); };
    const ico = failed ? ICON.warn : t.perm?.install ? ICON.plug : t.kind === "execute" ? ICON.term : t.kind === "edit" ? ICON.edit
      : t.kind === "read" ? ICON.read : t.kind === "search" ? ICON.search : ICON.tool;
    const sum = h("summary", { html: ico });
    sum.append(h("span", { class: "step-label", text: label(t) }));
    const meta = t.perm?.state === "auto" ? ({ auto: "auto", full: "full access" }[t.perm.mode] || "in project")
      : t.perm?.state === "allowed" ? "you allowed" : t.perm?.state === "rejected" ? "you rejected" : "";
    if (meta) sum.append(h("span", { class: "step-meta", text: meta }));
    d.append(sum);
    const detail = toolDetail(t);
    if (detail) d.append(detail); else sum.classList.add("bare");
    return d;
  }
  function textOf(content) {
    return (content || []).map((c) => c.type === "content" ? (c.content?.text || "") : "").filter(Boolean).join("\n");
  }
  function diffOf(content) {
    const diff = (content || []).find((c) => c.type === "diff");
    if (!diff) return null;
    const lines = [];
    const oldL = (diff.oldText || "").split("\n"), newL = (diff.newText || "").split("\n");
    if (diff.oldText) for (const l of oldL.slice(0, 80)) lines.push(h("span", { class: "del", text: "− " + l }));
    for (const l of newL.slice(0, 120)) lines.push(h("span", { class: "add", text: "+ " + l }));
    if (newL.length > 120) lines.push(h("span", { class: "more", text: `… ${newL.length - 120} more lines` }));
    return h("div", { class: "code-diff" }, h("div", { class: "code-path", text: diff.path || "" }), h("pre", {}, ...lines.flatMap((x) => [x, "\n"])));
  }
  function unified(text) {
    const lines = text.split("\n").map((l) => h("span", { class: l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "more" : "", text: l }));
    return h("div", { class: "code-diff" }, h("pre", { class: "code-unified" }, ...lines.flatMap((x) => [x, "\n"])));
  }
  function toolDetail(t) {
    const box = h("div", { class: "code-detail" });
    if (t.kind === "execute" && cmdOf(t)) box.append(h("pre", { class: "code-cmd", text: "$ " + cmdOf(t) }));
    const diff = t.kind === "edit" ? diffOf(t.content) : null;
    if (diff) box.append(diff);
    let out = textOf(t.content).replace(/\n\nIf this command created or rewrote a deliverable file[\s\S]*$/, "");
    if (out) {
      if (out.length > 6000) out = out.slice(0, 6000) + "\n…";
      box.append(h("pre", { class: "code-out", text: out }));
    }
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
  function paintPending() {
    const waiting = [...st.tools.values()].filter((t) => t.perm?.state === "pending");
    els.pending.hidden = !waiting.length;
    if (!waiting.length) { els.pending.replaceChildren(); return; }
    const t = waiting[0];
    const [title, what] = cardTitle(t);
    const body = h("div", { class: "code-card-body" });
    if (t.kind === "execute") body.append(h("pre", { class: "code-cmd", text: cmdOf(t) || t.title }));
    else if (t.kind === "edit") body.append(t.perm.diff ? unified(t.perm.diff) : h("div", { class: "code-path", text: pathOf(t) }));
    else if (pathOf(t)) body.append(h("div", { class: "code-path", text: pathOf(t) }));
    if (t.input?.description) body.append(h("p", { class: "code-why", text: t.input.description }));
    if (t.perm.trust) body.append(h("p", { class: "code-warn", text: "This adds the plugin with --trust: its tools would run without asking you. Decline and ask Qwen to install it without --trust." }));
    const allow = h("button", { type: "button", class: "code-allow", text: t.perm.install ? "Install" : "Allow" });
    const reject = h("button", { type: "button", class: "code-reject", text: t.perm.install ? "Decline" : "Reject" });
    const answer = async (yes) => {
      allow.disabled = reject.disabled = true;
      try { await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/answer`, { requestId: t.perm.rid, allow: yes }); t.perm.state = yes ? "allowed" : "rejected"; render(); }
      catch (e) { toast(e.message, { error: true }); allow.disabled = reject.disabled = false; }
    };
    allow.onclick = () => answer(true);
    reject.onclick = () => answer(false);
    els.pending.replaceChildren(h("div", { class: "code-card" + (t.perm.install ? " install" : ""), role: "group", "aria-label": title },
      h("div", { class: "code-card-head", html: t.perm.install ? ICON.plug : t.kind === "execute" ? ICON.term : ICON.warn },
        h("strong", { text: title }), what ? h("span", { class: "code-card-what", text: what }) : null,
        waiting.length > 1 ? h("span", { class: "code-card-more", text: `+${waiting.length - 1} more` }) : null),
      body, h("div", { class: "code-card-actions" }, reject, allow)));
  }

  // ---------------------------------------------------------------- sending
  function paintSend() {
    els.send.classList.toggle("busy", st.busy);
    els.send.setAttribute("aria-label", st.busy ? "Stop" : "Send");
    const files = st.files.filter((a) => a.state !== "error");
    const waiting = st.files.some((a) => a.state === "uploading");
    els.send.disabled = st.sending || (!st.busy && ((!els.input.value.trim() && !files.length) || waiting || !st.project));
  }
  async function send() {
    const text = els.input.value.trim();
    st.files = st.files.filter((a) => a.state !== "error"); paintFiles();
    if ((!text && !st.files.length) || st.sending) return;
    st.sending = true; paintSend();
    try {
      if (!st.sid) {
        const r = await api("POST", "/api/code/sessions", { project: st.project, prefs: st.prefs });
        st.list.unshift({ id: r.id, title: (text || st.files[0]?.name || "New session").slice(0, 60), updatedAt: new Date().toISOString(), project: r.project || st.project });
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
  window.CodeView = { open: (sid) => { location.hash = sid ? "code=" + sid : "code"; }, newSession: () => newSession() };
})();
