// The app's own right-click menu, and click / shift-click / command-click selection for sidebar rows.
// Used by the chat list (app.js), the Code session list (code.js) and the Archive window (archive.js).
//
//   ContextMenu.show({ x, y }, [
//     { label: "Pin", key: "P", icon: svg, run: () => … },
//     { label: "Mark as read", key: "U", disabled: true },
//     { separator: true },
//     { label: "Delete", key: "D", danger: true, run: () => … },
//   ]);
//   items may also carry `heading: "3 selected"` (a quiet, non-clickable line). A letter in `key` is the
//   shortcut while the menu is open. The menu closes on Esc, a click or tap outside, the wheel, or the window turning.
//
//   const sel = RowSelect.create({ container, row: ".chat-item", onMenu: (ids, e, row) => ContextMenu.show(…) });
//   sel.paint()   after the rows are rebuilt: keeps the selection, marks the selected rows
//   sel.ids()     the selected ids, in the order the rows are shown; sel.clear()
//   Rows carry data-id. A plain click opens the row as usual (and clears the selection); ⌘/Ctrl-click
//   toggles a row; Shift-click selects the run from the last row you picked; right-click on a selected row
//   acts on the whole selection, on any other row on that row alone. Esc clears the selection.
(() => {
  "use strict";
  if (window.ContextMenu) return;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  let open = null;   // { pop, off, restore }
  const IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

  function close({ restoreFocus = false } = {}) {
    if (!open) return;
    const { pop, off, restore } = open;
    open = null;
    off();
    // the menu is already closed as far as the page can tell; only the picture lingers
    if (window.Anim) Anim.leave(pop, "pop"); else pop.remove();
    if (restoreFocus && restore?.isConnected) restore.focus({ preventScroll: true });
  }

  function show(at, items, { label = "Actions" } = {}) {
    close();
    items = items.filter(Boolean);
    while (items[0]?.separator) items.shift();
    while (items.at(-1)?.separator) items.pop();
    if (!items.length) return null;
    const pop = el("div", "pop ctx-menu");
    pop.setAttribute("role", "menu");
    pop.setAttribute("aria-label", label);
    const rows = [];
    for (const it of items) {
      if (it.separator) { const s = el("div", "ctx-sep"); s.setAttribute("role", "separator"); pop.append(s); continue; }
      if (it.heading) { pop.append(el("div", "ctx-head", it.heading)); continue; }
      const b = el("button", "ctx-item" + (it.danger ? " danger" : ""));
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.tabIndex = -1;
      if (it.disabled) b.setAttribute("aria-disabled", "true");
      if (it.icon) { const i = el("span", "ctx-icon"); i.innerHTML = it.icon; b.append(i); }
      b.append(el("span", "ctx-label", it.label));
      if (it.key) b.append(el("kbd", "ctx-key", it.key));
      b.addEventListener("click", () => {
        if (it.disabled) return;
        close();
        it.run?.();
      });
      b.addEventListener("pointermove", () => { if (document.activeElement !== b && !it.disabled) b.focus({ preventScroll: true }); });
      pop.append(b);
      rows.push({ b, it });
    }
    // inside an open modal dialog (the Archive window) it must live in the dialog, or the dialog covers it
    (document.querySelector("dialog:modal") || document.body).append(pop);

    // place at the pointer, kept inside the window
    const m = 8, w = pop.offsetWidth, h = pop.offsetHeight;
    const x = Math.max(m, Math.min(at.x, innerWidth - w - m));
    const y = at.y + h + m > innerHeight ? Math.max(m, at.y - h) : at.y;
    pop.style.left = x + "px";
    pop.style.top = Math.max(m, y) + "px";
    window.Anim?.origin(pop, { left: at.x, right: at.x, top: at.y, bottom: at.y }, { up: y !== at.y });   // grows from the cursor
    window.Anim?.enter(pop, "pop");

    const live = () => rows.filter((r) => !r.it.disabled).map((r) => r.b);
    const onDown = (e) => { if (!pop.contains(e.target)) close(); };
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const list = live(), i = list.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close({ restoreFocus: true }); return; }
      if (e.key === "Tab") { close(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); list[(i + 1) % list.length]?.focus(); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); list[(i - 1 + list.length) % list.length]?.focus(); return; }
      if (e.key === "Home") { e.preventDefault(); list[0]?.focus(); return; }
      if (e.key === "End") { e.preventDefault(); list.at(-1)?.focus(); return; }
      if (e.key === "Enter" || e.key === " ") { if (i >= 0) { e.preventDefault(); list[i].click(); } return; }
      if (e.key.length === 1) {
        const hit = rows.find((r) => r.it.key && r.it.key.toLowerCase() === e.key.toLowerCase());
        if (hit) { e.preventDefault(); e.stopPropagation(); if (!hit.it.disabled) hit.b.click(); }
      }
    };
    // a phone's keyboard coming or going resizes the window without moving anything the menu belongs to
    const w0 = innerWidth;
    const onAway = (e) => {
      if ((e.type === "scroll" || e.type === "wheel") && pop.contains(e.target)) return;
      if (e.type === "resize" && innerWidth === w0) return;
      close();
    };
    const restore = document.activeElement;
    addEventListener("pointerdown", onDown, true);
    addEventListener("contextmenu", onDown, true);
    addEventListener("keydown", onKey, true);
    // the user scrolling (a wheel; a finger presses outside first) closes it, not a page that scrolls by itself
    // (a streaming reply following its end closed it the moment it opened)
    addEventListener("wheel", onAway, { capture: true, passive: true });
    addEventListener("resize", onAway);
    addEventListener("blur", onAway);
    open = { pop, restore, off() {
      removeEventListener("pointerdown", onDown, true); removeEventListener("contextmenu", onDown, true);
      removeEventListener("keydown", onKey, true); removeEventListener("wheel", onAway, { capture: true });
      removeEventListener("resize", onAway); removeEventListener("blur", onAway);
    } };
    // a menu opened from the keyboard starts on its first item; from the pointer it waits for one
    if (at.keyboard) live()[0]?.focus({ preventScroll: true });
    else pop.tabIndex = -1, pop.focus({ preventScroll: true });
    return pop;
  }

  // ---------------------------------------------------------------- row selection
  function create({ container, row: rowSel, onMenu, onOpen }) {
    const picked = new Set();
    let anchor = null;
    const rows = () => [...container.querySelectorAll(rowSel)].filter((r) => r.dataset.id);
    const idOf = (r) => r.dataset.id;

    function paint() {
      const here = new Set(rows().map(idOf));
      for (const id of [...picked]) if (!here.has(id)) picked.delete(id);
      if (anchor && !here.has(anchor)) anchor = null;
      for (const r of rows()) {
        const on = picked.has(idOf(r));
        r.classList.toggle("selected", on);
        if (on) r.setAttribute("aria-selected", "true"); else r.removeAttribute("aria-selected");
      }
      container.classList.toggle("has-selection", picked.size > 1);
    }
    function set(ids, a = anchor) { picked.clear(); for (const id of ids) picked.add(id); anchor = a; paint(); }
    const clear = () => { if (picked.size || anchor) { picked.clear(); anchor = null; paint(); } };
    const ids = () => rows().map(idOf).filter((id) => picked.has(id));

    // iPhone and iPad send no contextmenu for a long press, so the menu comes from a press held still
    // (Android sends one; a mouse right-clicks). The tap that ends it doesn't open the row.
    let held = null, swallow = false;
    if (IOS) {
      const drop = () => { clearTimeout(held?.timer); held = null; };
      container.addEventListener("touchstart", (e) => {
        drop(); swallow = false;
        const r = e.touches.length === 1 && e.target.closest(rowSel);
        if (!r || !container.contains(r) || !r.dataset.id || e.target.closest(".rename, input, textarea, button")) return;
        const t = e.touches[0];
        held = { x: t.clientX, y: t.clientY, timer: setTimeout(() => {
          held = null; swallow = true;
          const id = idOf(r);
          if (!picked.has(id)) set([id], id);
          navigator.vibrate?.(10);
          onMenu?.(ids(), { x: t.clientX, y: t.clientY }, r);
        }, 480) };
      }, { passive: true });
      container.addEventListener("touchmove", (e) => {
        const t = e.touches[0];
        if (held && (Math.abs(t.clientX - held.x) > 8 || Math.abs(t.clientY - held.y) > 8)) drop();
      }, { passive: true });
      container.addEventListener("touchend", (e) => {
        drop();
        if (swallow) { e.preventDefault(); setTimeout(() => { swallow = false; }, 400); }
      }, { passive: false });
      container.addEventListener("touchcancel", drop, { passive: true });
    }
    container.addEventListener("click", (e) => {
      if (swallow) { swallow = false; e.preventDefault(); e.stopPropagation(); return; }
      const r = e.target.closest(rowSel);
      if (!r || !container.contains(r) || !r.dataset.id || e.button) return;
      if (e.target.closest(".chat-tools, .rename, input, textarea")) return;
      const id = idOf(r);
      // the row that is open counts as picked: clicking a chat and then ⌘/Shift-clicking another starts from it
      const active = container.querySelector(rowSel + ".active")?.dataset.id || null;
      const from = picked.size ? anchor : (active || anchor);
      if (e.shiftKey && from) {
        e.preventDefault();
        const all = rows().map(idOf), a = all.indexOf(from), b = all.indexOf(id);
        if (a >= 0 && b >= 0) set(all.slice(Math.min(a, b), Math.max(a, b) + 1), from);
        return;
      }
      if (e.metaKey || e.ctrlKey || e.shiftKey) {
        e.preventDefault();
        const base = active || anchor;      // (a plain click is the anchor before the open chat has repainted)
        if (!picked.size && base && base !== id) picked.add(base);
        if (picked.has(id)) picked.delete(id); else picked.add(id);
        anchor = id;
        paint();
        return;
      }
      if (picked.size) { picked.clear(); paint(); }
      anchor = id;       // a plain click is where a Shift-click range starts
      onOpen?.(id, r, e);
    }, true);

    container.addEventListener("contextmenu", (e) => {
      const r = e.target.closest(rowSel);
      if (!r || !container.contains(r) || !r.dataset.id || e.target.closest(".rename, input, textarea")) return;
      e.preventDefault();
      const id = idOf(r);
      if (!picked.has(id)) set([id], id);
      onMenu?.(ids(), { x: e.clientX, y: e.clientY }, r);
    });
    // the menu key, or Shift+F10, on a focused row
    container.addEventListener("keydown", (e) => {
      const r = e.target.closest?.(rowSel);
      if (!r || !r.dataset.id || !(e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey))) return;
      e.preventDefault();
      const id = idOf(r);
      if (!picked.has(id)) set([id], id);
      const b = r.getBoundingClientRect();
      onMenu?.(ids(), { x: b.left + 24, y: b.bottom - 4, keyboard: true }, r);
    });
    // Esc puts the selection away (unless a menu or dialog has it)
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !picked.size || open || document.querySelector("dialog[open]:not(.dlg-archive)")) return;
      if (container.offsetParent === null) return;
      clear();
    });
    return { paint, clear, ids, has: (id) => picked.has(id), get size() { return picked.size; }, set };
  }

  window.ContextMenu = { show, close, get isOpen() { return !!open; } };
  window.RowSelect = { create };
})();
