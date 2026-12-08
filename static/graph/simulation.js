/**
 * Force-directed layout engine for the Shiel graph views.
 *
 * Pure computation - no DOM, no canvas - so it is unit-testable in Node and
 * portable to any host (web component, React, Svelte, native shell).
 *
 * The force model follows the well-tuned d3-force conventions (inverse-distance
 * many-body repulsion with a cutoff, degree-biased link springs, centroid
 * centering, positional collision) with:
 *   - deterministic initial placement (sunflower spiral - no RNG, so the same
 *     data always lays out identically),
 *   - a uniform-grid neighbor search so large graphs (1k+ nodes) stay at 60fps,
 *   - alpha cooling with reheat-on-change semantics (Obsidian-like settling).
 */

const ALPHA_DECAY = 0.0228; // ~300 ticks to rest (d3 default)
const ALPHA_MIN = 0.001;
const FRICTION = 0.6; // velocity multiplier per tick (d3 "velocityDecay: 0.4")
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const GRID_THRESHOLD = 120; // above this node count, switch brute force -> grid

export function createSimulation(options = {}) {
  const {
    charge = -110, // negative = repulsion
    chargeDistanceMax = 320,
    linkDistance = 58,
    centerStrength = 0.08,
    collisionPadding = 3,
    collisionIterations = 2,
  } = options;

  // Mutable viewport size (resize() reassigns these), so they are NOT in the
  // const destructuring above.
  let width = options.width ?? 800;
  let height = options.height ?? 600;

  let nodes = [];
  let links = [];
  let byId = new Map();
  let alpha = 0;
  let alphaTarget = 0;

  const clampMinD2 = 1; // d3 distanceMin2

  function radiusOf(n) {
    return n.r ?? 5;
  }

  /**
   * Replace the graph. Nodes with a known id keep their position/velocity/pin;
   * new nodes are placed on a deterministic sunflower spiral around the center.
   * Links may reference endpoints by id (string) or by node object.
   */
  function setGraph(nextNodes, nextLinks = []) {
    const prev = byId;
    byId = new Map();

    let fresh = 0;
    nodes = nextNodes.map((n) => {
      const old = prev.get(n.id);
      const node = { ...n };
      if (old) {
        node.x = old.x;
        node.y = old.y;
        node.vx = old.vx;
        node.vy = old.vy;
        node.fx = old.fx;
        node.fy = old.fy;
      } else {
        // Sunflower spiral: even angular spread, radius ~ sqrt(index).
        const r = 16 * Math.sqrt(fresh + 0.5);
        const theta = fresh * GOLDEN_ANGLE;
        node.x = width / 2 + r * Math.cos(theta);
        node.y = height / 2 + r * Math.sin(theta);
        node.vx = 0;
        node.vy = 0;
        fresh++;
      }
      byId.set(node.id, node);
      return node;
    });

    links = [];
    for (const l of nextLinks) {
      const s = typeof l.source === "string" ? byId.get(l.source) : l.source;
      const t = typeof l.target === "string" ? byId.get(l.target) : l.target;
      if (s && t && s !== t) links.push({ ...l, source: s, target: t });
    }

    // Degrees drive link-spring strength/bias (d3 convention) and node radius.
    const deg = new Map();
    for (const n of nodes) deg.set(n.id, 0);
    for (const l of links) {
      deg.set(l.source.id, deg.get(l.source.id) + 1);
      deg.set(l.target.id, deg.get(l.target.id) + 1);
    }
    for (const n of nodes) {
      n.degree = deg.get(n.id) ?? 0;
      if (n.r == null) n.r = 3.5 + 1.6 * Math.sqrt(n.degree); // set by adapter if provided
    }
    return { nodes, links };
  }

  function reheat(a = 0.5) {
    alpha = Math.max(alpha, a);
  }

  function setAlphaTarget(a) {
    alphaTarget = a;
    if (a > 0) alpha = Math.max(alpha, a);
  }

  function pin(node, x, y) {
    node.fx = x;
    node.fy = y;
  }

  function unpin(node) {
    node.fx = null;
    node.fy = null;
  }

  // -- forces ------------------------------------------------------------------

  function applyCharge() {
    const n = nodes.length;
    if (n < 2) return;
    const maxD2 = chargeDistanceMax * chargeDistanceMax;

    if (n <= GRID_THRESHOLD) {
      for (let i = 0; i < n; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < n; j++) {
          const b = nodes[j];
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          if (dx === 0 && dy === 0) {
            dx = ((i * 31 + j) % 7) * 1e-3 - 0.003; // deterministic jiggle
            dy = ((i * 17 + j) % 11) * 1e-3 - 0.005;
          }
          let d2 = dx * dx + dy * dy;
          if (d2 > maxD2) continue;
          if (d2 < clampMinD2) d2 = clampMinD2;
          const w = (charge * alpha) / d2;
          a.vx += dx * w;
          a.vy += dy * w;
          b.vx -= dx * w;
          b.vy -= dy * w;
        }
      }
      return;
    }

    // Uniform-grid neighbor search (each node sees neighbors; pairs are visited
    // from both sides, applying force to one side each - symmetric and correct).
    const cell = Math.max(chargeDistanceMax, 32);
    const grid = new Map();
    const keyOf = (cx, cy) => cx * 73856093 ^ cy * 19349663;
    for (let i = 0; i < n; i++) {
      const node = nodes[i];
      const cx = Math.floor(node.x / cell);
      const cy = Math.floor(node.y / cell);
      const k = keyOf(cx, cy);
      let bucket = grid.get(k);
      if (!bucket) grid.set(k, (bucket = []));
      bucket.push(node);
    }
    for (let i = 0; i < n; i++) {
      const a = nodes[i];
      const cx = Math.floor(a.x / cell);
      const cy = Math.floor(a.y / cell);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(keyOf(cx + ox, cy + oy));
          if (!bucket) continue;
          for (const b of bucket) {
            if (b === a) continue;
            let dx = b.x - a.x;
            let dy = b.y - a.y;
            if (dx === 0 && dy === 0) {
              dx = 1e-3;
              dy = -1e-3;
            }
            let d2 = dx * dx + dy * dy;
            if (d2 > maxD2) continue;
            if (d2 < clampMinD2) d2 = clampMinD2;
            const w = (charge * alpha) / d2;
            a.vx += dx * w;
            a.vy += dy * w;
          }
        }
      }
    }
  }

  function applyLinks() {
    for (const l of links) {
      const s = l.source;
      const t = l.target;
      let dx = t.x + t.vx - s.x - s.vx;
      let dy = t.y + t.vy - s.y - s.vy;
      let d = Math.sqrt(dx * dx + dy * dy);
      if (d < 1e-6) {
        dx = 1e-3;
        dy = -1e-3;
        d = Math.sqrt(dx * dx + dy * dy);
      }
      const strength = 1 / Math.max(1, Math.min(s.degree || 1, t.degree || 1));
      const bias = (s.degree || 1) / ((s.degree || 1) + (t.degree || 1));
      const f = ((d - linkDistance) / d) * alpha * strength;
      const fx = dx * f;
      const fy = dy * f;
      t.vx -= fx * bias;
      t.vy -= fy * bias;
      s.vx += fx * (1 - bias);
      s.vy += fy * (1 - bias);
    }
  }

  function applyCenter() {
    const n = nodes.length;
    if (!n) return;
    let mx = 0;
    let my = 0;
    for (const node of nodes) {
      mx += node.x;
      my += node.y;
    }
    mx /= n;
    my /= n;
    const sx = (width / 2 - mx) * centerStrength;
    const sy = (height / 2 - my) * centerStrength;
    for (const node of nodes) {
      node.x += sx;
      node.y += sy;
    }
  }

  function applyCollision() {
    for (let iter = 0; iter < collisionIterations; iter++) {
      const n = nodes.length;
      for (let i = 0; i < n; i++) {
        const a = nodes[i];
        const ra = radiusOf(a);
        for (let j = i + 1; j < n; j++) {
          const b = nodes[j];
          const rsum = ra + radiusOf(b) + collisionPadding;
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          let d2 = dx * dx + dy * dy;
          if (d2 >= rsum * rsum || d2 === 0) continue;
          const d = Math.sqrt(d2);
          const push = ((rsum - d) / d) * 0.5;
          const px = dx * push;
          const py = dy * push;
          if (a.fx == null) a.x -= px;
          if (a.fy == null) a.y -= py;
          if (b.fx == null) b.x += px;
          if (b.fy == null) b.y += py;
        }
      }
    }
  }

  function integrate() {
    for (const node of nodes) {
      if (node.fx != null) {
        node.x = node.fx;
        node.vx = 0;
      } else {
        node.vx *= FRICTION;
        node.x += node.vx;
      }
      if (node.fy != null) {
        node.y = node.fy;
        node.vy = 0;
      } else {
        node.vy *= FRICTION;
        node.y += node.vy;
      }
    }
  }

  /** Advance one tick. Returns true if the simulation is still "hot". */
  function tick() {
    alpha += (alphaTarget - alpha) * ALPHA_DECAY;
    if (alpha < ALPHA_MIN && alphaTarget === 0) return false;
    applyCharge();
    applyLinks();
    applyCenter();
    integrate();
    applyCollision();
    return true;
  }

  function running() {
    return alpha >= ALPHA_MIN || alphaTarget > 0;
  }

  function resize(w, h) {
    // Keep the centroid anchored when the viewport changes.
    const dx = (w - width) / 2;
    const dy = (h - height) / 2;
    for (const node of nodes) {
      node.x += dx;
      node.y += dy;
    }
    width = w;
    height = h;
  }

  return {
    get nodes() {
      return nodes;
    },
    get links() {
      return links;
    },
    get alpha() {
      return alpha;
    },
    get width() {
      return width;
    },
    get height() {
      return height;
    },
    setGraph,
    reheat,
    setAlphaTarget,
    pin,
    unpin,
    tick,
    running,
    resize,
    nodeById: (id) => byId.get(id),
  };
}