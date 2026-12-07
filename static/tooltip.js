// The app's own tooltips. Any element with a `title` gets one: on mouse hover after a short delay
// (the OS/browser one takes about a second), and on keyboard focus. The title moves to data-tip so the
// native tooltip never shows; icon-only elements keep their accessible name through aria-label.
// Touch screens get none (no hover); long-press stays free for the context menu.
(() => {
  "use strict";
  if (window.Tooltip) return;
  const DELAY = 350, WARM = 1000;   // first tip after 350ms; moving to a neighbour within 1s is instant
  let tip = null, timer = 0, cur = null, lastHide = 0;

  function take(el) {
    const t = el.getAttribute("title");
    if (t == null) return el.dataset.tip || "";
    el.removeAttribute("title");
    if (t.trim()) {
      el.dataset.tip = t;
      if (!el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby") && !el.textContent.trim()) el.setAttribute("aria-label", t);
    }
    return el.dataset.tip || "";
  }
  function hide() {
    clearTimeout(timer); timer = 0;
    if (tip) { tip.remove(); tip = null; lastHide = Date.now(); }
    cur = null;
  }
  function place(el) {
    const r = el.getBoundingClientRect(), m = 6;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = r.left + r.width / 2 - w / 2;
    x = Math.max(m, Math.min(x, innerWidth - w - m));
    let y = r.bottom + m, below = true;
    if (y + h > innerHeight - m) { y = r.top - h - m; below = false; }
    tip.style.left = x + "px"; tip.style.top = Math.max(m, y) + "px";
    tip.dataset.side = below ? "below" : "above";
  }
  function show(el) {
    const text = el.dataset.tip;
    if (!el.isConnected || !text) return;
    hide();
    cur = el;
    tip = document.createElement("div");
    tip.className = "tooltip";
    tip.setAttribute("role", "tooltip");
    tip.textContent = text;
    if (Date.now() - lastHide < WARM) tip.classList.add("instant");
    (document.querySelector("dialog:modal") || document.body).append(tip);
    place(el);
  }
  function arm(el, delay) {
    if (el === cur) return;
    hide();
    if (!take(el)) return;
    const wait = Date.now() - lastHide < WARM ? 0 : delay;
    timer = setTimeout(() => show(el), wait);
    cur = el;
  }
  const target = (e) => e.target instanceof Element ? e.target.closest("[title], [data-tip]") : null;

  document.addEventListener("pointerover", (e) => {
    if (e.pointerType !== "mouse") return;
    const el = target(e);
    if (!el) { if (cur && !cur.contains(e.target)) hide(); return; }
    arm(el, DELAY);
  });
  document.addEventListener("pointerout", (e) => {
    if (cur && !cur.contains(e.relatedTarget)) hide();
  });
  document.addEventListener("focusin", (e) => {
    const el = target(e);
    if (el && el.matches(":focus-visible")) arm(el, DELAY);
  });
  document.addEventListener("focusout", hide);
  document.addEventListener("pointerdown", hide, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); }, true);
  addEventListener("scroll", hide, true);
  addEventListener("resize", hide);
  window.Tooltip = { hide };
})();
