// The Memory graph page (the button under Archive in the sidebar, route #memory): a slowly turning 3D cloud of
// what the profiles remember, colored by profile. Each profile is a hub with its memories around it; memories
// store no links, so memory-to-memory lines join ones that share an uncommon word. The nodes nearest the viewer
// carry titles, placed so that no two overlap. Pointing at a node only lights it and its links; clicking one opens its
// memory as formatted text: a bubble beside the node, or on a phone a bottom sheet with a Close button.
(() => {
  const STOP = new Set("about after also been from have into just like likes more only over prefers some than that their them then they this user uses very want wants what when where which while with would your".split(" "));

  function connect(nodes) {
    const byWord = new Map();
    for (const n of nodes) {
      if (!n.hub) continue;   // profile hubs have no hub of their own
      for (const w of new Set(n.text.toLowerCase().match(/[\p{L}\p{N}]{4,}/gu))) {
        if (!STOP.has(w)) byWord.set(w, [...(byWord.get(w) || []), n]);
      }
    }
    const links = nodes.filter((n) => n.hub).map((n) => [n, n.hub]);
    const degree = new Map(), seen = new Set();
    const cap = Math.max(4, nodes.length * 0.1);   // a word in many memories says nothing
    for (const group of [...byWord.values()].sort((a, b) => a.length - b.length)) {
      if (group.length > cap) break;
      for (let i = 0; i < group.length; i++) for (let j = i + 1; j < group.length; j++) {
        const a = group[i], b = group[j], key = `${a.id} ${b.id}`;
        if (seen.has(key) || degree.get(a) >= 3 || degree.get(b) >= 3) continue;
        seen.add(key); links.push([a, b]);
        degree.set(a, (degree.get(a) || 0) + 1); degree.set(b, (degree.get(b) || 0) + 1);
      }
    }
    return links;
  }

  // a small 3D force layout, run to rest once; turning the cloud costs no physics
  function settle(nodes, links) {
    for (let heat = 1; heat > 0.02; heat *= 0.98) {
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j], dx = b.x - a.x || 0.1, dy = b.y - a.y || 0.1, dz = b.z - a.z || 0.1;
          const f = Math.min(600 / (dx * dx + dy * dy + dz * dz), 0.3) * heat;
          a.vx -= dx * f; a.vy -= dy * f; a.vz -= dz * f; b.vx += dx * f; b.vy += dy * f; b.vz += dz * f;
        }
      }
      for (const [a, b] of links) {
        const dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z, d = Math.hypot(dx, dy, dz) || 1;
        const f = ((d - 60) / d) * (b.hub ? 0.006 : 0.03) * heat;
        a.vx += dx * f; a.vy += dy * f; a.vz += dz * f; b.vx -= dx * f; b.vy -= dy * f; b.vz -= dz * f;
      }
      for (const n of nodes) {
        for (const [p, v] of [["x", "vx"], ["y", "vy"], ["z", "vz"]]) {
          n[v] = (n[v] - n[p] * 0.008 * heat) * 0.85;   // pull to the middle, then damp
          n[p] += n[v];
        }
      }
    }
  }

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const pointers = new Map();
  const phone = matchMedia("(max-width: 860px)");   // the width where shiel.css turns pill menus into sheets
  let canvas, stage, ctx, caption, nodes = [], links = [], radius = 1, frame = 0, last = 0, unsub = null, shown = false;
  let yaw = 0, pitch = -0.3, zoom = 1, hover = null, sel = null, card = null;
  let travel = 0, multi = false;   // how far the pointer moved since it went down, and whether a second finger joined

  // the open memory: card is { pop, scrim, undrag, w, h }; sel is its node
  function dismiss(opts = {}) {
    if (!card) return;
    const { pop, scrim, undrag } = card;
    card = sel = null; undrag?.();
    if (window.Anim) {
      Anim.leave(pop, scrim ? "sheet" : "pop", { then: () => pop.remove(), ...opts });
      if (scrim) Anim.leave(scrim, "scrim", { then: () => scrim.remove(), ...opts });
    } else { pop.remove(); scrim?.remove(); }
  }
  function dismissNow() { if (card) { card.undrag?.(); card.pop.remove(); card.scrim?.remove(); } card = sel = null; }

  function reveal(n) {
    if (sel === n) { dismiss(); return; }
    dismiss();
    sel = n;
    const sheet = phone.matches;
    const pop = el("div", sheet ? "pop pill-menu pill-sheet mem-bubble" : "pop mem-bubble mem-pop");
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", n.isHub ? n.text : `Memory in ${n.hubName}`);
    pop.tabIndex = -1;
    const scroll = el("div", "mem-scroll");
    if (n.hubName) scroll.append(el("div", "pill-menu-head mem-from", n.hubName));
    const body = el("div", "body mem-body");
    if (n.isHub) body.textContent = n.text;
    else if (window.renderMarkdown) body.innerHTML = window.renderMarkdown(n.text);
    else { body.textContent = n.text; body.classList.add("plain"); }
    scroll.append(body);
    pop.append(scroll);
    let scrim = null, undrag = null;
    if (sheet) {
      const close = el("button", "btn-quiet mem-close", "Close"); close.type = "button";
      close.addEventListener("click", () => dismiss());
      pop.append(close);
      scrim = el("div", "pill-scrim"); scrim.addEventListener("click", () => dismiss());
      document.body.append(scrim, pop);
    } else stage.append(pop);
    card = { pop, scrim, undrag: null, w: 0, h: 0, x: NaN, y: NaN };
    if (!sheet) { place(true); Anim.origin?.(pop, { left: n.sx, right: n.sx, top: n.sy, bottom: n.sy }); }
    if (window.Anim) { Anim.enter(pop, sheet ? "sheet" : "pop"); if (scrim) Anim.enter(scrim, "scrim"); }
    if (scrim && window.SheetDrag) card.undrag = SheetDrag.attach(pop, { scrim, handle: ".mem-scroll", dismiss: (velocity, fromY) => dismiss({ velocity, fromY }) });
  }

  // beside the node, on the side with more room, kept inside the canvas; called every frame so it follows the node
  function place(force) {
    if (!card || card.scrim || !sel) return;
    const { pop } = card, w = canvas.clientWidth, h = canvas.clientHeight, pad = 12, gap = sel.r + 10;
    pop.style.maxHeight = `${Math.max(0, h - pad * 2)}px`;
    const bw = pop.offsetWidth, bh = pop.offsetHeight;
    const right = sel.sx + gap + bw + pad <= w, left = sel.sx - gap - bw - pad >= 0;
    let x = right || (!left && sel.sx < w / 2) ? sel.sx + gap : sel.sx - gap - bw;
    x = Math.min(w - bw - pad, Math.max(pad, x));
    const y = Math.min(h - bh - pad, Math.max(pad, sel.sy - bh / 2));
    if (force || x !== card.x || y !== card.y) { pop.style.left = `${Math.round(x)}px`; pop.style.top = `${Math.round(y)}px`; card.x = x; card.y = y; }
  }

  function build() {
    const page = el("div", "arch-page");
    const head = el("header", "arch-head");
    const back = el("a", "icon-btn arch-back"); back.href = "#"; back.setAttribute("aria-label", "Back"); back.dataset.tooltip = "Back";
    back.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>';
    back.addEventListener("click", (e) => { e.preventDefault(); window.nav.back(""); });
    head.append(back, el("h1", "arch-title", "Memory graph"));
    stage = el("div", "mem-stage");
    canvas = el("canvas", "mem-canvas"); canvas.setAttribute("role", "img");
    stage.append(canvas);
    caption = el("p", "arch-note mem-caption"); caption.setAttribute("role", "status");   // only the empty and error states
    page.append(head, stage, caption);
    document.getElementById("view-memory").replaceChildren(page);
    ctx = canvas.getContext("2d");
    listen();
  }

  async function load() {
    const profiles = window.Api.settings?.profiles || [];
    let lists;
    try { lists = await Promise.all(profiles.map((p) => window.Api.listMemories(p.id))); }
    catch (e) { dismissNow(); caption.textContent = e.message; return; }
    dismissNow();
    const next = [];
    const add = (id, text, slot, hub) => {
      const spread = () => (Math.random() - 0.5) * 200;
      const n = { id, text, slot, hub, x: spread(), y: spread(), z: spread(), vx: 0, vy: 0, vz: 0, alpha: 0 };
      const short = hub && text.length > 32 ? `${text.slice(0, 31).trimEnd()}…` : text;
      n.title = short; n.isHub = !hub; n.hubName = hub?.text; next.push(n); return n;
    };
    profiles.forEach((p, i) => {
      if (!lists[i].length) return;
      const hub = add(p.id, p.name, i);
      for (const m of lists[i]) add(`${p.id}:${m.id}`, m.text, i, hub);
    });
    nodes = next; links = connect(nodes); hover = null;
    settle(nodes, links);
    radius = Math.max(60, ...nodes.map((n) => Math.hypot(n.x, n.y, n.z)));
    const count = nodes.filter((n) => n.hub).length;
    caption.textContent = count ? "" : "Nothing remembered yet";
    canvas.setAttribute("aria-label", `Memory graph of ${count} memories. They are listed in Settings under Profiles.`);
  }

  // where each node lands on screen: turn, tilt, then a little perspective
  function project(w, h) {
    const k = zoom * Math.min(w, h) / 2 / (radius * 1.15), far = radius * 3;
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    for (const n of nodes) {
      const x = n.x * cy + n.z * sy, z = n.z * cy - n.x * sy;
      const y = n.y * cp - z * sp, depth = n.y * sp + z * cp;
      const s = far / (far - depth);
      n.sx = w / 2 + x * s * k; n.sy = h / 2 + y * s * k;
      n.near = Math.min(1, Math.max(0, (depth / radius + 1) / 2));   // 1 is closest to the viewer
      n.r = (n.hub ? 4 : 8) * s * Math.min(1.5, Math.max(0.7, k));
    }
  }

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = devicePixelRatio || 1;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    project(w, h);
    const css = getComputedStyle(canvas), v = (name) => parseFloat(css.getPropertyValue(name));
    const color = (slot) => {   // the shared hue wheel (shiel.css --wheel-*), one step per profile
      const i = slot % 8, lap = slot >= 8 ? 1 : 0;
      return `oklch(${v("--wheel-l") + (i % 2) * v("--wheel-lift") + lap * 0.08} ${v("--wheel-c") - lap * 0.05} ${v("--wheel-h") + i * 45})`;
    };
    const pointed = hover || sel;   // an open memory keeps its node and links lit
    const lit = new Set([pointed]);
    for (const [a, b] of links) { if (a === pointed) lit.add(b); if (b === pointed) lit.add(a); }

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 1;
    for (const [a, b] of links) {
      const on = a === pointed || b === pointed;
      ctx.globalAlpha = pointed ? (on ? 0.9 : 0.06) : 0.1 + 0.4 * (a.near + b.near) / 2;
      ctx.strokeStyle = a.slot === b.slot ? color(a.slot) : css.getPropertyValue("--muted");
      ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke();
    }
    const order = [...nodes].sort((a, b) => a.near - b.near);   // back to front
    for (const n of order) {
      ctx.globalAlpha = pointed && !lit.has(n) ? 0.15 : 0.3 + 0.7 * n.near;
      ctx.fillStyle = color(n.slot);
      ctx.beginPath(); ctx.arc(n.sx, n.sy, n.r, 0, 7); ctx.fill();
    }

    // titles: the one pointed at, then profiles, then those already titled (so they don't flicker), then the closest
    const rank = (n) => (n === pointed ? 4 : !n.hub ? 2 : n.alpha ? 1 : 0);
    const wanted = order.filter((n) => n === pointed || !n.hub || n.near > 0.6).sort((a, b) => rank(b) - rank(a) || b.near - a.near);
    const boxes = [], titled = new Set();
    ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.lineJoin = "round"; ctx.lineWidth = 3;
    ctx.strokeStyle = css.getPropertyValue("--tile"); ctx.fillStyle = css.color;
    for (const n of wanted) {
      if (titled.size >= 16) break;
      ctx.font = `${n.hub ? 400 : 600} ${n.hub ? 12 : 13}px ${css.fontFamily}`;
      const half = ctx.measureText(n.title).width / 2;
      const x = Math.min(w - half - 4, Math.max(half + 4, n.sx)), y = n.sy + n.r + 3;
      const box = [x - half - 4, y - 2, x + half + 4, y + 17];
      if (y < 0 || box[3] > h || boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
      boxes.push(box); titled.add(n);
      n.alpha = Math.min(1, n.alpha + 0.1);
      ctx.globalAlpha = n.alpha;
      ctx.strokeText(n.title, x, y); ctx.fillText(n.title, x, y);
    }
    for (const n of nodes) if (!titled.has(n)) n.alpha = 0;
    ctx.globalAlpha = 1;
  }

  function tick(time) {
    if (!still.matches && !hover && !sel && !pointers.size) yaw += Math.min(50, time - last) * 0.00012;   // a turn in about 50 s
    last = time;
    draw();
    place();
    frame = requestAnimationFrame(tick);
  }

  function listen() {
    const at = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
    const pick = (p) => nodes.filter((n) => Math.hypot(n.sx - p.x, n.sy - p.y) < n.r + 8).sort((a, b) => b.near - a.near)[0] || null;
    const point = (n) => { hover = n; canvas.classList.toggle("over", !!n); };
    const scale = (factor) => { zoom = Math.min(5, Math.max(0.4, zoom * factor)); };

    canvas.onpointerdown = (e) => {
      canvas.setPointerCapture(e.pointerId);
      if (!pointers.size) { travel = 0; multi = false; }
      pointers.set(e.pointerId, at(e));
      if (pointers.size > 1) multi = true;
    };
    canvas.onpointermove = (e) => {
      const p = at(e), was = pointers.get(e.pointerId);
      if (!was) { if (e.pointerType === "mouse") point(pick(p)); return; }
      const other = [...pointers].find(([id]) => id !== e.pointerId)?.[1];
      pointers.set(e.pointerId, p);
      travel += Math.abs(p.x - was.x) + Math.abs(p.y - was.y);
      if (other) { scale(Math.hypot(p.x - other.x, p.y - other.y) / (Math.hypot(was.x - other.x, was.y - other.y) || 1)); return; }
      yaw += (p.x - was.x) * 0.008;
      pitch = Math.min(1.3, Math.max(-1.3, pitch - (p.y - was.y) * 0.008));
    };
    canvas.onpointerup = canvas.onpointercancel = (e) => { pointers.delete(e.pointerId); };
    // a click, not the end of a drag or a pinch, picks a node: its memory opens, or the open one closes
    canvas.addEventListener("click", (e) => {
      if (travel > 6 || multi) return;
      const n = pick(at(e));
      if (n) reveal(n); else dismiss();
    });
    canvas.onpointerleave = (e) => { if (e.pointerType === "mouse" && !pointers.size) point(null); };
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); scale(Math.exp(-e.deltaY * 0.002)); }, { passive: false });
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !shown || e.defaultPrevented || document.querySelector("dialog[open], .ctx-menu")) return;
      if (card) { e.preventDefault(); dismiss(); } else window.nav.back("");   // Esc closes an open memory first
    });
    phone.addEventListener("change", dismissNow);   // a bubble and a sheet are different things
  }

  // called by app.js when the route is #memory / leaves it
  function show() {
    if (!canvas) build();
    if (shown) return;
    shown = true;
    let seen = null;
    unsub = window.Api.onSettings((s) => {   // also reloads when profiles arrive or change
      const key = JSON.stringify((s.profiles || []).map((p) => [p.id, p.name]));
      if (key !== seen) { seen = key; load(); }
    });
    frame = requestAnimationFrame(tick);
  }
  function point0() { hover = null; canvas?.classList.remove("over"); }
  function hide() {
    if (!shown) return;
    shown = false;
    unsub?.(); cancelAnimationFrame(frame); pointers.clear(); dismissNow(); point0();
  }

  document.getElementById("memoryBtn")?.addEventListener("click", () => { window.appShell?.closeDrawer?.(); window.nav("memory"); });
  window.MemoryGraph = { show, hide };
  if (location.hash === "#memory") show();    // loaded straight onto the page: the router ran before this file did
})();
