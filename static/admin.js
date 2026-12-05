// Admin dashboard: reads /api/admin/* (admins only) and draws tiles, charts, tables and the activity log.
// All names and labels from the server go in with textContent, never innerHTML.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const SVGNS = "http://www.w3.org/2000/svg";
  const TZ = -new Date().getTimezoneOffset() * 60;
  const state = {
    tab: "overview", days: 30, owner: "", measure: "total", live: true,
    feedBefore: null, kind: "", onlyOnline: false, sort: { people: ["last_seen", -1] }, accounts: new Set(),
  };
  const SOURCES = [
    { key: "chat", label: "Chat", color: "var(--s1)" },
    { key: "code", label: "Code", color: "var(--s2)" },
    { key: "api", label: "API", color: "var(--s3)" },
    { key: "helper", label: "Helpers", color: "var(--s4)" },
  ];
  const sourceOf = (k) => (k === "title" ? "helper" : SOURCES.some((s) => s.key === k) ? k : "helper");

  // ------------------------------------------------------------ small helpers
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function svg(tag, attrs) {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
    return e;
  }
  function icon(path) {
    const s = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
    s.append(svg("path", { d: path }));
    return s;
  }
  const nf = new Intl.NumberFormat();
  function compact(n) {
    n = Number(n) || 0;
    const a = Math.abs(n);
    if (a < 10000) return nf.format(Math.round(n));
    for (const [d, s] of [[1e9, "B"], [1e6, "M"], [1e3, "K"]]) {
      if (a >= d) { const v = n / d; return (Math.abs(v) < 100 ? v.toFixed(1).replace(/\.0$/, "") : Math.round(v)) + s; }
    }
    return String(n);
  }
  const full = (n) => nf.format(Math.round(Number(n) || 0));
  function ago(t) {
    if (!t) return "—";
    const s = Math.max(0, Date.now() / 1000 - t);
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    if (s < 86400 * 30) return `${Math.round(s / 86400)} d ago`;
    return new Date(t * 1000).toLocaleDateString();
  }
  function duration(s) {
    s = Math.max(0, Math.round(s || 0));
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.round(s / 60)} min`;
    if (s < 86400) return `${(s / 3600).toFixed(s < 36000 ? 1 : 0)} h`;
    return `${Math.round(s / 86400)} d`;
  }
  const msText = (v) => (v < 1 ? "<1 ms" : v < 10000 ? `${full(v)} ms` : `${(v / 1000).toFixed(1)} s`);
  const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const dateTime = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const who = (o) => o || "API key (no account)";
  function empty(target, text) { target.replaceChildren(el("p", "empty", text)); }

  async function get(path, params = {}) {
    const q = new URLSearchParams({ tz: TZ, ...params });
    const r = await fetch(`/api/admin/${path}?${q}`, { cache: "no-store", credentials: "same-origin" });
    if (r.status === 404) throw new Error("This account can't open the admin dashboard.");
    if (!r.ok) throw new Error(`The server answered ${r.status}.`);
    return r.json();
  }
  function exportLink(a, table) {
    a.onclick = (e) => {
      e.preventDefault();
      location.href = `/api/admin/export?table=${table}&days=${table === "requests" ? Math.min(30, state.days) : state.days}`;
    };
  }

  // ------------------------------------------------------------ tooltip
  const tip = $("tip");
  function showTip(evOrRect, head, rows, total) {
    tip.replaceChildren();
    tip.append(el("div", "t-head", head));
    for (const r of rows) {
      const row = el("div", "t-row");
      const line = el("span", "line"); line.style.background = r.color || "var(--muted)";
      row.append(line, el("b", null, r.value), el("span", null, r.label));
      tip.append(row);
    }
    if (total) { const t = el("div", "t-row t-total"); t.append(el("i"), el("b", null, total.value), el("span", null, total.label)); tip.append(t); }
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x, y;
    if (evOrRect.clientX != null) { x = evOrRect.clientX + 14; y = evOrRect.clientY + 14; }
    else { x = evOrRect.right + 8; y = evOrRect.top; }
    if (x + w > innerWidth - 8) x = Math.max(8, x - w - 28);
    if (y + h > innerHeight - 8) y = Math.max(8, innerHeight - h - 8);
    tip.style.left = `${x}px`; tip.style.top = `${y}px`;
  }
  const hideTip = () => { tip.hidden = true; };

  // ------------------------------------------------------------ charts
  /** Stacked columns over time. buckets: [t...]; series: [{key,label,color}]; get(t,key) -> number. */
  function columns(target, { buckets, series, get: val, fmt = compact, bucketS = 86400, unit = "" }) {
    target.replaceChildren();
    const totals = buckets.map((t) => series.reduce((a, s) => a + (val(t, s.key) || 0), 0));
    const max = Math.max(0, ...totals);
    if (!buckets.length || !max) return empty(target, "Nothing recorded in this period yet.");
    if (series.length > 1) {
      const lg = el("ul", "legend");
      for (const s of series) { const li = el("li"); const k = el("span", "key"); k.style.background = s.color; li.append(k, document.createTextNode(s.label)); lg.append(li); }
      target.append(lg);
    }
    const W = Math.max(320, target.clientWidth || 640), H = target.classList.contains("short") ? 160 : 220;
    const L = 44, R = 6, T = 8, B = 24;
    const step = niceStep(max);
    const top = Math.ceil(max / step) * step;
    const y = (v) => T + (H - T - B) * (1 - v / top);
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${unit || "Values"} per ${bucketS === 3600 ? "hour" : "day"}` });
    for (let v = 0; v <= top + 1e-9; v += step) {
      s.append(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: v === 0 ? "base" : "grid-line" }));
      const tx = svg("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }); tx.textContent = compact(v); s.append(tx);
    }
    const band = (W - L - R) / buckets.length;
    const bw = Math.max(2, Math.min(24, band * 0.62));
    const labelEvery = Math.ceil(buckets.length / Math.max(2, Math.floor((W - L) / 64)));
    buckets.forEach((t, i) => {
      const cx = L + band * i + band / 2;
      let acc = 0;
      const parts = series.map((sr) => ({ sr, v: val(t, sr.key) || 0 })).filter((p) => p.v > 0);
      parts.forEach((p, j) => {
        const y0 = y(acc), y1 = y(acc + p.v);
        const gap = j < parts.length - 1 ? 0 : 0;
        const hgt = Math.max(1, y0 - y1 - (j > 0 ? 2 : 0) - gap);
        const r = j === parts.length - 1 ? Math.min(4, hgt / 2, bw / 2) : 0;
        s.append(svg("path", { d: barPath(cx - bw / 2, y1, bw, hgt, r), fill: p.sr.color, class: "mark" }));
        acc += p.v;
      });
      if (i % labelEvery === 0 || i === buckets.length - 1 && buckets.length < 8) {
        const tx = svg("text", { x: cx, y: H - 6, "text-anchor": "middle" });
        tx.textContent = bucketS === 3600 ? new Date(t * 1000).toLocaleTimeString([], { hour: "numeric" })
          : new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
        s.append(tx);
      }
      const hit = svg("rect", { x: L + band * i, y: T, width: band, height: H - T - B, class: "band", tabindex: "0",
        "aria-label": `${labelOf(t, bucketS)}: ${fmt(totals[i])}` });
      const show = (e) => {
        hit.classList.add("hot");
        showTip(e.clientX != null ? e : hit.getBoundingClientRect(), labelOf(t, bucketS),
          series.slice().reverse().map((sr) => ({ color: sr.color, label: sr.label, value: fmt(val(t, sr.key) || 0) })),
          series.length > 1 ? { label: "Total", value: fmt(totals[i]) } : null);
      };
      const hide = () => { hit.classList.remove("hot"); hideTip(); };
      hit.addEventListener("pointermove", show); hit.addEventListener("pointerleave", hide);
      hit.addEventListener("focus", show); hit.addEventListener("blur", hide);
      s.append(hit);
    });
    target.append(s);
    // the same numbers as a table (for screen readers, and for colors too light to read)
    const foot = el("div", "chart-foot");
    const btn = el("button", "linkish", "Show as table"); btn.type = "button";
    const wrap = el("div", "chart-table"); wrap.hidden = true;
    const tbl = el("table"); const hr = el("tr"); hr.append(el("th", null, bucketS === 3600 ? "Hour" : "Day"));
    for (const sr of series) hr.append(el("th", "num", sr.label));
    if (series.length > 1) hr.append(el("th", "num", "Total"));
    const thead = el("thead"); thead.append(hr); const tb = el("tbody");
    buckets.forEach((t, i) => {
      if (!totals[i]) return;
      const tr = el("tr"); tr.append(el("td", null, labelOf(t, bucketS)));
      for (const sr of series) tr.append(el("td", "num", full(val(t, sr.key) || 0)));
      if (series.length > 1) tr.append(el("td", "num", full(totals[i])));
      tb.append(tr);
    });
    tbl.append(thead, tb); wrap.append(tbl);
    btn.onclick = () => { wrap.hidden = !wrap.hidden; btn.textContent = wrap.hidden ? "Show as table" : "Hide table"; };
    foot.append(btn);
    target.append(foot, wrap);
  }
  function labelOf(t, bucketS) {
    const d = new Date(t * 1000);
    return bucketS === 3600 ? d.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })
      : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  }
  function niceStep(max) {
    const raw = max / 4, mag = 10 ** Math.floor(Math.log10(raw || 1));
    for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * mag && (m * mag >= 1)) return Math.max(1, m * mag);
    return Math.max(1, 10 * mag);   // counts: never a fractional tick
  }
  function barPath(x, y, w, h, r) {
    // rounded data end (top), square at the baseline
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }
  /** Time buckets from `days` ago to now, at the viewer's midnight / hour. */
  function bucketList(days, bucketS) {
    const now = Date.now() / 1000;
    const end = Math.floor((now + TZ) / bucketS) * bucketS - TZ;
    const n = Math.round(days * 86400 / bucketS);
    return Array.from({ length: n }, (_, i) => end - (n - 1 - i) * bucketS);
  }

  /** Horizontal bars: rows [{key,label,parts:[{v,color,label}],sub}] */
  function barList(target, rows, { fmt = compact, onPick } = {}) {
    target.replaceChildren();
    if (!rows.length) return empty(target, "Nothing recorded in this period yet.");
    const max = Math.max(...rows.map((r) => r.parts.reduce((a, p) => a + p.v, 0))) || 1;
    const ul = el("ul", "bars");
    for (const r of rows) {
      const tot = r.parts.reduce((a, p) => a + p.v, 0);
      const li = el("li");
      const k = el("span", "k");
      if (r.color) { const key = el("span", "key"); key.style.background = r.color; k.append(key); }
      if (onPick && r.key) { const a = el("a", "who-link", r.label); a.href = "#"; a.onclick = (e) => { e.preventDefault(); onPick(r.key); }; k.append(a); }
      else k.append(document.createTextNode(r.label));
      const v = el("span", "v", fmt(tot)); v.title = full(tot);
      const track = el("div", "track");
      track.setAttribute("aria-hidden", "true");
      r.parts.filter((p) => p.v > 0).forEach((p) => {
        const f = el("span", "seg-fill"); f.style.width = `${(p.v / max) * 100}%`; f.style.background = p.color;
        f.addEventListener("pointermove", (e) => showTip(e, r.label, [{ color: p.color, label: p.label, value: full(p.v) }]));
        f.addEventListener("pointerleave", hideTip);
        track.append(f);
      });
      li.append(k, v, track);
      if (r.sub) li.append(el("span", "sub", r.sub));
      ul.append(li);
    }
    target.append(ul);
  }

  function tile(label, value, sub, { live, title, delta } = {}) {
    const t = el("div", "tile" + (live ? " live" : "") + (live && !Number(value) ? " zero" : ""));
    t.append(el("div", "label", label));
    const v = el("div", "value", typeof value === "number" ? compact(value) : value);
    if (title || typeof value === "number") v.title = title || full(value);
    t.append(v);
    if (sub || delta) {
      const s = el("div", "sub");
      if (delta) { const d = el("span", "delta " + delta.dir, delta.text); s.append(d, document.createTextNode(" ")); }
      if (sub) s.append(document.createTextNode(sub));
      t.append(s);
    }
    return t;
  }
  function deltaOf(now, prev, period) {
    if (!prev) return now ? null : null;
    const pct = Math.round(((now - prev) / prev) * 100);
    if (!isFinite(pct)) return null;
    return { dir: pct >= 0 ? "up" : "down", text: `${pct >= 0 ? "↑" : "↓"} ${Math.abs(pct)}%`, period };
  }
  const rangeName = () => ({ 1: "24 hours", 7: "7 days", 30: "30 days", 90: "90 days", 365: "year" })[state.days] || `${state.days} days`;

  // ------------------------------------------------------------ activity text
  const KIND = {
    "session.start": ["Signed in", (d) => [d.device, d.country, d.ip].filter(Boolean).join(" · ")],
    "chat.reply": ["Reply", (d) => {
      const bits = [];
      if (d.status && d.status !== "done") bits.push(d.status === "cancelled" ? "stopped" : `error: ${d.error || "failed"}`);
      if (d.completion) bits.push(`${compact(d.completion)} tokens written`);
      if (d.prompt) bits.push(`${compact(d.prompt)} read${d.cached ? ` (${Math.round((d.cached / d.prompt) * 100)}% cached)` : ""}`);
      if (d.seconds) bits.push(duration(d.seconds));
      if (d.tps) bits.push(`${d.tps} tok/s`);
      if (d.tools?.length) {
        const c = {}; d.tools.forEach((t) => { c[t] = (c[t] || 0) + 1; });
        bits.push(Object.entries(c).map(([k, n]) => (n > 1 ? `${k} ×${n}` : k)).join(", "));
      }
      if (d.profile) bits.push(`profile ${d.profile}`);
      return bits.join(" · ");
    }],
    "chat.stop": ["Stopped a reply"], "chat.delete": ["Deleted a chat"], "chat.delete_all": ["Deleted all chats"],
    "data.export": ["Downloaded all chats"], "settings.update": ["Changed settings"],
    "settings.civitai_key": ["Changed the Civitai key"],
    "memory.add": ["Saved a memory"], "memory.delete": ["Forgot memories"], "profile.delete": ["Deleted a profile"],
    "file.upload": ["Uploaded a file", (d) => [d.kind, d.size ? `${compact(d.size / 1024)} KB` : ""].filter(Boolean).join(" · ")],
    "image.queued": ["Queued images", (d) => [`${d.count} image${d.count === 1 ? "" : "s"}`, d.size, d.steps ? `${d.steps} steps` : "",
      d.source === "chat" ? "from chat" : ""].filter(Boolean).join(" · ")],
    "image.cancel": ["Cancelled an image"], "image.queue_clear": ["Cleared the image queue"],
    "image.lora_add": ["Added a LoRA"], "image.lora_delete": ["Removed a LoRA"], "image.delete": ["Deleted an image"],
    "code.session_new": ["Started a Code session"], "code.session_delete": ["Deleted a Code session"],
    "code.prompt": ["Sent a Code prompt"], "code.approval": ["Answered a Code approval"], "code.stop": ["Stopped Code"],
    "code.repo_clone": ["Cloned a repository"], "code.repo_remove": ["Removed a repository"],
    "code.plugin_remove": ["Removed a Code plugin"], "code.projects": ["Changed Code projects"],
  };
  function describe(a) {
    const k = KIND[a.kind];
    return { what: k ? k[0] : a.kind, detail: k && k[1] && a.detail ? k[1](a.detail) : "" };
  }
  function feedItems(target, items, { compactMode = false, append = false, lastDay = null } = {}) {
    if (!append) target.replaceChildren();
    let day = lastDay;
    for (const a of items) {
      const d = new Date(a.at * 1000).toDateString();
      if (!compactMode && d !== day) {
        day = d;
        const today = new Date().toDateString(), yest = new Date(Date.now() - 86400000).toDateString();
        target.append(el("li", "day", d === today ? "Today" : d === yest ? "Yesterday" :
          new Date(a.at * 1000).toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })));
      }
      const li = el("li");
      const tm = el("time", null, compactMode ? ago(a.at).replace(" ago", "") : clock(a.at));
      tm.dateTime = new Date(a.at * 1000).toISOString(); tm.title = new Date(a.at * 1000).toLocaleString();
      const { what, detail } = describe(a);
      const body = el("div");
      body.append(el("span", "what", what), document.createTextNode(" "), el("span", "who", who(a.owner)));
      li.append(tm, body);
      if (detail) li.append(el("div", "detail", detail));
      target.append(li);
    }
    if (!target.children.length) target.append(el("li", "empty", "No activity recorded yet."));
    return day;
  }

  // ------------------------------------------------------------ tables
  function table(target, cols, rows, { sortKey, onSort, onPick } = {}) {
    target.replaceChildren();
    if (!rows.length) return empty(target, "Nothing recorded yet.");
    const t = el("table"), thead = el("thead"), hr = el("tr"), tb = el("tbody");
    for (const c of cols) {
      const th = el("th", c.num ? "num" : null);
      if (c.sort && onSort) {
        const b = el("button", null, c.label); b.type = "button"; b.onclick = () => onSort(c.sort);
        th.append(b);
        if (sortKey && sortKey[0] === c.sort) th.setAttribute("aria-sort", sortKey[1] > 0 ? "ascending" : "descending");
      } else th.textContent = c.label;
      hr.append(th);
    }
    thead.append(hr);
    for (const r of rows) {
      const tr = el("tr");
      if (onPick) { tr.className = "pick"; tr.tabIndex = 0; tr.onclick = () => onPick(r); tr.onkeydown = (e) => { if (e.key === "Enter") onPick(r); }; }
      for (const c of cols) {
        const td = el("td", c.num ? "num" : null);
        const v = c.cell(r);
        if (v instanceof Node) td.append(v); else td.textContent = v ?? "—";
        tr.append(td);
      }
      tb.append(tr);
    }
    t.append(thead, tb);
    target.append(t);
  }
  function onlineCell(on, label) {
    const c = el("span", "cell-main");
    const d = el("span", "dot" + (on ? " on" : "")); c.append(d, document.createTextNode(label));
    return c;
  }

  // ------------------------------------------------------------ tabs
  async function loadOverview() {
    const o = await get("overview", { days: state.days });
    addAccounts(o.online.map((s) => s.owner));
    const u = o.usage, p = o.usage_prev;
    const replies = (o.kinds.find((k) => k.kind === "chat.reply") || {}).n || 0;
    const images = o.kinds.filter((k) => k.kind === "image.queued").reduce((a, k) => a + k.n, 0);
    const code = o.kinds.filter((k) => k.kind === "code.prompt").reduce((a, k) => a + k.n, 0);
    const w = o.work;
    const busy = w.replies.length + w.images.length + w.code.filter((c) => c.busy).length;
    $("tiles").replaceChildren(
      tile("Connected now", o.online_people, `${o.online.length} session${o.online.length === 1 ? "" : "s"}`, { live: true }),
      tile(`People, last ${rangeName()}`, o.people, `${o.people_total} ${o.people_total === 1 ? "account" : "accounts"} in all`),
      tile(`Tokens, last ${rangeName()}`, u.total, `vs previous ${rangeName()}`, { delta: deltaOf(u.total, p.total) }),
      tile("Tokens today", o.usage_today.total, `${compact(o.usage_today.completion)} written`),
      tile("Replies", replies, `last ${rangeName()}`),
      tile("Images queued", images, code ? `${compact(code)} Code prompts` : `last ${rangeName()}`),
    );
    // running now
    const work = $("work"); work.replaceChildren();
    const group = (title, items, row) => {
      const g = el("div", "work-group"); g.append(el("h3", null, `${title} · ${items.length}`));
      if (!items.length) { g.append(el("p", "empty", "None")); return g; }
      const ul = el("ul", "rows");
      for (const it of items) { const li = el("li"); const [main, side] = row(it); li.append(el("span", "main", main), el("span", "side", side)); ul.append(li); }
      g.append(ul); return g;
    };
    work.append(
      group("Replies being written", w.replies, (r) => [who(r.owner), `${compact(r.tokens)} tokens · ${duration(o.now - r.started)}${r.tools ? ` · ${r.tools} tools` : ""}`]),
      group("Images", w.images, (r) => [who(r.owner), r.status === "running" ? `step ${r.step} of ${r.steps}` : "queued"]),
      group("Code sessions open", w.code, (r) => [`${r.owner || "Opened before the last restart"} · ${r.project || "project"}`, r.pending ? `${r.pending} waiting for approval` : r.busy ? "working" : "idle"]),
    );
    if (!busy) work.prepend(el("p", "hint", "The model is idle."));
    // services
    const sv = $("services"); sv.replaceChildren();
    for (const s of o.services) {
      const li = el("li");
      const st = el("span", "state " + (s.ok ? "ok" : "down"));
      st.append(icon(s.ok ? "M5 12.5l4.5 4.5L19 7" : "M6 6l12 12M18 6L6 18"), document.createTextNode(s.ok ? "Up" : "Down"));
      const name = el("span", "name", s.name); name.append(el("span", "detail", s.detail || ""));
      li.append(st, name, el("span", "small-muted", s.ms != null && s.ok ? `${s.ms} ms` : ""));
      sv.append(li);
    }
    const dk = o.disk;
    $("disk").textContent = `Disk: ${dk.free_gb} GB free of ${dk.total_gb} GB · app data ${compact(dk.data_mb)} MB · image drive ${dk.image_free_gb} GB free.`;
    // online
    const ol = $("onlineList");
    if (!o.online.length) empty(ol, "Nobody has the app open right now.");
    else {
      const ul = el("ul", "rows");
      for (const s of o.online) {
        const li = el("li");
        const m = el("span", "main"); m.append(onlineCell(true, who(s.owner)));
        li.append(m, el("span", "side", [s.device, s.area, s.country].filter(Boolean).join(" · ")));
        ul.append(li);
      }
      ol.replaceChildren(ul);
    }
    feedItems($("recent"), o.recent, { compactMode: true });
  }

  async function loadUsage() {
    const d = await get("usage", { days: state.days, ...(state.owner ? { owner: state.owner } : {}) });
    addAccounts(d.by_owner.map((r) => r.key));
    const t = d.totals;
    const freshTotal = t.prompt - t.cached;
    $("usageTiles").replaceChildren(
      tile("All tokens", t.total, `${full(t.calls)} model call${t.calls === 1 ? "" : "s"}`),
      tile("Written", t.completion, "tokens the model generated"),
      tile("Read", t.prompt, t.prompt ? `${Math.round((t.cached / t.prompt) * 100)}% from cache` : "prompt tokens"),
      tile("Read, not cached", freshTotal, "prompt tokens processed"),
    );
    const m = state.measure;
    const measureOf = (r) => (m === "completion" ? r.completion : m === "fresh" ? (r.prompt - r.cached) : r.prompt + r.completion) || 0;
    $("usageChartTitle").textContent = { total: "All tokens", completion: "Tokens written", fresh: "Tokens read (not cached)" }[m]
      + (d.bucket === 3600 ? " per hour" : " per day");
    const map = new Map();
    for (const r of d.series) {
      const k = `${r.t}|${sourceOf(r.source)}`;
      map.set(k, (map.get(k) || 0) + measureOf(r));
    }
    const present = new Set(d.series.map((r) => sourceOf(r.source)));
    const series = SOURCES.filter((s) => present.has(s.key));
    columns($("usageChart"), { buckets: bucketList(state.days, d.bucket), series: series.length ? series : SOURCES.slice(0, 1),
      get: (tt, key) => map.get(`${tt}|${key}`), bucketS: d.bucket, unit: "Tokens" });
    const rowFor = (r, label, color) => ({
      key: r.key, label, color,
      parts: [{ v: r.prompt - r.cached, color: "var(--s1)", label: "read" }, { v: r.completion, color: "var(--s2)", label: "written" }]
        .map((p) => ({ ...p, v: Math.max(0, p.v || 0) })),
      sub: `${full(r.calls)} call${r.calls === 1 ? "" : "s"} · ${compact(r.completion)} written · ${compact(r.prompt)} read${r.prompt ? ` (${Math.round((r.cached / r.prompt) * 100)}% cached)` : ""}`,
    });
    const simple = (r, label, color) => ({ ...rowFor(r, label, color), parts: [{ v: (r.prompt || 0) + (r.completion || 0), color: color || "var(--s1)", label: "tokens" }] });
    barList($("byOwner"), d.by_owner.map((r) => simple(r, who(r.key))), { onPick: (o) => { setOwner(o); go("activity"); } });
    const bySrc = {};
    for (const r of d.by_source) {
      const k = sourceOf(r.key);
      const a = bySrc[k] || (bySrc[k] = { key: k, calls: 0, prompt: 0, cached: 0, completion: 0 });
      for (const f of ["calls", "prompt", "cached", "completion"]) a[f] += r[f] || 0;
    }
    barList($("bySource"), SOURCES.filter((s) => bySrc[s.key]).map((s) => simple(bySrc[s.key], s.label, s.color)));
    barList($("byModel"), d.by_model.map((r) => simple(r, r.key || "qwen4-35b-a3b")));
  }

  async function loadPeople() {
    const d = await get("users", { days: state.days });
    addAccounts(d.users.map((u) => u.owner));
    const [key, dir] = state.sort.people;
    const rows = d.users.slice().sort((a, b) => (key === "owner" ? String(a.owner).localeCompare(String(b.owner)) * dir
      : ((a[key] || 0) - (b[key] || 0)) * dir));
    table($("peopleTable"), [
      { label: "Account", sort: "owner", cell: (u) => onlineCell(u.online, u.owner) },
      { label: "Last seen", sort: "last_seen", cell: (u) => (u.online ? "Now" : ago(u.last_seen)) },
      { label: "First seen", sort: "first_seen", cell: (u) => (u.first_seen ? new Date(u.first_seen * 1000).toLocaleDateString() : "—") },
      { label: "Sessions", sort: "sessions", num: true, cell: (u) => full(u.sessions) },
      { label: "Replies", sort: "replies", num: true, cell: (u) => full(u.replies) },
      { label: "Images", sort: "images", num: true, cell: (u) => full(u.images) },
      { label: "Code", sort: "code", num: true, cell: (u) => full(u.code) },
      { label: "Tokens", sort: "tokens", num: true, cell: (u) => compact(u.tokens) },
      { label: "Requests", sort: "requests", num: true, cell: (u) => compact(u.requests) },
    ], rows, {
      sortKey: state.sort.people,
      onSort: (k) => { state.sort.people = [k, state.sort.people[0] === k ? -state.sort.people[1] : -1]; loadPeople(); },
      onPick: (u) => { setOwner(u.owner); go("activity"); },
    });
    const days = Math.min(state.days, 30);
    const byT = new Map(d.daily.map((r) => [r.t, r.people]));
    columns($("dailyChart"), { buckets: bucketList(days, 86400), series: [{ key: "p", label: "People", color: "var(--s1)" }],
      get: (t) => byT.get(t) || 0, fmt: full, unit: "People" });
    barList($("devices"), d.devices.map((r) => ({ key: null, label: r.device || "Unknown",
      parts: [{ v: r.sessions, color: "var(--s1)", label: "sessions" }], sub: `${r.people} ${r.people === 1 ? "person" : "people"}` })), { fmt: full });
  }

  async function loadSessions() {
    const d = await get("sessions", { ...(state.owner ? { owner: state.owner } : {}), ...(state.onlyOnline ? { active: 1 } : {}) });
    addAccounts(d.sessions.map((s) => s.owner));
    table($("sessionsTable"), [
      { label: "Account", cell: (s) => onlineCell(s.online, s.owner) },
      { label: "Device", cell: (s) => s.device || "—" },
      { label: "From", cell: (s) => { const c = el("span"); c.append(document.createTextNode(s.country || "")); if (s.ip) c.append(el("span", "small-muted mono", `${s.country ? " · " : ""}${s.ip}`)); return c; } },
      { label: "Last in", cell: (s) => s.area || "—" },
      { label: "Signed in", cell: (s) => dateTime(s.first_seen) },
      { label: "Last seen", cell: (s) => (s.online ? "Now" : ago(s.last_seen)) },
      { label: "Length", num: true, cell: (s) => duration(s.last_seen - s.first_seen) },
      { label: "Requests", num: true, cell: (s) => full(s.requests) },
    ], d.sessions);
  }

  let feedDay = null;
  async function loadActivity(more = false) {
    const d = await get("activity", { limit: 100, ...(state.owner ? { owner: state.owner } : {}), ...(state.kind ? { kind: state.kind } : {}),
      ...(more && state.feedBefore ? { before: state.feedBefore } : {}) });
    addAccounts(d.activity.map((a) => a.owner));
    const ks = $("kind");
    const have = new Set([...ks.options].map((o) => o.value));
    const groups = new Set(d.kinds.map((k) => k.kind.split(".")[0]));
    for (const g of groups) if (!have.has(g)) { const o = el("option", null, { chat: "Chat", session: "Sign-ins", image: "Images", code: "Code", file: "Uploads", settings: "Settings", memory: "Memory", profile: "Profiles", data: "Exports" }[g] || g); o.value = g; ks.append(o); }
    feedDay = feedItems($("feed"), d.activity, { append: more, lastDay: more ? feedDay : null });
    state.feedBefore = d.activity.length ? d.activity[d.activity.length - 1].id : null;
    $("moreFeed").hidden = d.activity.length < 100;
  }

  async function loadTelemetry() {
    const d = await get("telemetry", { days: state.days });
    const total = d.series.reduce((a, r) => a + r.n, 0);
    const errors = d.series.reduce((a, r) => a + (r.errors || 0), 0);
    const refused = d.series.reduce((a, r) => a + (r.refused || 0), 0);
    const timed = d.routes.filter((r) => r.avg_ms > 0);
    const avg = timed.reduce((a, r) => a + r.avg_ms * r.n, 0) / Math.max(1, timed.reduce((a, r) => a + r.n, 0));
    $("reqTiles").replaceChildren(
      tile("Requests", total, `last ${d.days === 1 ? "24 hours" : `${d.days} days`}`),
      tile("Server errors", errors, total ? `${((errors / total) * 100).toFixed(2)}% of requests` : ""),
      tile("Refused", refused, "4xx: not found, signed out, conflicts"),
      tile("Average time", `${Math.round(avg)} ms`, "per request, streams left out", { title: `${avg.toFixed(1)} ms` }),
    );
    const byT = new Map(d.series.map((r) => [r.t, r]));
    columns($("reqChart"), {
      buckets: bucketList(d.days, d.bucket),
      series: [{ key: "ok", label: "Answered", color: "var(--s1)" }, { key: "refused", label: "Refused (4xx)", color: "var(--warn)" },
        { key: "errors", label: "Server errors (5xx)", color: "var(--bad)" }],
      get: (t, k) => { const r = byT.get(t); if (!r) return 0; return k === "ok" ? r.n - (r.errors || 0) - (r.refused || 0) : r[k] || 0; },
      fmt: full, bucketS: d.bucket, unit: "Requests",
    });
    table($("routesTable"), [
      { label: "Route", cell: (r) => { const c = el("span"); c.append(el("span", "small-muted", `${r.method} `), el("code", null, r.route)); return c; } },
      { label: "Requests", num: true, cell: (r) => full(r.n) },
      { label: "4xx", num: true, cell: (r) => full(r.refused || 0) },
      { label: "5xx", num: true, cell: (r) => full(r.errors || 0) },
      { label: "Average", num: true, cell: (r) => (/\/(events|stream)$/.test(r.route) ? "stream" : msText(r.avg_ms || 0)) },
      { label: "p95", num: true, cell: (r) => (r.p95_ms > 0 ? msText(r.p95_ms) : "—") },
      { label: "Slowest", num: true, cell: (r) => (r.max_ms > 0 ? msText(r.max_ms) : "—") },
    ], d.routes);
  }

  const LOADERS = { overview: loadOverview, usage: loadUsage, people: loadPeople, sessions: loadSessions, activity: loadActivity, telemetry: loadTelemetry };

  // ------------------------------------------------------------ state & controls
  function addAccounts(list) {
    let added = false;
    for (const a of list) if (a && !state.accounts.has(a)) { state.accounts.add(a); added = true; }
    if (!added) return;
    const sel = $("account"), cur = sel.value;
    sel.replaceChildren(el("option", null, "All accounts")); sel.options[0].value = "";
    for (const a of [...state.accounts].sort()) { const o = el("option", null, a); o.value = a; sel.append(o); }
    sel.value = cur;
  }
  function setOwner(o) { state.owner = o || ""; addAccounts([o]); $("account").value = state.owner; }
  function go(tab) { if (location.hash !== `#${tab}`) location.hash = tab; else show(); }

  let busy = false, queued = false;
  async function refresh() {
    if (busy) { queued = true; return; }
    busy = true;
    const main = $("main");
    main.classList.add("loading");
    try {
      await LOADERS[state.tab]();
      $("updated").textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
    } catch (e) {
      $("updated").textContent = e.message;
    } finally {
      main.classList.remove("loading");
      busy = false;
      if (queued) { queued = false; refresh(); }
    }
  }
  function show() {
    const tab = (location.hash || "#overview").slice(1);
    state.tab = LOADERS[tab] ? tab : "overview";
    document.body.dataset.tab = state.tab;
    for (const a of document.querySelectorAll("#tabs a")) {
      if (a.dataset.tab === state.tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    for (const p of document.querySelectorAll(".tab")) p.hidden = p.dataset.panel !== state.tab;
    $("account").parentElement.hidden = state.tab === "overview" || state.tab === "people" || state.tab === "telemetry";
    state.feedBefore = null;
    refresh();
  }
  function seg(groupId, attr, cur, onPick) {
    const g = $(groupId);
    const paint = (v) => g.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset[attr] === String(v))));
    paint(cur);
    g.addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      paint(b.dataset[attr]); onPick(b.dataset[attr]);
    });
  }

  seg("range", "days", state.days, (v) => { state.days = Number(v); refresh(); });
  seg("measure", "m", state.measure, (v) => { state.measure = v; refresh(); });
  $("account").addEventListener("change", (e) => { state.owner = e.target.value; state.feedBefore = null; refresh(); });
  $("kind").addEventListener("change", (e) => { state.kind = e.target.value; state.feedBefore = null; refresh(); });
  $("onlyOnline").addEventListener("change", (e) => { state.onlyOnline = e.target.checked; refresh(); });
  $("live").addEventListener("change", (e) => { state.live = e.target.checked; });
  $("moreFeed").addEventListener("click", () => loadActivity(true).catch((e) => { $("updated").textContent = e.message; }));
  exportLink($("exportUsage"), "usage"); exportLink($("exportSessions"), "sessions");
  exportLink($("exportActivity"), "activity"); exportLink($("exportRequests"), "requests");
  window.addEventListener("hashchange", show);
  let lastW = innerWidth;
  window.addEventListener("resize", () => { if (Math.abs(innerWidth - lastW) > 40) { lastW = innerWidth; refresh(); } });
  setInterval(() => {
    // the activity log only refreshes at its newest page, so "Show older" isn't undone
    if (state.live && document.visibilityState === "visible" && !(state.tab === "activity" && $("feed").children.length > 101)) refresh();
  }, 15000);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && state.live) refresh(); });

  // theme: the account's Theme setting, like the app
  fetch("/api/settings", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((s) => {
    const t = s?.display?.theme;
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  }).catch(() => {});
  show();
})();
