// Button groups (window.Segmented): the selected option's pill slides to the newly chosen one, the way the strip's
// Chat / Image / Code switch always has. Nothing to call: every group matching GROUPS is found by itself (also
// the ones a script builds later or rebuilds) and kept in step with whichever option is selected.
//
// How it works. The pill is the group's own ::before (shiel.css, `[data-seg]::before`), so no markup changes and a
// group rebuilt by replaceChildren keeps it. This file only measures the selected option and writes four custom
// properties on the group (--seg-x, --seg-y, --seg-w, --seg-h); CSS draws and slides it (a micro-state
// `transition` on transform and size, --dur-3 on --ease). Colour comes from --seg-bg / --seg-sh, set per kind of
// group in the stylesheets that own the group's look.
//   data-seg        the group has a placed pill; the selected option's own fill is switched off meanwhile
//   data-seg-on     the option the pill sits under
//   data-seg-still  set for one frame while the pill is put somewhere without sliding
// The first placement and any resize (fonts load, the window changes, the group appears from display: none) put
// the pill in place without sliding; only a change of selection slides. A group that is not shown yet is placed
// when it first gets a size. Reduced motion needs nothing here: shiel.css collapses the transition.
//
// What counts as selected is what the stylesheets already style: a radio's `input:checked + span`, or a button
// with aria-current / aria-pressed / aria-selected / aria-checked="true" or .on. A change of those attributes, of
// a radio's state (the change event), a click, or a rebuild updates the pill. Code that sets `input.checked`
// without an event calls Segmented.sync(group). Layout uses offsetLeft / offsetTop, never getBoundingClientRect, so
// a group inside a popover that is still scaling in is measured at its real size.
(() => {
  "use strict";
  if (window.Segmented) return;

  const GROUPS = ".segmented, .pm-tabs, .shapes, .profile-modes, .modes";
  const SELECTED = [
    "input:checked + span", 'button[aria-current="true"]', 'button[aria-pressed="true"]',
    'button[aria-selected="true"]', 'button[aria-checked="true"]', "button.on",
  ].join(",");
  const ATTRS = ["aria-current", "aria-pressed", "aria-selected", "aria-checked", "class", "hidden"];

  const placed = new WeakMap();   // group -> "x|y|w|h" last written
  const known = new WeakSet();    // groups that are being watched
  const dirty = new Set();        // groups to re-place on the next frame
  let rescan = false, queued = false;

  const visible = (el) => el.offsetWidth > 0 && el.offsetHeight > 0;

  // el's position inside g's padding box, through the offsetParent chain (unaffected by transforms)
  function offsetIn(el, g) {
    let x = 0, y = 0, n = el;
    while (n && n !== g) { x += n.offsetLeft; y += n.offsetTop; n = n.offsetParent; }
    return n === g ? { x, y } : null;
  }

  function place(g, still) {
    if (!g.isConnected) return;
    const on = [...g.querySelectorAll(SELECTED)].find(visible);
    for (const old of g.querySelectorAll("[data-seg-on]")) if (old !== on) old.removeAttribute("data-seg-on");
    if (!on || !visible(g)) {
      if (!on && g.hasAttribute("data-seg")) { g.removeAttribute("data-seg"); placed.delete(g); }
      return;
    }
    const at = offsetIn(on, g);
    if (!at) return;
    const key = [at.x, at.y, on.offsetWidth, on.offsetHeight].join("|");
    on.setAttribute("data-seg-on", "");
    const first = !g.hasAttribute("data-seg");
    if (placed.get(g) === key && !first) return;
    const jump = first || still;
    if (jump) g.setAttribute("data-seg-still", "");
    const st = g.style;
    st.setProperty("--seg-x", at.x + "px"); st.setProperty("--seg-y", at.y + "px");
    st.setProperty("--seg-w", on.offsetWidth + "px"); st.setProperty("--seg-h", on.offsetHeight + "px");
    placed.set(g, key);
    g.setAttribute("data-seg", "");
    if (jump) { void g.offsetWidth; g.removeAttribute("data-seg-still"); }
  }

  // a group is watched for size changes of itself and its options (a resize or a font load is a jump, not a slide)
  const ro = window.ResizeObserver ? new ResizeObserver((entries) => {
    for (const e of entries) {
      const g = e.target.closest(GROUPS);
      if (g) place(g, true);
    }
  }) : null;

  function adopt(g) {
    if (known.has(g)) return;
    known.add(g);
    if (ro) { ro.observe(g); for (const c of g.children) ro.observe(c); }
    place(g, true);
  }

  function flush() {
    queued = false;
    if (rescan) { rescan = false; for (const g of document.querySelectorAll(GROUPS)) adopt(g); }
    const list = [...dirty]; dirty.clear();
    for (const g of list) {
      if (ro && g.isConnected) for (const c of g.children) ro.observe(c);   // options added by a rebuild (observing twice is a no-op)
      place(g, false);
    }
  }
  function queue() { if (!queued) { queued = true; requestAnimationFrame(flush); } }
  function mark(g) { dirty.add(g); queue(); }

  function start() {
    rescan = true; queue();
    new MutationObserver((records) => {
      for (const r of records) {
        if (r.type === "attributes") {
          const g = r.target.closest && r.target.closest(GROUPS);
          if (g) mark(g);
        } else {
          const g = r.target.closest && r.target.closest(GROUPS);
          if (g) mark(g);
          else if (r.addedNodes.length) { rescan = true; queue(); }
        }
      }
    }).observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ATTRS });
    // a radio's state is a property, not an attribute: its change (and a click, for a button group that
    // flips its own attributes in the same task) is the signal
    const touched = (e) => { const g = e.target instanceof Element && e.target.closest(GROUPS); if (g) mark(g); };
    document.addEventListener("change", touched, true);
    document.addEventListener("click", touched, true);
    window.addEventListener("pageshow", () => { rescan = true; queue(); });
    document.fonts?.ready.then(() => { rescan = true; queue(); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, { once: true }); else start();

  window.Segmented = {
    GROUPS,
    // re-measure one group (or all) after code changed a selection without an event; slide = animate it
    sync(g, slide) {
      if (g) place(g, !slide);
      else for (const x of document.querySelectorAll(GROUPS)) place(x, !slide);
    },
  };
})();
