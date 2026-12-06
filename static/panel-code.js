// Side panel, Code mode: "Environment". Where the open session works (folder or worktree, branch,
// permissions), which files it changed, how full its context is, and the session's token usage.
// Data: GET /api/code/sessions/<sid>/environment?project=<path>. code.js sends "frith:codestate"
// {sid, project, busy, alive, reason} when a session opens or closes, when it starts or stops
// working, and (throttled) when a step that can change files finishes.
(() => {
  "use strict";
  const C = window.PanelCommon;
  const { el, isNum, fmtN, full, clampPct, fmtPct, section, row, num, chip, empty, meter, collapsible } = C;
  const tidy = (p) => String(p || "").replace(/^\/(Users|home)\/[^/]+(?=\/|$)/, "~");
  // a long path keeps its start and its end: ~/Developer/…/projects/frith
  function midTrunc(s, max = 40) {
    if (s.length <= max) return s;
    const head = Math.ceil((max - 1) * 0.4), tail = max - 1 - head;
    return s.slice(0, head) + "…" + s.slice(s.length - tail);
  }
  const MODES = { manual: "Manual", auto: "Auto", full: "Full access" };

  // ---------------------------------------------------------------- state
  const S = {
    body: null, active: false,
    code: { sid: null, project: null, busy: false, alive: true, unfiltered: false, protection: null, mode: null },
    data: null, error: null, loaded: false, forKey: "",
    seq: 0, ctrl: null, timer: 0, last: 0,
    allFiles: false,
  };
  const key = (c) => `${c.sid}|${c.project}`;
  const codeOf = (d) => ({ sid: d.sid || null, project: d.project || null, busy: !!d.busy, alive: d.alive !== false,
    unfiltered: !!d.unfiltered, protection: d.protection || null, mode: d.mode || null });

  // ---------------------------------------------------------------- building blocks
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); window.appShell?.toast?.("Path copied."); }
    catch { window.appShell?.toast?.(text, { ms: 6000 }); }
  }

  // ---------------------------------------------------------------- sections
  function environment(d) {
    const e = d.environment;
    if (!e) return section("Environment", null, empty("No environment details for this session."));
    const kids = [];
    const wt = e.kind === "worktree";
    const lead = el("div", "pc-lead");
    lead.append(chip(wt ? "Worktree" : "Local", wt ? "accent" : null,
      wt ? "Working on its own branch in a separate folder; your project stays untouched." : "Working in your project folder."));
    const name = e.name || (e.path ? String(e.path).split("/").filter(Boolean).pop() : "") || "Project";
    const n = el("span", "pc-name", name); n.title = name;
    lead.append(n);
    if (e.sandboxed) lead.append(chip("Sandboxed", "ok", "Commands run in a sandbox that limits what they can reach."));
    kids.push(lead);

    if (e.path) {
      const shown = tidy(e.path);
      const p = el("div", "pc-path");
      const t = el("span", "pc-mono", midTrunc(shown)); t.title = e.path;
      const b = el("button", "btn-quiet small", "Copy path"); b.type = "button";
      b.setAttribute("aria-label", `Copy path ${e.path}`);
      b.onclick = () => copy(e.path);
      p.append(t, b);
      kids.push(p);
    }

    const rows = el("div", "sp-rows");
    if (e.host) rows.append(row("Host", e.host));
    if (e.repo) rows.append(row("Repository", e.repo));
    if (e.is_git !== false && e.branch) {
      const v = el("span", "pc-value-line");
      v.append(el("span", "pc-mono", e.branch));
      if (e.upstream != null && isNum(e.ahead) && isNum(e.behind)) {
        const ab = el("span", "pc-num pc-muted", `↑${e.ahead} ↓${e.behind}`);
        ab.title = `${e.ahead} ahead of and ${e.behind} behind ${e.upstream}`;
        v.append(ab);
      }
      rows.append(row("Branch", v));
    }
    if (wt && e.base_branch) rows.append(row("Based on", e.base_branch, { mono: true }));
    if (e.head) rows.append(row("Head", String(e.head).slice(0, 8), { mono: true, title: e.head }));
    if (e.mode) rows.append(row("Permissions", MODES[e.mode] || e.mode, { signal: e.mode === "full" }));
    if (rows.childNodes.length) kids.push(rows);
    return section("Environment", null, ...kids);
  }

  const STATUS = { M: "Modified", A: "Added", D: "Deleted", R: "Renamed", "?": "Untracked", U: "Conflict" };
  function fileRow(f) {
    const path = String(f.path || "");
    const i = path.lastIndexOf("/");
    const dir = i >= 0 ? path.slice(0, i + 1) : "", name = i >= 0 ? path.slice(i + 1) : path;
    const st = STATUS[f.status] ? f.status : "M";
    // a file is clickable only when the transcript really shows its diff
    const canJump = !!window.CodeView?.hasFile?.(path);
    const r = el(canJump ? "button" : "div", "pc-file-row");
    if (canJump) { r.type = "button"; r.title = `Show ${path} in the session`; r.onclick = () => window.CodeView.revealFile(path); }
    else r.title = path;
    const s = el("span", "pc-st s-" + (st === "?" ? "q" : st), st);
    s.title = (STATUS[st] || "") + (f.staged ? ", staged" : "");
    s.setAttribute("aria-label", s.title);
    const fp = el("span", "pc-fpath");
    fp.append(el("span", "pc-fname", name));
    if (dir) fp.append(el("span", "pc-fdir", dir));
    r.append(s, fp);
    const c = el("span", "pc-fcount");
    if (isNum(f.added) && f.added > 0) c.append(el("span", "pc-add", `+${fmtN(f.added)}`));
    if (isNum(f.removed) && f.removed > 0) c.append(el("span", "pc-del", `−${fmtN(f.removed)}`));
    if (c.childNodes.length) r.append(c);
    if (f.staged) { const dot = el("span", "pc-staged"); dot.title = "Staged"; r.append(dot); }
    const li = el("li", "sp-item pc-file");
    li.append(r);
    return li;
  }
  function changes(d) {
    const e = d.environment, c = d.changes;
    const sec = (count, ...kids) => collapsible("files", "File changes", count, kids, { open: (count || 0) <= 8 });
    if (e && e.is_git === false) return sec(null, empty("Not a git repository."));
    const files = Array.isArray(c?.files) ? c.files : [];
    const total = isNum(c?.count) ? c.count : files.length;
    if (!c || !total) return sec(null, empty("No changes yet."));
    const stat = el("div", "pc-stat");
    stat.append(el("span", "pc-files", `${total} ${total === 1 ? "file" : "files"}`));
    if (isNum(c.added) && c.added > 0) stat.append(el("span", "pc-add", `+${fmtN(c.added)}`));
    if (isNum(c.removed) && c.removed > 0) stat.append(el("span", "pc-del", `−${fmtN(c.removed)}`));
    const kids = [stat];
    const LIMIT = 8;
    const open = S.allFiles;
    const list = el("ul", "sp-list");
    for (const f of open ? files : files.slice(0, LIMIT)) list.append(fileRow(f));
    kids.push(list);
    if (files.length > LIMIT) {
      const more = el("button", "sp-more", open ? "Show fewer" : `Show all ${total}`);
      more.type = "button"; more.setAttribute("aria-expanded", String(open));
      more.onclick = () => { S.allFiles = !S.allFiles; paint(); };
      kids.push(more);
    }
    if (c.truncated || total > files.length) kids.push(el("p", "pc-note", `Only the first ${files.length} files are listed.`));
    return sec(total, ...kids);
  }

  // the plain meter, used until the server sends a breakdown
  function contextMeter(d) {
    const c = d.context;
    const unavailable = d.usage?.available === false;
    if (!c || !isNum(c.used)) {
      return unavailable ? section("Context window", null, empty("Not reported by this agent.")) : null;
    }
    if (!isNum(c.size) || c.size <= 0) {
      const r = el("div", "sp-rows"); r.append(row("In context", el("span", "pc-num", `${fmtN(c.used)} tokens`)));
      return section("Context window", null, r);
    }
    const pct = clampPct(isNum(c.pct) ? c.pct : (c.used / c.size) * 100);
    const line = el("div", "pc-meter-line");
    const l = el("span", "pc-num", `${fmtN(c.used)} of ${fmtN(c.size)}`);
    l.title = `${full(c.used)} of ${full(c.size)} tokens`;
    line.append(l, el("span", "pc-num pc-pct" + (pct > 80 ? " pc-sig" : ""), fmtPct(pct)));
    return section("Context window", null, line, meter(pct, "Context used"),
      pct > 80 ? el("p", "pc-note pc-sig", "Close to full. The agent may compact earlier steps.") : null);
  }
  function contextUsage(d) {
    const diagram = C.contextDiagram(d.breakdown, d.context?.size);
    return diagram ? section("Context window", null, diagram) : contextMeter(d);
  }

  function tokens(d) {
    const u = d.usage;
    if (u && u.available === false) return section("Session tokens", null, empty("Not reported by this agent."));
    if (!u) return null;
    return section("Session tokens", null, C.stackBar(u), C.usageRows(u, "Calls"));
  }

  function agent(d) {
    const s = d.session;
    if (!s) return null;
    const rows = el("div", "sp-rows");
    if (s.label || s.agent) rows.append(row("Agent", s.label || s.agent));
    if (s.model) rows.append(row("Model", s.model));
    const state = s.alive === false ? "Stopped" : s.busy ? "Working" : "Idle";
    const v = el("span", "pc-value-line");
    if (state === "Working") v.append(el("span", "door sm live"));
    v.append(el("span", state === "Working" ? "live-text" : null, state));
    if (state === "Working") v.lastChild.setAttribute("aria-label", "Working");
    rows.append(row("State", v, { muted: state !== "Working" }));
    return section("Agent", null, rows);
  }

  // What the session header used to carry as chips: anything that makes this session riskier than usual.
  // Nothing here when the session is protected, not in Full access, and not unfiltered.
  function warnList() {
    const c = S.code, items = [];
    if (!c.sid) return items;
    const pr = c.protection;
    if (pr && !pr.on) items.push(["Not protected", pr.detail || pr.label || "Only approval prompts restrict this agent."]);
    if ((c.mode || S.data?.environment?.mode) === "full") items.push(["Full access", "The agent can run commands and edit files without asking."]);
    if (c.unfiltered) items.push(["Unfiltered", "This session uses the unfiltered adapter."]);
    return items;
  }
  // The flags live in their own pill under the panel (#spFlags); the plain explanation is each chip's tooltip.
  // It follows the open session whether or not the panel is showing, so the dot on the panel button and the pill agree.
  const flagsEl = () => document.getElementById("spFlags");
  function paintFlags() {
    const items = warnList(), host = flagsEl();
    document.body.toggleAttribute("data-code-warn", items.length > 0);
    if (!host) return;
    host.replaceChildren(...items.map(([t, why]) => chip(t, null, why)));
  }
  // a vertical wheel scrolls the row sideways
  flagsEl()?.addEventListener("wheel", (e) => {
    const h = e.currentTarget;
    if (h.scrollWidth <= h.clientWidth || Math.abs(e.deltaX) >= Math.abs(e.deltaY)) return;
    h.scrollLeft += e.deltaY; e.preventDefault();
  }, { passive: false });

  // ---------------------------------------------------------------- paint
  function paint() {
    if (!S.body) return;
    const out = [];
    if (!S.code.sid) {
      S.body.replaceChildren(empty("Open or start a session to see its environment."));
      return;
    }
    if (S.error) { const p = el("p", "pc-error", S.error); p.setAttribute("role", "status"); out.push(p); }
    if (!S.data) {
      if (!S.error) out.push(empty(S.loaded ? "Nothing to show yet." : "Loading environment…"));
    } else {
      for (const f of [environment, contextUsage, tokens, (x) => C.toolsSection(x.tools), (x) => C.connectorsSection(x.connectors), changes, agent]) {
        try { const n = f(S.data); if (n) out.push(n); } catch (e) { console.error("panel-code", e); }
      }
    }
    S.body.replaceChildren(...out);
  }

  // ---------------------------------------------------------------- loading
  async function load() {
    if (!S.active || !S.code.sid || !window.Api) return;
    S.last = Date.now();
    const seq = ++S.seq;
    S.ctrl?.abort();
    const ctrl = S.ctrl = new AbortController();
    const k = key(S.code);
    try {
      const url = `/api/code/sessions/${encodeURIComponent(S.code.sid)}/environment?project=${encodeURIComponent(S.code.project || "")}`;
      const data = await window.Api.req("GET", url, undefined, { signal: ctrl.signal });
      if (seq !== S.seq || k !== key(S.code)) return;
      S.data = data && typeof data === "object" ? data : null; S.error = null;
    } catch (e) {
      if (e.name === "AbortError" || seq !== S.seq) return;
      S.error = e.signedOut ? "You've been signed out." : "Couldn't load the environment. It will try again shortly.";
    }
    S.loaded = true; S.forKey = k;
    paint();
  }
  // at most every 3 s while the agent works; otherwise soon after the last change
  function schedule(ms = 600) {
    clearTimeout(S.timer);
    if (!S.active || !S.code.sid) return;
    let wait = ms;
    if (S.code.busy) wait = Math.max(ms, S.last + 3000 - Date.now());
    S.timer = setTimeout(load, wait);
  }

  addEventListener("frith:codestate", (e) => {
    const d = e.detail || {};
    const was = S.code;
    S.code = codeOf(d);
    paintFlags();   // also puts a dot on the panel's button while it is closed
    if (key(was) !== key(S.code)) { S.data = null; S.error = null; S.loaded = false; S.allFiles = false; S.ctrl?.abort(); S.seq++; if (S.active) paint(); }
    // a turn that just ended is worth showing right away
    schedule(was.busy && !S.code.busy ? 300 : 600);
  });

  // ---------------------------------------------------------------- register
  const provider = {
    title: "Environment",
    mount(body) { S.body = body; body.classList.add("pc-code"); paint(); },
    show() {
      S.active = true;
      const cur = window.CodeView?.state?.();
      if (cur) S.code = codeOf(cur);
      if (S.forKey !== key(S.code)) { S.data = null; S.error = null; S.loaded = false; }
      paint();
      load();
    },
    hide() { S.active = false; clearTimeout(S.timer); S.ctrl?.abort(); S.seq++; },
    refresh() { schedule(0); },
  };
  function register() { window.SidePanel.register("code", provider); }
  if (window.SidePanel) register();
  else addEventListener("DOMContentLoaded", () => window.SidePanel?.register && register(), { once: true });
})();
