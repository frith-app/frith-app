// Shiel memory graph — integration entry (ES module).
//
// Vendors the shiel-graph component (copied byte-for-byte from the shiel-graph
// package into this directory: palette.js, simulation.js, renderer.js,
// graph-view.js, graph-view.css) and glues it to Shiel's memory store:
//
//   window.ShielGraph        { createGraphView }    the component
//   window.ShielMemoryGraph  { … }                  Shiel data helpers (below)
//
// Surfaces (the host owns the chrome; graph-view.css ships the chip/toolbar/
// list classes, host.css the layout):
//   - Settings → Memory graph: full view of every profile's memories.
//   - Chat session panel → Memories: inline view of the open chat's profile.
//
// Memories don't store links; edges are computed from text similarity (shared
// content words). Write paths announce changes on `document`:
//   shiel:memory-written   {profile, memory}   memory = {id, text, created}
//   shiel:memory-forgotten {profile, id}
//   shiel:memory-cleared   {profile}
// (`profile` is the profile id.) Folder→color assignments persist in
// localStorage, keyed by profile id, so a profile keeps its color across
// sessions and on both surfaces.

import { createGraphView } from "./graph-view.js";
import { FOLDER_SLOTS, FOLDER_COLOR_CAPACITY, OTHER_COLOR, CHROME } from "./palette.js";

window.ShielGraph = { createGraphView };

const LABEL_MAX = 80;      // node labels are truncated for canvas/tooltip legibility
const SLOT_KEY = "shiel.graph.slots.v1";
const LINK_CAP = 4;        // most similarity edges per node (full graph)
const INGEST_CAP = 3;      // most edges for a just-written memory

// ---------------------------------------------------------------- text similarity

// Common words carry no signal between short memory notes.
const STOP = new Set(("about,above,after,again,all,also,am,an,and,any,are,as,at,be,because,before,being,below,between,both,but,by,can,could,did,do,does,doing,down,during,each,few,for,from,further,get,got,go,going,gone,had,has,have,having,he,her,here,hers,him,his,how,i,if,in,into,is,it,its,itself,just,keep,kept,know,known,like,made,make,many,may,might,more,most,much,must,my,no,nor,not,now,of,off,on,once,only,or,other,our,out,over,own,said,same,see,seen,shall,she,should,since,so,some,still,such,than,that,the,their,them,then,there,these,they,thing,things,this,those,through,to,too,take,under,until,up,us,very,was,we,went,were,what,when,where,which,while,who,why,will,wish,with,would,you,your").split(","));

