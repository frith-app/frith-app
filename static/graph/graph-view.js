/**
 * GraphView - Obsidian-style force graph component for Shiel.
 *
 * Two mounting modes share one engine:
 *   - "inline": compact card graph that appears/updates when new memories or
 *     knowledge are written in (call view.ingest(...) from the write path).
 *   - "full":   universal graph for the profile-settings surface (search,
 *     folder filters, labels, list-view companion, zoom/pan).
 *
 * DOM-dependent orchestration layer: simulation (pure) + renderer (canvas) +
 * pointer/keyboard interaction + theme + tooltip. Host apps own the surrounding
 * chrome (headers, toolbars, legend chips) and can style it with the
 * --sg-* custom properties this component sets on its container.
 *
 * Events (view.on(name, cb)):
 *   "ingested"        {memory, linkedCount}
 *   "nodeclick"       {node}
 *   "nodedoubleclick" {node}          (double-click also unpins the node)
 *   "backgroundclick" {}
 *   "select"          {node|null}
 *   "hover"           {node|null}
 *   "search"          {query, matchCount}
 *   "foldertoggle"    {folder, hidden}
 *   "data"            {nodes, links}
 */

import { createSimulation } from "./simulation.js";
import { createRenderer } from "./renderer.js";
import { createFolderPalette, CHROME, OTHER_COLOR } from "./palette.js";

const MIN_K = 0.08;
const MAX_K = 6;
const CLICK_SLOP = 4; // px of movement still counted as a click

const CSS_VAR_MAP = {
  surface: "--sg-surface",
  plane: "--sg-plane",
  ink: "--sg-ink",
  inkSecondary: "--sg-ink-secondary",
  inkMuted: "--sg-ink-muted",
  gridline: "--sg-gridline",
  baseline: "--sg-baseline",
  border: "--sg-border",
  halo: "--sg-halo",
};

