// Code mode: Qwen Code (qwen serve) working in a project folder on the Mac.
// The server's bridge approves edits inside the project by itself; everything else
// (commands, installs, edits elsewhere) shows here as a card to Allow or Reject.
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
  };
  const base = (p) => String(p || "").split("/").filter(Boolean).pop() || p || "";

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
      h("p", { text: "Qwen Code works in a project folder on your Mac. It edits files there on its own; commands, installs and anything outside the folder wait for you to tap Allow." }));
    els.thread = h("section", { class: "thread", "aria-live": "polite" }, els.msgs, els.empty);
    els.pending = h("div", { class: "code-pending", hidden: true });
    els.input = h("textarea", { rows: "1", placeholder: "Ask Qwen Code", enterkeyhint: "send", "aria-label": "Message" });
    els.send = h("button", { type: "submit", class: "send", "aria-label": "Send", disabled: true,
      html: '<svg class="i-send" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg><svg class="i-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>' });
    // which repo a new session starts in; fixed once the session exists
    els.where = h("select", { class: "code-where", "aria-label": "Repository for this session" });
    els.where.onchange = () => { st.project = els.where.value; localStorage.setItem("code.project", st.project); };
    els.form = h("form", { class: "composer", autocomplete: "off" },
      els.pending,
      h("div", { class: "box" }, els.input, h("div", { class: "controls" }, h("label", { class: "pill code-where-pill", html: ICON.repo }, els.where), els.send)));
    root.replaceChildren(els.banner, els.thread, els.form);
    els.newBtn.onclick = () => newSession();
    els.input.addEventListener("input", () => { autosize(); paintSend(); });
    els.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(hover: hover)").matches) { e.preventDefault(); els.form.requestSubmit(); }
    });
    els.form.addEventListener("submit", (e) => { e.preventDefault(); st.busy ? stop() : send(); });
  }
  function autosize() { els.input.style.height = "auto"; els.input.style.height = Math.min(els.input.scrollHeight, 220) + "px"; }

  // ---------------------------------------------------------------- state
  const st = { epoch: "", started: false, up: null, projects: [], project: null, list: [], sid: null, es: null, lastN: 0,
               items: [], tools: new Map(), busy: false, alive: true, trimmed: false, openSteps: new Set(), sending: false,
               groupBy: localStorage.getItem("code.groupBy") === "recent" ? "recent" : "repo",
               collapsed: new Set(JSON.parse(localStorage.getItem("code.collapsed") || "[]")) };

  async function start() {
    if (!st.started) { st.started = true; build(); }
    await refreshStatus();
  }

  async function refreshStatus() {
    try {
      const s = await api("GET", "/api/code/status");
      st.up = s.up; st.projects = s.projects;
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
    els.where.replaceChildren(...st.projects.map((p) => h("option", { value: p.path, text: repoLabel(p), title: p.path })));
    els.where.value = st.project || "";
    els.where.disabled = !!st.sid;   // a session stays in the repo it started in
    els.where.title = st.sid ? "This session's repository" : "Repository for the new session";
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
    for (const p of st.projects) {
      const items = shown.filter((s) => s.project === p.path);
      if (q && !items.length) continue;
      const closed = st.collapsed.has(p.path) && !q;
      const toggle = h("button", { type: "button", class: "code-repo-toggle", "aria-expanded": String(!closed), title: p.path, html: ICON.chevron });
      toggle.append(h("span", { class: "code-repo-name", text: repoLabel(p) }));
      if (p.branch) toggle.append(h("span", { class: "code-repo-branch", text: p.branch }));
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
    if (s.busy) a.append(h("span", { class: "code-busy-dot", "aria-label": "Working", title: "Working" }));
    a.append(h("span", { class: "code-row-title", text: s.title || "New session" }));
    if (withRepo) a.append(h("span", { class: "code-row-repo", text: repoLabel(projectOf(s.project)) }));
    const del = h("button", { type: "button", html: ICON.trash, "aria-label": `Delete "${s.title || "New session"}"`, title: "Delete" });
    del.onclick = () => deleteSession(s);
    row.append(a, h("span", { class: "chat-tools" }, del));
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
    st.sid = null; st.items = []; st.tools = new Map(); st.busy = false;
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
  function close() { if (st.es) { st.es.close(); st.es = null; } }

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
      case "auto_approved": { const t = byRid(f.requestId); if (t) { t.perm.state = "auto"; } return; }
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
        const last = lastItem();
        if (last?.type === "user" && last.open) last.text += text; else st.items.push({ type: "user", text, open: true });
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
      if (it.type === "user") out.push(h("div", { class: "msg user" }, h("div", { class: "bubble", text: it.text.trim() })));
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
    const meta = t.perm?.state === "auto" ? "in project" : t.perm?.state === "allowed" ? "you allowed" : t.perm?.state === "rejected" ? "you rejected" : "";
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
    els.send.disabled = st.sending || (!st.busy && (!els.input.value.trim() || !st.project));
  }
  async function send() {
    const text = els.input.value.trim();
    if (!text || st.sending) return;
    st.sending = true; paintSend();
    try {
      if (!st.sid) {
        const r = await api("POST", "/api/code/sessions", { project: st.project });
        st.list.unshift({ id: r.id, title: text.slice(0, 60), updatedAt: new Date().toISOString(), project: r.project || st.project });
        history.replaceState(null, "", "#code=" + r.id);
        open(r.id);
      }
      await api("POST", `/api/code/sessions/${encodeURIComponent(st.sid)}/prompt`, { text, project: st.project });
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
    if (c?.code) { tab.hidden = false; if (location.hash.startsWith("#code")) route(); }
  }).catch(() => {});
  window.CodeView = { open: (sid) => { location.hash = sid ? "code=" + sid : "code"; }, newSession: () => newSession() };
})();
