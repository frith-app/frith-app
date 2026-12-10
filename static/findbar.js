/* Find in conversation (desktop app only: the browser has its own Cmd+F).

     FindBar.open()    show the bar and focus its field (the native Find menu item calls this)
     FindBar.close()   hide it, clear the highlights, return focus to where it was
     FindBar.isOpen

   Cmd+F (macOS) / Ctrl+F (others) opens it while <body> has the `shiel-desktop` class (checked at keydown, the
   desktop script adds the class after this one loads). It searches the visible conversation of the active mode:
   the chat thread in Chat, the transcript in Code; Image and the other pages have nothing to search.
   Case-insensitive; a match lies within one text node (a hit split by inline markup, like half of it bold,
   is not found). Highlights use the CSS Custom Highlight API (find-all, find-current); without it the current
   match is selected instead. The search re-runs, throttled, while the thread changes (a streaming reply), and
   keeps the current match where it can. It closes on a mode or route change. */
(() => {
  "use strict";
  const DEBOUNCE = 120, THROTTLE = 250, LIMIT = 5000;
  const HAS_HL = typeof CSS !== "undefined" && !!CSS.highlights && typeof Highlight === "function";
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

  const ICON = {
    up: '<path d="M6 15l6-6 6 6"/>',
    down: '<path d="M6 9l6 6 6-6"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
  };
  const svg = (p) => `<svg viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;
  function btn(label, tip, path) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "icon-btn"; b.setAttribute("aria-label", label); b.dataset.tooltip = tip;
    b.innerHTML = svg(path);
    // keep the field focused (and the phone keyboard up) while pressing a button; the action runs on click
    b.addEventListener("mousedown", (e) => e.preventDefault());
    return b;
  }

  let bar = null, input, count, prevB, nextB, closeB;
  let opened = false, returnTo = null, mode = "";
  let matches = [], cur = -1, query = "";
  let observer = null, observed = null, debounceT = 0, throttleT = 0, lastRun = 0;

  function build() {
    bar = document.createElement("div");
    bar.className = "findbar"; bar.hidden = true;
    bar.setAttribute("role", "search"); bar.setAttribute("aria-label", "Find in conversation");
    input = document.createElement("input");
    input.type = "text"; input.className = "findbar-input"; input.placeholder = "Find";
    input.setAttribute("aria-label", "Find in conversation");
    input.autocomplete = "off"; input.spellcheck = false; input.autocapitalize = "off"; input.enterKeyHint = "search";
    count = document.createElement("span");
    count.className = "findbar-count"; count.setAttribute("aria-live", "polite"); count.setAttribute("role", "status");
    prevB = btn("Previous match", "Previous", ICON.up);
    nextB = btn("Next match", "Next", ICON.down);
    closeB = btn("Close find", "Close", ICON.close);
    bar.append(input, count, prevB, nextB, closeB);
    input.addEventListener("input", () => { clearTimeout(debounceT); debounceT = setTimeout(() => run({ reset: true }), DEBOUNCE); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); clearTimeout(debounceT); if (input.value !== query) run({ reset: true }); else step(e.shiftKey ? -1 : 1); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    });
    prevB.addEventListener("click", () => step(-1));
    nextB.addEventListener("click", () => step(1));
    closeB.addEventListener("click", () => close());
    (document.querySelector(".main") || document.body).append(bar);
  }

  // ------------------------------------------------------------------ what to search
  function container() {
    const m = window.appShell?.mode || document.body.dataset.mode;
    const c = m === "chat" ? document.querySelector("#view-chat #messages")
      : m === "code" ? document.querySelector("#view-code .column") : null;
    return c && c.closest(".view") && !c.closest(".view").hidden ? c : null;
  }

  function collect(root, q) {
    const out = [], needle = q.toLowerCase();
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        const p = n.parentElement;
        if (!p || !n.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        if (p.closest("script, style, [hidden], [inert], .findbar")) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    for (let n; (n = w.nextNode()) && out.length < LIMIT;) {
      const t = n.nodeValue.toLowerCase();
      for (let i = t.indexOf(needle); i !== -1 && out.length < LIMIT; i = t.indexOf(needle, i + needle.length)) {
        const r = document.createRange();
        r.setStart(n, i); r.setEnd(n, i + needle.length);
        if (r.getClientRects().length) out.push(r);   // text in a closed <details> or display:none has no box
      }
    }
    return out;
  }

  // ------------------------------------------------------------------ search
  function run({ reset = false } = {}) {
    clearTimeout(throttleT); lastRun = performance.now();
    query = input.value;
    const root = container();
    if (!root || !query.trim()) { matches = []; cur = -1; paint(); return; }
    const keep = !reset && cur >= 0 ? matches[cur] : null;
    const next = collect(root, query);
    let idx = -1;
    if (keep) idx = next.findIndex((r) => r.startContainer === keep.startContainer && r.startOffset === keep.startOffset);
    if (idx < 0) idx = next.length ? (keep ? Math.min(cur, next.length - 1) : 0) : -1;
    matches = next; cur = idx;
    paint();
    if (reset || idx !== -1 && !keep) show();
  }

  function step(d) {
    if (!matches.length) { if (input.value.trim()) run({ reset: true }); return; }
    cur = (cur + d + matches.length) % matches.length;
    paint(); show();
  }

  function paint() {
    count.textContent = !query.trim() ? "" : matches.length ? `${cur + 1} of ${matches.length}` : "No results";
    bar.classList.toggle("none", !!query.trim() && !matches.length);
    prevB.disabled = nextB.disabled = !matches.length;
    if (HAS_HL) {
      if (matches.length) {
        CSS.highlights.set("find-all", new Highlight(...matches));
        CSS.highlights.set("find-current", new Highlight(matches[cur]));
      } else clearHighlights();
    }
  }

  function clearHighlights() {
    if (HAS_HL) { CSS.highlights.delete("find-all"); CSS.highlights.delete("find-current"); }
  }

  function show() {
    const r = matches[cur];
    if (!r) return;
    const el = r.startContainer.parentElement;
    if (el) el.scrollIntoView({ block: "center", inline: "nearest", behavior: "auto" });
    if (!HAS_HL) { const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  }

  // ------------------------------------------------------------------ watching the thread
  function watch() {
    const root = container();
    if (root === observed) return;
    observer?.disconnect(); observed = root;
    if (!root) return;
    observer = new MutationObserver(() => {
      if (throttleT) return;
      const wait = Math.max(0, THROTTLE - (performance.now() - lastRun));
      throttleT = setTimeout(() => { throttleT = 0; if (opened) run(); }, wait);
    });
    observer.observe(root, { childList: true, subtree: true, characterData: true });
  }

  // ------------------------------------------------------------------ open / close
  function position() {
    // under the thread's title strip when it has one, so the bar never covers its buttons
    const main = bar.parentElement, root = container();
    const head = root?.closest(".thread")?.querySelector(".chat-title:not([hidden])");
    const top = head ? Math.max(0, head.getBoundingClientRect().bottom - main.getBoundingClientRect().top) : 0;
    bar.style.setProperty("--find-top", top + "px");
  }

  function open() {
    if (!container()) return false;
    if (!bar) build();
    if (opened) { input.focus(); input.select(); return true; }
    opened = true; mode = window.appShell?.mode || "";
    const a = document.activeElement;
    returnTo = a && a !== document.body && !bar.contains(a) ? a : null;
    position();
    bar.hidden = false;
    window.Anim?.enter(bar, "pop");
    watch();
    input.focus(); input.select();
    if (input.value.trim()) run({ reset: true });
    return true;
  }

  function close() {
    if (!opened) return;
    opened = false; clearTimeout(debounceT); clearTimeout(throttleT); throttleT = 0;
    observer?.disconnect(); observed = null;
    matches = []; cur = -1; clearHighlights();
    if (!HAS_HL) getSelection().removeAllRanges();
    const back = returnTo; returnTo = null;
    if (back && document.contains(back)) back.focus({ preventScroll: true });
    else if (bar.contains(document.activeElement)) document.activeElement.blur();
    if (window.Anim) window.Anim.leave(bar, "pop", { then: () => { if (!opened) bar.hidden = true; } });
    else bar.hidden = true;
  }

  // ------------------------------------------------------------------ wiring
  document.addEventListener("keydown", (e) => {
    if (e.key.toLowerCase() !== "f" || e.isComposing || e.defaultPrevented) return;
    if (!document.body.classList.contains("shiel-desktop")) return;
    if (!(mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey) || e.shiftKey || e.altKey) return;
    if (e.target instanceof Element && e.target.closest(".xterm")) return;
    if (document.querySelector("dialog[open]")) return;
    if (!open()) return;   // nothing to search here: leave the key alone
    e.preventDefault();
  });
  const away = () => { if (opened) close(); };
  addEventListener("hashchange", away);
  document.addEventListener("click", (e) => {
    // a mode switch or another conversation: the thread being searched is gone
    if (opened && e.target instanceof Element && e.target.closest(".modes [data-mode], .chat-item, #newChatTop, #newChatSide")) setTimeout(away, 0);
  }, true);
  addEventListener("resize", () => { if (opened) position(); });

  window.FindBar = { open: () => open(), close: () => close(), get isOpen() { return opened; } };
})();