export function createGraphView(container, options = {}) {
  const mode = options.mode === "full" ? "full" : "inline";

  // -- state -------------------------------------------------------------------
  let data = { nodes: [], links: [] };
  let palette = options.palette || createFolderPalette();
  let themePref = options.theme || "auto"; // "auto" | "light" | "dark"
  let themeResolved = "light";
  let chrome = CHROME.light;

  let reducedMotion =
    typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

  const sim = createSimulation({
    width: options.width ?? 800,
    height: options.height ?? (mode === "full" ? 480 : 240),
  });

  const transform = { k: 1, tx: 0, ty: 0 };
  let transformAnim = null;
  let fitTimer = null;

  let hoverId = null;
  let selectedId = null;
  let neighbors = new Map();
  let hiddenFolders = new Set();
  let matches = null; // Set<nodeId> | null
  let pulses = new Map(); // nodeId -> {node, start, dur}
  let physicsPaused = false;
  let labelMode = options.labelMode || "auto"; // "auto" | "all" | "off"
  let edgeColorMode = options.edgeColorMode || "source"; // "source" | "target" | "neutral"
  let rafId = null;
  let firstSizePending = true;

  // -- dom ---------------------------------------------------------------------
  container.classList.add("sg-container", mode === "inline" ? "sg-inline" : "sg-full");
  container.style.position = container.style.position || "relative";

  function makeCanvas() {
    const c = document.createElement("canvas");
    c.className = "sg-canvas";
    c.tabIndex = 0;
    c.setAttribute("role", "img");
    c.setAttribute(
      "aria-label",
      mode === "inline"
        ? "Knowledge graph of memories and their links"
        : "Universal knowledge graph. Use arrow keys to pan, plus and minus to zoom, zero to fit."
    );
    return c;
  }

  const canvas = makeCanvas();
  container.prepend(canvas);
  const renderer = createRenderer(canvas);

  const tooltip = document.createElement("div");
  tooltip.className = "sg-tooltip";
  tooltip.hidden = true;

  // -- events (tiny emitter) ------------------------------------------------------
  const listeners = new Map();
  function on(evt, cb) {
    if (!listeners.has(evt)) listeners.set(evt, new Set());
    listeners.get(evt).add(cb);
    return () => listeners.get(evt)?.delete(cb);
  }
  function emit(evt, payload) {
    const set = listeners.get(evt);
    if (set) for (const cb of set) {
      try {
        cb(payload);
      } catch (err) {
        console.error(`[graph-view] listener error for "${evt}":`, err);
      }
    }
  }

  // -- theme ---------------------------------------------------------------------
  const mqDark = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : null;
  const mqReduce = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;

  function applyTheme() {
    themeResolved =
      themePref === "auto" ? (mqDark?.matches ? "dark" : "light") : themePref;
    chrome = CHROME[themeResolved];
    for (const [key, varName] of Object.entries(CSS_VAR_MAP)) {
      container.style.setProperty(varName, chrome[key]);
    }
    container.dataset.theme = themeResolved;
    requestDraw();
  }

  // -- color -----------------------------------------------------------------------
  function colorFor(node) {
    if (node.folder == null || node.folder === "") return OTHER_COLOR[themeResolved];
    return palette.colorFor(node.folder, themeResolved);
  }

  function isHidden(node) {
    return node.folder != null && hiddenFolders.has(node.folder);
  }

  // -- data -------------------------------------------------------------------------
  function normalize(next) {
    const nodes = (next.nodes || []).map((n) => ({ ...n }));
    const ids = new Set(nodes.map((n) => n.id));
    const links = (next.links || [])
      .filter((l) => ids.has(idOf(l.source)) && ids.has(idOf(l.target)))
      .map((l) => ({ ...l, source: idOf(l.source), target: idOf(l.target) }));
    return { nodes, links };
  }

  function idOf(v) {
    return typeof v === "string" ? v : v?.id;
  }

  function rebuildNeighbors() {
    neighbors = new Map();
    for (const n of data.nodes) neighbors.set(n.id, new Set());
    for (const l of sim.links) {
      neighbors.get(l.source.id)?.add(l.target.id);
      neighbors.get(l.target.id)?.add(l.source.id);
    }
  }

  function setData(next, { reheat = 0.8, prewarmTicks = 0, fit = true, animateFit = true } = {}) {
    data = normalize(next);
    // Eagerly assign folder slots so legends are correct before first paint.
    for (const n of data.nodes) {
      if (n.folder != null && n.folder !== "") palette.slotOf(n.folder);
    }
    sim.setGraph(data.nodes, data.links);
    rebuildNeighbors();
    if (prewarmTicks > 0) {
      sim.reheat(1);
      for (let i = 0; i < prewarmTicks; i++) sim.tick();
    }
    sim.reheat(reheat);
    if (fit) fitToView({ animate: animateFit && !reducedMotion });
    requestDraw();
    emit("data", { nodes: data.nodes, links: data.links });
  }

  /**
   * Add (or update) a memory/knowledge node plus its links - the write-in
   * trigger for the inline view. Spawns the new node at the centroid of its
   * linked neighbors, pulses it, reheats the layout, and auto-fits once the
   * graph has settled a moment.
   */
  function ingest(payload) {
    const memory = payload.memory || payload.node;
    const declaresLinks = Array.isArray(payload.links);
    const nodes = data.nodes.filter((n) => n.id !== memory.id).concat([{ ...memory }]);
    const ids = new Set(nodes.map((n) => n.id));

    // When the payload declares the memory's full link set, replace any stale
    // edges touching it; otherwise keep existing edges and just append.
    let links = data.links;
    if (declaresLinks) {
      links = links.filter((l) => l.source !== memory.id && l.target !== memory.id);
    }
    links = links.concat(
      (payload.links || [])
        .map((l) => ({ ...l, source: idOf(l.source), target: idOf(l.target) }))
        .filter((l) => l.source !== l.target && ids.has(l.source) && ids.has(l.target))
    );
    // Dedupe links (same unordered pair) so re-ingesting doesn't stack edges.
    const seen = new Set();
    const deduped = links.filter((l) => {
      const key = l.source < l.target ? `${l.source}|${l.target}` : `${l.target}|${l.source}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });

    data = { nodes, links: deduped };
    if (memory.folder != null && memory.folder !== "") palette.slotOf(memory.folder);
    sim.setGraph(data.nodes, data.links);
    rebuildNeighbors();

    const node = sim.nodeById(memory.id);
    const nbrIds = neighbors.get(memory.id);
    const nbrs = nbrIds ? [...nbrIds].map((id) => sim.nodeById(id)).filter(Boolean) : [];
    if (node && nbrs.length) {
      const cx = nbrs.reduce((s, n) => s + n.x, 0) / nbrs.length;
      const cy = nbrs.reduce((s, n) => s + n.y, 0) / nbrs.length;
      node.x = cx + (Math.random() - 0.5) * 12;
      node.y = cy + (Math.random() - 0.5) * 12;
      node.vx = 0;
      node.vy = 0;
    }

    sim.reheat(0.65);
    if (node) {
      pulses.set(node.id, {
        node,
        start: performance.now(),
        dur: reducedMotion ? 2200 : 1400,
      });
    }
    cancelPendingFit();
    fitTimer = setTimeout(() => {
      fitTimer = null;
      fitToView({ animate: true });
    }, 550);
    requestDraw();
    const linkedCount = deduped.filter(
      (l) => l.source === memory.id || l.target === memory.id
    ).length;
    emit("ingested", { memory: { ...memory }, linkedCount });
  }

  // -- viewport --------------------------------------------------------------------
  function visibleNodes() {
    return sim.nodes.filter((n) => !isHidden(n));
  }

  function fitToView({ animate = true, ids = null, padding = 48 } = {}) {
    const list = ids
      ? ids.map((id) => sim.nodeById(id)).filter((n) => n && !isHidden(n))
      : visibleNodes();
    if (!list.length) return;
    const { width: cw, height: ch } = renderer.size;
    if (!cw || !ch) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of list) {
      minX = Math.min(minX, n.x - n.r);
      maxX = Math.max(maxX, n.x + n.r);
      minY = Math.min(minY, n.y - n.r);
      maxY = Math.max(maxY, n.y + n.r);
    }
    const bw = Math.max(1, maxX - minX);
    const bh = Math.max(1, maxY - minY);
    const kMax = mode === "inline" ? 1.4 : 1.8;
    const k = Math.max(MIN_K, Math.min(kMax, Math.min((cw - padding * 2) / bw, (ch - padding * 2) / bh)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const to = { k, tx: cw / 2 - cx * k, ty: ch / 2 - cy * k };
    if (animate && !reducedMotion) {
      transformAnim = { from: { ...transform }, to, start: performance.now(), dur: 350 };
    } else {
      Object.assign(transform, to);
      transformAnim = null;
    }
    requestDraw();
  }

  function zoomAt(pos, factor) {
    const k0 = transform.k;
    const k1 = Math.max(MIN_K, Math.min(MAX_K, k0 * factor));
    if (k1 === k0) return;
    transform.tx = pos.x - (pos.x - transform.tx) * (k1 / k0);
    transform.ty = pos.y - (pos.y - transform.ty) * (k1 / k0);
    transform.k = k1;
    transformAnim = null;
    requestDraw();
  }

  function focus(nodeId) {
    const node = sim.nodeById(nodeId);
    if (!node) return;
    select(nodeId);
    const { width: cw, height: ch } = renderer.size;
    const k = Math.max(transform.k, 1);
    transformAnim = reducedMotion
      ? null
      : {
          from: { ...transform },
          to: { k, tx: cw / 2 - node.x * k, ty: ch / 2 - node.y * k },
          start: performance.now(),
          dur: 300,
        };
    if (reducedMotion) {
      transform.k = k;
      transform.tx = cw / 2 - node.x * k;
      transform.ty = ch / 2 - node.y * k;
    }
    requestDraw();
  }

  function select(nodeId) {
    selectedId = nodeId;
    emit("select", nodeId ? publicNode(sim.nodeById(nodeId)) : null);
    requestDraw();
  }

  function publicNode(n) {
    if (!n) return null;
    return {
      id: n.id,
      label: n.label ?? n.id,
      folder: n.folder ?? null,
      degree: n.degree ?? 0,
      pinned: n.fx != null,
      x: n.x,
      y: n.y,
      ...n.meta,
    };
  }

  // -- search / filters ----------------------------------------------------------------
  function search(query) {
    const q = (query || "").trim().toLowerCase();
    if (!q) {
      matches = null;
      emit("search", { query: "", matchCount: 0 });
    } else {
      matches = new Set(
        sim.nodes
          .filter((n) => !isHidden(n))
          .filter(
            (n) =>
              String(n.label ?? n.id).toLowerCase().includes(q) ||
              String(n.folder ?? "").toLowerCase().includes(q)
          )
          .map((n) => n.id)
      );
      emit("search", { query: q, matchCount: matches.size });
    }
    requestDraw();
  }

  function focusFirstMatch() {
    if (!matches || !matches.size) return false;
    const first = sim.nodes.find((n) => matches.has(n.id));
    if (first) {
      focus(first.id);
      return true;
    }
    return false;
  }

  function toggleFolder(folder) {
    if (hiddenFolders.has(folder)) hiddenFolders.delete(folder);
    else hiddenFolders.add(folder);
    emit("foldertoggle", { folder, hidden: hiddenFolders.has(folder) });
    requestDraw();
  }

  function setPhysicsPaused(paused) {
    physicsPaused = Boolean(paused);
    if (!physicsPaused) sim.reheat(0.3);
    requestDraw();
  }

  // -- tooltip ---------------------------------------------------------------------------
  function updateTooltip(node, pos) {
    if (!node) {
      tooltip.hidden = true;
      return;
    }
    tooltip.textContent = "";
    const label = document.createElement("div");
    label.className = "sg-tooltip-label";
    label.textContent = node.label ?? node.id;
    const meta = document.createElement("div");
    meta.className = "sg-tooltip-meta";
    const deg = node.degree ?? 0;
    meta.textContent = `${node.folder ?? "unfiled"} · ${deg} link${deg === 1 ? "" : "s"}${node.fx != null ? " · pinned" : ""}`;
    tooltip.append(label, meta);
    tooltip.hidden = false;
    positionTooltip(pos);
  }

  function positionTooltip(pos) {
    const { width: cw } = renderer.size;
    const tw = tooltip.offsetWidth || 160;
    const x = Math.min(Math.max(8, pos.x + 14), Math.max(8, cw - tw - 8));
    tooltip.style.transform = `translate(${x}px, ${pos.y + 16}px)`;
  }

  // -- interaction -------------------------------------------------------------------------
  const pointers = new Map(); // pointerId -> {x, y}
  let drag = null; // {type:"node"|"pan", ...}
  let pinchPrevDist = null;

  function localPos(e) {
    const rect = canvas.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  function toWorld(pos) {
    return { x: (pos.x - transform.tx) / transform.k, y: (pos.y - transform.ty) / transform.k };
  }

  function hitTest(pos) {
    for (let i = sim.nodes.length - 1; i >= 0; i--) {
      const n = sim.nodes[i];
      if (isHidden(n)) continue;
      const sx = n.x * transform.k + transform.tx;
      const sy = n.y * transform.k + transform.ty;
      const r = Math.max(2, (n.r ?? 5) * transform.k);
      const tol = Math.max(r + 6, 10);
      const dx = pos.x - sx;
      const dy = pos.y - sy;
      if (dx * dx + dy * dy <= tol * tol) return n;
    }
    return null;
  }

  function cancelPendingFit() {
    if (fitTimer) {
      clearTimeout(fitTimer);
      fitTimer = null;
    }
  }

  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, localPos(e));
    cancelPendingFit();
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinchPrevDist = Math.hypot(a.x - b.x, a.y - b.y);
      drag = null;
      return;
    }
    const pos = localPos(e);
    const hit = hitTest(pos);
    if (hit) {
      drag = { type: "node", node: hit, moved: false, startX: pos.x, startY: pos.y };
      if (!physicsPaused) {
        sim.setAlphaTarget(0.3);
        sim.reheat(Math.max(sim.alpha, 0.3));
      }
    } else {
      drag = { type: "pan", moved: false, startX: pos.x, startY: pos.y, tx0: transform.tx, ty0: transform.ty };
      canvas.style.cursor = "grabbing";
    }
    requestDraw();
  });

  canvas.addEventListener("pointermove", (e) => {
    const pos = localPos(e);
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, pos);

    if (pinchPrevDist != null && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (dist > 0 && pinchPrevDist > 0) {
        zoomAt({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, dist / pinchPrevDist);
      }
      pinchPrevDist = dist;
      return;
    }

    if (drag?.type === "node") {
      const w = toWorld(pos);
      if (physicsPaused) {
        drag.node.x = w.x;
        drag.node.y = w.y;
      } else {
        sim.pin(drag.node, w.x, w.y);
      }
      if (Math.hypot(pos.x - drag.startX, pos.y - drag.startY) > CLICK_SLOP) drag.moved = true;
      requestDraw();
      return;
    }
    if (drag?.type === "pan") {
      transform.tx = drag.tx0 + (pos.x - drag.startX);
      transform.ty = drag.ty0 + (pos.y - drag.startY);
      if (Math.hypot(pos.x - drag.startX, pos.y - drag.startY) > CLICK_SLOP) drag.moved = true;
      transformAnim = null;
      requestDraw();
      return;
    }

    // hover
    const hit = hitTest(pos);
    const id = hit?.id ?? null;
    if (id !== hoverId) {
      hoverId = id;
      updateTooltip(hit, pos);
      emit("hover", hit ? publicNode(hit) : null);
      requestDraw();
    } else if (hit) {
      positionTooltip(pos);
    }
    canvas.style.cursor = hit ? "pointer" : "grab";
  });

  function endPointer(e) {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinchPrevDist = null;
    if (!drag) return;
    if (drag.type === "node") {
      sim.setAlphaTarget(0);
      if (!physicsPaused) sim.reheat(0.2);
      if (!drag.moved) {
        select(drag.node.id);
        emit("nodeclick", { node: publicNode(drag.node) });
      }
      // dragged nodes stay pinned (Obsidian behavior); double-click unpins
    } else if (drag.type === "pan" && !drag.moved) {
      select(null);
      emit("backgroundclick", {});
    }
    canvas.style.cursor = "grab";
    drag = null;
    requestDraw();
  }

  canvas.addEventListener("pointerup", endPointer);
  canvas.addEventListener("pointercancel", endPointer);
  canvas.addEventListener("pointerleave", () => {
    if (!drag && hoverId != null) {
      hoverId = null;
      updateTooltip(null);
      emit("hover", null);
      requestDraw();
    }
  });

  canvas.addEventListener("dblclick", (e) => {
    const hit = hitTest(localPos(e));
    if (hit) {
      sim.unpin(hit);
      sim.reheat(0.3);
      emit("nodedoubleclick", { node: publicNode(hit) });
      requestDraw();
    }
  });

  canvas.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      cancelPendingFit();
      zoomAt(localPos(e), Math.exp(-e.deltaY * 0.0015));
    },
    { passive: false }
  );

  canvas.addEventListener("keydown", (e) => {
    const step = 40;
    const { width: cw, height: ch } = renderer.size;
    const center = { x: cw / 2, y: ch / 2 };
    switch (e.key) {
      case "ArrowLeft": transform.tx += step; break;
      case "ArrowRight": transform.tx -= step; break;
      case "ArrowUp": transform.ty += step; break;
      case "ArrowDown": transform.ty -= step; break;
      case "+": case "=": zoomAt(center, 1.2); break;
      case "-": case "_": zoomAt(center, 1 / 1.2); break;
      case "0": fitToView({ animate: true }); break;
      case "Escape": select(null); search(""); break;
      default: return;
    }
    e.preventDefault();
    requestDraw();
  });

  // -- frame loop ----------------------------------------------------------------------------
  function scene(now) {
    return {
      nodes: sim.nodes,
      links: sim.links,
      transform,
      chrome,
      colorFor,
      hoverId,
      selectedId,
      neighbors,
      matches,
      labelMode,
      edgeColorMode,
      pulses: [...pulses.values()],
      isHidden,
      now,
      reducedMotion,
    };
  }

  function requestDraw() {
    if (rafId == null) rafId = requestAnimationFrame(frame);
  }

  let destroyed = false;

  function frame(now) {
    rafId = null;
    if (destroyed) return;
    let active = false;
    if (!physicsPaused && sim.running()) {
      sim.tick();
      active = true;
    }
    if (transformAnim) {
      const p = Math.min(1, (now - transformAnim.start) / transformAnim.dur);
      const e = 1 - Math.pow(1 - p, 3); // easeOutCubic
      const { from, to } = transformAnim;
      transform.k = from.k + (to.k - from.k) * e;
      transform.tx = from.tx + (to.tx - from.tx) * e;
      transform.ty = from.ty + (to.ty - from.ty) * e;
      if (p >= 1) transformAnim = null;
      else active = true;
    }
    if (pulses.size) {
      for (const [id, p] of pulses) {
        if (now - p.start >= p.dur) pulses.delete(id);
      }
      if (pulses.size) active = true;
    }
    renderer.draw(scene(now));
    if (active) requestDraw();
  }

  // -- sizing --------------------------------------------------------------------------------
  const ro =
    typeof ResizeObserver === "function"
      ? new ResizeObserver((entries) => {
          const rect = entries[0]?.contentRect;
          if (!rect) return;
          const w = Math.round(rect.width);
          const h = Math.round(rect.height);
          if (w > 0 && h > 0) {
            sim.resize(w, h);
            if (firstSizePending) {
              firstSizePending = false;
              fitToView({ animate: false });
            }
          }
          requestDraw();
        })
      : null;

  // -- mount ---------------------------------------------------------------------------------
  container.appendChild(tooltip);
  ro?.observe(container);

  const onThemeChange = () => themePref === "auto" && applyTheme();
  const onReduceChange = (e) => (reducedMotion = e.matches);
  if (mqDark) mqDark.addEventListener("change", onThemeChange);
  if (mqReduce) mqReduce.addEventListener("change", onReduceChange);

  applyTheme();

  // Initial data (optional)
  if (options.data) {
    setData(options.data, {
      reheat: 0,
      prewarmTicks: options.prewarmTicks ?? 90,
      fit: false,
    });
    // Fit once we know the real canvas size (firstSizePending handles it),
    // but also fit immediately in case the container is already laid out.
    requestAnimationFrame(() => fitToView({ animate: false }));
  }

  // -- public API ------------------------------------------------------------------------------
  const api = {
    el: container,
    mode,
    on,
    setData: (d, opts) => setData(d, opts),
    ingest,
    focus,
    fitToView,
    select,
    search,
    focusFirstMatch,
    zoomBy: (factor) => zoomAt({ x: renderer.size.width / 2, y: renderer.size.height / 2 }, factor),
    toggleFolder,
    getHiddenFolders: () => new Set(hiddenFolders),
    setLabelMode: (m) => { labelMode = m; requestDraw(); },
    setEdgeColorMode: (m) => { edgeColorMode = m; requestDraw(); },
    setPhysicsPaused,
    setTheme: (t) => { themePref = t; applyTheme(); },
    getTheme: () => themeResolved,
    palette,
    getStats: () => ({
      nodes: visibleNodes().length,
      totalNodes: sim.nodes.length,
      links: sim.links.length,
      folders: palette.folders(),
      otherFolders: palette.otherFolders(),
    }),
    getNode: (id) => publicNode(sim.nodeById(id)),
    getTransform: () => ({ ...transform }),
    destroy() {
      destroyed = true;
      cancelPendingFit();
      if (rafId != null) cancelAnimationFrame(rafId);
      if (mqDark) mqDark.removeEventListener("change", onThemeChange);
      if (mqReduce) mqReduce.removeEventListener("change", onReduceChange);
      ro?.disconnect();
      tooltip.remove();
      canvas.remove();
      container.classList.remove("sg-container", "sg-inline", "sg-full");
      listeners.clear();
    },
  };

  return api;
}