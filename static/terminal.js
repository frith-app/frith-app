// Desktop-only interactive terminal. All process operations use the desktop gateway;
// server project paths are never used as local working directories.
(() => {
  "use strict";
  let root, env, terminalPane, tabs, term, fit, id, cursor = 0, timer, folder = "", decoder, resizeObserver;
  let inputQueue = Promise.resolve(), pendingDraft = null;
  const encoder = new TextEncoder();
  const $el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const button = (text, fn) => { const b = $el("button", "btn small", text); b.type = "button"; b.addEventListener("click", fn); return b; };
  async function api(path, body) {
    const options = { method: body === undefined ? "GET" : "POST", cache: "no-store", headers: { "X-Shiel-Terminal": "1" } };
    if (body !== undefined) { options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(body); }
    const response = await fetch(`/_desktop/terminal/${path}`, options);
    let data; try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) throw new Error(data.error || `Terminal request failed (${response.status})`);
    return data;
  }
  function script(src) {
    return new Promise((resolve, reject) => { const n = document.createElement("script"); n.src = src; n.onload = resolve; n.onerror = () => reject(new Error("Could not load the terminal")); document.head.append(n); });
  }
  let libraries;
  function loadLibraries() {
    return libraries ||= script("vendor/xterm-6.0.0/lib/xterm.js").then(() => script("vendor/xterm-fit-0.11.0/lib/addon-fit.js"));
  }
  function status(text) { root.querySelector(".local-term-status").textContent = text; }
  function selected(which) {
    env.hidden = which !== "environment"; terminalPane.hidden = which !== "terminal";
    tabs.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === which)));
    if (which === "terminal") requestAnimationFrame(resize);
  }
  function resize() {
    if (!fit || terminalPane.hidden || !terminalPane.isConnected) return;
    try { fit.fit(); if (id) api("resize", { id, cols: term.cols, rows: term.rows }).catch((e) => status(e.message)); } catch {}
  }
  async function poll(session) {
    if (id !== session) return;
    try {
      const r = await api(`output?id=${encodeURIComponent(session)}&from=${cursor}`);
      if (id !== session) return;
      cursor = r.next;
      if (r.truncated) { decoder = new TextDecoder(); term.write("\r\n[Earlier output was discarded]\r\n"); }
      if (r.data?.length) term.write(decoder.decode(new Uint8Array(r.data), { stream: true }));
      if (r.exited) { term.write(decoder.decode()); id = null; status("Terminal exited"); return; }
      timer = setTimeout(() => poll(session), 150);
    } catch (e) { if (id === session) { id = null; status(e.message); } }
  }
  function write(data) {
    if (!id || !data) return;
    const session = id, bytes = Array.from(encoder.encode(data));
    inputQueue = inputQueue.then(() => api("input", { id: session, data: bytes })).catch((e) => status(e.message));
  }
  async function start() {
    if (id) { term?.focus(); return; }
    const startButton = root.querySelector(".local-term-start"); startButton.disabled = true;
    try {
      await loadLibraries();
      if (!term) {
        term = new window.Terminal({ cursorBlink: true, fontFamily: "monospace", scrollback: 5000, convertEol: false });
        fit = new window.FitAddon.FitAddon(); term.loadAddon(fit); term.open(root.querySelector(".local-term-screen"));
        term.onData(write);
        resizeObserver = new ResizeObserver(resize); resizeObserver.observe(root.querySelector(".local-term-screen"));
      }
      resize(); term.reset(); decoder = new TextDecoder(); cursor = 0;
      const r = await api("start", { ...(folder ? { cwd: folder } : {}), cols: term.cols, rows: term.rows });
      id = r.id; status(folder ? `Local terminal: ${folder}` : "Local terminal: home folder"); poll(id); term.focus();
    } catch (e) { status(e.message); }
    finally { startButton.disabled = false; }
  }
  async function stop() {
    if (!id) return;
    const session = id; id = null; clearTimeout(timer);
    try { await api("close", { id: session }); status("Terminal closed"); } catch (e) { status(e.message); }
  }
  async function chooseFolder() {
    try {
      const r = await fetch("/_desktop/pick-folder", { method: "POST", cache: "no-store" });
      const data = await r.json(); if (!r.ok) throw new Error(data.error || "Could not choose folder");
      if (data.path) { folder = data.path; status(`Next terminal starts in ${folder}`); }
    } catch (e) { status(e.message); }
  }
  function mount(body) {
    root = $el("div", "local-term-wrap"); tabs = $el("div", "segmented local-term-tabs");
    const environmentButton = button("Environment", () => selected("environment")); environmentButton.dataset.view = "environment";
    const terminalButton = button("Terminal", () => selected("terminal")); terminalButton.dataset.view = "terminal";
    tabs.append(environmentButton, terminalButton); env = $el("div", "local-term-environment");
    terminalPane = $el("section", "local-term-panel"); terminalPane.setAttribute("aria-label", "Local terminal");
    const actions = $el("div", "local-term-actions");
    const startButton = button("Start terminal", start); startButton.classList.add("local-term-start");
    actions.append(startButton, button("Choose folder", chooseFolder), button("Close terminal", stop));
    const info = $el("p", "local-term-status", "Runs on this computer, starting in your home folder"); info.setAttribute("role", "status");
    const screen = $el("div", "local-term-screen"); screen.setAttribute("aria-label", "Terminal output");
    const draft = $el("textarea", "input local-term-draft"); draft.placeholder = "Review a command here"; draft.setAttribute("aria-label", "Command to run");
    const run = button("Run command", () => { if (!id) { status("Start the terminal before running a command"); return; } if (draft.value.trim()) { write(cleanCommand(draft.value).replace(/\n/g, "\r") + "\r"); draft.value = ""; term.focus(); } });
    terminalPane.append(actions, info, screen, draft, run); root.append(tabs, env, terminalPane); body.append(root); selected("environment");
    if (pendingDraft !== null) { const text = pendingDraft; pendingDraft = null; requestAnimationFrame(() => stage(text)); }
    return env;
  }
  // Never pass terminal control sequences from a model response as keyboard input.
  function cleanCommand(text) { return String(text).replace(/\r\n?/g, "\n").replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g, ""); }
  function stage(text) {
    text = cleanCommand(text);
    window.SidePanel?.open();
    if (!root) { pendingDraft = text; return; }
    selected("terminal"); const draft = root.querySelector(".local-term-draft"); draft.value = text; draft.focus();
  }
  window.LocalTerminal = { mount, show() { if (root && !terminalPane.hidden) requestAnimationFrame(resize); }, hide() {}, stage };

  // Code blocks are dynamically rendered and re-rendered during streaming.
  function addActions() {
    if (!document.body.classList.contains("shiel-desktop")) return;
    document.querySelectorAll("#view-code .body .code").forEach((block) => {
      const lang = block.querySelector(".code-lang")?.textContent?.trim().toLowerCase();
      if (!["sh", "shell", "bash", "zsh", "powershell", "pwsh", "cmd"].includes(lang) || block.querySelector("[data-local-terminal]")) return;
      const b = document.createElement("button"); b.type = "button"; b.dataset.localTerminal = ""; b.dataset.tooltip = "Open terminal"; b.setAttribute("aria-label", "Review command in local terminal");
      b.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6l6 6-6 6M13 18h7" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/></svg>';
      b.addEventListener("click", () => stage(block.querySelector("pre code")?.textContent || ""));
      block.querySelector(".code-head")?.append(b);
    });
  }
  addEventListener("DOMContentLoaded", () => {
    let scheduled = false;
    new MutationObserver(() => { if (!scheduled) { scheduled = true; requestAnimationFrame(() => { scheduled = false; addActions(); }); } }).observe(document.querySelector("#view-code"), { childList: true, subtree: true });
    addActions();
  }, { once: true });
})();
