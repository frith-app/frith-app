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
  let v = -1, ctl = null, wake = null, primed = false;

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
    const before = new Map([...items].map(([k, it]) => [k, it.state]));
    items.clear();
    for (const it of list || []) items.set(it.key, it);
    for (const it of items.values()) {
      // something new needs an answer somewhere else on the page: say so
      if (it.state === "waiting" && before.get(it.key) !== "waiting" && primed && !isViewed(it.key) && visible()) {
        const t = it.title || "A Code session";
        window.appShell?.toast(`${t.length > 32 ? t.slice(0, 31).trimEnd() + "…" : t} needs your OK.`, {
          ms: 8000, action: { label: "Open", run: () => { location.hash = (it.url || "/").replace(/^\/?/, ""); } } });
      }
    }
    primed = true;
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
        if (location.hash !== e.data.hash) location.hash = e.data.hash; else refresh();
      }
    });
  }
  const begin = () => { loop(); presence(); };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", begin); else begin();
})();
