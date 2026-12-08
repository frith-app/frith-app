/**
 * Canvas renderer for the Shiel graph views.
 *
 * Stateless drawing layer: graph-view.js assembles a scene (positions from the
 * simulation, transform, highlight sets, theme tokens) and hands it to
 * draw(scene). Mark specs follow the dataviz skill: >= 8px-equivalent nodes
 * (radius 3.5-10 + 2px surface ring), thin 1.25px edges, text in ink tokens
 * (never series color) with a surface halo, selective direct labels.
 */

const FONT = '500 11px system-ui, -apple-system, "Segoe UI", sans-serif';
const EDGE_WIDTH = 1.25;
const NODE_RING = 2; // surface ring on marks (gap between overlapping nodes)

export function createRenderer(canvas) {
  const ctx = canvas.getContext("2d");
  let cssW = 0;
  let cssH = 0;
  let dpr = 1;

  function resize() {
    dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(0, Math.round(rect.width));
    const h = Math.max(0, Math.round(rect.height));
    if (w === cssW && h === cssH && canvas.width === Math.round(w * dpr)) return;
    cssW = w;
    cssH = h;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }

  function draw(scene) {
    resize();
    if (!cssW || !cssH) return;
    const {
      nodes, links, transform, chrome, colorFor,
      hoverId = null, selectedId = null, neighbors = null,
      matches = null, labelMode = "auto", edgeColorMode = "source",
      pulses = [], isHidden, now = performance.now(), reducedMotion = false,
    } = scene;
    const { k, tx, ty } = transform;
    const toScreenX = (x) => x * k + tx;
    const toScreenY = (y) => y * k + ty;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    ctx.fillStyle = chrome.surface;
    ctx.fillRect(0, 0, cssW, cssH);

    // -- highlight sets --------------------------------------------------------
    const focusId = hoverId || selectedId;
    const focusSet = focusId && neighbors ? neighbors.get(focusId) : null;

    function nodeAlpha(node) {
      if (isHidden && isHidden(node)) return 0;
      if (focusId) {
        if (node.id === focusId || (focusSet && focusSet.has(node.id))) return 1;
        return 0.12;
      }
      if (matches) return matches.has(node.id) ? 1 : 0.15;
      return 1;
    }

    const visible = nodes.filter((n) => !isHidden || !isHidden(n));

    // -- edges -----------------------------------------------------------------
    ctx.lineWidth = EDGE_WIDTH;
    for (const l of links) {
      const s = l.source;
      const t = l.target;
      if ((isHidden && (isHidden(s) || isHidden(t)))) continue;
      let alpha = 0.5;
      if (focusId) {
        alpha = s.id === focusId || t.id === focusId ? 0.75 : 0.06;
      } else if (matches) {
        alpha = matches.has(s.id) || matches.has(t.id) ? 0.6 : 0.07;
      }
      if (alpha <= 0) continue;
      ctx.globalAlpha = alpha;
      ctx.strokeStyle =
        edgeColorMode === "neutral" ? chrome.edgeNeutral : colorFor(edgeColorMode === "target" ? t : s);
      ctx.beginPath();
      ctx.moveTo(toScreenX(s.x), toScreenY(s.y));
      ctx.lineTo(toScreenX(t.x), toScreenY(t.y));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // -- nodes -------------------------------------------------------------------
    for (const node of visible) {
      const a = nodeAlpha(node);
      if (a === 0) continue;
      const x = toScreenX(node.x);
      const y = toScreenY(node.y);
      const r = Math.max(2, (node.r ?? 5) * k);
      const color = colorFor(node);

      ctx.globalAlpha = a;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      // 2px surface ring: separates overlapping marks.
      ctx.lineWidth = NODE_RING;
      ctx.strokeStyle = chrome.surface;
      ctx.stroke();

      // pinned indicator: subtle muted ring
      if (node.fx != null && node.fy != null && a === 1) {
        ctx.beginPath();
        ctx.arc(x, y, r + 2.5, 0, Math.PI * 2);
        ctx.lineWidth = 1;
        ctx.strokeStyle = chrome.inkMuted;
        ctx.stroke();
      }

      // hover / selection rings
      if (node.id === hoverId || node.id === selectedId) {
        ctx.beginPath();
        ctx.arc(x, y, r + (node.id === selectedId ? 4 : 3), 0, Math.PI * 2);
        ctx.lineWidth = node.id === selectedId ? 2 : 1.5;
        ctx.strokeStyle = chrome.ink;
        ctx.stroke();
      }
    }

    // -- new-memory pulses --------------------------------------------------------
    for (const p of pulses) {
      const node = p.node;
      if (isHidden && isHidden(node)) continue;
      const prog = Math.min(1, Math.max(0, (now - p.start) / p.dur));
      const x = toScreenX(node.x);
      const y = toScreenY(node.y);
      const r = Math.max(2, (node.r ?? 5) * k);
      const radius = reducedMotion ? r + 4 : r + 3 + 14 * prog;
      ctx.globalAlpha = reducedMotion ? (prog < 1 ? 0.9 : 0) : (1 - prog) * 0.9;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.lineWidth = 2;
      ctx.strokeStyle = colorFor(node);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // -- labels (selective direct labels; text in ink tokens, surface halo) -------
    ctx.font = FONT;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const showAll = labelMode === "all";
    for (const node of visible) {
      const a = nodeAlpha(node);
      if (a < 0.5) continue;
      const isFocus = node.id === hoverId || node.id === selectedId || (focusSet && focusSet.has(node.id));
      const isMatch = matches ? matches.has(node.id) : false;
      const show =
        showAll || isFocus || isMatch || (labelMode === "auto" && ((node.degree ?? 0) >= 3 || k >= 1.6));
      if (!show) continue;
      const x = toScreenX(node.x);
      const y = toScreenY(node.y) + Math.max(2, (node.r ?? 5) * k) + 4;
      const label = node.label || node.id;
      ctx.globalAlpha = a;
      ctx.lineWidth = 3;
      ctx.strokeStyle = chrome.halo;
      ctx.strokeText(label, x, y);
      ctx.fillStyle = node.id === focusId || isMatch ? chrome.ink : chrome.inkSecondary;
      ctx.fillText(label, x, y);
    }
    ctx.globalAlpha = 1;
  }

  return {
    draw,
    resize,
    get size() {
      return { width: cssW, height: cssH, dpr };
    },
  };
}