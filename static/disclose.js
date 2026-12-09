// Disclosure motion (window.Disclose): a body that opens and closes with a short height tween and a fade. Load
// after anim.js. Two ways to use it. Height is a layout property: it never runs on the compositor and every frame
// re-lays out the page, so the tween is short (open 240 ms, close 180 ms) and a body taller than the window skips
// the height move and only fades.
//
// 1. <details> (delegated, nothing to call). A click on the <summary> of a <details> that matches an opted-in
//    selector (Disclose.selectors, extend with Disclose.register(".my-details")) is taken over: the details'
//    own height tweens between its closed and open height (overflow hidden meanwhile) while the content
//    fades. Expanding sets `open` at once (so the "toggle" event, :open styles and find-in-page keep working);
//    collapsing tweens to the closed height quickly and removes `open` at the end, with data-closing on the
//    element meanwhile so a chevron can already rotate back (`[open]:not([data-closing])`). A second click
//    mid-way reverses from the current height. Only a user click or key press on the summary animates; setting
//    `.open` from code, find-in-page and streaming re-renders stay instant. Under reduced motion, without
//    Element.animate, for a summary with nothing to reveal, for a click on a link or button inside the summary, or when
//    another handler called preventDefault, the browser's own toggle runs untouched.
//
// 2. Any other body (a settings group, a tray, a picker, a "hidden" div) with Disclose.open / Disclose.close.
//      Disclose.open(el)         el is already displayed (the caller removed [hidden] / added the open class):
//                                its height, padding, margin and opacity tween from 0 to what CSS gives it.
//      Disclose.close(el, done)  tweens el to 0, then calls done() (hide it / drop the open class). The caller
//                                keeps el displayed until done runs. Returns a Promise that resolves after done.
//      Disclose.cancel(el)       stop and snap to rest.
//    A call mid-way reverses from the current values. Under reduced motion or without Element.animate open() does
//    nothing and close() calls done() at once.
(() => {
  "use strict";
  if (window.Disclose) return;

  const reduced = () => (window.Anim ? window.Anim.reduced() : !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches));
  const live = () => !reduced() && typeof Element.prototype.animate === "function";

  // ------------------------------------------------------------------ timing
  // height tweens: a layout property never overshoots, and a long spring tail would cost many extra layout frames
  const T = {
    open: { ms: 240, easing: "cubic-bezier(.16, 1, .3, 1)" }, close: { ms: 180, easing: "cubic-bezier(.4,0,.2,1)" },
    fadeIn: { ms: 170, easing: "cubic-bezier(0,0,.58,1)" }, fadeOut: { ms: 100, easing: "cubic-bezier(.42,0,1,1)" },
  };
  const tall = (h) => px(h) > window.innerHeight;   // taller than the window: fade only, no height move

  // no empty style="" left behind once nothing inline remains
  const tidy = (el) => { if (el.getAttribute("style") === "") el.removeAttribute("style"); };
  const px = (v) => parseFloat(v) || 0;
  const SIDES = ["paddingTop", "paddingBottom", "marginTop", "marginBottom"];

  // ------------------------------------------------------------------ bodies (mode 2)
  const runs = new WeakMap();   // el -> { anims, prevOverflow, timer, finish(run) }

  function stop(el, snap) {
    const r = runs.get(el);
    if (!r) return;
    runs.delete(el);
    clearTimeout(r.timer);
    for (const a of r.anims) { try { a.cancel(); } catch (e) { /* gone */ } }
    if (snap !== false) { el.style.overflow = r.prevOverflow; tidy(el); }
    return r;
  }

  function snapshot(el) {
    const cs = getComputedStyle(el), o = { height: cs.height, opacity: cs.opacity };
    for (const p of SIDES) o[p] = cs[p];
    return o;
  }
  const ZERO = { height: "0px", opacity: "0", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", marginBottom: "0px" };

  // animate el from `from` to `to` (snapshots); then(): after the animation (caller hides etc.)
  function play(el, from, to, tm, fade, prevOverflow, then) {
    const flat = tall(from.height) || tall(to.height);
    const kf = { height: [from.height, to.height] };
    if (!flat) for (const p of SIDES) if (from[p] !== to[p]) kf[p] = [from[p], to[p]];
    const anims = [];
    el.style.overflow = "hidden";
    const r = { anims, prevOverflow, timer: 0 };
    runs.set(el, r);
    let a, b;
    try {
      a = flat ? el.animate({ opacity: [from.opacity, to.opacity] }, { duration: fade.ms, easing: fade.easing, fill: "forwards" })
        : el.animate(kf, { duration: tm.ms, easing: tm.easing, fill: "forwards" });
      b = flat ? null : el.animate({ opacity: [from.opacity, to.opacity] }, { duration: fade.ms, easing: fade.easing, fill: "forwards" });
    } catch (e) { runs.delete(el); el.style.overflow = prevOverflow; if (a) a.cancel(); then(); return Promise.resolve(); }
    anims.push(a);
    if (b) anims.push(b);
    return new Promise((resolve) => {
      let done = false;
      const end = () => {
        if (done || runs.get(el) !== r) return resolve();
        done = true;
        try { then(); } finally { stop(el); resolve(); }
      };
      a.onfinish = end;
      r.timer = setTimeout(end, (flat ? fade.ms : tm.ms) + 150);
    });
  }

  function open(el) {
    if (!el || !live()) return Promise.resolve();
    const prev = runs.get(el);
    const prevOverflow = prev ? prev.prevOverflow : el.style.overflow;
    const from = prev ? snapshot(el) : null;
    if (prev) stop(el, false);
    const to = snapshot(el);
    if (!/px$/.test(to.height)) { stop(el); return Promise.resolve(); }
    return play(el, from || ZERO, to, T.open, T.fadeIn, prevOverflow, () => {});
  }

  function close(el, done) {
    const fin = typeof done === "function" ? done : () => {};
    if (!el || !live() || !el.isConnected || !el.getClientRects().length) { fin(); return Promise.resolve(); }
    const prev = runs.get(el);
    const prevOverflow = prev ? prev.prevOverflow : el.style.overflow;
    const from = prev ? snapshot(el) : null;
    if (prev) stop(el, false);
    const nat = snapshot(el);
    if (!/px$/.test(nat.height)) { stop(el); fin(); return Promise.resolve(); }
    return play(el, from || nat, ZERO, T.close, T.fadeOut, prevOverflow, fin);
  }

  function cancel(el) { stop(el); }

  // ------------------------------------------------------------------ <details> (mode 1)
  const dets = new Map();   // details -> { anims, prevOverflow, timer, token }

  // the `height` value (content or border box, whichever the element uses) of a details at a given outer height
  function heightProp(d, outer) {
    const cs = getComputedStyle(d);
    if (cs.boxSizing === "border-box") return outer;
    return Math.max(0, outer - px(cs.paddingTop) - px(cs.paddingBottom) - px(cs.borderTopWidth) - px(cs.borderBottomWidth));
  }
  // the outer height a details has with only its summary showing
  function closedOuter(d, sum) {
    const cs = getComputedStyle(d), sc = getComputedStyle(sum);
    const top = d.getBoundingClientRect().top, bottom = sum.getBoundingClientRect().bottom;
    return (bottom - top) + px(sc.marginBottom) + px(cs.paddingBottom) + px(cs.borderBottomWidth);
  }
  const bodyKids = (d, sum) => [...d.children].filter((c) => c !== sum);

  function stopDet(d, keepOverflow) {
    const r = dets.get(d);
    if (!r) return null;
    dets.delete(d);
    clearTimeout(r.timer);
    for (const a of r.anims) { try { a.cancel(); } catch (e) { /* gone */ } }
    if (!keepOverflow) { d.style.overflow = r.prevOverflow; tidy(d); }
    return r;
  }

  function runDetails(d, sum, closing, closedH) {
    const prev = dets.get(d);
    const prevOverflow = prev ? prev.prevOverflow : d.style.overflow;
    const kids = bodyKids(d, sum);
    // where it is now: the running animation's values, else the resting height / opacity
    const fromH = px(getComputedStyle(d).height);
    // a fresh open starts the content invisible (a closed body reports opacity 1, which would fade 1 to 1)
    const fresh = !prev && !closing;
    const fromOp = new Map(kids.map((c) => [c, fresh ? "0" : getComputedStyle(c).opacity]));
    if (prev) stopDet(d, true);
    let toH;
    if (closing) {
      toH = heightProp(d, closedOuter(d, sum));
      d.setAttribute("data-closing", "");
    } else {
      d.removeAttribute("data-closing");
      d.open = true;
      toH = px(getComputedStyle(d).height);
    }
    // expanding from rest starts at the closed height measured before `open` was set (toggle())
    const startH = prev || closing ? fromH : closedH;
    const tm = closing ? T.close : T.open, fade = closing ? T.fadeOut : T.fadeIn;
    const flat = tall(startH) || tall(toH);   // taller than the window: fade the content only
    d.style.overflow = "hidden";
    const r = { anims: [], prevOverflow, timer: 0 };
    dets.set(d, r);
    try {
      if (!flat) r.anims.push(d.animate({ height: [startH + "px", toH + "px"] }, { duration: tm.ms, easing: tm.easing, fill: "forwards" }));
      for (const c of kids) r.anims.push(c.animate({ opacity: [fromOp.get(c), closing ? "0" : "1"] }, { duration: fade.ms, easing: fade.easing, delay: fresh ? 40 : 0, fill: "both" }));
    } catch (e) {
      stopDet(d);
      if (closing) { d.open = false; d.removeAttribute("data-closing"); }
      return;
    }
    let done = false;
    const end = () => {
      if (done || dets.get(d) !== r) return;
      done = true;
      if (closing) { d.open = false; d.removeAttribute("data-closing"); }
      stopDet(d);
    };
    r.anims[0].onfinish = end;
    r.timer = setTimeout(end, (flat ? fade.ms + 40 : tm.ms) + 150);
  }

  function toggle(d) {
    const sum = [...d.children].find((c) => c.localName === "summary");
    if (!sum) return false;
    if (!live() || !bodyKids(d, sum).length) return false;
    const closing = d.open && !d.hasAttribute("data-closing");
    runDetails(d, sum, closing, d.open ? 0 : px(getComputedStyle(d).height));
    return true;
  }

  const selectors = [
    ".thinking", ".step", ".cc-planblock", ".cc-todos", ".sa-card", ".learn-more", ".welcome-more",
    ".imp-server", ".imp-detail", ".rt-run", ".generated-file-preview", ".error-details",
  ];
  const matches = (d) => d.localName === "details" && selectors.some((s) => d.matches(s));

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button > 0) return;
    const t = e.target instanceof Element ? e.target : null;
    const sum = t && t.closest("summary");
    const d = sum && sum.parentElement;
    if (!d || !matches(d) || [...d.children].find((c) => c.localName === "summary") !== sum) return;
    // a link or button inside the summary does its own thing
    const inner = t.closest("a, button, input, select, textarea, label");
    if (inner && sum.contains(inner) && inner !== sum) return;
    if (!toggle(d)) return;
    e.preventDefault();
  });

  window.Disclose = {
    selectors,
    register(sel) { if (sel && !selectors.includes(sel)) selectors.push(sel); },
    toggle, open, close, cancel,
  };
})();
