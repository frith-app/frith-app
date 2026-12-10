// Shiel Desktop: no browser right-click menu on the app's own UI.
// The native menu stays where it helps: in text fields (cut / copy / paste / spelling) and over
// a selection inside conversation text (copy / look up). Everywhere else, including every image,
// it's suppressed, so there's no "Save Image As…", "Reload" or "Inspect" on the chrome.
// Shiel's own context menus call preventDefault themselves and keep working: this listener
// runs in the bubble phase and never stops propagation. Paired with lockdown.css.
(() => {
  "use strict";
  if (window.__shielLockdown) return;
  window.__shielLockdown = true;

  const EDITABLE = 'input:not([type="button"], [type="submit"], [type="reset"], [type="checkbox"], [type="radio"], [type="range"], [type="color"], [type="file"]), textarea, [contenteditable]:not([contenteditable="false"])';
  const READABLE = ".msg .bubble, .msg .body, .msg .error-text, .thinking .thoughts, .code-out, .img-lightbox .lb-prompt, .img-lightbox .lb-neg, "
    + ".code-diff, .dview-file, .generated-file-preview, .cc-output, .vdoc-md";
  const MEDIA = "img, svg, video, canvas, picture";

  function selectionInside(target) {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return false;
    // the selection may span several readable blocks (diff hunks inside one file): any readable ancestor of it will do
    const at = sel.getRangeAt(0).commonAncestorContainer;
    for (let box = target.closest(READABLE); box; box = box.parentElement?.closest(READABLE)) if (box.contains(at)) return true;
    return false;
  }

  document.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented) return;
    const t = e.target instanceof Element ? e.target : e.target?.parentElement;
    if (!t) return e.preventDefault();
    if (t.closest(EDITABLE) && !t.disabled) return;
    if (!t.closest(MEDIA) && selectionInside(t)) return;
    e.preventDefault();
  });

  // Dragging an image or link out of the window would hand the OS a file or URL.
  document.addEventListener("dragstart", (e) => {
    const t = e.target instanceof Element ? e.target : e.target?.parentElement;
    if (t?.closest(EDITABLE)) return;
    if (t?.closest("a, img, svg, video, canvas, picture")) e.preventDefault();
  });
})();
