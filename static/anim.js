// Shiel's one way to animate something entering, leaving or moving (window.Anim). Dependency-free: no animation
// library. Load order: anim.js before any other app script except touch.js. Without Element.animate everything
// degrades to an instant show/hide.
//
// HOW IT DRAWS. Native Web Animations on the individual CSS properties `opacity`, `translate` and `scale`
// (`el.animate(..., { fill: "both" })`), so they run on the compositor and keep going while the main thread is
// busy rendering a streamed reply. A spring is a small built-in damped-spring solver (Anim.spring, the same maths
// as the spring generator of motion.dev, which it replaced) sampled once into a handful of keyframes. Every spring
// channel is a multi-keyframe animation whose keyframes each carry the keyword `linear` and which has no
// effect-level easing: the values are interpolated here, not by a CSS linear-easing function. Why: WebKit
// (iPhone, Home Screen apps) cannot run an animation on the compositor when its easing is a linear-easing
// function with points (or steps), so that would put every spring back on the main thread, the very thread a
// streamed reply keeps busy; the plain `linear` keyword and cubic-bezier() are accelerated. Tweens stay two
// keyframes with a cubic-bezier easing. An interrupt (enter mid-leave, reopen mid-close) reads the current
// computed values and starts the new animation from them, so there is no jump (a drag hands its speed over with the
// `velocity` option, below). Anim never touches `transform`: the individual properties compose with it (order: translate, scale, then transform),
// so a resting transform such as `.toast { transform: translateX(-50%) }` survives. When an animation settles
// Anim cancels it, leaving nothing inline. Surface authors:
//   - Do not put enter/exit keyframes, `animation:` or `transition: opacity/transform` for entering on an
//     element you animate with Anim. The hidden start state is applied by Anim.enter, synchronously, before the
//     first paint; the element's CSS describes only its rest state.
//   - Rest state must be opacity 1 with no `translate`/`scale` of its own.
//   - Set `transform-origin` in CSS or with Anim.origin (scale grows from it).
//   - Never animate `transform`, `translate`, `scale` or `opacity` on the same element yourself while Anim does.
//
// API (every function is safe to call with a missing element)
//   Anim.reduced()                       true when the person prefers reduced motion. Then enter and leave (and the
//                                        dialog backdrop) are short opacity-only cross-fades, 150 ms in and 120 ms
//                                        out, with no translate, scale, bounce or morph (as on iOS: reduced motion
//                                        cross-fades rather than cuts). Anim.flip and Disclose still apply at once.
//   Anim.spring({ visualDuration, bounce = 0, velocity = 0 }) -> { ms, frames }
//                                        The settle curve of a 0 -> 1 spring (visualDuration in seconds, bounce 0..1;
//                                        mass 1, stiffness (2PI / (1.2 * visualDuration))^2, damping ratio
//                                        clamp(.05, 1, 1 - bounce), settled at |1 - x| <= .005 and |v| <= .01 per
//                                        second). velocity: the starting speed in progress per second (1 = the whole
//                                        travel in one second; negative moves away first). Cached (the key includes
//                                        velocity, rounded to .1) and frozen. `ms` is the settle time in ms (50 ms steps,
//                                        at most 2000). `frames` is an ascending array of [offset, progress]
//                                        pairs: offset 0..1 of `ms`, first [0, 0], last [1, 1], at most ~40,
//                                        progress above 1 where it overshoots. Linear interpolation between them
//                                        stays within ~.003 of the true curve, so a caller can draw it with
//                                        frames.map(([offset, p]) => ({ offset, prop: from + (to - from) * p,
//                                        easing: "linear" })) and a duration of `ms`.
//   Anim.presets                         { name: { in, out } } (see below). Tune values here only.
//   Anim.enter(el, preset = "pop", { origin, up, dy, dx, dir, delay, velocity, fromY, source, live, travel } = {}) -> { finished, stop() }   (stop snaps to rest)
//                                        Hides el at the preset's start state now, then springs to rest. If el
//                                        is mid-leave, that leave is cancelled (its then() never runs, inert is
//                                        cleared, its promise resolves) and el springs back to rest from its
//                                        current opacity, offset, scale and velocity: no restart, no blink.
//                                        origin: an anchor rect, forwarded to Anim.origin (with `up`).
//                                        dy / dx: start offset override, px number or "100%" string.
//                                        dir: for slideX, the side el comes from ("left"|"right"|-1|1).
//                                        delay: seconds (use Anim.stagger for lists).
//                                        fromY: the px offset a drag left el at; the move starts there (a spring
//                                        back to rest), from the element's current opacity and scale, and its inline
//                                        drag `translate` (and a scrim's inline opacity from Anim.scrimTo) is
//                                        replaced by the animation's first frame in the same task: no jump.
//                                        velocity: px per ms along y at that moment (positive = down), handed to the
//                                        spring (converted to progress per second over the distance left). A scrim
//                                        takes the same velocity and fromY and follows the sheet's curve exactly.
//                                        live: start every channel from its current computed value (implied by fromY).
//                                        source: the DOMRect (or element) of the control that opened it; "sheet" and
//                                        "modal" then grow from it (see MORPH). Ignored when fromY is given or el is
//                                        coming back from a leave.
//   Anim.leave(el, preset = "fade", { then, dy, velocity, fromY, source, travel } = {}) -> Promise
//                                        Marks el inert with pointer-events none at once, animates it away, runs
//                                        then() (default el.remove()), resolves after then(). A second call on a
//                                        leaving element returns the same promise. A later Anim.enter or
//                                        Anim.cancel cancels it. A leave always ends by timer too, so a
//                                        background tab (no animation frames) never leaves it stuck.
//                                        dy: exit offset override, px number or "100%" string, like enter's dy.
//                                        Only needed for an unusual exit: the "sheet" preset already measures the
//                                        element's distance to the viewport bottom (edgeDy) for both its enter and
//                                        exit, so a phone sheet inset above the edge leaves no sliver on its first
//                                        or last frame.
//                                        Default preset: "fade". (closeDialog and guardDialog default to "modal".)
//                                        fromY, velocity: as for enter; a drag-dismiss leaves from fromY with the
//                                        release speed, so it never jumps and finishes sooner when flicked. Always
//                                        slides down (no morph). travel: for the "scrim" preset only, the sheet's
//                                        full px distance (defaults to the last sheet measured), so the scrim's
//                                        speed matches the sheet's. source: shrink back into that rect if it is
//                                        still on screen (see MORPH), else slide away as usual.
//   Anim.scrimTo(scrimEl, progress)      While dragging: cancel anything running on the scrim and set its opacity to
//                                        progress (0 hidden .. 1 fully dimmed) at once. The next Anim.enter/leave
//                                        of that scrim continues from here and clears the inline value.
//   Anim.cancel(el)                      Stop any leave and any running Anim animation on el and snap it to rest:
//                                        clear inert and inline values, skip then(), resolve the promise. Prefer
//                                        Anim.enter for a smooth reopen.
//   Anim.openDialog(dlg, preset = "modal", opts)
//                                        showModal() if not open, plays the enter, and fades the ::backdrop with
//                                        dlg.animate(..., { pseudoElement: "::backdrop" }) . Reopening mid-close continues from the current card and
//                                        backdrop values. Returns the enter controls.
//   Anim.closeDialog(dlg, preset = "modal", returnValue, { source, velocity, fromY }) -> Promise
//                                        Animates the card and backdrop out, then dlg.close(returnValue), so the
//                                        normal "close" event still fires. No-op if not open. The backdrop runs the
//                                        card's own spring (same frames, same duration) mapped onto opacity.
//   Anim.guardDialog(dlg, preset)        Esc (the "cancel" event) runs the animated close. Idempotent; returns dlg.
//   Anim.origin(pop, anchorRect, { up }) Point pop's transform-origin at its anchor (centre x clamped to the pop,
//                                        the edge nearest the anchor) and record the slide direction used by the
//                                        pop preset (opens downward: slides in from above; `up`: from below). For a point (context menu at
//                                        the cursor) pass { left: x, right: x, top: y, bottom: y }. Call after
//                                        placing the pop and before Anim.enter.
//   Anim.flip(elements, mutate) -> Promise
//                                        FLIP for layout changes (a list closing a gap, items reordering): measure
//                                        every element's rect, run mutate() (sync or async), invert with
//                                        `translate`, spring to identity. Position only, no scale. Don't flip an
//                                        element that is entering or leaving. Resolves when settled.
//   Anim.stagger(els, preset = "item", { each = 0.03, ...opts }) -> { finished, stop() }
//                                        Anim.enter on each element with delay i * each.
//
// MORPH (iOS 26: things grow out of the control that opened them). With `source` the "sheet" and "modal" presets
// start at the source's centre, scaled to max(.35, source width / el width) (at most .9), at opacity 0, and spring to
// rest; opacity rises over the first 40% of the move. On leave they shrink back into the source (opacity falls over
// the last 40%) when it is still on screen. transform-origin is set to the point of el nearest the source and put
// back afterwards; only `translate`, `scale` and `opacity` are animated. Never for an element at least 80% of the
// viewport wide: a full-width (phone) sheet always slides up from the bottom of the screen and back down.
//
// PRESETS. Each has `in: { from, transition }` (animates from `from` to rest: opacity 1, offsets 0, scale 1) and
// `out: { to, transition, gate }` (animates from wherever it is to `to`). `transition` is { default, opacity?, x?, y?, scale? }:
// `default` for every value, per-value overrides by name (opacity, x, y, scale); an entry may carry `delay` (s).
// Exits are bounce-0 springs that move from the first frame (no ease-in tween with a dead start) and are shorter
// than enters; only opacity-only exits under 100 ms (tip, fade) are ease-out tweens. `gate` (default "opacity") is the
// value whose finish ends the leave: a tween ends it when it finishes, a spring when it has covered 99% of its travel
// (read from the sampled frames), with a timer backstop in both cases. Offsets are px, or a
// "NN%" string. `dirY`/`dirX` mean the sign follows the anchor direction (see Anim.origin) or `dir`.
//   pop     anchored menus and popovers          modal   centred dialogs, lightboxes' cards
//   sheet   phone bottom sheets                  toast   notices rising into place
//   tip     tooltips (almost a fade)             fade    backdrops, scrims
//   scrim   the dimming behind a phone sheet: the sheet's own spring (same frames and duration), on opacity
//   slideX  side panes (`dir` option)            item    list / stream items, made for staggering
(() => {
  "use strict";
  if (window.Anim) return;

  const mq = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : null;
  const reduced = () => !!(mq && mq.matches);

  // ------------------------------------------------------------------ presets
  const spr = (visualDuration, bounce = 0) => ({ type: "spring", visualDuration, bounce });
  const out = (ms, ease = "easeOut") => ({ duration: ms / 1000, ease });   // opacity-only exits under 100 ms
  const SHEET_IN = spr(.24, .1), SHEET_OUT = spr(.20);
  const presets = {
    pop: {
      in: { from: { opacity: 0, scale: .90, y: 6 }, dirY: true,
            transition: { default: spr(.20, .15), opacity: { duration: .12, ease: "easeOut" } } },
      out: { to: { opacity: 0, scale: .96, y: 3 }, dirY: true, transition: { default: spr(.12) } },
    },
    modal: {
      in: { from: { opacity: 0, scale: .94, y: 10 },
            transition: { default: spr(.26, .1), opacity: { duration: .16, ease: "easeOut" } } },
      out: { to: { opacity: 0, scale: .97, y: 4 }, transition: { default: spr(.16) } },
    },
    sheet: {
      in: { from: { y: "100%" }, edge: true, transition: { default: SHEET_IN } },
      out: { to: { y: "100%" }, edge: true, gate: "y", transition: { default: SHEET_OUT } },
    },
    toast: {
      in: { from: { opacity: 0, y: 12, scale: .985 },
            transition: { default: spr(.34, .15), opacity: { duration: .14, ease: "easeOut" } } },
      out: { to: { opacity: 0, y: 8, scale: .98 }, transition: { default: spr(.16) } },
    },
    tip: {
      in: { from: { opacity: 0, scale: .98 },
            transition: { default: spr(.14), opacity: { duration: .1, ease: "easeOut" } } },
      out: { to: { opacity: 0 }, transition: { default: out(80) } },
    },
    scrim: {   // the dimming behind a sheet: the sheet's own spring on opacity, so it tracks the card
      scrim: true,
      in: { from: { opacity: 0 }, transition: { default: SHEET_IN } },
      out: { to: { opacity: 0 }, transition: { default: SHEET_OUT } },
    },
    fade: {
      in: { from: { opacity: 0 }, transition: { default: { duration: .18, ease: "easeOut" } } },
      out: { to: { opacity: 0 }, transition: { default: out(100) } },
    },
    slideX: {
      in: { from: { opacity: 0, x: 28 }, dirX: true,
            transition: { default: spr(.3, .1), opacity: { duration: .16, ease: "easeOut" } } },
      out: { to: { opacity: 0, x: 16 }, dirX: true, transition: { default: spr(.16) } },
    },
    item: {
      in: { from: { opacity: 0, y: 8 },
            transition: { default: spr(.3, .1), opacity: { duration: .18, ease: "easeOut" } } },
      out: { to: { opacity: 0, y: 4 }, transition: { default: spr(.14) } },
    },
  };

  const REST = { opacity: 1, x: 0, y: 0, scale: 1 };
  const NOOP = () => ({ finished: Promise.resolve(), stop() {} });

  // 12 | "100%" -> [12, "px"] | [100, "%"]
  function val(v) {
    if (typeof v === "string") { const m = /^(-?[\d.]+)(%|px)?$/.exec(v.trim()); return m ? [parseFloat(m[1]), m[2] || "px"] : [0, "px"]; }
    return [Number(v) || 0, "px"];
  }

  const dirs = new WeakMap();     // pop -> +1 (opens upward, slides in from below) | -1 (opens downward)
  const states = new WeakMap();   // el -> { anims: { opacity|translate|scale: Animation }, gen }
  const leaving = new WeakMap();  // el -> { promise, finish(run), onCancel }
  const guarded = new WeakMap();  // dlg -> preset | undefined
  const bds = new WeakMap();      // dlg -> running ::backdrop Animation
  const flips = new WeakMap();    // el -> Animation
  const rests = new WeakMap();    // el -> its rest rect, measured for a morph (kept while it animates)
  const origins = new WeakMap();  // el -> the inline transform-origin it had before a morph (put back when it settles)
  const dragged = new WeakSet();  // scrims whose inline opacity came from Anim.scrimTo
  let edgeLast = 0;               // the last sheet travel edgeDy measured (px)

  // ------------------------------------------------------------------ spring solver
  // The settle curve of a 0 -> 1 damped spring, mass 1: stiffness w^2 with w = 2PI / (1.2 * visualDuration), damping
  // ratio z = clamp(.05, 1, 1 - bounce). Analytic under- and critically damped solutions, t in seconds.
  // A starting velocity v0 (progress per second) changes the sine term: with y = 1 - x, y(0) = 1, y'(0) = -v0.
  const springs = new Map();   // "visualDuration|bounce|velocity" -> { ms, frames }

  function spring({ visualDuration, bounce = 0, velocity = 0 } = {}) {
    const v0 = Math.round((Number(velocity) || 0) * 10) / 10;
    const key = `${visualDuration}|${bounce}|${v0}`;
    let hit = springs.get(key);
    if (hit) return hit;
    const w = 2 * Math.PI / (1.2 * visualDuration), z = Math.min(1, Math.max(.05, 1 - bounce));
    const wd = w * Math.sqrt(1 - z * z), k = z * w, B = (k - v0) / wd;
    const at = (t) => {   // [position, velocity]
      const e = Math.exp(-k * t);
      return z < 1
        ? [1 - e * (Math.cos(wd * t) + B * Math.sin(wd * t)), e * (v0 * Math.cos(wd * t) + (wd + k * B) * Math.sin(wd * t))]
        : [1 - e * (1 + (w - v0) * t), e * (v0 + w * (w - v0) * t)];
    };
    let ms = 0;
    for (let x = at(0); ms < 2000 && !(Math.abs(x[1]) <= .01 && Math.abs(1 - x[0]) <= .005); ms += 50) x = at((ms + 50) / 1e3);
    const n = Math.max(2, Math.ceil(ms / 4)), pts = [];
    for (let i = 0; i <= n; i++) pts.push([i / n, i === n ? 1 : at(ms * i / n / 1e3)[0]]);
    // Sample every ~4 ms, then drop points the line through their neighbours reproduces within tol (Douglas-Peucker).
    const thin = (tol) => {
      const keep = new Set([0, n]);
      const walk = (a, b) => {
        let m = -1, far = tol;
        for (let i = a + 1; i < b; i++) {
          const d = Math.abs(pts[i][1] - (pts[a][1] + (pts[b][1] - pts[a][1]) * (i - a) / (b - a)));
          if (d > far) { far = d; m = i; }
        }
        if (m > 0) { keep.add(m); walk(a, m); walk(m, b); }
      };
      walk(0, n);
      return [...keep].sort((p, q) => p - q);
    };
    let idx, tol = .002;
    while ((idx = thin(tol)).length > 40) tol *= 1.4;
    const frames = Object.freeze(idx.map((i) => Object.freeze([Math.round(pts[i][0] * 1e4) / 1e4, Math.round(pts[i][1] * 1e4) / 1e4])));
    if (springs.size >= 96) springs.delete(springs.keys().next().value);   // drag velocities are arbitrary: bound the cache
    springs.set(key, hit = Object.freeze({ ms, frames }));
    return hit;
  }

  // ------------------------------------------------------------------ drawing (native WAAPI, compositor-driven)
  // One Web Animation per property group (opacity, translate, scale), `fill: "both"`, so the animation holds
  // the start state through a delay and the end state until it is cancelled. Springs are not computed per frame
  // in JS: the solver above is sampled once into keyframes whose values are interpolated here, each with the
  // `linear` keyword easing (see the header for why not a CSS linear-easing function).
  const PROP = { opacity: "opacity", x: "translate", y: "translate", scale: "scale" };
  const EASE = { easeOut: "cubic-bezier(0,0,.58,1)", easeIn: "cubic-bezier(.42,0,1,1)", easeInOut: "cubic-bezier(.42,0,.58,1)", linear: "linear" };
  const TWEEN = [[0, 0], [1, 1]];

  // The time (ms) a sampled spring has covered 99% of its travel: where a spring gate ends a leave.
  function reach(sp) {
    const f = sp.frames;
    for (let i = 1; i < f.length; i++) {
      if (f[i][1] >= .99) {
        const [o0, p0] = f[i - 1], [o1, p1] = f[i];
        return Math.round(sp.ms * (o0 + (o1 - o0) * (p1 === p0 ? 1 : (.99 - p0) / (p1 - p0))));
      }
    }
    return sp.ms;
  }

  // { ms, frames, easing, reach, spring } for one transition: a spring ({ visualDuration, bounce }, started at
  // `velocity` progress per second) or a tween ({ duration, ease }).
  function timing(tr, velocity = 0) {
    if (tr.type === "spring" || tr.visualDuration != null) {
      const s = spring({ visualDuration: tr.visualDuration, bounce: tr.bounce || 0, velocity });
      return { ms: s.ms, frames: s.frames, easing: "linear", reach: reach(s), spring: true };
    }
    const e = tr.ease, ms = (tr.duration || .2) * 1000;
    return { ms, frames: TWEEN, easing: Array.isArray(e) ? `cubic-bezier(${e.join(",")})` : EASE[e] || EASE.easeOut, reach: ms, spring: false };
  }

  // One channel of a { n, unit } pair as px ("%" is of the element's own size, unaffected by transforms).
  const px = (c, size) => (c ? (c[1] === "%" ? c[0] / 100 * size : c[0]) : 0);
  const num = (s) => parseFloat(s) || 0;
  const round = (v) => Math.round(v * 1e3) / 1e3;
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  // The current computed translate of el as [x, y] px (it may be "none", have one component, or keep a "%").
  function translateNow(el) {
    const v = getComputedStyle(el).translate, a = !v || v === "none" ? [] : v.trim().split(/\s+/);
    const one = (s, size) => (!s ? 0 : s.endsWith("%") ? num(s) / 100 * size : num(s));
    return [one(a[0], el.offsetWidth), one(a[1], el.offsetHeight)];
  }

  // The current computed value of an animated property as a number vector (translate: [x, y] px).
  function current(el, prop) {
    if (prop === "translate") return translateNow(el);
    const v = getComputedStyle(el)[prop];
    return [!v || v === "none" ? 1 : parseFloat(v)];
  }

  function dispose(el) {
    const st = states.get(el);
    if (st) {
      st.gen++;
      for (const p in st.anims) { try { st.anims[p].cancel(); } catch (e) { /* gone */ } }
      states.delete(el);
    }
    rests.delete(el);
    if (origins.has(el)) {   // a morph moved transform-origin: put back what was there
      const prev = origins.get(el);
      if (prev) el.style.transformOrigin = prev; else el.style.removeProperty("transform-origin");
      origins.delete(el);
    }
    tidy(el);
  }

  // Leave no empty style="" behind once nothing inline is left.
  function tidy(el) { if (el.getAttribute && el.getAttribute("style") === "") el.removeAttribute("style"); }

  // Animate el to `target` ({ ch: [n, unit] }). `start` ({ ch: [n, unit] }) is where a channel begins when el has
  // nothing running on it; a running animation (or o.live) continues from its current computed value (no jump).
  // o: { delay, gate, onGate, onAll, live, hand (clear inline values), explicit: { ch: [n, unit] } forced start values, velocity (px/ms along y),
  // dist (px, the travel an opacity-only spring stands for) }. Returns the gate wait in ms (0 if none).
  function run(el, target, start, transition, o = {}) {
    let st = states.get(el);
    if (!st) { st = { anims: {}, gen: 0 }; states.set(el, st); }
    const gen = ++st.gen, props = {}, ms0 = (o.delay || 0) * 1000, ex = o.explicit || {};
    for (const ch in target) {
      const p = PROP[ch], g = props[p] || (props[p] = { to: {}, from: {}, tr: transition[ch] || transition.default, gate: false });
      g.to[ch] = target[ch]; g.from[ch] = start[ch] || [REST[ch], "px"];
      if (ch === o.gate) g.gate = true;
      if (transition[ch]) g.tr = transition[ch];
    }
    const now = {};
    for (const p in props) now[p] = o.live || st.anims[p] ? current(el, p) : null;
    for (const p in st.anims) { try { st.anims[p].cancel(); } catch (e) { /* gone */ } delete st.anims[p]; }
    let left = Object.keys(props).length, gateMs = 0, gated = false;
    const w = el.offsetWidth, h = el.offsetHeight, vel = o.velocity || 0;
    const fireGate = () => { if (st.gen !== gen || gated) return; gated = true; if (o.onGate) o.onGate(); };
    for (const p in props) {
      const g = props[p], tl = p === "translate", ch = p === "scale" ? "scale" : "opacity", b = now[p];
      const from = tl ? [ex.x ? px(ex.x, w) : b ? b[0] : px(g.from.x, w), ex.y ? px(ex.y, h) : b ? b[1] : px(g.from.y, h)]
        : [ex[ch] ? ex[ch][0] : b ? b[0] : g.from[ch][0]];
      const to = tl ? [px(g.to.x, w), px(g.to.y, h)] : [g.to[ch][0]];
      const dist = tl ? to[1] - from[1] : o.dist || 0;   // a progress velocity needs the distance it is spent over
      const t = timing(g.tr, vel && Math.abs(dist) >= 1 ? clamp(vel * 1e3 / dist, -30, 30) : 0), ms = ms0 + (g.tr.delay || 0) * 1e3;
      let a;
      try {
        a = el.animate(t.frames.map(([offset, q]) => {
          const v = from.map((f, i) => round(f + (to[i] - f) * q));
          return { offset, [p]: tl ? `${v[0]}px ${v[1]}px` : String(p === "opacity" ? clamp(v[0], 0, 1) : v[0]), easing: t.easing };
        }), { duration: t.ms, delay: ms, fill: "both" });
      } catch (e) { left--; continue; }
      st.anims[p] = a;
      if (g.gate) {
        gateMs = t.reach + ms;
        if (t.spring && o.onGate) setTimeout(fireGate, gateMs + 16);   // a spring's gate is its 99% mark, not its finish
      }
      a.onfinish = () => {
        if (st.gen !== gen) return;
        if (g.gate) fireGate();
        if (--left === 0 && o.onAll) o.onAll();
      };
    }
    // a drag left inline values behind: the animation's first frame replaces them in this same task
    for (const p in props) if ((o.hand || dragged.has(el)) && el.style[p]) el.style.removeProperty(p);
    dragged.delete(el);
    if (left === 0 && o.onAll) queueMicrotask(o.onAll);
    return gateMs;
  }

  // How far el must move down from its rest position to be fully below the viewport (plus a margin for its
  // shadow), in px; null when it has no box. A sheet inset above the bottom edge needs more than 100% of its own
  // height, or a sliver of it stays visible on the first and last frame.
  function edgeDy(el) {
    const r = el.getBoundingClientRect();
    if (!r.height) return null;
    const cur = translateNow(el)[1];
    return edgeLast = Math.ceil(Math.max(r.height, (window.innerHeight || document.documentElement.clientHeight) - (r.top - cur)) + 16);
  }

  // The values of one side of a preset, signed by direction and overridden by options: { ch: [n, unit] }.
  function sideValues(side, o, el) {
    const vals = side.from || side.to, sign = side.dirY ? (dirs.get(el) || -1) : 1, res = {};
    for (const ch in vals) {
      let [n, u] = val(vals[ch]);
      if (ch === "y") {
        if (o.dy !== undefined) [n, u] = val(o.dy);
        else if (side.edge && el) { const d = edgeDy(el); if (d != null) [n, u] = [d, "px"]; }
        else if (side.dirY) n *= sign;
      }
      if (ch === "x") {
        if (o.dx !== undefined) [n, u] = val(o.dx);
        else if (side.dirX) n *= o.dir === "left" || o.dir === -1 ? -1 : 1;   // default: comes from the right
      }
      res[ch] = [n, u];
    }
    return res;
  }

  // ------------------------------------------------------------------ morph
  // The values that put el at `src` (a DOMRect or an element) for a sheet or modal, and the transition that draws
  // them, or null when there is no source to grow from or shrink into (missing, empty or off screen).
  function morph(el, src, dir, tr) {
    if (src && typeof src.getBoundingClientRect === "function") src = src.getBoundingClientRect();
    if (!src || !(src.width > 0) || !(src.height > 0)) return null;
    const vw = window.innerWidth || document.documentElement.clientWidth, vh = window.innerHeight || document.documentElement.clientHeight;
    if (src.left + src.width <= 0 || src.top + src.height <= 0 || src.left >= vw || src.top >= vh) return null;
    if (el.offsetWidth >= vw * .8) return null;   // a full-width sheet always slides up from the bottom edge, never grows from its button
    let rest = states.has(el) && rests.get(el);
    if (!rest) {   // el is at rest (or carries only a drag translate): its box without that move
      const r = el.getBoundingClientRect(), t = translateNow(el);
      if (!r.width || !r.height) return null;
      rests.set(el, rest = { left: r.left - t[0], top: r.top - t[1], width: r.width, height: r.height });
    }
    const sx = src.left + src.width / 2, sy = src.top + src.height / 2;
    const s = Math.min(.9, Math.max(.35, src.width / rest.width));
    // scale about the point of el nearest the source, and move that point onto the source's centre
    const ox = clamp(sx - rest.left, 0, rest.width), oy = clamp(sy - rest.top, 0, rest.height);
    if (!origins.has(el)) origins.set(el, el.style.transformOrigin);
    el.style.transformOrigin = `${Math.round(ox)}px ${Math.round(oy)}px`;
    const move = timing(tr.default).reach / 1e3;   // seconds the spring needs to cover 99% of the way
    return {
      vals: { opacity: [0, "px"], scale: [s, "px"], x: [round(sx - rest.left - ox), "px"], y: [round(sy - rest.top - oy), "px"] },
      transition: { default: tr.default, opacity: dir === "in" ? { duration: .4 * move, ease: "easeOut" } : { duration: .4 * move, delay: .6 * move, ease: "easeOut" } },
    };
  }

  const CROSS = { in: { default: { duration: .15, ease: "easeOut" } }, out: { default: { duration: .12, ease: "easeOut" } } };   // reduced motion

  // ------------------------------------------------------------------ enter
  function cancelLeave(el) {
    const rec = leaving.get(el);
    if (rec) rec.finish(false);
  }

  function enter(el, preset = "pop", opts = {}) {
    if (!el) return NOOP();
    const def = presets[preset] || presets.fade, side = def.in;
    const wasLeaving = !!leaving.get(el);
    cancelLeave(el);
    if (opts.origin) origin(el, opts.origin, { up: !!opts.up });
    if (!el.animate) { dispose(el); return NOOP(); }

    const hand = opts.fromY !== undefined;
    let from, transition = side.transition, explicit = null;
    if (reduced()) {   // cross-fade only: no movement, no bounce, no morph
      from = { opacity: [0, "px"] }; transition = CROSS.in;
    } else {
      from = sideValues(side, opts, el);
      const m = !wasLeaving && !hand && (preset === "sheet" || preset === "modal") && morph(el, opts.source, "in", side.transition);
      if (m) { from = m.vals; transition = m.transition; }
      if (hand && from.y) explicit = { y: from.y = [Number(opts.fromY) || 0, "px"] };   // the spring back starts where the drag left it
    }
    const target = {};
    for (const ch in from) target[ch] = [REST[ch], from[ch][1]];
    let resolve;
    const finished = new Promise((r) => { resolve = r; });
    let st;
    run(el, target, from, transition, {
      delay: opts.delay || 0, live: hand || !!opts.live, hand: hand || !!opts.live, explicit,
      velocity: reduced() ? 0 : Number(opts.velocity) || 0, dist: def.scrim ? -(Number(opts.fromY) || 0) : 0,
      onAll: () => { if (states.get(el) === st) dispose(el); resolve(); },
    });
    st = states.get(el);
    return { finished, stop() { if (states.get(el) === st) dispose(el); resolve(); } };
  }

  // ------------------------------------------------------------------ leave
  function leave(el, preset, opts) {
    if (!el) return Promise.resolve();
    if (preset && typeof preset === "object") { opts = preset; preset = undefined; }
    if (typeof preset !== "string" || !presets[preset]) preset = "fade";
    const open = leaving.get(el);
    if (open) return open.promise;
    const o = opts || {}, then = o.then, def = presets[preset], side = def.out;
    let done = false, timer = 0, resolve;
    const promise = new Promise((r) => { resolve = r; });
    const prevPE = el.style.pointerEvents;
    const rec = {
      promise,
      onCancel: o.onCancel,
      finish(run) {
        if (done) return; done = true; clearTimeout(timer); leaving.delete(el);
        const st = states.get(el);
        if (st) st.gen++;   // its finish events no longer count; an enter replaces the animations from where they are
        try {
          if (run) (then || (() => el.remove()))();
          else if (rec.onCancel) rec.onCancel();
        } finally {
          if (run) dispose(el);   // a cancelled leave keeps its values for the enter that cancelled it
          el.inert = false;
          if (prevPE) el.style.pointerEvents = prevPE; else el.style.removeProperty("pointer-events");
          tidy(el);
          resolve();
        }
      },
    };
    leaving.set(el, rec);
    el.inert = true;
    el.style.pointerEvents = "none";
    if (!el.isConnected || !el.animate) { queueMicrotask(() => rec.finish(true)); return promise; }

    const hand = o.fromY !== undefined;
    let to, transition = side.transition, gate = side.gate || "opacity", explicit = null;
    if (reduced()) { to = { opacity: [0, "px"] }; transition = CROSS.out; gate = "opacity"; }
    else {
      to = sideValues(side, o, el);
      const m = !hand && (preset === "sheet" || preset === "modal") && morph(el, o.source, "out", side.transition);
      if (m) { to = m.vals; transition = m.transition; gate = "y"; }
      if (hand && to.y) explicit = { y: [Number(o.fromY) || 0, "px"] };
    }
    const ms = run(el, to, {}, transition, {
      live: true, hand, explicit, gate, onGate: () => rec.finish(true),
      velocity: reduced() ? 0 : Number(o.velocity) || 0, dist: def.scrim ? (Number(o.travel) || edgeLast) - (Number(o.fromY) || 0) : 0,
    });
    timer = setTimeout(() => rec.finish(true), (ms || 300) + 150);
    return promise;
  }

  // ------------------------------------------------------------------ cancel
  function cancel(el) {
    if (!el) return;
    const rec = leaving.get(el);
    if (rec) rec.finish(false);
    dispose(el);
  }

  // The dimming behind a sheet while a finger drags it: opacity follows the drag at once.
  function scrimTo(el, progress) {
    if (!el) return;
    cancel(el);
    el.style.opacity = String(round(clamp(Number(progress) || 0, 0, 1)));
    dragged.add(el);
  }

  // ------------------------------------------------------------------ dialogs
  // The ::backdrop plays the card's own spring (same frames, same duration) on opacity, so the dimming tracks the card.
  // It starts from the backdrop's computed opacity (a drag, an earlier fade) unless `fresh` (just opened: from 0),
  // and takes a drag's release speed the way the scrim preset does: o.velocity px/ms over o.dist px of card travel.
  function bdTo(dlg, to, preset, kind, o = {}) {
    if (!dlg.animate) return;
    const old = bds.get(dlg);
    let from = to === 1 ? 0 : 1;
    if (!o.fresh) {
      try { const c = parseFloat(getComputedStyle(dlg, "::backdrop").opacity); if (isFinite(c)) from = c; } catch (e) { /* keep */ }
    }
    if (old) old.cancel();
    const pv = !reduced() && o.velocity && Math.abs(o.dist) >= 1 ? clamp(o.velocity * 1e3 / o.dist, -30, 30) : 0;
    const t = timing(reduced() ? CROSS[kind].default : (presets[preset] || presets.modal)[kind].transition.default, pv);
    let a;
    try {
      a = dlg.animate(t.frames.map(([offset, q]) => ({ offset, opacity: clamp(round(from + (to - from) * q), 0, 1), easing: t.easing })),
        { duration: t.ms, fill: "forwards", pseudoElement: "::backdrop" });
    } catch (e) { bds.delete(dlg); return; }
    bds.set(dlg, a);
    a.onfinish = () => { if (to === 1) { a.cancel(); if (bds.get(dlg) === a) bds.delete(dlg); } };
  }

  function dropBackdrop(dlg) {
    const a = bds.get(dlg);
    if (a) { try { a.cancel(); } catch (e) { /* gone */ } bds.delete(dlg); }
  }

  function openDialog(dlg, preset = "modal", opts) {
    if (!dlg) return NOOP();
    const fresh = !dlg.open;
    if (fresh) dlg.showModal();
    const ctrl = enter(dlg, preset, opts);
    const fromY = opts && opts.fromY;
    bdTo(dlg, 1, preset, "in", { fresh, velocity: opts && opts.velocity, dist: -(Number(fromY) || 0) });
    return ctrl;
  }

  function closeDialog(dlg, preset, returnValue, opts) {
    if (!dlg || !dlg.open) return Promise.resolve();
    if (typeof preset !== "string" || !presets[preset]) preset = "modal";
    const open = leaving.get(dlg);
    if (open) return open.promise;
    const o = opts || {};
    const p = leave(dlg, preset, {
      source: o.source, velocity: o.velocity, fromY: o.fromY,
      then: () => { dropBackdrop(dlg); if (dlg.open) dlg.close(returnValue); },
      onCancel: () => bdTo(dlg, 1, preset, "in"),
    });
    bdTo(dlg, 0, preset, "out", { velocity: o.velocity, dist: edgeLast - (Number(o.fromY) || 0) });   // after the leave measured edgeLast
    return p;
  }

  function guardDialog(dlg, preset) {
    if (!dlg) return dlg;
    const had = guarded.has(dlg);
    guarded.set(dlg, preset);
    if (had) return dlg;
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); closeDialog(dlg, guarded.get(dlg)); });
    return dlg;
  }

  // ------------------------------------------------------------------ origin
  function origin(pop, a, { up = false } = {}) {
    const r = pop.getBoundingClientRect();
    const cx = (a.left + a.right) / 2;
    const x = Math.min(Math.max(cx - r.left, 0), r.width || 0);
    pop.style.transformOrigin = `${Math.round(x)}px ${up ? "100%" : "0"}`;
    dirs.set(pop, up ? 1 : -1);
  }

  // ------------------------------------------------------------------ flip, stagger
  async function flip(elements, mutate) {
    const els = Array.from(elements || []);
    if (reduced() || !els.length) { await (mutate && mutate()); return; }
    const first = els.map((el) => el.getBoundingClientRect());   // includes any flip still in flight: no jump
    els.forEach((el) => { const f = flips.get(el); if (f) { f.cancel(); flips.delete(el); } });
    await (mutate && mutate());
    const t = spring({ visualDuration: .28, bounce: .1 }), jobs = [];
    els.forEach((el, i) => {
      if (!el.isConnected || states.has(el) || !el.animate) return;
      const b = el.getBoundingClientRect(), dx = first[i].left - b.left, dy = first[i].top - b.top;
      if (Math.abs(dx) < .5 && Math.abs(dy) < .5) return;
      const a = el.animate(t.frames.map(([offset, q]) => ({ offset, translate: `${round(dx * (1 - q))}px ${round(dy * (1 - q))}px`, easing: "linear" })), { duration: t.ms, fill: "both" });
      flips.set(el, a);
      jobs.push(new Promise((resolve) => {
        a.onfinish = () => { if (flips.get(el) === a) flips.delete(el); a.cancel(); resolve(); };
        a.oncancel = resolve;
      }));
    });
    await Promise.all(jobs);
  }

  function stagger(els, preset = "item", { each = .03, ...opts } = {}) {
    const ctrls = Array.from(els || []).map((el, i) => enter(el, preset, { ...opts, delay: (opts.delay || 0) + i * each }));
    return { finished: Promise.all(ctrls.map((c) => c.finished)).then(() => {}), stop() { ctrls.forEach((c) => c.stop()); } };
  }

  window.Anim = { reduced, spring, presets, enter, leave, cancel, scrimTo, openDialog, closeDialog, guardDialog, origin, flip, stagger };
})();
