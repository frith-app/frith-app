// What's running, waiting for you or newly finished, across chats, Code sessions and Image mode
// (window.Activity), and push notifications on this device (window.Push).
//
// Activity follows the server with a long poll (GET /api/activity?v=N) while the page is visible.
// Pages say which item they show (Activity.view); a finished item counts as seen once it is shown
// in a visible page, on any device. Presence: while the page is in use (visible, focused, touched
// in the last two minutes) it tells the server, which then holds back pushes.
(() => {
  "use strict";

  // ------------------------------------------------------------ activity
  const items = new Map();
  const viewing = { chat: null, code: null, image: "image" };
  const listeners = new Set();
  let v = -1, ctl = null, wake = null;

  const device = (() => {
    let id = localStorage.getItem("qwen.device");
    if (!id) { id = Math.random().toString(36).slice(2, 12); localStorage.setItem("qwen.device", id); }
    return id;
  })();

  const visible = () => document.visibilityState === "visible";
  const currentMode = () => (document.body.dataset.page === "settings" ? null : document.body.dataset.mode || "chat");
  const kindOf = (key) => String(key).split(":")[0];

  // "waiting" | "running" | "done" | "error" (finished, not seen yet) | null
  function mark(key) {
    const it = items.get(key);
    if (!it) return null;
    if (it.state === "running" || it.state === "waiting") return it.state;
    return it.seen ? null : it.state;
  }

  function summary(kind, { except } = {}) {
    let best = null;
    const rank = { waiting: 3, error: 2, done: 2, running: 1 };
    for (const it of items.values()) {
      if (kindOf(it.key) !== kind || it.key === except) continue;
      const m = mark(it.key);
      if (m && (!best || rank[m] > rank[best])) best = m;
    }
    return best;
  }

  function apply(list) {
    items.clear();
    for (const it of list || []) items.set(it.key, it);
    seeViewed();
    emit();
  }

  function isViewed(key) {
    const m = currentMode();
    return !!m && viewing[m] === key;
  }

  function seeViewed() {
    if (!visible()) return;
    const key = viewing[currentMode()];
    const it = key && items.get(key);
    if (!it || it.seen || (it.state !== "done" && it.state !== "error")) return;
    it.seen = true;
    window.Api.req("POST", "/api/activity/seen", { key }).catch(() => {});
  }

  function emit() {
    paintTabs();
    paintBadge();
    paintNotices();
    for (const fn of listeners) { try { fn(); } catch (e) { console.warn(e); } }
  }

  function paintTabs() {
    const mode = currentMode();
    for (const b of document.querySelectorAll(".modes [data-mode]")) {
      const m = b.dataset.mode === mode ? null : summary(b.dataset.mode);
      setDot(b, m, { chat: "chat", code: "Code session", image: "render" }[b.dataset.mode] || b.dataset.mode);
    }
    // narrow screens: the list is behind the menu button
    const open = document.getElementById("openDrawer");
    if (open && mode) setDot(open, summary(mode, { except: viewing[mode] }), mode === "code" ? "Code session" : "chat");
  }

  const LABEL = { waiting: "needs your OK", running: "is working", done: "has finished", error: "stopped with an error" };
  function setDot(host, m, what) {
    let dot = host.querySelector(":scope > .act-dot");
    if (!m) { dot?.remove(); return; }
    if (!dot) { dot = document.createElement("span"); dot.className = "act-dot"; host.append(dot); }
    dot.dataset.state = m;
    dot.title = `A ${what} ${LABEL[m]}`;
    dot.setAttribute("aria-label", dot.title);
    dot.setAttribute("role", "img");
  }

  function paintBadge() {
    if (!("setAppBadge" in navigator)) return;
    let n = 0;
    for (const it of items.values()) if (it.state === "waiting" || ((it.state === "done" || it.state === "error") && !it.seen)) n++;
    (n ? navigator.setAppBadge(n) : navigator.clearAppBadge()).catch(() => {});
  }

  // ------------------------------------------------------------ notices
  // A card for each Code session waiting for an OK that isn't on screen: at the bottom of the sidebar
  // where there is one, else under the top bar. It goes once the session is answered or opened, or
  // when closed; closing hides that one request, not the next one.
  const SHUT = "qwen.notices.shut";
  const shut = new Set((() => { try { return JSON.parse(sessionStorage.getItem(SHUT)) || []; } catch { return []; } })());
  const shutId = (it) => `${it.key}@${it.at || 0}`;
  const wide = matchMedia("(min-width: 861px)");
  let box = null;

  const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
  const go = (it) => { nav((it.url || "/").replace(/^\/?/, "")); window.appShell?.closeDrawer?.(); };

  function noticeHost() {
    const drawer = document.getElementById("drawer");
    // the sidebar, when it's on screen as a column (narrow screens slide it away; Image mode hides it)
    if (wide.matches && drawer && getComputedStyle(drawer).display !== "none") return drawer;
    return document.body;
  }

  function place() {
    if (!box) return;
    const host = noticeHost();
    const docked = host !== document.body;
    if (docked) {
      const foot = host.querySelector(":scope > .account");
      if (box.parentNode !== host || box.nextElementSibling !== foot) host.insertBefore(box, foot);
    } else if (box.parentNode !== document.body) document.body.append(box);
    box.classList.toggle("docked", docked);
    if (!docked) {
      const bar = document.querySelector(".topbar");
      const bottom = bar && bar.offsetParent ? bar.getBoundingClientRect().bottom : 0;
      box.style.setProperty("--notice-top", `${Math.max(0, Math.round(bottom))}px`);
    }
  }

  function noticeCard(it) {
    const card = document.createElement("div");
    card.className = "notice";
    card.dataset.key = it.key;
    const title = it.title || "A Code session";
    const ask = String(it.body || "").replace(/^Needs your OK\.\s*/, "");
    const open = document.createElement("button");
    open.type = "button";
    open.className = "notice-go";
    open.innerHTML = svg("M7 17L17 7M9 7h8v8");
    open.setAttribute("aria-label", `Open ${title}`);
    open.title = "Open";
    const text = document.createElement("p");
    text.className = "notice-text";
    const strong = document.createElement("strong");
    strong.textContent = title;
    text.append(strong, " needs your OK");
    if (ask) { const s = document.createElement("span"); s.className = "notice-ask"; s.textContent = ask; text.append(s); }
    const x = document.createElement("button");
    x.type = "button";
    x.className = "notice-x";
    x.innerHTML = svg("M6 6l12 12M18 6L6 18");
    x.setAttribute("aria-label", "Close this notice");
    let dragged = false;
    const open_ = () => { if (!dragged) go(items.get(card.dataset.key) || it); };
    open.addEventListener("click", open_);
    text.addEventListener("click", open_);
    x.addEventListener("click", () => dismiss(card, it));
    swipeUp(card, () => dismiss(card, it), (d) => { dragged = d; });
    card.append(x, text, open);
    return card;
  }

  function dismiss(card, it) {
    const cur = items.get(card.dataset.key) || it;
    shut.add(shutId(cur));
    try { sessionStorage.setItem(SHUT, JSON.stringify([...shut].slice(-50))); } catch {}
    paintNotices();
  }

  // Under the top bar (phones): drag the card up and let go to hide it; a short drag springs back.
  // In the sidebar it stays put.
  function swipeUp(card, done, setDragged) {
    let y0 = 0, t0 = 0, dy = 0, id = null;
    const undocked = () => !card.closest(".notices")?.classList.contains("docked");
    const reset = () => { card.style.transition = ""; card.style.translate = ""; card.style.opacity = ""; };
    card.addEventListener("pointerdown", (e) => {
      if (!undocked() || e.button !== 0 || e.target.closest(".notice-x")) return;
      id = e.pointerId; y0 = e.clientY; t0 = e.timeStamp; dy = 0;
      setDragged(false);
      card.style.transition = "none";
    });
    card.addEventListener("pointermove", (e) => {
      if (e.pointerId !== id) return;
      const raw = e.clientY - y0;
      if (Math.abs(raw) > 6 && !card.hasPointerCapture(id)) { card.setPointerCapture(id); setDragged(true); }
      if (!card.hasPointerCapture(id)) return;
      dy = raw < 0 ? raw : raw * 0.25;           // a little give downwards
      card.style.translate = `0 ${dy}px`;
      card.style.opacity = String(Math.max(0.2, 1 + Math.min(0, dy) / (card.offsetHeight * 1.5)));
    });
    const end = (e) => {
      if (e.pointerId !== id) return;
      id = null;
      const fast = dy < -12 && -dy / Math.max(1, e.timeStamp - t0) > 0.5;   // a flick
      if (dy < -card.offsetHeight * 0.4 || fast) {
        card.style.transition = "translate .18s ease-in, opacity .18s ease-in";
        card.style.translate = `0 ${-card.offsetHeight - 24}px`;
        card.style.opacity = "0";
        setTimeout(done, 170);
      } else {
        card.style.transition = "translate .2s ease-out, opacity .2s ease-out";
        card.style.translate = card.style.opacity = "";
        setTimeout(reset, 220);
      }
      // a drag isn't a tap: let the click that follows it pass without opening
      setTimeout(() => setDragged(false), 0);
    };
    card.addEventListener("pointerup", end);
    card.addEventListener("pointercancel", end);
  }

  function paintNotices() {
    const want = [...items.values()]
      .filter((it) => it.state === "waiting" && !isViewed(it.key) && !shut.has(shutId(it)))
      .sort((a, b) => (a.at || 0) - (b.at || 0));
    if (!want.length) { box?.remove(); box = null; return; }
    if (!box) {
      box = document.createElement("section");
      box.className = "notices";
      box.setAttribute("aria-label", "Needs your OK");
      box.setAttribute("aria-live", "polite");
    }
    const keep = new Set(want.map((it) => it.key));
    for (const c of [...box.children]) if (!keep.has(c.dataset.key)) c.remove();
    for (const it of want) {
      let c = box.querySelector(`:scope > [data-key="${CSS.escape(it.key)}"]`);
      const sig = `${it.at}|${it.title}|${it.body}`;
      if (c && c.dataset.sig !== sig) { c.remove(); c = null; }
      if (!c) { c = noticeCard(it); c.dataset.sig = sig; }
      box.append(c);    // oldest first; the newest is last (and the one a phone shows)
    }
    box.dataset.more = want.length > 1 ? String(want.length - 1) : "";
    place();
  }
  wide.addEventListener("change", place);
  addEventListener("resize", () => { if (box && !box.classList.contains("docked")) place(); });

  async function loop() {
    let failures = 0;
    for (;;) {
      if (!visible()) await new Promise((res) => { wake = res; });
      wake = null;
      ctl = new AbortController();
      try {
        const d = await window.Api.req("GET", `/api/activity?v=${v}`, undefined, { signal: ctl.signal });
        failures = 0;
        const changed = d.v !== v;
        v = d.v;
        if (changed) apply(d.items);
      } catch (e) {
        if (e.signedOut) { await new Promise((res) => setTimeout(res, 60000)); continue; }
        if (ctl.signal.aborted) continue;
        failures++;
        await new Promise((res) => { wake = res; setTimeout(res, Math.min(2000 * 2 ** failures, 30000)); });
      }
    }
  }
  function refresh() { v = -1; ctl?.abort(); wake?.(); }

  // ------------------------------------------------------------ presence
  let lastInput = Date.now(), sentActive = false, presenceT = 0;
  const inUse = () => visible() && document.hasFocus() && Date.now() - lastInput < 120000;
  function presence(force) {
    const active = inUse();
    if (!active && !sentActive && !force) return;
    sentActive = active;
    fetch("/api/presence", { method: "POST", keepalive: true, cache: "no-store", redirect: "manual",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ active, device }) }).catch(() => {});
  }
  for (const ev of ["pointerdown", "keydown", "wheel", "touchstart"]) {
    addEventListener(ev, () => { const was = inUse(); lastInput = Date.now(); if (!was) presence(); }, { passive: true, capture: true });
  }
  addEventListener("focus", () => { presence(); seeViewed(); });
  addEventListener("blur", () => presence(true));
  document.addEventListener("visibilitychange", () => {
    presence(true);
    if (visible()) { refresh(); seeViewed(); }
    else ctl?.abort();
  });
  addEventListener("pagehide", () => { sentActive = true; presenceOff(); });
  function presenceOff() { if (sentActive) { sentActive = false; fetch("/api/presence", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ active: false, device }) }).catch(() => {}); } }
  setInterval(() => { if (inUse()) presence(); else if (sentActive) presence(true); }, 20000);

  addEventListener("modechange", () => { seeViewed(); emit(); });
  addEventListener("hashchange", () => setTimeout(() => { seeViewed(); emit(); }, 0));

  window.Activity = {
    mark, summary, refresh,
    get: (key) => items.get(key) || null,
    // a page shows this item now (key null: nothing in particular)
    view(mode, key) { if (viewing[mode] === key) return; viewing[mode] = key; seeViewed(); emit(); },
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    LABEL,
  };

  // ------------------------------------------------------------ push
  const PREFS = "qwen.notify.prefs";
  const ua = navigator.userAgent;
  const isIOS = /iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window && isSecureContext;
  let reg = null;

  function deviceName() {
    const os = isIOS ? (/iPad/.test(ua) || !/iPhone|iPod/.test(ua) ? "iPad" : "iPhone") : /Android/.test(ua) ? "Android" :
      /Mac/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "this device";
    const br = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
    return `${standalone ? "Qwen app" : br} on ${os}`;
  }
  const prefs = () => { try { return { waiting: true, done: true, ...JSON.parse(localStorage.getItem(PREFS)) }; } catch { return { waiting: true, done: true }; } };
  const keyBytes = (k) => Uint8Array.from(atob(k.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  const sameKey = (a, b) => a && b && a.byteLength === b.byteLength && new Uint8Array(a).every((x, i) => x === b[i]);

  async function registration() {
    if (!supported) return null;
    if (!reg) reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    return reg;
  }

  async function currentSub() {
    const r = await registration();
    return r ? r.pushManager.getSubscription() : null;
  }

  async function send(sub, p = prefs()) {
    return window.Api.req("POST", "/api/push/subscribe", { subscription: sub.toJSON(), device: deviceName(), prefs: p });
  }

  async function subscribe() {
    const r = await registration();
    const { key } = await window.Api.req("GET", "/api/push/key");
    const want = keyBytes(key);
    let sub = await r.pushManager.getSubscription();
    if (sub && !sameKey(sub.options?.applicationServerKey, want)) { await sub.unsubscribe(); sub = null; }
    if (!sub) sub = await r.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: want });
    await send(sub);
    return sub;
  }

  window.Push = {
    supported, isIOS, standalone,
    // iPhone and iPad send web pushes only to apps added to the Home Screen
    needsInstall: isIOS && !standalone,
    permission: () => (supported ? Notification.permission : "unsupported"),
    prefs,
    async status() {
      const sub = supported && Notification.permission === "granted" ? await currentSub().catch(() => null) : null;
      return { on: !!sub, permission: this.permission(), prefs: prefs() };
    },
    // call straight from a click: browsers only ask for permission after a user gesture
    async enable() {
      if (!supported) throw new Error("This browser can't show notifications from websites.");
      const perm = await Notification.requestPermission();
      if (perm !== "granted") throw new Error(perm === "denied"
        ? "Notifications are blocked for this site. Allow them in your browser's or device's settings, then try again."
        : "Notifications weren't allowed.");
      await subscribe();
    },
    async disable() {
      const sub = await currentSub();
      if (!sub) return;
      await window.Api.req("POST", "/api/push/unsubscribe", { endpoint: sub.endpoint }).catch(() => {});
      await sub.unsubscribe();
    },
    async setPrefs(p) {
      const next = { ...prefs(), ...p };
      localStorage.setItem(PREFS, JSON.stringify(next));
      const sub = await currentSub();
      if (sub) await send(sub, next);
    },
    async test() {
      const sub = await currentSub();
      if (!sub) throw new Error("Turn notifications on first.");
      await window.Api.req("POST", "/api/push/test", { endpoint: sub.endpoint });
    },
  };

  // ------------------------------------------------------------ start
  if (supported) {
    registration().then(async () => {
      // keep the server's copy of this device's subscription current (it may have been dropped,
      // or the server's key replaced)
      if (Notification.permission === "granted" && await currentSub()) await subscribe();
    }).catch((e) => console.warn("push", e));
    navigator.serviceWorker.addEventListener("message", (e) => {
      if (e.data?.type === "open" && typeof e.data.hash === "string") {
        if (location.hash !== e.data.hash) nav(e.data.hash); else refresh();
      }
    });
  }
  const begin = () => { loop(); presence(); };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", begin); else begin();
})();
