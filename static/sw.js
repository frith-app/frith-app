// Service worker: shows push notifications and opens the right chat or session when one is tapped.
// It does not cache anything; the app always loads fresh from the server.
"use strict";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

async function setBadge(n) {
  if (!("setAppBadge" in self.navigator) || typeof n !== "number") return;
  try { n > 0 ? await self.navigator.setAppBadge(n) : await self.navigator.clearAppBadge(); } catch {}
}

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data ? e.data.text() : "" }; }
  // Every push must show a notification: Safari ends the subscription of a site that pushes silently.
  e.waitUntil(Promise.all([
    setBadge(d.badge),
    self.registration.showNotification(d.title || "Frith", {
      body: d.body || "",
      tag: d.tag || undefined,
      renotify: !!d.tag,
      icon: "/icon-192.png",
      badge: "/badge-96.png",   // Android status bar: white on transparent
      requireInteraction: d.kind === "waiting",
      data: { url: d.url || "/", key: d.tag || null },
    }),
  ]));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "/", self.location.origin);
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const win = wins.find((c) => new URL(c.url).origin === url.origin);
    if (win) {
      // the app routes by its hash: tell the open page where to go instead of reloading it
      win.postMessage({ type: "open", hash: url.hash });
      try { await win.focus(); } catch {}
      return;
    }
    await self.clients.openWindow(url.href);
  })());
});

// The browser replaced the subscription (keys rotated, or it expired): register the new one.
self.addEventListener("pushsubscriptionchange", (e) => {
  e.waitUntil((async () => {
    const r = await fetch("/api/push/key", { cache: "no-store" });
    if (!r.ok) return;
    const { key } = await r.json();
    const raw = atob(key.replace(/-/g, "+").replace(/_/g, "/"));
    const sub = await self.registration.pushManager.subscribe({
      userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, (c) => c.charCodeAt(0)) });
    await fetch("/api/push/subscribe", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subscription: sub.toJSON(), device: "", prefs: {} }),
    });
  })());
});
