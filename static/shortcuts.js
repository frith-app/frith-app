// Shared keyboard guard and app-level actions.
//
//   ShielKeys.shouldIgnore(e, { allowInModal, allowInInput })
//       true when a global shortcut must leave this keydown alone:
//         - an IME is composing, or another handler already used the key (defaultPrevented)
//         - the key came from the terminal (.xterm): Escape and every Ctrl chord belong to the shell on every
//           platform; on macOS a Cmd chord (metaKey without ctrlKey) never reaches a shell, so it still works
//         - a <dialog> is open, unless allowInModal
//         - a text field has focus, only when allowInInput is false (the default lets chords through; a bare
//           key such as "?" passes false)
//   ShielKeys.chord(e, key, { shift, alt })
//       exact match: Cmd or Ctrl held, shift and alt exactly as asked, so Cmd+Shift+1 never fires Cmd+1.
//       `key` is e.key (lower case) or "Digit1"-style e.code for digits and punctuation.
//   ShielKeys.MAC, ShielKeys.MOD ("⌘" or "Ctrl")
//
//   ShielActions = { openPalette, newPrimary, switchMode(mode), openSettings, toggleSidebar, toggleSidePanel }
//       the app's own entry points behind one name each, for the keyboard handlers and for the desktop shell
//       (tray and menu call window.ShielActions?.x?.()). Each does nothing when its target does not exist.
(() => {
  "use strict";
  if (window.ShielKeys) return;

  const MAC = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");
  const EDITABLE = "input, textarea, select, [contenteditable=''], [contenteditable='true']";

  function shouldIgnore(e, { allowInModal = false, allowInInput = true } = {}) {
    if (e.isComposing || e.defaultPrevented) return true;
    const t = e.target instanceof Element ? e.target : null;
    if (t?.closest(".xterm")) {
      if (e.key === "Escape" || e.ctrlKey) return true;
      if (!(MAC && e.metaKey)) return true;
    }
    if (!allowInModal && document.querySelector("dialog[open]")) return true;
    if (!allowInInput && t?.closest(EDITABLE)) return true;
    return false;
  }

  function chord(e, key, { shift = false, alt = false } = {}) {
    if (!(e.metaKey || e.ctrlKey) || (e.metaKey && e.ctrlKey)) return false;
    if (!!e.shiftKey !== !!shift || !!e.altKey !== !!alt) return false;
    return /^(Digit|Key|Numpad)/.test(key) ? e.code === key : String(e.key).toLowerCase() === key;
  }

  window.ShielKeys = { shouldIgnore, chord, MAC, MOD: MAC ? "⌘" : "Ctrl" };

  const PAGES = /^#(image|code|settings|archive|connectors|memory)/;
  const tab = (m) => document.querySelector(`.modes [data-mode="${m}"]`);
  const tabShown = (m) => { const b = tab(m); return !!b && !b.hidden && !b.closest("[hidden]"); };

  window.ShielActions = {
    openPalette() { window.Palette?.open?.(); },
    // Code mode: a new session. Anywhere else (Settings, Archive, Image, Connectors, Memory too): Chat, empty.
    newPrimary() {
      const mode = window.appShell?.mode;
      if (mode === "code" && window.CodeView?.newSession) { window.CodeView.newSession(); return; }
      if (PAGES.test(location.hash)) window.nav?.("");
      document.getElementById("newChatTop")?.click();
    },
    switchMode(m) {
      if (m !== "chat" && m !== "image" && m !== "code") return;
      if (!tabShown(m)) return;
      if (m === "chat" && location.hash.startsWith("#memory")) window.nav?.("");
      window.appShell?.setMode?.(m);
    },
    openSettings() { window.appShell?.openSettings?.() ?? window.nav?.("settings"); },
    toggleSidebar() {
      if (matchMedia("(min-width: 861px)").matches) document.getElementById("sidebarToggle")?.click();
      else window.appShell?.openDrawer?.();
    },
    toggleSidePanel() { window.SidePanel?.toggle?.(); },
  };
})();
