// Icon-only button tooltips.
// Rules enforced here:
//   1. Tooltips apply ONLY to icon-only buttons (buttons with an icon/graphic and no visible text label).
//   2. Use `data-tooltip="..."` for visual tooltip copy (1–3 words) and `aria-label` for full accessible names.
//   3. Disabled completely on mobile and touch-screen devices ((hover: none), (pointer: coarse), or touch input).
(() => {
  "use strict";
  if (window.Tooltip) return;
  const DELAY = 350, WARM = 1000;   // first tip after 350ms; moving to a neighbour within 1s is instant
  const BTN_SEL = [
    "[data-tooltip]",
    "button[title]",
    "[role='button'][title]",
    "input[type='button'][title]",
    "input[type='submit'][title]",
    "input[type='reset'][title]",
    "a.icon-btn[title]",
    "a.stage-btn[title]",
    "label.icon-btn[title]",
    "label.attach[title]",
  ].join(", ");
  const NO_HOVER_MQ = "(hover: none), (pointer: coarse)";

  let tip = null, timer = 0, cur = null, lastHide = 0, lastFor = null, touchInput = false;

  const isTouchEnv = () => {
    try { return window.matchMedia?.(NO_HOVER_MQ).matches ?? false; }
    catch { return false; }
  };

  function hasVisibleText(el) {
    const walk = (node) => {
      for (let c = node.firstChild; c; c = c.nextSibling) {
        if (c.nodeType === 3) {
          if (c.nodeValue.trim()) return true;
        } else if (c.nodeType === 1) {
          const tag = c.tagName.toUpperCase();
          if (tag === "SVG" || tag === "STYLE" || tag === "SCRIPT" || tag === "NOSCRIPT" || (typeof SVGElement !== "undefined" && c instanceof SVGElement)) continue;
          if (c.hidden || c.getAttribute("aria-hidden") === "true" || c.classList.contains("sr-only")) continue;
          const cs = getComputedStyle(c);
          if (cs.display === "none" || cs.visibility === "hidden") continue;
          if (walk(c)) return true;
        }
      }
      return false;
    };
    return walk(el);
  }

  function isButtonLike(el) {
    if (!(el instanceof Element)) return false;
    const tag = el.tagName;
    if (tag === "BUTTON") return true;
    if (tag === "INPUT") return ["button", "submit", "reset"].includes((el.getAttribute("type") || "").toLowerCase());
    if (el.getAttribute("role") === "button") return true;
    if (tag === "A" || tag === "LABEL") {
      return el.classList.contains("icon-btn")
        || el.classList.contains("stage-btn")
        || el.classList.contains("attach")
        || (!!el.querySelector("svg, img, .ico, .shape-box") && !hasVisibleText(el));
    }
    return false;
  }

  function hasIconGraphic(el) {
    return el.classList.contains("icon-btn") || !!el.querySelector("svg, img, .ico, .shape-box");
  }

  function isIconOnlyButton(el) {
    if (!isButtonLike(el)) return false;
    if (el.disabled) return false;
    if (!hasIconGraphic(el)) return false;
    return !hasVisibleText(el);
  }

  function readTip(el) {
    if (!(el instanceof Element)) return "";
    // Always suppress native browser tooltips on buttons so labeled buttons never show `title` either.
    const nativeTitle = el.getAttribute("title");
    if (nativeTitle != null) el.removeAttribute("title");

    if (!isIconOnlyButton(el)) return "";

    let text = (el.getAttribute("data-tooltip") || "").trim();
    if (!text && nativeTitle && nativeTitle.trim()) {
      text = nativeTitle.trim();
      el.setAttribute("data-tooltip", text);
    }
    if (text && !el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby")) {
      el.setAttribute("aria-label", text);
    }
    return text;
  }

  // The tip fades out (Anim "tip") instead of vanishing; `fast` removes it at once, which show() uses so a
  // tip re-shown on the next button never stacks on the one still fading.
  const leaving = new Set();
  function hide(fast) {
    clearTimeout(timer); timer = 0;
    if (tip) {
      const t = tip;
      tip = null; lastHide = Date.now(); lastFor = t._for || null;
      if (fast === true || !window.Anim) t.remove();
      else { leaving.add(t); Anim.leave(t, "tip").then(() => leaving.delete(t)); }
    }
    cur = null;
  }
  const purge = () => { for (const n of leaving) { Anim.cancel?.(n); n.remove(); } leaving.clear(); };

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
    if (isTouchEnv() || touchInput || !el.isConnected || !isIconOnlyButton(el)) { hide(); return; }
    const text = (el.getAttribute("data-tooltip") || "").trim();
    if (!text) { hide(); return; }
    // re-hovering the button whose tip is still fading out: reverse that same tip from where it is
    const back = [...leaving].find((n) => n._for === el);
    if (back && window.Anim) {
      hide(true);
      leaving.delete(back); purge();
      cur = el; tip = back;
      tip.textContent = text;
      place(el);
      Anim.enter(tip, "tip");
      return;
    }
    hide(true); purge();
    cur = el;
    tip = document.createElement("div");
    tip._for = el;
    tip.className = "tooltip";
    tip.setAttribute("role", "tooltip");
    tip.textContent = text;
    if (Date.now() - lastHide < WARM && lastFor !== el) tip.classList.add("instant");
    (el.closest("dialog:modal") || document.querySelector("dialog:modal") || document.body).append(tip);
    place(el);
    // hopping to a different neighbouring button within the warm window swaps at once; a first tip, or the same
    // button's tip coming back after it finished fading, fades in
    if (!tip.classList.contains("instant")) window.Anim?.enter(tip, "tip");
  }

  function arm(el, delay) {
    if (isTouchEnv() || touchInput) { hide(); return; }
    if (el === cur) return;
    hide();
    if (!readTip(el)) return;
    const wait = Date.now() - lastHide < WARM ? 0 : delay;
    timer = setTimeout(() => show(el), wait);
    cur = el;
  }

  function set(el, text) {
    if (!(el instanceof Element)) return;
    el.removeAttribute("title");
    const t = String(text || "").trim();
    if (t && isButtonLike(el)) {
      el.setAttribute("data-tooltip", t);
      if (!el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby") && !hasVisibleText(el)) {
        el.setAttribute("aria-label", t);
      }
      if (cur === el && tip) {
        if (isIconOnlyButton(el)) { tip.textContent = t; place(el); }
        else hide();
      }
    } else {
      el.removeAttribute("data-tooltip");
      if (cur === el) hide();
    }
  }

  const target = (e) => (e.target instanceof Element ? e.target.closest(BTN_SEL) : null);

  document.addEventListener("touchstart", () => { touchInput = true; hide(); }, { capture: true, passive: true });
  document.addEventListener("pointerover", (e) => {
    const el = target(e);
    if (e.pointerType && e.pointerType !== "mouse") {
      touchInput = true;
      if (el) el.removeAttribute("title");
      hide();
      return;
    }
    if (!e.pointerType || isTouchEnv()) {
      if (el) el.removeAttribute("title");
      hide();
      return;
    }
    touchInput = false;
    if (!el) { if (cur && !cur.contains(e.target)) hide(); return; }
    arm(el, DELAY);
  });
  document.addEventListener("pointermove", (e) => {
    if (e.pointerType === "mouse") touchInput = false;
  }, { passive: true });
  document.addEventListener("pointerout", (e) => {
    if (cur && !cur.contains(e.relatedTarget)) hide();
  });
  document.addEventListener("focusin", (e) => {
    if (isTouchEnv() || touchInput) return;
    const el = target(e);
    if (el && el.matches(":focus-visible")) arm(el, DELAY);
  });
  document.addEventListener("focusout", hide);
  document.addEventListener("pointerdown", (e) => {
    if (e.pointerType && e.pointerType !== "mouse") touchInput = true;
    hide();
  }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") hide();
    else if (e.key === "Tab" || e.key.startsWith("Arrow")) touchInput = false;
  }, true);
  document.addEventListener("visibilitychange", hide);
  addEventListener("blur", hide);
  addEventListener("scroll", hide, true);
  addEventListener("resize", hide);

  window.Tooltip = { hide: () => hide(), set, isIconOnlyButton };
})();
