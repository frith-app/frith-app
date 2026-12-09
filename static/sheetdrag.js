// Drag-to-dismiss for phone bottom sheets (window.SheetDrag), the way iOS sheets behave. Load after anim.js.
//
//   const detach = SheetDrag.attach(sheetEl, { scrim, dismiss, handle, enabled })
//
//   sheetEl   the sheet (a fixed-position element, or a <dialog> opened with Anim.openDialog).
//   scrim     the dimming behind it: its element, or the dialog itself when the dimming is its ::backdrop.
//   dismiss   (velocity, fromY) => void. The owner's own close path (aria, state, focus), which must end in
//             Anim.leave(sheet, "sheet", { velocity, fromY, then }) or Anim.closeDialog(dialog, "sheet", undefined, { velocity, fromY }).
//             velocity is px/ms, positive downward (0 when the sheet was dragged past the threshold and then held
//             still), as Anim takes it; fromY is the dragged offset in px. Called once, with the inline offset still on
//             the sheet and the scrim's inline opacity still set, so Anim starts from where the finger left them.
//             Pass both on to the scrim's own Anim.leave(scrim, "scrim", { velocity, fromY }) too.
//   handle    optional selector or element: a grab region where a drag starts whatever the sheet's scroll
//             position. The sheet's top HANDLE_PX is one always.
//   enabled   optional () => boolean; false lets the sheet be, e.g. the side panel on a wide screen.
//
// GESTURE (all numbers below)
//   - A drag starts on the handle region, or anywhere else on the sheet when every scroller under the finger
//     is at scrollTop 0 and the first move is downward and mostly vertical; otherwise the content scrolls.
//   - While dragging, the sheet's inline `translate` follows the finger one to one; pulled up past rest it
//     rubber-bands (offset x RUBBER, capped at RUBBER_CAP). The scrim's opacity is 1 - offset / distance to the
//     bottom of the screen, so it is fully clear exactly when the sheet is gone.
//   - On release (velocity over the last VELOCITY_MS): dismiss when the offset passed DISMISS_FRACTION of the
//     sheet's height or the downward speed passed DISMISS_SPEED px/ms; otherwise spring back with
//     Anim.enter(sheet, "sheet", { velocity, fromY }) (and Anim.enter(scrim, "scrim", ...); a dialog goes through
//     Anim.openDialog, which also brings its ::backdrop back).
//   - Reduced motion: the sheet still follows the finger (direct manipulation); the release is Anim's instant
//     end state (dismiss) or a snap back.
//   - A tap (no movement) is left alone and clicks as usual.
//
// WHY TOUCH EVENTS FOR A FINGER. A touch-action:pan-y scroller makes the browser take over a vertical touch and
// cancel its pointer events, so a drag that starts on scrolled-to-top content cannot be a pointer drag. A finger is
// therefore followed with touchstart / touchmove (non-passive, preventDefault once the drag is taken) /
// touchend; a mouse or pen uses pointer events with setPointerCapture. Neither acts on the press itself.
(() => {
  "use strict";
  if (window.SheetDrag) return;
  const SLOP = 6;                 // px a press may move before it is a gesture
  const HANDLE_PX = 44;           // the top of a sheet is always a grab region
  const RUBBER = 0.3, RUBBER_CAP = 40;
  const DISMISS_FRACTION = 0.3;   // of the sheet's height
  const DISMISS_SPEED = 0.5;      // px/ms downward
  const FLICK_MIN = 12;           // a flick must have moved at least this far down to dismiss
  const VELOCITY_MS = 80;
  const A = () => window.Anim;
  const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
  const attached = new WeakMap();

  function translateY(el) {
    const v = getComputedStyle(el).translate;
    if (!v || v === "none") return 0;
    const p = v.trim().split(/\s+/)[1];
    if (!p) return 0;
    return p.endsWith("%") ? parseFloat(p) / 100 * el.offsetHeight : parseFloat(p) || 0;
  }

  function attach(sheet, opts = {}) {
    if (!sheet) return () => {};
    attached.get(sheet)?.();
    const { scrim = null, dismiss, handle = null, enabled, preset: presetName = "sheet" } = opts;
    const dialogScrim = !!scrim && scrim === sheet && sheet.tagName === "DIALOG";   // ::backdrop
    let g = null;                  // the current gesture
    let bd = null;                 // paused animation driving a dialog's ::backdrop

    const inHandle = (target, y) => {
      if (y - sheet.getBoundingClientRect().top < HANDLE_PX) return true;
      if (!handle || !(target instanceof Element)) return false;
      const h = typeof handle === "string" ? target.closest(handle) : (handle.contains(target) ? handle : null);
      return !!h && sheet.contains(h);
    };
    // true when something between the finger and the sheet is scrolled down (the content scrolls instead)
    const scrolledDown = (target) => {
      for (let n = target instanceof Element ? target : null; n; n = n === sheet ? null : n.parentElement) {
        if (n.scrollTop > 0 && n.scrollHeight > n.clientHeight) return true;
      }
      return false;
    };

    // ---- scrim
    function setScrim(op) {
      if (!scrim) return;
      if (dialogScrim) {
        // a paused animation, held at time 0 and moved along with a negative delay: unlike setting currentTime,
        // that already applies in the frame it is created in (a pending animation ignores currentTime until ready)
        const delay = -(1 - op) * 1000;
        if (bd) { bd.effect.updateTiming({ delay }); return; }
        try {
          bd = sheet.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 1000, delay, easing: "linear", fill: "both", pseudoElement: "::backdrop" });
          bd.pause();
        } catch (e) { bd = null; }
      } else if (A()?.scrimTo) A().scrimTo(scrim, op);
      else scrim.style.opacity = String(op);
    }
    function clearScrim() {
      if (bd) { try { bd.cancel(); } catch (e) { /* gone */ } bd = null; }
      if (scrim && !dialogScrim) scrim.style.removeProperty("opacity");
    }
    function backdropNow() {
      try { const o = parseFloat(getComputedStyle(sheet, "::backdrop").opacity); return isFinite(o) ? o : 1; } catch (e) { return 1; }
    }
    // ---- gesture
    function begin(y, t) {
      const Anim = A();
      const op0 = scrim ? (dialogScrim ? backdropNow() : parseFloat(getComputedStyle(scrim).opacity)) : 1;
      const base = translateY(sheet);
      // a sheet grabbed mid-enter: freeze it where it is (Anim.cancel snaps to rest, so put the offset back inline)
      Anim?.cancel(sheet);
      if (scrim && !dialogScrim) Anim?.cancel(scrim);
      const rest = sheet.getBoundingClientRect();
      g.taken = true;
      g.base = base;
      g.restTop = rest.top - base;
      g.h = rest.height;
      g.dist = Math.max(rest.height, (innerHeight || document.documentElement.clientHeight) - g.restTop);
      g.y0 = y;
      g.samples = [{ t, y }];
      g.off = base;
      g.op0 = isFinite(op0) ? op0 : 1;
      sheet.style.willChange = "translate";
      move(y, t);
    }
    function move(y, t) {
      let off = g.base + (y - g.y0);
      if (off < 0) off = -Math.min(-off * RUBBER, RUBBER_CAP);
      g.off = off;
      sheet.style.translate = `0 ${off}px`;
      setScrim(g.op0 * (1 - clamp(off, 0, g.dist) / g.dist));
      g.samples.push({ t, y });
      while (g.samples.length > 2 && t - g.samples[0].t > VELOCITY_MS) g.samples.shift();
    }
    function velocity(st, t) {
      const s = st.samples, last = s[s.length - 1];
      if (s.length < 2 || t - last.t > 60) return 0;   // the finger stopped before it lifted
      const first = s[0];
      return last.t > first.t ? (last.y - first.y) / (last.t - first.t) : 0;   // px/ms, + down
    }
    function finish(t, cancelled) {
      const st = g; g = null;
      if (!st || !st.taken) return;
      const v = cancelled ? 0 : velocity(st, t), off = st.off;   // px/ms, + down
      const go = !cancelled && off > 0 && (off > st.h * DISMISS_FRACTION || (v > DISMISS_SPEED && off > FLICK_MIN));
      const Anim = A();
      sheet.style.removeProperty("will-change");
      if (go && typeof dismiss === "function") {
        dismiss(Math.max(0, v), off);
      } else if (Anim) {
        if (dialogScrim) Anim.openDialog(sheet, presetName, { velocity: v, fromY: off });   // card and ::backdrop spring back
        else {
          Anim.enter(sheet, presetName, { velocity: v, fromY: off });
          if (scrim) Anim.enter(scrim, "scrim", { velocity: v, fromY: off });
        }
      }
      // Anim has read the offset and the scrim's opacity (a dialog's ::backdrop too) and starts its first frame from
      // them; what is inline can go
      sheet.style.removeProperty("translate");
      if (sheet.getAttribute("style") === "") sheet.removeAttribute("style");
      clearScrim();
      if (scrim && !dialogScrim && scrim.getAttribute("style") === "") scrim.removeAttribute("style");
    }

    // ---- touch (a finger)
    function onTouchStart(e) {
      g = null;
      if (e.touches.length !== 1 || (enabled && !enabled()) || sheet.inert) return;
      const p = e.touches[0];
      g = { kind: "touch", id: p.identifier, x0: p.clientX, y0: p.clientY, target: e.target, handle: inHandle(e.target, p.clientY), taken: false, dead: false };
    }
    function onTouchMove(e) {
      if (!g || g.kind !== "touch") return;
      if (e.touches.length !== 1) { if (g.taken) finish(e.timeStamp, true); g = null; return; }
      const p = e.touches[0];
      if (!sheet.isConnected) { g = null; return; }
      if (!g.taken) {
        if (g.dead) return;
        const dx = p.clientX - g.x0, dy = p.clientY - g.y0;
        if (Math.abs(dx) < SLOP && Math.abs(dy) < SLOP) return;
        const vertical = Math.abs(dy) > Math.abs(dx);
        if (!vertical || (!g.handle && (dy < 0 || scrolledDown(g.target)))) { g.dead = true; return; }
        begin(g.y0, e.timeStamp);
      }
      if (e.cancelable) e.preventDefault();
      move(p.clientY, e.timeStamp);
    }
    function onTouchEnd(e) {
      if (!g || g.kind !== "touch") return;
      finish(e.timeStamp, e.type === "touchcancel");
      g = null;
    }

    // ---- mouse / pen
    function onPointerDown(e) {
      if (e.pointerType === "touch" || e.button !== 0 || (enabled && !enabled()) || sheet.inert) return;
      g = { kind: "pointer", id: e.pointerId, x0: e.clientX, y0: e.clientY, target: e.target, handle: inHandle(e.target, e.clientY), taken: false, dead: false };
    }
    function onPointerMove(e) {
      if (!g || g.kind !== "pointer" || e.pointerId !== g.id) return;
      if (!g.taken) {
        if (g.dead) return;
        const dx = e.clientX - g.x0, dy = e.clientY - g.y0;
        if (Math.abs(dx) < SLOP && Math.abs(dy) < SLOP) return;
        if (Math.abs(dy) <= Math.abs(dx) || (!g.handle && (dy < 0 || scrolledDown(g.target)))) { g.dead = true; return; }
        try { sheet.setPointerCapture(e.pointerId); } catch (err) { /* gone */ }
        begin(g.y0, e.timeStamp);
        const swallow = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
        addEventListener("click", swallow, { capture: true, once: true });
        setTimeout(() => removeEventListener("click", swallow, true), 0);
      }
      move(e.clientY, e.timeStamp);
    }
    function onPointerUp(e) {
      if (!g || g.kind !== "pointer" || e.pointerId !== g.id) return;
      finish(e.timeStamp, e.type === "pointercancel");
      g = null;
    }

    sheet.addEventListener("touchstart", onTouchStart, { passive: true });
    sheet.addEventListener("touchmove", onTouchMove, { passive: false });
    sheet.addEventListener("touchend", onTouchEnd, { passive: true });
    sheet.addEventListener("touchcancel", onTouchEnd, { passive: true });
    sheet.addEventListener("pointerdown", onPointerDown);
    sheet.addEventListener("pointermove", onPointerMove);
    sheet.addEventListener("pointerup", onPointerUp);
    sheet.addEventListener("pointercancel", onPointerUp);

    function detach() {
      if (attached.get(sheet) !== detach) return;
      attached.delete(sheet);
      sheet.removeEventListener("touchstart", onTouchStart);
      sheet.removeEventListener("touchmove", onTouchMove);
      sheet.removeEventListener("touchend", onTouchEnd);
      sheet.removeEventListener("touchcancel", onTouchEnd);
      sheet.removeEventListener("pointerdown", onPointerDown);
      sheet.removeEventListener("pointermove", onPointerMove);
      sheet.removeEventListener("pointerup", onPointerUp);
      sheet.removeEventListener("pointercancel", onPointerUp);
      if (g && g.taken) { sheet.style.removeProperty("translate"); clearScrim(); }
      g = null;
    }
    attached.set(sheet, detach);
    return detach;
  }

  window.SheetDrag = { attach };
})();