function tokens(text) {
  const out = new Set();
  for (const w of String(text || "").toLowerCase().split(/[^a-z0-9']+/)) {
    if (w.length > 2 && !STOP.has(w)) out.add(w);
  }
  return out;
}

// Two notes are linked when they share enough content words: >= 2 shared, or
// 1 shared that covers a fifth of the shorter note (short notes agree easily,
// and one distinctive word — a place, a person — is often the whole point).
function pairScore(mt, nt) {
  let shared = 0;
  for (const t of mt) if (nt.has(t)) shared++;
  if (!shared) return null;
  const overlap = shared / Math.min(mt.size, nt.size);
  if (shared < 2 && overlap < 0.2) return null;
  return { shared, overlap };
}

// Every link in a node set, via an inverted index. Tokens seen in too many
// nodes are skipped: a word shared by a third of the graph says nothing.
function linkAll(nodes) {
  const toks = nodes.map((n) => tokens(n.label));
  const index = new Map();
  toks.forEach((set, i) => {
    for (const t of set) {
      let list = index.get(t);
      if (!list) index.set(t, (list = []));
      list.push(i);
    }
  });
  const cap = Math.max(8, Math.floor(nodes.length * 0.15));
  const shared = new Map();   // "i|j" (i<j) -> count
  for (const list of index.values()) {
    if (list.length > cap) continue;
    for (let a = 0; a < list.length; a++) {
      for (let b = a + 1; b < list.length; b++) {
        const i = list[a], j = list[b];
        const key = i < j ? `${i}|${j}` : `${j}|${i}`;
        shared.set(key, (shared.get(key) || 0) + 1);
      }
    }
  }
  const rows = [];
  for (const [key, n] of shared) {
    const [i, j] = key.split("|").map(Number);
    const s = pairScore(toks[i], toks[j]);
    if (s && s.shared === n) rows.push({ i, j, ...s });
  }
  rows.sort((x, y) => y.shared - x.shared || y.overlap - x.overlap
    || String(nodes[x.i].id).localeCompare(String(nodes[y.i].id))
    || String(nodes[x.j].id).localeCompare(String(nodes[y.j].id)));
  const deg = nodes.map(() => 0);
  const links = [];
  for (const r of rows) {
    if (deg[r.i] >= LINK_CAP || deg[r.j] >= LINK_CAP) continue;
    deg[r.i]++; deg[r.j]++;
    links.push({ source: nodes[r.i].id, target: nodes[r.j].id });
  }
  return links;
}

// Links between one (new) node and an existing set — the write-in edges.
function linksFor(node, nodes) {
  const mt = tokens(node.label);
  const rows = [];
  for (const n of nodes) {
    if (n.id === node.id) continue;
    const s = pairScore(mt, tokens(n.label));
    if (s) rows.push({ n, ...s });
  }
  rows.sort((a, b) => b.shared - a.shared || b.overlap - a.overlap || String(a.n.id).localeCompare(String(b.n.id)));
  return rows.slice(0, INGEST_CAP).map(({ n }) => ({ source: node.id, target: n.id }));
}

// ---------------------------------------------------------------- nodes

function nodeFor(profile, memory) {
  const text = String(memory?.text ?? memory?.label ?? "").trim();
  return {
    id: `${profile.id}:m${memory.id}`,
    label: text.length > LABEL_MAX ? `${text.slice(0, LABEL_MAX - 1).trimEnd()}…` : text,
    folder: profile.name || profile.id,
    created: memory.created ?? null,
    meta: { text, profileId: profile.id, memoryId: memory.id },
  };
}

const allProfiles = () =>
  Array.isArray(window.Api?.settings?.profiles) ? window.Api.settings.profiles.filter((p) => p && p.id) : [];

async function memsOf(pid) {
  try { return await window.Api.listMemories(pid); } catch { return []; }
}

async function loadAll() {
  const profiles = allProfiles();
  const lists = await Promise.all(profiles.map((p) => memsOf(p.id)));
  const nodes = [];
  profiles.forEach((p, i) => { for (const m of lists[i]) nodes.push(nodeFor(p, m)); });
  return { profiles, nodes, links: linkAll(nodes) };
}

async function loadProfile(profileId) {
  const profiles = allProfiles();
  const profile = profiles.find((p) => p.id === profileId);
  if (!profile) return null;
  const nodes = (await memsOf(profileId)).map((m) => nodeFor(profile, m));
  return { profile, profiles, nodes, links: linkAll(nodes) };
}

// ---------------------------------------------------------------- palette

function savedSlots() {
  try { return JSON.parse(localStorage.getItem(SLOT_KEY)) || {}; } catch { return {}; }
}

// Folder→color, stable across sessions (localStorage, keyed by profile id) and
// identical on every surface. A profile keeps its saved slot; new profiles take
// the next free one; past the validated capacity folders fold into the neutral
// "Other" (identity there rides on labels and the legend, never color alone).
function paletteFor() {
  const profiles = allProfiles();
  const saved = savedSlots();
  const byFolder = new Map();   // folder name -> slot
  const persist = {};
  const taken = new Set();
  const nextFree = () => { for (let s = 0; s < FOLDER_COLOR_CAPACITY; s++) if (!taken.has(s)) return s; return -1; };
  for (const p of profiles) {
    const folder = p.name || p.id;
    if (byFolder.has(folder)) { persist[p.id] = byFolder.get(folder); continue; }   // two profiles, one name: one color
    let slot = saved[p.id];
    if (!(Number.isInteger(slot) && slot >= 0 && slot < FOLDER_COLOR_CAPACITY && !taken.has(slot))) slot = nextFree();
    if (slot >= 0) taken.add(slot);
    byFolder.set(folder, slot);
    persist[p.id] = slot;
  }
  // Never persist an empty list: settings may not be loaded yet, and the saved
  // slots must survive until real ones replace them.
  if (profiles.length) { try { localStorage.setItem(SLOT_KEY, JSON.stringify(persist)); } catch { /* private mode */ } }

  const extra = new Map();   // folders not in the profile list: session-only slots
  const merged = () => new Map([...extra, ...byFolder]);
  const slotOf = (folder) => {
    if (byFolder.has(folder)) return byFolder.get(folder);
    if (!extra.has(folder)) { const s = nextFree(); if (s >= 0) taken.add(s); extra.set(folder, s); }
    return extra.get(folder);
  };
  const sorted = (pred) => [...merged().entries()].filter(([, s]) => pred(s)).sort((a, b) => a[1] - b[1]).map(([f]) => f);
  return {
    capacity: FOLDER_COLOR_CAPACITY,
    slotOf,
    colorFor(folder, mode = "light") {
      const s = slotOf(folder);
      return s < 0 ? OTHER_COLOR[mode] : FOLDER_SLOTS[s][mode];
    },
    folders: () => sorted((s) => s >= 0),
    otherFolders: () => sorted((s) => s < 0),
    legend(mode = "light") {
      const items = sorted((s) => s >= 0).map((folder) => ({ folder, color: FOLDER_SLOTS[byFolder.get(folder) ?? slotOf(folder)][mode], isOther: false }));
      const others = sorted((s) => s < 0);
      if (others.length) {
        items.push({
          folder: others.length === 1 ? others[0] : `Other (${others.length} profiles)`,
          color: OTHER_COLOR[mode],
          isOther: others.length > 1,
          folders: others,
        });
      }
      return items;
    },
    reset() {},
  };
}

// ---------------------------------------------------------------- theme

// Shiel's own theme wins (its display setting), else the OS. The graph is told
// the resolved theme rather than "auto", so an explicit Shiel theme is respected.
function resolvedTheme() {
  const t = document.documentElement.dataset.theme;
  if (t === "light" || t === "dark") return t;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function watchTheme(cb) {
  const mo = new MutationObserver(() => cb(resolvedTheme()));
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  const mq = matchMedia("(prefers-color-scheme: dark)");
  const onMq = () => cb(resolvedTheme());
  mq.addEventListener("change", onMq);
  return () => { mo.disconnect(); mq.removeEventListener("change", onMq); };
}

// The host chrome (legend chips, toolbar buttons, list) sits outside the
// graph container, so it doesn't inherit the component's --sg-* variables:
// apply them to a wrapper element from the same palette tokens.
const CHROME_VARS = {
  surface: "--sg-surface", plane: "--sg-plane", ink: "--sg-ink",
  inkSecondary: "--sg-ink-secondary", inkMuted: "--sg-ink-muted",
  gridline: "--sg-gridline", baseline: "--sg-baseline",
  border: "--sg-border", halo: "--sg-halo",
};

function applyChrome(el, theme) {
  const c = CHROME[theme] || CHROME.light;
  for (const [key, varName] of Object.entries(CHROME_VARS)) el.style.setProperty(varName, c[key]);
}

window.ShielMemoryGraph = {
  LABEL_MAX,
  nodeFor,
  linkAll,
  linksFor,
  loadAll,
  loadProfile,
  paletteFor,
  resolvedTheme,
  watchTheme,
  applyChrome,
};