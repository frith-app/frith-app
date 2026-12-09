// Touch guard: on a phone, a finger only ever scrolls something that can scroll.
//
// The app is a fixed shell (html and body never scroll), but iOS still moves the page when a drag lands
// on something that can't scroll: the whole app rubber-bands in a Home Screen app, and with the keyboard
// up the visible part of the page slides away under the finger. Menus that scroll hit the same thing at
// their ends. So, once per gesture, at its first move, this walks up from where the finger landed:
//   - an element that scrolls on the drag's axis and can still move that way: let the browser scroll it
//   - one at its end that keeps the drag to itself (overscroll-behavior: contain / none): also fine
//   - an element that handles touch itself (touch-action without that pan, a range slider): leave it be
//   - nothing found, or a scroller at its end that would hand the drag on: cancel the drag's moves
// It never touches taps, two-finger gestures (pinch zoom stays), or a press-and-hold that turns into a drag
// (text selection, drag and drop). In a browser tab a drag from the screen edge stays the browser's.
//
// Pages that scroll the document itself (Admin, Login, Setup) keep their normal scrolling: the root
// counts as a scroller there. While a modal <dialog> is open, the walk stops at the dialog, so the page
// behind it never scrolls.
//
// Rules for new UI, so the guard has nothing to fight (see AGENTS.md, "Touch"):
//   - act on click, never on pointerdown / touchstart / mousedown
//   - give every scrolling list, menu and sheet overscroll-behavior: contain
//   - a custom drag sets touch-action on its element (none, pan-y…) and uses pointer events
(() => {
  "use strict";
  if (window.TouchGuard) return;
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const EDGE = 24;          // a tab's own back / forward swipe starts this close to a side
  const HOLD_MS = 350;      // a drag that starts after a hold this long is a selection or drag and drop
  const SCROLLS = /^(auto|scroll|overlay)$/;
  let g = null;             // { x, y, t, target, block: null | true | false }

  const parent = (el) => el.parentElement || (el.getRootNode?.() instanceof ShadowRoot ? el.getRootNode().host : null);

  // can el, on this axis, take a drag of this sign (d > 0: the finger moves right / down)?
  function verdict(el, axis, d) {
    const cs = getComputedStyle(el);
    const ta = cs.touchAction;
    if (ta && ta !== "auto" && ta !== "manipulation") {
      // the element decides for itself: no pan on this axis means a script handles the drag
      const pans = ta.includes(axis === "x" ? "pan-x" : "pan-y") || ta.includes(axis === "x" ? (d > 0 ? "pan-left" : "pan-right") : (d > 0 ? "pan-up" : "pan-down"));
      if (!pans) return "own";
    }
    if (el.matches?.('input[type="range"], [role="slider"]')) return "own";
    const over = axis === "x" ? cs.overflowX : cs.overflowY;
    const root = el === document.documentElement || el === document.body;
    const can = root ? over !== "hidden" && over !== "clip" : SCROLLS.test(over) || (el.tagName === "TEXTAREA" && over !== "hidden");
    if (!can) return null;
    const size = axis === "x" ? el.scrollWidth - el.clientWidth : el.scrollHeight - el.clientHeight;
    if (size <= 1) return null;
    const pos = axis === "x" ? Math.abs(el.scrollLeft) : el.scrollTop;
    // the finger moving down/right shows what's above/left: room is the scrolled distance
    const room = d > 0 ? pos > 0.5 : pos < size - 0.5;
    if (room) return "scroll";
    const ob = axis === "x" ? cs.overscrollBehaviorX : cs.overscrollBehaviorY;
    if (root || ob === "contain" || ob === "none") return "scroll";   // bounces in place, nothing behind it moves
    return "end";
  }

  function decide(target, axis, d) {
    let modal = null;
    try { modal = document.querySelector("dialog:modal"); } catch { modal = document.querySelector("dialog[open]"); }
    if (modal && !modal.contains(target)) return true;
    for (let el = target; el && el.nodeType === 1; el = parent(el)) {
      const v = verdict(el, axis, d);
      if (v === "own" || v === "scroll") return false;
      if (el === modal) return true;
    }
    return true;
  }

  addEventListener("touchstart", (e) => {
    g = null;
    if (e.touches.length !== 1) return;
    const t = e.touches[0];
    if (!standalone && (t.clientX < EDGE || t.clientX > innerWidth - EDGE)) return;
    g = { x: t.clientX, y: t.clientY, t: e.timeStamp, target: e.target, block: null };
  }, { capture: true, passive: true });

  addEventListener("touchmove", (e) => {
    if (!g) return;
    if (e.touches.length !== 1) { g = null; return; }
    const t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
    if (g.block === null) {
      if (Math.abs(dx) < 3 && Math.abs(dy) < 3) return;
      if (e.timeStamp - g.t > HOLD_MS) { g = null; return; }
      const axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
      g.block = decide(g.target, axis, axis === "x" ? dx : dy);
    }
    if (g.block && e.cancelable) e.preventDefault();
  }, { capture: true, passive: false });

  const end = () => { g = null; };
  addEventListener("touchend", end, { capture: true, passive: true });
  addEventListener("touchcancel", end, { capture: true, passive: true });

  // Dismissing the keyboard without its Done bar (iOS draws that bar itself; a page can't hide it).
  // While a message box has focus on a touch screen, the keyboard goes away when the user
  //   - taps anywhere outside the composer and its menus (the sidebar button included), or
  //   - sends (the send button submits the composer's form).
  // Both act on click, so a scroll that starts on the page never closes it. Taps on the composer, its
  // menus and sheets, dialogs and context menus leave focus alone.
  const touchOnly = matchMedia("(hover: none)");
  const BOX = ".composer textarea, .composer input:not([type=checkbox], [type=radio], [type=button], [type=submit], [type=file], [type=range], [type=color])";
  const KEEP = ".composer, .pop, .pill-scrim, [role=menu], [role=listbox], dialog, [role=dialog]";
  const dismiss = () => { const a = document.activeElement; if (a?.matches?.(BOX)) a.blur(); };
  document.addEventListener("click", (e) => {
    if (!touchOnly.matches || !document.activeElement?.matches?.(BOX)) return;
    if (e.target.closest?.(KEEP)) return;
    dismiss();
  }, true);
  // after the form's own handler has taken the draft
  document.addEventListener("submit", (e) => {
    if (touchOnly.matches && e.target.matches?.(".composer")) setTimeout(dismiss, 0);
  }, true);

  window.TouchGuard = { decide, dismissKeyboard: dismiss };
})();
