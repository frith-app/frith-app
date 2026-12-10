// Resizable sidebar (.drawer) and side panel (#sidePanel) on desktop widths (min-width 861px).
//
// Widths are the custom properties --drawer and --panel; this file only ever sets them as inline styles on
// .shell (and removes them again), so the stylesheet defaults stay the source of the default widths.
// Two role="separator" handles are children of .shell, positioned over the gutters from the live rects of the
// tiles (a short rAF loop follows the grid while it animates). Preferences: localStorage shiel.drawerW /
// shiel.panelW (px integers). A window too narrow for a stored width shrinks it temporarily, never the preference.
(() => {
  "use strict";
  const root = document.documentElement;
  const shell = document.querySelector(".shell");
  if (!shell) return;

  const MIN_MAIN = 352;   // 22rem: the work area never gets narrower than this
  const SIDES = {
    drawer: { key: "shiel.drawerW", prop: "--drawer", min: 224, max: 448, label: "Resize sidebar", id: "drawer" },
    panel:  { key: "shiel.panelW",  prop: "--panel",  min: 256, max: 512, label: "Resize side panel", id: "sidePanel" },
  };
  const mq = matchMedia("(min-width: 861px)");

  const pref = { drawer: null, panel: null };   // stored preference, px or null (= default)
  const cur = { drawer: 0, panel: 0 };          // width last applied (effective), px
  const limit = { drawer: 0, panel: 0 };        // effective max (range max and the main-width floor)
  const handles = {};
  let drag = null;
  const over = { panel: null };   // temporary panel width, never stored

  const el = (side) => document.getElementById(SIDES[side].id) || (side === "drawer" ? document.querySelector(".drawer") : null);
  const num = (v) => { const n = parseFloat(v); return Number.isFinite(n) ? n : 0; };
  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));

  // ------------------------------------------------------------------ storage
  function load() {
    for (const [side, s] of Object.entries(SIDES)) {
      let v = null;
      try { v = parseInt(localStorage.getItem(s.key), 10); } catch {}
      pref[side] = Number.isFinite(v) && v >= s.min && v <= s.max ? v : null;
    }
  }
  function save(side) {
    try {
      if (pref[side] == null) localStorage.removeItem(SIDES[side].key);
      else localStorage.setItem(SIDES[side].key, String(pref[side]));
    } catch {}
  }

  // ------------------------------------------------------------------ state
  const gap = () => num(getComputedStyle(root).getPropertyValue("--gap")) || 6;
  const rem = () => num(getComputedStyle(root).fontSize) || 16;
  const defaults = () => ({ drawer: Math.round(17.5 * rem()), panel: Math.round(clamp(innerWidth * 0.22, 16 * rem(), 20 * rem())) });

  function visible(side) {
    if (!mq.matches) return false;
    const node = el(side);
    if (!node || getComputedStyle(node).display === "none") return false;
    return side === "drawer" ? root.dataset.sidebar !== "hidden" : root.dataset.panel === "open";
  }
  // room for the three columns: the shell's content box
  function room() {
    const cs = getComputedStyle(shell);
    return shell.clientWidth - num(cs.paddingLeft) - num(cs.paddingRight);
  }

  // The widths to show, given the preferences (or `want` overrides) and which sides are visible.
  // Shrinks the panel first, then the sidebar, so the work area keeps MIN_MAIN. Returns { drawer, panel, maxDrawer, maxPanel }.
  function solve(want) {
    const d0 = defaults(), g = gap(), T = room();
    const w = {
      drawer: clamp(want.drawer ?? d0.drawer, SIDES.drawer.min, SIDES.drawer.max),
      panel: clamp(want.panel ?? d0.panel, SIDES.panel.min, SIDES.panel.max),
    };
    const dv = visible("drawer"), pv = visible("panel");
    const dT = () => (dv ? w.drawer + g : 0), pT = () => (pv ? w.panel + g : 0);
    let over = dT() + pT() + MIN_MAIN - T;
    if (over > 0 && pv) { const cut = Math.min(over, w.panel - SIDES.panel.min); w.panel -= cut; over -= cut; }
    if (over > 0 && dv) { const cut = Math.min(over, w.drawer - SIDES.drawer.min); w.drawer -= cut; over -= cut; }
    // a hidden side is only range-limited; it is solved again when it is shown
    // the most each side can take right now with the other as it is
    const maxD = clamp(T - MIN_MAIN - g - (pv ? w.panel + g : 0), SIDES.drawer.min, SIDES.drawer.max);
    const maxP = clamp(T - MIN_MAIN - g - (dv ? w.drawer + g : 0), SIDES.panel.min, SIDES.panel.max);
    return { drawer: Math.round(w.drawer), panel: Math.round(w.panel), maxDrawer: Math.floor(maxD), maxPanel: Math.floor(maxP) };
  }

  // Write the solved widths to the shell: an inline value only when it differs from the stylesheet default
  // (or the stored preference), so a default setup carries no inline style at all.
  function apply(want) {
    if (!want && over.panel != null) want = { ...pref, panel: over.panel };   // a temporary width (ShielPanelWidth)
    const d0 = defaults();
    if (!mq.matches) {
      for (const s of Object.values(SIDES)) shell.style.removeProperty(s.prop);
      updateHandles();
      return;
    }
    const r = solve(want || pref);
    for (const side of ["drawer", "panel"]) {
      const s = SIDES[side];
      cur[side] = r[side];
      limit[side] = side === "drawer" ? r.maxDrawer : r.maxPanel;
      const wanted = (want || pref)[side];
      if (wanted == null && r[side] === d0[side]) shell.style.removeProperty(s.prop);
      else shell.style.setProperty(s.prop, r[side] + "px");
    }
    updateHandles();
  }

  // ------------------------------------------------------------------ handles
  function make(side) {
    const s = SIDES[side];
    const h = document.createElement("div");
    h.className = "rz rz-" + side;
    h.setAttribute("role", "separator");
    h.setAttribute("aria-orientation", "vertical");
    h.setAttribute("aria-label", s.label);
    h.setAttribute("aria-controls", s.id);
    h.tabIndex = 0;
    h.title = "Drag to resize. Double-click to reset.";
    h.hidden = true;
    h.setAttribute("aria-hidden", "true");
    h.dataset.side = side;
    shell.append(h);
    h.addEventListener("pointerdown", (e) => onDown(e, side));
    h.addEventListener("pointermove", onMove);
    h.addEventListener("pointerup", (e) => endDrag(e, false));
    h.addEventListener("pointercancel", (e) => endDrag(e, true));
    h.addEventListener("lostpointercapture", (e) => { if (drag) endDrag(e, false); });
    h.addEventListener("dblclick", () => reset(side));
    h.addEventListener("keydown", (e) => onKey(e, side));
    handles[side] = h;
  }

  function updateHandles() {
    for (const side of ["drawer", "panel"]) {
      const h = handles[side];
      if (!h) continue;
      const show = visible(side);
      if (h.hidden === show) {
        h.hidden = !show;
        h.setAttribute("aria-hidden", String(!show));
      }
      if (!show) continue;
      const s = SIDES[side];
      h.setAttribute("aria-valuemin", String(s.min));
      h.setAttribute("aria-valuemax", String(limit[side] || s.max));
      h.setAttribute("aria-valuenow", String(cur[side] || Math.round(el(side).getBoundingClientRect().width)));
    }
    position();
  }

  // Put each visible handle on the gutter beside its tile and over the tile row (below the strip).
  function position() {
    const sr = shell.getBoundingClientRect();
    const main = shell.querySelector(".main");
    const mr = main ? main.getBoundingClientRect() : null;
    const g = gap();
    for (const side of ["drawer", "panel"]) {
      const h = handles[side];
      if (!h || h.hidden) continue;
      const node = el(side);
      if (!node) continue;
      const r = node.getBoundingClientRect();
      const top = (mr ? mr.top : r.top) - sr.top;
      const height = mr ? mr.height : r.height;
      const centre = side === "drawer" ? r.right + g / 2 : r.left - g / 2;
      h.style.transform = `translate(${Math.round(centre - sr.left - 5)}px, ${Math.round(top)}px)`;
      h.style.height = Math.max(0, Math.round(height)) + "px";
    }
  }

  // follow the grid while its tracks animate (and whenever something else may be moving the tiles)
  let followUntil = 0, following = false;
  function follow(ms) {
    followUntil = Math.max(followUntil, performance.now() + ms);
    if (following) return;
    following = true;
    const tick = () => {
      position();
      if (performance.now() < followUntil) requestAnimationFrame(tick);
      else following = false;
    };
    requestAnimationFrame(tick);
  }

  function refresh() {
    apply();
    follow(500);
  }

  // ------------------------------------------------------------------ pointer
  function onDown(e, side) {
    if (!mq.matches || e.button > 0) return;
    const h = handles[side];
    e.preventDefault();
    try { h.setPointerCapture(e.pointerId); } catch {}
    drag = { side, id: e.pointerId, x0: e.clientX, w0: cur[side] || Math.round(el(side).getBoundingClientRect().width), x: e.clientX, raf: 0, h };
    h.classList.add("dragging");
    root.classList.add("resizing");
  }
  function onMove(e) {
    if (!drag || e.pointerId !== drag.id) return;
    drag.x = e.clientX;
    if (!drag.raf) drag.raf = requestAnimationFrame(frame);
  }
  function widthFor(side, w) {
    // clamp to the side's range and to what leaves the work area MIN_MAIN with the other side as it is
    const s = SIDES[side];
    const g = gap(), other = side === "drawer" ? "panel" : "drawer";
    const room_ = room() - MIN_MAIN - g - (visible(other) ? cur[other] + g : 0);
    return Math.round(clamp(w, s.min, Math.min(s.max, room_)));
  }
  function frame() {
    if (!drag) return;
    drag.raf = 0;
    const { side } = drag;
    // the drawer grows with the pointer going right, the panel (grabbed by its left edge) going left
    const dx = drag.x - drag.x0;
    const w = widthFor(side, drag.w0 + (side === "drawer" ? dx : -dx));
    if (w === cur[side]) return;
    drag.moved = true;
    set(side, w);
  }
  function set(side, w) {
    over.panel = null;
    const want = { drawer: pref.drawer, panel: pref.panel };
    want[side] = w;
    apply(want);
    drag && (drag.last = w);
  }
  function endDrag(e, cancel) {
    if (!drag || (e && e.pointerId !== undefined && e.pointerId !== drag.id)) return;
    const d = drag;
    drag = null;
    if (d.raf) cancelAnimationFrame(d.raf);
    d.h.classList.remove("dragging");
    root.classList.remove("resizing");
    try { d.h.releasePointerCapture(d.id); } catch {}
    if (cancel) { apply(); return; }
    if (d.moved && d.last != null) {
      pref[d.side] = d.last;
      save(d.side);
    }
    apply();
  }

  // a keyboard / reset change is instant too: the tile width jumps, so the track must not lag behind it
  function instant() {
    root.classList.add("rz-instant");
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove("rz-instant")));
  }

  function reset(side) {
    instant();
    pref[side] = null;
    save(side);
    apply();
  }

  // ------------------------------------------------------------------ keyboard
  function onKey(e, side) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const s = SIDES[side];
    const step = e.shiftKey ? 64 : 16;
    // arrows move the edge: the drawer's edge is its right side, the panel's its left
    const grow = side === "drawer" ? "ArrowRight" : "ArrowLeft";
    const shrink = side === "drawer" ? "ArrowLeft" : "ArrowRight";
    let w = cur[side];
    if (e.key === grow) w += step;
    else if (e.key === shrink) w -= step;
    else if (e.key === "Home") w = s.min;
    else if (e.key === "End") w = s.max;
    else return;
    e.preventDefault();
    w = widthFor(side, w);
    instant();
    pref[side] = w;
    save(side);
    apply();
  }

  // ------------------------------------------------------------------ boot
  // The Terminal view asks for the widest panel while it shows: use(px) applies (clamped to the range and the
  // room), clear() returns to the stored width. Neither touches the preference.
  window.ShielPanelWidth = { max: SIDES.panel.max, use(px) { over.panel = px; apply(); }, clear() { over.panel = null; apply(); } };
  load();
  apply();        // before the handles exist: sets the inline widths right away
  make("drawer");
  make("panel");
  updateHandles();
  follow(500);

  new MutationObserver(refresh).observe(root, { attributes: true, attributeFilter: ["data-sidebar", "data-panel", "data-queue", "data-sp-anim"] });
  new MutationObserver(refresh).observe(document.body, { attributes: true, attributeFilter: ["data-mode", "data-img-section", "data-page"] });
  if (typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(() => { if (!drag) apply(); else position(); });
    ro.observe(shell);
    const po = new ResizeObserver(position);
    for (const n of [el("drawer"), el("panel"), shell.querySelector(".main")]) if (n) po.observe(n);
  }
  shell.addEventListener("transitionrun", (e) => { if (e.target === shell) follow(450); });
  shell.addEventListener("transitionend", (e) => { if (e.target === shell) position(); });
  addEventListener("resize", () => { if (!drag) apply(); });
  // Escape while dragging puts the width back
  addEventListener("keydown", (e) => { if (drag && e.key === "Escape") { e.preventDefault(); endDrag(null, true); } }, true);
  (mq.addEventListener ? mq.addEventListener.bind(mq, "change") : mq.addListener.bind(mq))(refresh);
  window.addEventListener("storage", (e) => {
    if (e.key === SIDES.drawer.key || e.key === SIDES.panel.key) { load(); apply(); }
  });
})();
