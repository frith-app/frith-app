// The Diff drawer of Code mode: everything the open session changed in its folder, as a slide-over tile over
// #view-code (a sheet on phones). Opened from the Overview panel (static/panel-code.js), one file or all of them.
// Routes: GET /api/code/sessions/<sid>/diff, POST .../revert. Both are in shiel/code/code_diff.py (which also
// documents commit and merge; the panel's "Finish worktree" section calls those).
//
//   window.DiffView.open({ sid, project, path })   -> Promise   path: the file to show (omit: all changes)
//   window.DiffView.close()                         -> Promise
//   window.DiffView.available()                     false when the session's files live on the desktop app (the
//                                                   server can't see them: no diff, revert, commit or merge)
//   window.DiffView.sid                             the open session's id, or null
//
// The drawer shows git diff text through the same renderer as the transcript (window.CodeDiff, code.js): syntax
// highlighting, "show more" for long files, and a Unified | Split switch at 900px and wider. A change made here
// (revert) sends "shiel:diffchanged" so the panel reloads.
(() => {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const ICON_CLOSE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  const ICON_BACK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>';
  const ICON_REFRESH = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12a8 8 0 1 1-2.6-5.9M20 4v5h-5"/></svg>';
  const MODE_KEY = "shiel.diff.mode";
  const FILES_AT_FIRST = 8;
  const URL_ = (sid, a) => `/api/code/sessions/${encodeURIComponent(sid)}/${a}`;
  const isPhone = () => matchMedia("(max-width: 860px)").matches;
  const isWide = () => matchMedia("(min-width: 900px)").matches;
  const STATUS = { M: "Modified", A: "Added", D: "Deleted", "?": "New file", U: "Conflict" };

  let pane = null, ui = null, st = null, prevFocus = null, leaving = false, seq = 0;

  const available = () => !window.CodeRoute?.isLocal?.();
  const mode = () => (isWide() && localStorage.getItem(MODE_KEY) === "split" ? "split" : "unified");
  const busy = () => !!window.CodeView?.state?.().busy;
  const fmt = (n) => Number(n || 0).toLocaleString();

  function build() {
    pane = el("aside", "dview");
    pane.hidden = true;
    pane.setAttribute("aria-labelledby", "dviewTitle");
    pane.setAttribute("role", "dialog");
    pane.tabIndex = -1;
    const head = el("header", "dview-head");
    const close = el("button", "icon-btn dview-close"); close.type = "button";
    close.setAttribute("aria-label", "Close diff"); close.dataset.tooltip = "Close";
    close.innerHTML = ICON_CLOSE + ICON_BACK;
    const titles = el("div", "dview-titles");
    const title = el("h2", "dview-title"); title.id = "dviewTitle";
    const where = el("p", "dview-where");
    titles.append(title, where);
    const refresh = el("button", "icon-btn dview-refresh"); refresh.type = "button";
    refresh.setAttribute("aria-label", "Refresh diff"); refresh.dataset.tooltip = "Refresh";
    refresh.innerHTML = ICON_REFRESH;
    head.append(close, titles, refresh);

    const bar = el("div", "dview-bar");
    const all = el("button", "btn-quiet small dview-all", "All changes"); all.type = "button";
    const modes = el("div", "segmented dview-modes"); modes.setAttribute("role", "group"); modes.setAttribute("aria-label", "Layout");
    const uni = el("button", null, "Unified"); uni.type = "button";
    const spl = el("button", null, "Split"); spl.type = "button";
    modes.append(uni, spl);
    const revert = el("button", "btn-danger small dview-revert", "Revert file"); revert.type = "button";
    bar.append(all, modes, revert);

    const status = el("p", "dview-status"); status.setAttribute("role", "status"); status.hidden = true;
    const scroll = el("div", "dview-scroll");
    pane.append(head, bar, status, scroll);
    ui = { close, title, where, refresh, bar, all, modes, uni, spl, revert, status, scroll };

    close.onclick = () => close_();
    refresh.onclick = () => load();
    all.onclick = () => { if (st) { st.sel = null; paint(); } };
    uni.onclick = () => setMode("unified");
    spl.onclick = () => setMode("split");
    revert.onclick = () => revert_();
    // on the document: focus is nowhere in particular after a dialog or a repaint
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && st && !pane.hidden && !e.defaultPrevented && !document.querySelector("dialog[open]")) { e.preventDefault(); close_(); }
    });
    addEventListener("resize", () => { if (st && !pane.hidden) { paintBar(); if (hadSplit !== (mode() === "split")) paint(); } });
    // the session closed or changed: the drawer is about the old one
    addEventListener("shiel:codestate", (e) => {
      const d = e.detail || {};
      if (!st) return;
      if (d.sid !== st.sid) { close_(true); return; }
      if (st.wasBusy && !d.busy) load();       // the turn ended: show what it changed
      st.wasBusy = !!d.busy;
      paintBar();
    });
  }
  let hadSplit = false;

  function mount() {
    const host = document.getElementById("view-code");
    if (host && pane.parentElement !== host) host.append(pane);
  }

  function setMode(m) {
    try { localStorage.setItem(MODE_KEY, m); } catch {}
    paint();
  }

  function note(msg, error) {
    ui.status.textContent = msg || "";
    ui.status.hidden = !msg;
    ui.status.classList.toggle("error", !!error);
  }

  async function load() {
    if (!st) return;
    const mine = st, n = ++seq;
    ui.refresh.disabled = true;
    try {
      const data = await window.Api.req("GET", `${URL_(mine.sid, "diff")}?project=${encodeURIComponent(mine.project || "")}`);
      if (st !== mine || n !== seq) return;
      mine.data = data; mine.error = null;
      if (mine.sel && !data.files.some((f) => f.path === mine.sel)) mine.sel = null;
    } catch (e) {
      if (st !== mine || n !== seq) return;
      mine.error = e.message || "Couldn't load the changes.";
    }
    ui.refresh.disabled = false;
    paint();
  }

  const file = () => st?.data?.files.find((f) => f.path === st.sel) || null;

  function paintBar() {
    if (!st) return;
    const f = file();
    ui.all.hidden = !st.sel;
    ui.modes.hidden = !isWide();
    const split = mode() === "split";
    ui.uni.setAttribute("aria-pressed", String(!split));
    ui.spl.setAttribute("aria-pressed", String(split));
    window.Segmented?.sync?.(ui.modes);
    ui.revert.hidden = !f || !f.dirty;
    const agentBusy = busy();
    ui.revert.disabled = agentBusy;
    ui.revert.textContent = f && f.status === "?" ? "Delete file" : "Revert file";
    if (f && f.dirty && agentBusy) ui.revert.setAttribute("aria-description", "Available when the agent has finished.");
    else ui.revert.removeAttribute("aria-description");
  }

  function paint() {
    if (!st) return;
    hadSplit = mode() === "split";
    const data = st.data, f = file();
    ui.title.textContent = st.sel ? st.sel : "All changes";
    ui.title.classList.toggle("mono", !!st.sel);
    ui.where.replaceChildren();
    if (data) {
      const files = st.sel ? [f].filter(Boolean) : data.files;
      const a = files.reduce((s, x) => s + (x.added || 0), 0), r = files.reduce((s, x) => s + (x.removed || 0), 0);
      if (!st.sel) ui.where.append(el("span", null, `${fmt(data.count)} file${data.count === 1 ? "" : "s"}`));
      else if (f) ui.where.append(el("span", null, STATUS[f.status] || "Modified"));
      ui.where.append(el("span", "dview-add", `+${fmt(a)}`), el("span", "dview-del", `−${fmt(r)}`));
      if (data.environment === "worktree" && data.base_branch) ui.where.append(el("span", null, `against ${data.base_branch}`));
    }
    paintBar();
    note(st.error, true);
    const body = [];
    if (!data && !st.error) body.push(el("p", "dview-empty", "Loading changes"));
    else if (data) {
      if (!data.files.length) body.push(el("p", "dview-empty", "No changes in this folder."));
      else if (st.sel) body.push(fileView(f));
      else body.push(...allView(data));
      if (data.truncated) body.push(el("p", "dview-note", `Only the first ${data.files.length} of ${fmt(data.count)} files are listed.`));
    }
    const top = ui.scroll.scrollTop;
    ui.scroll.replaceChildren(...body);
    ui.scroll.scrollTop = st.keepTop ? top : 0;
    st.keepTop = false;
  }

  function fileView(f) {
    const box = el("section", "dview-file");
    if (!f) return box;
    box.setAttribute("aria-label", f.path);
    if (f.binary) { box.append(el("p", "dview-note", "Binary file. No preview.")); return box; }
    const parsed = f.diff ? window.CodeDiff?.parse?.(f.diff) || [] : [];
    if (!parsed.length) box.append(el("p", "dview-note", f.status === "D" ? "File deleted." : "No line changes. The file's mode or an empty file changed."));
    for (const p of parsed) box.append(window.CodeDiff.block(p, f.path, { split: mode() === "split", key: `drawer:${f.path}:${mode()}` }));
    if (f.truncated) box.append(el("p", "dview-note", "This file's diff is cut here. Open it in a terminal or editor to see the rest."));
    return box;
  }

  function indexRow(f) {
    const b = el("button", "dview-row"); b.type = "button";
    b.setAttribute("aria-label", `${f.path}, ${STATUS[f.status] || "modified"}`);
    const s = el("span", "dview-st s-" + (f.status === "?" ? "q" : f.status), f.status);
    s.setAttribute("aria-hidden", "true");
    const i = f.path.lastIndexOf("/");
    const p = el("span", "dview-fpath");
    p.append(el("span", "dview-fname", i >= 0 ? f.path.slice(i + 1) : f.path));
    if (i >= 0) p.append(el("span", "dview-fdir", f.path.slice(0, i + 1)));
    const c = el("span", "dview-count");
    if (f.added) c.append(el("span", "dview-add", `+${fmt(f.added)}`));
    if (f.removed) c.append(el("span", "dview-del", `−${fmt(f.removed)}`));
    b.append(s, p, c);
    b.onclick = () => { st.sel = f.path; paint(); };
    const li = el("li"); li.append(b);
    return li;
  }

  // every file: an index to pick one from, then the first few files in full (a long list would build thousands of rows)
  function allView(data) {
    const out = [];
    const ul = el("ul", "dview-index");
    ul.append(...data.files.map(indexRow));
    out.push(ul);
    const wrap = el("div", "dview-all-files");
    const shown = st.shown || FILES_AT_FIRST;
    for (const f of data.files.slice(0, shown)) {
      const sec = fileView(f);
      if (f.binary || !sec.querySelector(".code-diff")) { const h = el("h3", "dview-fh", f.path); sec.prepend(h); }
      wrap.append(sec);
    }
    out.push(wrap);
    if (data.files.length > shown) {
      const more = el("button", "btn-quiet small dview-more", `Show next ${Math.min(FILES_AT_FIRST, data.files.length - shown)} of ${fmt(data.files.length - shown)} files`);
      more.type = "button";
      more.onclick = () => { st.shown = shown + FILES_AT_FIRST; st.keepTop = true; paint(); };
      out.push(more);
    }
    return out;
  }

  async function revert_() {
    const f = file();
    if (!st || !f || !f.dirty || busy()) return;
    const del = f.status === "?";
    const ok = await window.Dialog.confirm(del
      ? `This deletes ${f.path}, which isn't in git yet. It can't be undone.`
      : `This discards the uncommitted changes in ${f.path} and restores it from the last commit. It can't be undone.`,
      { title: del ? "Delete file" : "Revert file", ok: del ? "Delete" : "Revert", danger: true });
    if (!ok || !st) return;
    const mine = st;
    ui.revert.disabled = true;
    try {
      await window.Api.req("POST", URL_(mine.sid, "revert"), { path: f.path, project: mine.project });
      window.appShell?.toast?.(del ? "File deleted." : "File reverted.");
      dispatchEvent(new CustomEvent("shiel:diffchanged", { detail: { sid: mine.sid } }));
      if (st === mine) { mine.sel = null; await load(); }
    } catch (e) {
      if (st === mine) { note(e.message || "Couldn't revert that file.", true); paintBar(); }
    }
  }

  async function open({ sid, project, path } = {}) {
    if (!sid || !available()) return;
    if (!pane) build();
    mount();
    if (st && st.sid !== sid) st = null;
    const fresh = !st;
    st = st || { sid, project, data: null, error: null, sel: null, wasBusy: busy() };
    st.project = project || st.project;
    st.sel = path || null;
    if (fresh || pane.hidden || leaving) {
      prevFocus = document.activeElement;
      leaving = false;
      pane.hidden = false;
      pane.classList.toggle("dview-phone", isPhone());
      if (window.Anim) window.Anim.enter(pane, isPhone() ? "sheet" : "slideX", { dir: "right" });
      requestAnimationFrame(() => pane.focus({ preventScroll: true }));
    }
    paint();
    await load();
  }

  function close_(quick) {
    if (!pane || pane.hidden || !st) { st = null; return Promise.resolve(); }
    st = null; seq++;
    leaving = true;
    const done = () => { if (leaving) { pane.hidden = true; leaving = false; } };
    try { if (!quick && prevFocus?.isConnected) prevFocus.focus({ preventScroll: true }); } catch {}
    prevFocus = null;
    if (window.Anim) return window.Anim.leave(pane, isPhone() ? "sheet" : "slideX", { then: () => { pane.style.visibility = ""; done(); } });
    done();
    return Promise.resolve();
  }

  window.DiffView = { open, close: () => close_(), available, get sid() { return st?.sid || null; } };
})();
