// Side panel, Chat mode: "Context". What the open chat is carrying into its next reply: how full the
// model's window is, token usage, the settings, memories, documents and skills it loaded.
// Read-only. Data: GET /api/chat-context (see the contract in the worker brief); it is refetched
// when the open chat, its profile or its running state changes (app.js's "shiel:chatstate" event
// {id, profile, busy}), so a finished reply refreshes the numbers.
(() => {
  "use strict";
  const C = window.PanelCommon;
  const { el, isNum, fmtN, full, fmtChars, clampPct, fmtPct, cap, section, row, num, chip, empty, meter, collapsible } = C;
  const EFFORT = { none: "Off", off: "Off", low: "Low", medium: "Medium", high: "High", xhigh: "Max", max: "Max" };

  // ---------------------------------------------------------------- state
  const S = {
    body: null, active: false,
    chat: { id: null, profile: null, busy: false },
    data: null, error: null, loaded: false,
    seq: 0, ctrl: null, timer: 0,
    allMem: false,
  };

  // ---------------------------------------------------------------- sections
  // the plain meter, used until the server sends a breakdown
  function contextMeter(d) {
    const u = d.usage || {};
    const last = isNum(u.last_prompt) ? u.last_prompt : null;
    const win = isNum(u.context_window) && u.context_window > 0 ? u.context_window : null;
    if (last == null || last <= 0) {
      return section("Context window", null,
        win ? empty(`Nothing sent yet. This chat can use up to ${fmtN(win)} tokens.`) : empty("Nothing sent yet in this chat."));
    }
    if (!win) {
      const r = el("div", "sp-rows");
      r.append(row("Last prompt", num(last, `${fmtN(last)} tokens`)));
      return section("Context window", null, r);
    }
    const pct = clampPct(isNum(u.context_pct) ? u.context_pct : (last / win) * 100);
    const line = el("div", "pc-meter-line");
    const left = el("span", "pc-num", `${fmtN(last)} of ${fmtN(win)}`);
    left.title = `${full(last)} of ${full(win)} tokens`;
    line.append(left, el("span", "pc-num pc-pct" + (pct > 80 ? " pc-sig" : ""), fmtPct(pct)));
    const note = pct > 80 ? el("p", "pc-note pc-sig", "Close to full. Earlier messages will be summarized to make room.") : null;
    return section("Context window", null, line, meter(pct, "Context window used"), note);
  }
  function contextWindow(d) {
    const diagram = C.contextDiagram(d.breakdown, d.usage?.context_window);
    const sec = diagram ? section("Context window", null, diagram) : contextMeter(d);
    if (d.chat) sec.append(...compacting(d));
    return sec;
  }
  // when this chat's earlier messages were (or will be) folded into a summary, and a way to do it now:
  // the button puts "/compact " in the message box, where a few words after it say what to keep
  function compacting(d) {
    const c = d.compact, out = [];
    const t = c && isNum(c.at) ? new Date(c.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
    if (c) out.push(el("p", "pc-note", `Earlier messages ${c.auto ? "were summarized automatically" : "summarized"}${t ? ` on ${t}` : ""}`
      + (isNum(c.before) && isNum(c.after) ? ` (${fmtN(c.before)} → ${fmtN(c.after)} tokens).` : ".")));
    else if (isNum(d.auto_compact_at)) out.push(el("p", "pc-note", `Earlier messages are summarized automatically past ${fmtN(d.auto_compact_at)} tokens.`));
    const b = el("button", "sp-more", "Compact now");
    b.type = "button";
    b.title = "Summarize the conversation so far into one message, to free up the context window";
    b.disabled = !!S.chat.busy;
    b.onclick = () => {
      const input = document.getElementById("input");
      if (!input) return;
      if (!input.value.trim()) { input.value = "/compact "; input.dispatchEvent(new Event("input", { bubbles: true })); }
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    };
    out.push(b);
    return out;
  }

  function tokenUsage(d) {
    const u = d.usage;
    if (!u || !(isNum(u.calls) && u.calls > 0) && !isNum(u.prompt) && !isNum(u.completion)) {
      return section("Token usage", null, empty(d.chat ? "No replies in this chat yet." : "Send a message to see usage."));
    }
    return section("Token usage", null, C.stackBar(u), C.usageRows(u, "Model calls"));
  }

  function settingsLoaded(d) {
    const p = d.profile, s = d.settings || {};
    const rows = el("div", "sp-rows");
    if (p) {
      rows.append(row("Profile", p.name || p.id || "–", { chip: p.unfiltered ? chip("Unfiltered", "signal") : null }));
      const len = (label, n, has) => row(label, n > 0 || has ? fmtChars(n) : "None", { muted: !(n > 0 || has) });
      rows.append(len("Instructions", p.instructions_chars, p.has_instructions),
        len("About you", p.about_chars), len("Notes", p.notes_chars));
    }
    if (s.model) rows.append(row("Model", s.model));
    if (s.thinking != null) rows.append(row("Thinking", EFFORT[String(s.thinking).toLowerCase()] || cap(String(s.thinking))));
    if (s.web != null) rows.append(row("Web search", s.web ? "On" : "Off", { muted: !s.web }));
    if (s.memory != null) {
      rows.append(row("Memory", s.memory ? "On" : "Off", { muted: !s.memory }));
      if (s.memory && s.review) rows.append(row("Remembering", "Asks first"));
    }
    if (!rows.childNodes.length) return section("Settings loaded", null, empty("Nothing to show yet."));
    return section("Settings loaded", null, rows);
  }

  function memories(d) {
    const m = d.memories;
    const sec = (count, ...kids) => collapsible("memories", "Memories", count, kids, { open: false });
    if (!m || m.enabled === false) { destroyGraph(); return sec(null, empty("Memory is off, so nothing is remembered between chats.")); }
    const items = Array.isArray(m.items) ? m.items.filter((x) => x && x.text) : [];
    const count = isNum(m.count) ? m.count : items.length;
    const kids = [];
    if (m.stale) {
      const c = chip("Updated since this chat started", "signal");
      c.title = (isNum(m.frozen_at) ? `This chat has the memories as of ${new Date(m.frozen_at).toLocaleString()}. ` : "")
        + "Memories changed since; use them now in this chat to pick up the new ones.";
      const w = el("div", "pc-chips"); w.append(c); w.style.marginBottom = "var(--s2)";
      kids.push(w);
    }
    if (!count || !items.length) {
      destroyGraph();
      kids.push(empty(count ? `${count} remembered, none shown.` : "Nothing remembered yet."));
      return sec(count || null, ...kids);
    }
    const LIMIT = 4;
    const open = S.allMem;
    const list = el("ul", "sp-list" + (open ? " pc-open" : ""));
    for (const it of (open ? items : items.slice(0, LIMIT))) {
      const li = el("li", "sp-item");
      const body = el("span", "pc-item-body");
      const t = el("span", "pc-t pc-clamp", it.text);
      t.title = it.text;
      body.append(t);
      li.append(body);
      list.append(li);
    }
    kids.push(list);
    if (items.length > LIMIT) {
      const more = el("button", "sp-more", open ? "Show fewer" : `Show all ${count}`);
      more.type = "button";
      more.setAttribute("aria-expanded", String(open));
      more.onclick = () => { S.allMem = !S.allMem; paint(); };
      kids.push(more);
    }
    if (isNum(m.chars) && m.chars > 0) kids.push(el("p", "pc-note", `${fmtChars(m.chars)} added to every reply`));
    const card = graphCard(d);
    if (card) kids.push(card);
    return sec(count, ...kids);
  }

  // ---------------------------------------------------------------- memory graph (inline)
  // A compact graph of this profile's memories under the list (graph/shiel-graph.js;
  // the data comes from the memories API, not this panel's 50-item list). It follows
  // writes live (shiel:memory-written / -forgotten / -cleared from settings.js and
  // learning.js) and re-reads the server on every panel reload, so memories saved
  // during a reply show up when it finishes.
  const G = { view: null, pid: null, box: null, nodes: [], profiles: [], stats: null, unTheme: null, seq: 0 };

  function destroyGraph() {
    G.seq++;
    G.unTheme?.(); G.unTheme = null;
    G.view?.destroy(); G.view = null;
    G.pid = null; G.box = null; G.stats = null; G.nodes = []; G.profiles = [];
  }

  function paintGraphStats() {
    if (!G.view || !G.stats) return;
    const s = G.view.getStats();
    G.stats.textContent = `${s.totalNodes} memories · ${s.links} links`;
  }

  function graphCard(d) {
    const m = d.memories, prof = d.profile;
    if (!window.ShielGraph || !window.ShielMemoryGraph || !prof?.id || !m || m.enabled === false) { destroyGraph(); return null; }
    const count = isNum(m.count) ? m.count : (Array.isArray(m.items) ? m.items.filter((x) => x && x.text).length : 0);
    if (!count) { destroyGraph(); return null; }
    if (G.view && G.pid === prof.id && G.box) { reloadGraph(prof.id); return G.box; }
    destroyGraph();
    const M = window.ShielMemoryGraph;
    const pid = prof.id, seq = ++G.seq;
    const box = el("div", "pc-graph");
    const head = el("div", "mg-head");
    const stats = el("span", "pc-note mg-stats"); stats.textContent = "Loading graph…";
    const fit = el("button", "sp-more", "Fit"); fit.type = "button";
    fit.onclick = () => G.view?.fitToView({ animate: true });
    head.append(stats, fit);
    const stage = el("div", "mg-graph mg-graph-inline");
    box.append(head, stage);
    G.pid = pid; G.box = box; G.stats = stats;
    (async () => {
      let r = null;
      try { r = await M.loadProfile(pid); } catch { /* offline */ }
      if (seq !== G.seq || !G.box) return;
      if (!r) { stats.textContent = "Couldn't load the graph."; return; }
      G.nodes = r.nodes; G.profiles = r.profiles;
      const view = window.ShielGraph.createGraphView(stage, { mode: "inline", palette: M.paletteFor(), theme: M.resolvedTheme() });
      G.view = view;
      G.unTheme = M.watchTheme((t) => view.setTheme(t));
      view.setData(r, { prewarmTicks: 90, fit: false });
      requestAnimationFrame(() => { if (seq === G.seq) view.fitToView({ animate: false }); });
      paintGraphStats();
    })();
    return box;
  }

  // Re-read this profile's memories, keeping the laid-out nodes where they are.
  function reloadGraph(pid) {
    const seq = G.seq, M = window.ShielMemoryGraph;
    (async () => {
      let r = null;
      try { r = await M.loadProfile(pid); } catch { return; }
      if (seq !== G.seq || !G.view || !G.box) return;
      if (r) {
        G.nodes = r.nodes; G.profiles = r.profiles;
        G.view.setData(r, { reheat: 0.3, prewarmTicks: 0, fit: false });
      }
      paintGraphStats();
    })();
  }

  function knowledge(d) {
    const docs = Array.isArray(d.knowledge) ? d.knowledge.filter(Boolean) : [];
    const sec = (count, ...kids) => collapsible("knowledge", "Knowledge", count, kids, { open: false });
    if (!docs.length) return sec(null, empty("No documents loaded."));
    const kids = [];
    for (const [src, label] of [["profile", "Profile"], ["chat", "This chat"]]) {
      const group = docs.filter((x) => (x.source === "chat" ? "chat" : "profile") === src);
      if (!group.length) continue;
      if (docs.some((x) => (x.source === "chat" ? "chat" : "profile") !== src)) kids.push(el("div", "pc-sub", label));
      const list = el("ul", "sp-list");
      for (const k of group) {
        const li = el("li", "sp-item");
        const body = el("span", "pc-item-body");
        const t = el("span", "pc-t", k.name || "Untitled");
        t.title = k.name || "";
        const meta = el("span", "pc-m");
        const partly = k.truncated && isNum(k.shown_chars) && isNum(k.chars) && k.shown_chars < k.chars;
        meta.append(el("span", "pc-num", partly ? `${fmtN(k.shown_chars)} of ${fmtChars(k.chars)}` : fmtChars(k.chars)));
        if (k.truncated) { const c = chip("Partly shown", "signal"); c.title = "Only the start of this document fits in the context window."; meta.append(c); }
        body.append(t, meta);
        li.append(body);
        list.append(li);
      }
      kids.push(list);
    }
    return sec(docs.length, ...kids);
  }

  const KIND = { skill: "Skills", app: "Apps", connector: "Apps", tool: "Tools", mcp: "Apps" };
  function skills(d) {
    const sk = Array.isArray(d.skills) ? d.skills.filter((x) => x && x.name) : [];
    if (!sk.length) return section("Skills & apps", null, empty("None loaded."));
    const groups = new Map();
    for (const x of sk) {
      const g = KIND[String(x.kind || "").toLowerCase()] || (x.kind ? cap(String(x.kind)) : "Skills");
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(x);
    }
    const kids = [];
    for (const [g, xs] of groups) {
      if (groups.size > 1) kids.push(el("div", "pc-sub", g));
      const w = el("div", "pc-chips");
      for (const x of xs) { const c = chip(x.name); if (x.kind) c.title = cap(String(x.kind)); w.append(c); }
      kids.push(w);
    }
    return section("Skills & apps", sk.length, ...kids);
  }

  // ---------------------------------------------------------------- paint
  function paint() {
    if (!S.body) return;
    const out = [];
    if (S.error) {
      const p = el("p", "pc-error", S.error); p.setAttribute("role", "status");
      out.push(p);
    }
    if (!S.data) {
      if (!S.error) out.push(empty(S.loaded ? "Nothing to show yet." : "Loading context…"));
    } else {
      const d = S.data;
      const fns = [contextWindow, tokenUsage, (x) => C.toolsSection(x.tools), (x) => C.connectorsSection(x.connectors),
        settingsLoaded, skills, memories, knowledge];
      for (const f of fns) {
        try { const n = f(d); if (n) out.push(n); } catch (e) { console.error("panel-chat", e); }
      }
    }
    S.body.replaceChildren(...out);
  }

  // ---------------------------------------------------------------- loading
  async function load() {
    if (!S.active || !window.Api) return;
    const seq = ++S.seq;
    S.ctrl?.abort();
    const ctrl = S.ctrl = new AbortController();
    const q = (withChat) => {
      const p = new URLSearchParams();
      if (withChat && S.chat.id) p.set("chat", S.chat.id);
      if (S.chat.profile) p.set("profile", S.chat.profile);
      const s = p.toString();
      return "/api/chat-context" + (s ? "?" + s : "");
    };
    try {
      let data;
      try { data = await window.Api.req("GET", q(true), undefined, { signal: ctrl.signal }); }
      catch (e) {
        // a chat the server hasn't stored yet: show the profile's side of things
        if (e.status === 404 && S.chat.id) data = await window.Api.req("GET", q(false), undefined, { signal: ctrl.signal });
        else throw e;
      }
      if (seq !== S.seq) return;
      S.data = data && typeof data === "object" ? data : null; S.error = null; S.loaded = true;
    } catch (e) {
      if (e.name === "AbortError" || seq !== S.seq) return;
      S.error = e.signedOut ? "You've been signed out." : "Couldn't load the context. It will try again when the chat changes.";
      S.loaded = true;
    }
    paint();
  }
  function schedule(ms = 400) {
    clearTimeout(S.timer);
    if (!S.active) return;
    S.timer = setTimeout(load, ms);
  }

  addEventListener("shiel:chatstate", (e) => {
    const d = e.detail || {};
    const changedChat = d.id !== S.chat.id || d.profile !== S.chat.profile;
    S.chat = { id: d.id || null, profile: d.profile || null, busy: !!d.busy };
    if (changedChat) { S.data = null; S.error = null; S.allMem = false; if (S.active) paint(); }
    schedule(400);
  });

  // The memory graph follows writes (settings.js, learning.js): a new memory is
  // ingested with its similarity links and pulses in; a forgotten one reloads the
  // card; a cleared profile rebuilds it from the server (or drops it).
  addEventListener("shiel:memory-written", (e) => {
    const d = e.detail || {};
    if (!G.view || !d.memory || d.profile !== G.pid) return;
    const prof = G.profiles.find((p) => p.id === d.profile);
    if (!prof) return;
    const M = window.ShielMemoryGraph;
    const node = M.nodeFor(prof, d.memory);
    G.view.ingest({ memory: node, links: M.linksFor(node, G.nodes) });
    G.nodes = G.nodes.filter((n) => n.id !== node.id).concat([node]);
    paintGraphStats();
  });
  addEventListener("shiel:memory-forgotten", (e) => {
    if (G.view && e.detail?.profile === G.pid) reloadGraph(G.pid);
  });
  addEventListener("shiel:memory-cleared", (e) => {
    if (!G.view || e.detail?.profile !== G.pid) return;
    destroyGraph();
    schedule(0);
  });

  // ---------------------------------------------------------------- register
  const provider = {
    title: "Context",
    mount(body) { S.body = body; body.classList.add("pc-chat"); paint(); },
    show() {
      S.active = true;
      const cur = window.appShell?.chatState?.();
      if (cur && (cur.id !== S.chat.id || cur.profile !== S.chat.profile)) { S.chat = { id: cur.id || null, profile: cur.profile || null, busy: !!cur.busy }; S.data = null; }
      paint();
      load();
    },
    hide() { S.active = false; clearTimeout(S.timer); S.ctrl?.abort(); S.seq++; },
    refresh() { schedule(0); },
  };
  function register() { window.SidePanel.register("chat", provider); }
  if (window.SidePanel) register();
  else addEventListener("DOMContentLoaded", () => window.SidePanel?.register && register(), { once: true });
})();
