// Image mode: the installed image models (WAI-Illustrious SDXL, FLUX.2 klein, Krea 2 Turbo, drop-in checkpoints) through the
// server's render queue. Each model keeps its own settings (settings.image.per_model).
// Create (model, prompt, settings, LoRAs, live preview, queue) · Gallery · LoRAs (installed + Civitai).
// Also provides window.renderImageStep(step) so chat shows the model's generate_image calls inline.
(() => {
  "use strict";
  const root = document.getElementById("view-image");
  if (!root) return;

  // ---------------------------------------------------------------- helpers
  function h(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (k === "html") n.innerHTML = v;  // only ever used with static SVG strings
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat()) if (c != null && c !== false) n.append(c.nodeType ? c : String(c));
    return n;
  }
  const $ = (s, r = root) => r.querySelector(s);
  const toast = (t, o) => window.appShell?.toast ? window.appShell.toast(t, o) : console.log(t);
  async function api(method, path, body) {
    const init = { method, cache: "no-store", headers: {} };
    if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    let r;
    try { r = await fetch(path, init); } catch { throw new Error("Couldn't reach the server. Check your connection and try again."); }
    if (r.status === 401) {
      dispatchEvent(new Event("shiel:signedout"));
      throw Object.assign(new Error("You've been signed out."), { status: 401, signedOut: true });
    }
    let data = null;
    try { data = await r.json(); } catch {}
    if (!r.ok) throw new Error(data?.error || `The server returned ${r.status}.`);
    return data;
  }
  const fmtSecs = (s) => s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
  const fmtSize = (b) => b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`;
  const loraLabel = (n) => n.replace(/\.safetensors$/, "");
  const clip = (t, n = 48) => (t.length > n ? t.slice(0, n - 1).trimEnd() + "…" : t);   // native dropdown lists don't truncate
  const ICON = {
    x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    dice: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="9" r="1.2" fill="currentColor"/><circle cx="15" cy="15" r="1.2" fill="currentColor"/><circle cx="15" cy="9" r="1.2" fill="currentColor"/><circle cx="9" cy="15" r="1.2" fill="currentColor"/></svg>',
    down: '<svg viewBox="0 0 24 24"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
    trash: '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
    left: '<svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>',
    right: '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>',
    copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></svg>',
    reuse: '<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0113.7-5.6L20 8.5M20 4v4.5h-4.5M20 12a8 8 0 01-13.7 5.6L4 15.5M4 20v-4.5h4.5"/></svg>',
    plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    open: '<svg viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/></svg>',
    pin: '<svg viewBox="0 0 24 24"><path d="M12 17v4M8 3h8l-1 6 3 3v2H6v-2l3-3z"/></svg>',
    stop: '<svg viewBox="0 0 24 24"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>',
  };
  const iconBtn = (svg, label, onclick, cls = "", tooltip = label) => h("button", { type: "button", class: "icon-btn " + cls, ...(tooltip ? { "data-tooltip": tooltip } : {}), "aria-label": label, html: svg, onclick });
  // a pill that reads on the black stage and in the lightbox
  const stageBtn = (label, onclick, svg, extra = {}) => h("button", { type: "button", class: "stage-btn", onclick, ...extra },
    svg ? h("span", { class: "stage-btn-ico", "aria-hidden": "true", html: svg }) : null, label);

  // ---------------------------------------------------------------- state
  let cfg = null;            // /api/image/config
  let pickedSize = false;    // the user changed the shape since the last picture: the stage previews it
  function sizePicked() { pickedSize = true; renderStage(); }
  let s = null;              // the user's image settings (synced as settings.image)
  let snap = { jobs: [], downloads: [], avg_step_s: 3.8 };
  let tab = "create";
  let gallery = { items: [], more: true, loaded: false, loading: false, total: 0, late: [] };
  let viewing = null;        // gallery item shown in the lightbox
  let lastStage = null;      // job shown on the stage
  let started = false;
  let ctl = {};              // the Create view's nodes (stage, queue, controls, fields), rebuilt by buildCreate

  const SYNC_KEYS = ["width", "height", "steps", "cfg", "sampler", "scheduler", "negative", "quality_tags", "sfw", "seed", "loras", "prompt", "count", "fixedSeed", "model", "per_model"];
  const PER_MODEL = ["width", "height", "steps", "cfg", "sampler", "scheduler", "negative", "quality_tags", "loras"];
  const pick = (o, keys) => Object.fromEntries(keys.filter((k) => o && o[k] !== undefined).map((k) => [k, o[k]]));
  // the model the settings are for, and the installed LoRAs that fit it
  const mdl = () => cfg.models?.find((m) => m.id === s?.model) || cfg.model;
  const fitLoras = () => cfg.loras.filter((l) => !mdl().lora_family || l.family === mdl().lora_family);
  function loadSettings() {
    const fromServer = window.Api?.settings?.image;
    let local = {};
    try { local = JSON.parse(localStorage.getItem("shiel.image.v1")) || {}; } catch {}
    // cfg.settings: the server's view of the current model's values (over its defaults)
    s = Object.assign({ prompt: "", count: 1, fixedSeed: false }, cfg.defaults, local, fromServer || {}, cfg.settings || {});
    if (!cfg.models?.some((m) => m.id === s.model)) s.model = cfg.model.id;
    cleanLoras();
  }
  function cleanLoras() {
    if (!Array.isArray(s.loras)) s.loras = [];
    const have = new Set(fitLoras().map((l) => l.name));
    s.loras = s.loras.filter((l) => have.has(l.name));
  }
  // another model: this one's values go to per_model, the other's come back (or its defaults)
  function switchModel(id, rebuild = true) {
    const m = cfg.models.find((x) => x.id === id);
    if (!m || id === s.model) return;
    const per = Object.assign({}, s.per_model || {});
    if (s.model) per[s.model] = pick(s, PER_MODEL);
    const mine = per[id] || {};
    delete per[id];
    Object.assign(s, pick(m.defaults, PER_MODEL), { loras: [] }, pick(mine, PER_MODEL), { model: id, per_model: per });
    cleanLoras();
    save();
    api("POST", "/api/image/warm", { model: id }).catch(() => {});
    setTimeout(() => checkEngine(), 900);   // after the settings have synced
    if (rebuild) { buildCreate(); if (tab === "loras") renderLoras(); }
  }
  let saveT = null;
  function save() {
    const out = {};
    for (const k of SYNC_KEYS) out[k] = s[k];
    try { localStorage.setItem("shiel.image.v1", JSON.stringify(out)); } catch {}
    clearTimeout(saveT);
    saveT = setTimeout(() => { try { window.Api?.setSettings?.({ image: out }); } catch {} }, 600);
  }

  // ---------------------------------------------------------------- layout
  root.innerHTML = "";
  // the section switch sits on the ground, first in the view: under the strip, in the centre column
  const tabs = h("nav", { class: "img-tabs segmented on-ground", "aria-label": "Image sections" },
    ["create", "gallery", "loras"].map((t) => h("button", { type: "button", "data-tab": t, onclick: () => go(t) },
      { create: "Create", gallery: "Gallery", loras: "LoRAs" }[t])));
  const barMeta = h("p", { class: "img-bar-meta", hidden: true });
  const barHint = h("p", { class: "img-bar-hint", hidden: true });   // Create: the model-load note, right-aligned
  const createEl = h("div", { class: "img-create", "data-panel": "create" });
  const galleryEl = h("div", { class: "img-gallery", "data-panel": "gallery", hidden: true });
  const lorasEl = h("div", { class: "img-loras", "data-panel": "loras", hidden: true });
  const lightbox = h("div", { class: "img-lightbox", hidden: true, role: "dialog", "aria-modal": "true", "aria-label": "Image" });
  const bar = h("div", { class: "img-bar" }, tabs, barMeta, barHint);
  const shell = h("div", { class: "img-shell" }, bar, createEl, galleryEl, lorasEl);
  root.append(shell, lightbox);
  createEl.append(h("p", { class: "img-loading", text: "Loading image settings…" }));
  document.body.dataset.imgSection = tab;   // the shell reads it before Image mode has loaded anything

  // ---------------------------------------------------------------- docking (wide screens)
  // On a wide screen Image mode uses the shell's slots like Chat and Code: the queue in the sidebar
  // (#drawerImage, in every section) and, in Create, the prompt, settings and Generate in the right panel (the
  // "image" side-panel provider below), leaving the stage alone in the middle. The section switch (.img-bar)
  // never moves: it is the first row of the view, under the strip. The same nodes move there and back (never
  // rebuilt), so references, handlers and live progress keep working. On a phone, and whenever a slot is
  // missing, they stay in the view: switch row, then the stage, queue, controls.
  const wide = matchMedia("(min-width: 861px)");
  let panelBody = null;                       // the side panel's container for Image, once it has mounted
  const panelNote = h("p", { class: "img-loading img-pane-note", text: "Loading image settings…" });
  const DOCK_SECTIONS = ["create"];           // sections whose controls live in the panel (the queue is docked in all of them)
  const byId = (id) => document.getElementById(id);

  function place() {
    const drawer = byId("drawerImage");
    const queueDocked = wide.matches && !!drawer;                                          // every section
    const ctlDocked = queueDocked && DOCK_SECTIONS.includes(tab) && !!panelBody;           // Create only
    const q = ctl.queue, c = ctl.controls;
    // a move drops focus: put it back
    const had = document.activeElement;
    const keep = had && had !== document.body && (q?.contains(had) || c?.contains(had)) ? had : null;
    if (queueDocked) { if (q && q.parentNode !== drawer) drawer.append(q); }
    else if (q && q.parentNode !== createEl) createEl.append(q);
    if (ctlDocked) { if (c && c.parentNode !== panelBody) panelBody.prepend(c); }
    else if (c && c.parentNode !== createEl) createEl.prepend(c);   // the original order inside Create: controls, stage, queue
    // .is-docked = the stacked fallback is off: the controls are in the panel and the queue in the sidebar
    createEl.classList.toggle("is-docked", queueDocked && ctlDocked);
    panelNote.hidden = !!c || !!panelNote.dataset.failed;
    if (keep && document.activeElement !== keep && keep.isConnected) keep.focus({ preventScroll: true });
  }
  wide.addEventListener("change", place);

  const panelProvider = {
    title: "Image settings",
    mount(el) {
      panelBody = el;
      el.classList.add("img-pane");
      el.append(panelNote);
      place();
    },
    show() { place(); },
    hide() {},   // the nodes stay where they are: the shell hides and cross-fades their containers
  };
  let panelRegistered = false;
  function registerPanel() {
    if (panelRegistered || !window.SidePanel?.register) return;
    panelRegistered = true;
    window.SidePanel.register("image", panelProvider);
  }
  registerPanel();
  document.addEventListener("DOMContentLoaded", registerPanel, { once: true });
  addEventListener("load", registerPanel, { once: true });

  function go(t, sub) { nav("image" + (t === "create" ? "" : "/" + t) + (sub ? "/" + sub : "")); }

  function route() {
    const hsh = location.hash;
    if (!hsh.startsWith("#image")) return;
    const parts = hsh.slice(1).split("/");
    const t = ["gallery", "loras", "view"].includes(parts[1]) ? parts[1] : "create";
    showTab(t === "view" ? "gallery" : t);
    if (t === "view" && parts[2]) openViewer(decodeURIComponent(parts[2]));
    else closeViewer(true);
  }

  function showTab(t) {
    tab = t;
    for (const b of tabs.querySelectorAll("button")) b.setAttribute("aria-current", String(b.dataset.tab === t));
    createEl.hidden = t !== "create"; galleryEl.hidden = t !== "gallery"; lorasEl.hidden = t !== "loras";
    barMeta.hidden = t !== "gallery";
    barHint.hidden = t !== "create";
    // the shell shows the Create panel (and the queue in the sidebar) by this
    document.body.dataset.imgSection = t;
    window.dispatchEvent(new CustomEvent("imagesection", { detail: { section: t } }));
    place();
    if (t === "gallery") { if (gallery.loaded) renderGallery(); else loadGallery(true); }   // images may have finished while away
    if (t === "loras") renderLoras();
  }

  // ---------------------------------------------------------------- start (lazily, the first time Image mode opens)
  async function start() {
    if (started) return;
    started = true;
    delete panelNote.dataset.failed; panelNote.hidden = !!ctl.controls;
    try {
      cfg = await api("GET", "/api/image/config");
    } catch (e) {
      started = false;
      panelNote.dataset.failed = "1"; panelNote.hidden = true;   // the stage area says what went wrong
      createEl.innerHTML = "";
      if (/no image model is installed/i.test(e.message || "")) {
        createEl.append(h("div", { class: "img-empty" }, h("h2", { class: "title", text: "No image model yet" }),
          h("p", { text: "Image mode needs an image model on this computer. Run shiel setup (or open setup from Shiel Desktop) and choose one, then come back." }),
          h("button", { type: "button", class: "btn-ground", onclick: () => start() }, "Check again")));
        return;
      }
      createEl.append(h("div", { class: "img-empty img-failed" }, h("h2", { class: "title", text: "Image mode couldn't load" }), h("p", { text: e.message }),
        h("button", { type: "button", class: "btn-ground", onclick: () => start() }, "Try again")));
      return;
    }
    loadSettings();
    buildCreate();
    ensureStream();
    api("POST", "/api/image/warm", {}).catch(() => {});
    route();
  }
  window.addEventListener("modechange", (e) => {
    if (e.detail?.mode === "image") { start(); if (started && cfg) api("POST", "/api/image/warm", {}).catch(() => {}); }
  });
  addEventListener("hashchange", () => { if (location.hash.startsWith("#image")) { start(); route(); } });
  if (location.hash.startsWith("#image") || document.body.dataset.mode === "image") start();
  window.Api?.onSettings?.((st) => {
    // another device changed the image settings: take them unless the user is typing here
    if (!cfg || !s || !st?.image || document.activeElement?.closest?.("#view-image, .img-controls")) return;
    const before = JSON.stringify(s), model = s.model;
    Object.assign(s, st.image);
    if (!cfg.models?.some((m) => m.id === s.model)) s.model = model;
    if (s.model !== model) buildCreate();
    else if (JSON.stringify(s) !== before) syncControls();
  });

  // ---------------------------------------------------------------- Create
  function buildCreate() {
    const scroller = panelBody?.closest(".sp-body"), scrolled = scroller?.scrollTop || 0;
    ctl.queue?.remove(); ctl.controls?.remove();   // they may be in the sidebar and the panel
    createEl.innerHTML = "";
    ctl = {};
    const m = mdl();
    const natural = m.prompt === "natural";
    // stage: the live preview / last image, always on black
    const stage = h("section", { class: "stage", "aria-label": "Current image" },
      h("div", { class: "stage-body" },
        h("div", { class: "stage-frame" },
          h("img", { class: "stage-img", alt: "", hidden: true }),
          h("div", { class: "stage-empty" },
            h("span", { class: "door live stage-door", "aria-hidden": "true" }),
            h("p", { class: "stage-hint", text: "Enter a prompt and click Generate. Live previews appear here as it renders." }),
            h("div", { class: "stage-offline", role: "note" },
              h("span", { class: "door off", "aria-hidden": "true" }),
              h("p", { class: "stage-offline-title", text: "Image engine unavailable" }),
              h("p", { class: "stage-offline-text", text: "New images can't start until it's running again. Your gallery and LoRAs work as usual." }),
              h("button", { type: "button", class: "btn-ground", onclick: (e) => checkEngine(e.currentTarget) }, h("span", { text: "Check again" })))),
          h("div", { class: "stage-bar", "aria-hidden": "true" }, h("span")))),
      h("div", { class: "stage-meta" },
        h("p", { class: "stage-status", role: "status" }),
        h("div", { class: "stage-actions" })));
    ctl.stage = stage;

    // prompt
    const prompt = h("textarea", { class: "img-prompt", rows: 2, "aria-label": "Prompt", spellcheck: natural ? "true" : "false",
      placeholder: natural ? "Describe the image you want to generate"
        : "1girl, café window, afternoon light, coffee cup, book" });
    // the prompt sits on the drafting table, right under the preview window
    stage.insertBefore(h("div", { class: "stage-prompt" }, prompt), stage.querySelector(".stage-meta"));
    prompt.value = s.prompt || "";
    prompt.addEventListener("input", () => { s.prompt = prompt.value; save(); updateGenerate(); });
    prompt.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); generate(); } });
    const countBtn = h("button", { type: "button", class: "pill menu-pill count", "aria-label": "How many images", "aria-haspopup": "listbox", "aria-expanded": "false",
      html: '<span class="menu-val">1 image</span><svg class="menu-chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>' });
    const countMenu = window.appShell.pillMenu(countBtn, {
      heading: "Batch size",
      options: [1, 2, 3, 4, 6, 8].map((n) => ({ value: n, label: n === 1 ? "1 image" : `${n} images` })),
      value: s.count || 1,
      onSelect: (n) => { s.count = +n; save(); updateGenerate(); },
    });
    const genBtn = h("button", { type: "button", class: "btn primary gen", onclick: generate }, "Generate");
    const eta = h("p", { class: "gen-eta" });
    ctl.prompt = prompt; ctl.count = countMenu; ctl.gen = genBtn; ctl.eta = eta;

    // settings
    // shapes drawn to scale: the longest side of the largest size fills the box
    const maxSide = Math.max(...m.sizes.map(([, w, hh]) => Math.max(w, hh)));
    const sizeChips = h("div", { class: "shapes", role: "group", "aria-label": "Shape" },
      m.sizes.map(([name, w, hh]) => h("button", { type: "button", class: "shape-opt", "data-w": w, "data-h": hh, "data-name": name,
        "data-tooltip": `${name} · ${w}×${hh}`, "aria-label": `${name}, ${w} by ${hh}`, onclick: () => { s.width = w; s.height = hh; save(); syncControls(); sizePicked(); } },
        h("span", { class: "shape-box", "aria-hidden": "true" },
          h("span", { class: "shape", style: `width:${(100 * w / maxSide).toFixed(1)}%;height:${(100 * hh / maxSide).toFixed(1)}%` })))));
    const wIn = numInput("Width", 512, 2048, 64, () => s.width, (v) => { s.width = v; sizePicked(); });
    const hIn = numInput("Height", 512, 2048, 64, () => s.height, (v) => { s.height = v; sizePicked(); });
    const steps = slider("Steps", 1, m.max_steps || 60, 1, () => s.steps, (v) => (s.steps = v));
    const cfgS = slider("CFG", 1, m.max_cfg || 15, 0.5, () => s.cfg, (v) => { s.cfg = v; ctl.negWrap && ctl.negWrap.classList.toggle("dim", m.negative_needs_cfg && v <= 1); });
    const sampler = selectEl("Sampler", m.samplers || cfg.samplers, () => s.sampler, (v) => (s.sampler = v),
      (v) => samplerName(v) + (cost(v) > 1 ? ` (${cost(v)}× slower)` : ""));
    const scheduler = selectEl("Scheduler", cfg.schedulers, () => s.scheduler, (v) => (s.scheduler = v));
    const seedIn = h("input", { type: "number", class: "input num seed-in", min: 0, max: 4294967295, "aria-label": "Seed", inputmode: "numeric" });
    const seedFix = h("input", { type: "checkbox", class: "switch", "aria-label": "Use a fixed seed" });
    seedIn.addEventListener("change", () => { s.seed = Math.max(0, Math.floor(+seedIn.value || 0)); s.fixedSeed = true; save(); syncControls(); });
    seedFix.addEventListener("change", () => { s.fixedSeed = seedFix.checked; if (s.fixedSeed && (s.seed ?? -1) < 0) s.seed = rand(); save(); syncControls(); });
    const seedRow = h("div", { class: "fld seed" },
      h("div", { class: "fld-head" }, h("span", { class: "label", text: "Seed" }),
        h("label", { class: "seed-fix" }, h("span", { text: "Fixed" }), seedFix)),
      h("div", { class: "seed-line" }, seedIn,
        iconBtn(ICON.dice, "New random seed", () => { s.seed = rand(); s.fixedSeed = true; save(); syncControls(); }, "", "Random seed")));
    const neg = h("textarea", { class: "img-prompt img-neg", rows: 2, hidden: true, "aria-label": "Negative prompt", spellcheck: "false",
      placeholder: "What to keep out of the picture" });
    neg.value = s.negative || "";
    neg.addEventListener("input", () => { s.negative = neg.value; save(); syncNegSum(); });
    neg.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); generate(); } });
    const qt = toggle("Add quality tags", `Appends “${cfg.quality_tags}”`, () => s.quality_tags, (v) => (s.quality_tags = v));
    const sfw = toggle("Filter explicit content", "Adds “nsfw” to the negative prompt", () => s.sfw, (v) => (s.sfw = v), "sfw-row");
    const reset = h("button", { type: "button", class: "link", onclick: () => {
      Object.assign(s, pick(m.defaults, PER_MODEL.filter((k) => k !== "loras")), { fixedSeed: false }); save(); syncControls(); toast(`Settings reset to ${m.name}’s defaults.`);
    } }, "Reset to defaults");
    // the negative prompt shares the prompt box under the preview: a Prompt / Negative switch picks the field
    const negNote = m.negative_needs_cfg ? "Used only when CFG is above 1." : "";
    const promptWrap = prompt.parentNode;
    const tabBtn = (key, label) => h("button", { type: "button", role: "tab", "data-k": key, text: label, onclick: () => showField(key) });
    const pTab = tabBtn("pos", "Prompt"), nTab = tabBtn("neg", "Negative");
    const hint = h("span", { class: "pm-hint" });
    const showField = (k) => {
      const isNeg = k === "neg";
      prompt.hidden = isNeg; neg.hidden = !isNeg;
      pTab.setAttribute("aria-selected", String(!isNeg)); nTab.setAttribute("aria-selected", String(isNeg));
      hint.textContent = isNeg ? negNote : "";
      (isNeg ? neg : prompt).focus({ preventScroll: true });
    };
    pTab.setAttribute("aria-selected", "true"); nTab.setAttribute("aria-selected", "false");
    promptWrap.prepend(h("div", { class: "pm-head" }, h("div", { class: "pm-tabs", role: "tablist", "aria-label": "Prompt field" }, pTab, nTab), hint));
    promptWrap.append(neg);
    const negWrap = promptWrap;   // .dim on it fades the negative field while CFG is 1
    ctl.negWrap = negWrap; ctl.negTab = nTab;
    const shapeName = h("span", { class: "fld-val" });
    ctl.sizeChips = sizeChips; ctl.wIn = wIn; ctl.hIn = hIn; ctl.steps = steps; ctl.cfgS = cfgS; ctl.shapeName = shapeName;
    ctl.sampler = sampler; ctl.scheduler = scheduler; ctl.seedIn = seedIn; ctl.seedFix = seedFix; ctl.neg = neg; ctl.qt = qt; ctl.sfw = sfw;

    const settings = section("settings", "Settings", matchMedia("(min-width: 861px)").matches,
      h("div", { class: "fld shape-fld" },
        h("div", { class: "fld-head" }, h("span", { class: "label", text: "Shape" }), shapeName),
        sizeChips,
        h("div", { class: "wh" }, wIn.el, h("span", { class: "times", "aria-hidden": "true", text: "×" }), hIn.el, h("span", { class: "mp" }))),
      h("div", { class: "fld-group" }, steps.el, cfgS.el),
      m.scheduler ? h("div", { class: "pair" }, sampler.el, scheduler.el) : sampler.el,
      seedRow,
      m.quality_tags || m.sfw_filter ? h("div", { class: "toggles" }, m.quality_tags ? qt.el : null, m.sfw_filter ? sfw.el : null) : null,
      h("div", { class: "reset-row" }, reset));
    ctl.settingsSum = settings.querySelector(".sum");
    ctl.mp = settings.querySelector(".mp");

    // LoRAs in use
    const loraList = h("div", { class: "lora-active" });
    const loraPick = h("select", { class: "lora-pick input", "aria-label": "Add a LoRA" });
    loraPick.addEventListener("change", () => {
      const name = loraPick.value; loraPick.value = "";
      if (!name || s.loras.some((l) => l.name === name)) return;
      const info = fitLoras().find((l) => l.name === name);
      s.loras.push({ name, weight: info?.weight ?? 1 });
      save(); renderActiveLoras();
    });
    const loras = section("loras", "LoRAs", true, loraList,
      h("div", { class: "lora-add" }, loraPick, h("button", { type: "button", class: "link", onclick: () => go("loras") }, "Browse LoRAs")));
    ctl.loraList = loraList; ctl.loraPick = loraPick; ctl.loraSum = loras.querySelector(".sum");

    // the model: a row that opens the list of installed models (just the row when there's only one)
    const modelLabel = h("span", { class: "row-val" }, h("span", { class: "img-model-name", text: m.name }),
      m.version ? h("span", { class: "model-ver", text: " " + m.version }) : null);
    let model;
    if ((cfg.models || []).length > 1) {
      const opts = h("div", { class: "model-list", role: "radiogroup", "aria-label": "Image model" },
        cfg.models.map((x) => h("button", { type: "button", class: "model-opt", role: "radio", "aria-checked": String(x.id === m.id),
          onclick: () => switchModel(x.id) },
          h("span", { class: "model-opt-text" },
            h("span", { class: "model-opt-top" }, h("span", { class: "img-model-name", text: x.name }),
              x.version ? h("span", { class: "model-ver", text: " " + x.version }) : null, h("span", { class: "tag", text: x.base })),
            x.about ? h("span", { class: "model-about", text: x.about }) : null,
            x.license ? h("span", { class: "model-about", text: x.license }) : null),
          h("span", { class: "radio", "aria-hidden": "true" }))));
      model = section("model", "Model", false, opts);
      const sum = model.querySelector(".sum");
      sum.replaceWith(h("span", { class: "sum model-sum" }, modelLabel, h("span", { class: "tag", text: m.base })));
    } else {
      model = h("div", { class: "sec-row model-row", title: [m.file, m.family && `${m.family} (${m.base})`].filter(Boolean).join("\n") },
        h("span", { class: "row-lbl", text: "Model" }), h("span", { class: "sum model-sum" }, modelLabel, h("span", { class: "tag", text: m.base })));
    }

    // queue
    const clearBtn = (label, body) => h("button", { type: "button", class: "btn small", onclick: () => api("POST", "/api/image/queue/clear", body).catch((e) => toast(e.message, { error: true })) }, label);
    const cancelWaiting = clearBtn("Cancel waiting", {}), clearFinished = clearBtn("Clear finished", { finished: true });
    const queue = h("section", { class: "queue", "aria-label": "Render queue" },
      h("div", { class: "queue-head" }, h("h2", { class: "queue-title", text: "Queue" }), h("span", { class: "queue-count" })),
      h("ol", { class: "queue-list" }),
      h("p", { class: "queue-empty", text: "Nothing waiting. Images you start here or in chat line up here." }),
      h("div", { class: "queue-tools" }, cancelWaiting, clearFinished));
    ctl.queue = queue; ctl.cancelWaiting = cancelWaiting; ctl.clearFinished = clearFinished;

    // the controls tile: prompt first, settings under it, Generate pinned to its foot
    const controls = h("section", { class: "img-controls", "aria-label": "Prompt and settings" },
      h("div", { class: "ctl-body" },
        model, settings, loras),
      h("div", { class: "ctl-foot" },
        h("div", { class: "gen-row" }, h("span", { class: "count-wrap" }, countBtn), genBtn),
        eta));
    ctl.controls = controls;
    createEl.append(controls, stage, queue);
    place();
    syncControls();
    renderActiveLoras();
    renderQueue();
    renderStage();
    if (scroller && scrolled) scroller.scrollTop = scrolled;
  }

  const samplerName = (v) => ({ euler: "Euler", euler_ancestral: "Euler a", dpmpp_2m: "DPM++ 2M", dpmpp_2m_sde: "DPM++ 2M SDE",
    dpmpp_sde: "DPM++ SDE", dpmpp_3m_sde: "DPM++ 3M SDE", dpmpp_2s_ancestral: "DPM++ 2S a", uni_pc: "UniPC", ddim: "DDIM",
    heun: "Heun", lms: "LMS", lcm: "LCM", dpm_2: "DPM2", dpm_2_ancestral: "DPM2 a", er_sde: "ER-SDE" }[v] || v);
  const rand = () => Math.floor(Math.random() * 4294967295);

  function numInput(label, min, max, step, get, set) {
    const i = h("input", { type: "number", class: "input num", min, max, step, "aria-label": label, inputmode: "numeric" });
    i.addEventListener("change", () => { let v = Math.round((+i.value || min) / step) * step; v = Math.min(max, Math.max(min, v)); set(v); save(); syncControls(); });
    return { el: i, sync: () => { i.value = get(); } };
  }
  function slider(label, min, max, step, get, set) {
    const r = h("input", { type: "range", min, max, step, "aria-label": label });
    const n = h("input", { type: "number", min, max, step, class: "input num", "aria-label": label, inputmode: "decimal" });
    const apply = (v) => { v = Math.min(max, Math.max(min, +v)); if (Number.isNaN(v)) return; set(v); save(); r.value = v; n.value = v; updateGenerate(); };
    r.addEventListener("input", () => apply(r.value));
    n.addEventListener("change", () => apply(n.value));
    return { el: h("div", { class: "slider-row" }, h("span", { class: "label", text: label }), r, n), sync: () => { r.value = get(); n.value = get(); } };
  }
  function selectEl(label, opts, get, set, name = (v) => v) {
    const sel = h("select", { class: "input", "aria-label": label }, opts.map((o) => h("option", { value: o }, name(o))));
    sel.addEventListener("change", () => { set(sel.value); save(); updateGenerate(); });
    return { el: h("label", { class: "fld" }, h("span", { class: "label", text: label }), sel), sync: () => { sel.value = get(); } };
  }
  function toggle(label, hint, get, set, cls = "") {
    const c = h("input", { type: "checkbox", class: "switch" });
    const row = h("label", { class: "switch-row img-toggle " + cls },
      h("span", { class: "switch-text" }, h("span", { class: "toggle-name", text: label }), h("span", { class: "field-hint", text: hint })), c);
    const mark = () => row.classList.toggle("off", !c.checked);
    c.addEventListener("change", () => { set(c.checked); save(); mark(); });
    return { el: row, sync: () => { c.checked = !!get(); mark(); } };
  }

  // a collapsible group of the controls tile; remembers whether it was open
  function section(key, title, openByDefault, ...body) {
    let open = openByDefault;
    try { const v = localStorage.getItem(`shiel.image.open.${key}`); if (v != null) open = v === "1"; } catch {}
    const d = h("details", { class: `setup-sec sec-${key}`, open: open || null },
      h("summary", {}, h("span", { class: "sec-row" },
        h("span", { class: "row-lbl", text: title }), h("span", { class: "sum" }),
        h("span", { class: "chev", "aria-hidden": "true", html: ICON.right }))),
      h("div", { class: "sec-body" }, ...body));
    d.addEventListener("toggle", () => { try { localStorage.setItem(`shiel.image.open.${key}`, d.open ? "1" : "0"); } catch {} });
    return d;
  }

  function syncNegSum() {
    ctl.negTab?.classList.toggle("has", !!(s.negative || "").trim());
  }

  function syncControls() {
    if (!ctl.prompt) return;
    if (document.activeElement !== ctl.prompt) ctl.prompt.value = s.prompt || "";
    if (document.activeElement !== ctl.neg) ctl.neg.value = s.negative || "";
    ctl.count.setValue(s.count || 1);
    for (const x of [ctl.wIn, ctl.hIn, ctl.steps, ctl.cfgS, ctl.sampler, ctl.scheduler, ctl.qt, ctl.sfw]) x.sync();
    let shape = "Custom";
    for (const b of ctl.sizeChips.children) {
      const on = +b.dataset.w === s.width && +b.dataset.h === s.height;
      b.setAttribute("aria-pressed", String(on));
      if (on) shape = b.dataset.name;
    }
    ctl.shapeName.textContent = shape;
    ctl.seedFix.checked = !!s.fixedSeed;
    ctl.seedIn.disabled = !s.fixedSeed;
    ctl.seedIn.value = s.fixedSeed && s.seed >= 0 ? s.seed : "";
    ctl.seedIn.placeholder = "Random";
    ctl.settingsSum.textContent = `${s.width}×${s.height} · ${s.steps} steps · CFG ${s.cfg}` + (mdl().kind === "flux2" ? "" : ` · ${samplerName(s.sampler)}`);
    ctl.negWrap?.classList.toggle("dim", !!mdl().negative_needs_cfg && s.cfg <= 1);
    ctl.settingsSum.title = ctl.settingsSum.textContent;
    ctl.mp.textContent = `${((s.width * s.height) / 1e6).toFixed(1)} MP`;
    syncNegSum();
    renderActiveLoras();
    updateGenerate();
  }

  function renderActiveLoras() {
    if (!ctl.loraList) return;
    ctl.loraList.innerHTML = "";
    for (const l of s.loras) {
      const info = fitLoras().find((x) => x.name === l.name) || {};
      const label = `${loraLabel(l.name)} weight`;
      const r = h("input", { type: "range", min: -2, max: 2, step: 0.05, value: l.weight, "aria-label": label });
      const n = h("input", { type: "number", class: "input num w", min: -2, max: 2, step: 0.05, value: (+l.weight).toFixed(2), "aria-label": label, inputmode: "decimal" });
      const apply = (v, from) => {
        v = Math.min(2, Math.max(-2, +v)); if (Number.isNaN(v)) return;
        l.weight = v; if (from !== r) r.value = v; if (from !== n) n.value = v.toFixed(2); save();
      };
      r.addEventListener("input", () => apply(r.value, r));
      n.addEventListener("change", () => apply(n.value, null));
      const trig = (info.trigger_words || []).slice(0, 4).map((t) => h("button", { type: "button", class: "chip trig",
        "aria-label": `Add “${t}” to the prompt`, onclick: () => addToPrompt(t) }, h("span", { class: "trig-plus", "aria-hidden": "true", html: ICON.plus }), t));
      ctl.loraList.append(h("div", { class: "lora-row" },
        h("div", { class: "lora-top" }, h("span", { class: "lora-name", text: info.title || loraLabel(l.name), title: l.name }),
          iconBtn(ICON.x, `Remove ${loraLabel(l.name)}`, () => { s.loras = s.loras.filter((x) => x !== l); save(); renderActiveLoras(); }, "lora-x", "Remove")),
        h("div", { class: "lora-weight" }, r, n),
        trig.length ? h("div", { class: "trigs" }, trig) : null));
    }
    const fit = fitLoras(), fam = mdl().lora_label || "this model";
    if (!s.loras.length) ctl.loraList.append(h("p", { class: "lora-none", text: fit.length ? "None in use." : cfg.loras.length ? `None of your LoRAs are for ${fam}.` : "No LoRAs installed yet." }));
    ctl.loraPick.innerHTML = "";
    ctl.loraPick.append(h("option", { value: "" }, fit.length ? "Add a LoRA…" : `No ${fam} LoRAs installed`));
    for (const l of fit) if (!s.loras.some((x) => x.name === l.name)) ctl.loraPick.append(h("option", { value: l.name, title: l.title || loraLabel(l.name) }, clip(l.title || loraLabel(l.name))));
    ctl.loraPick.disabled = !fit.length;
    ctl.loraSum.textContent = s.loras.length ? `${s.loras.length} in use` : fit.length ? "None" : "";
  }
  function addToPrompt(t) {
    const cur = (s.prompt || "").trim();
    if (cur.toLowerCase().split(/\s*,\s*/).includes(t.toLowerCase())) return;
    s.prompt = cur ? `${t}, ${cur}` : t;
    ctl.prompt.value = s.prompt; save(); updateGenerate();
  }

  // estimated seconds for one image at the current settings
  const cost = (sampler) => cfg?.sampler_cost?.[sampler] || 1;
  const modelOf = (id) => cfg.models?.find((m) => m.id === id) || cfg.model;
  const stepS = (id) => snap.step_s?.[id] || modelOf(id)?.step_s || 3.8;     // per step at 1280²
  const overhead = (id) => modelOf(id)?.overhead_s ?? 2.5;
  // seconds per step of a queued/running job (the server sends it for its size and sampler)
  const jobStepS = (j) => j.step_s || stepS(j.model) * (j.cost || 1) * (j.width * j.height) / 1638400;
  function estimate(p) {
    const px = (p.width * p.height) / (1280 * 1280);
    return p.steps * stepS(s.model) * px * cost(p.sampler) + overhead(s.model);
  }
  function queueSeconds() {
    let t = 0;
    for (const j of snap.jobs) {
      if (j.status === "running") t += Math.max(0, (j.steps - j.step)) * jobStepS(j) + overhead(j.model);
      else if (j.status === "queued") t += j.steps * jobStepS(j) + overhead(j.model);
    }
    return t + (snap.others_s ?? (snap.others || 0) * 70);
  }
  function updateGenerate() {
    if (!ctl.gen) return;
    const n = +s.count || 1;
    ctl.gen.disabled = !(s.prompt || "").trim();
    ctl.gen.textContent = n > 1 ? `Generate ${n}` : "Generate";
    const one = estimate(s), wait = queueSeconds();
    const shortcut = /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent) ? "⌘↵" : "Ctrl+Enter";
    ctl.eta.textContent = cfg.online === false ? "The image engine isn't reachable right now." : `About ${fmtSecs(one * n)}${n > 1 ? ` for ${n}` : ""}` + (wait > 1 ? `, after ${fmtSecs(wait)} of queued work` : "") +
      (matchMedia("(pointer: coarse)").matches ? "." : `. ${shortcut} to generate.`);
  }

  async function generate() {
    const prompt = (s.prompt || "").trim();
    if (!prompt) { ctl.prompt.focus(); return; }
    const params = { model: s.model, prompt, width: s.width, height: s.height, steps: s.steps, cfg: s.cfg, sampler: s.sampler, scheduler: s.scheduler,
      negative: s.negative, quality_tags: s.quality_tags, sfw: s.sfw, seed: s.fixedSeed ? s.seed : -1, loras: s.loras };
    ctl.gen.disabled = true;
    try {
      const r = await api("POST", "/api/image/jobs", { params, count: +s.count || 1 });
      if (!s.fixedSeed) s.lastSeed = r.seed;
    } catch (e) { toast(e.message, { error: true }); }
    finally { updateGenerate(); }
  }

  // ---------------------------------------------------------------- live state from the server
  let streamCtl = null;
  async function follow() {
    let failures = 0;
    for (;;) {
      let dog = null;
      try {
        streamCtl = new AbortController();
        const ctl = streamCtl;
        const pet = () => { clearTimeout(dog); dog = setTimeout(() => ctl.abort(), 40000); };  // server pings every 15 s
        pet();
        const r = await fetch("/api/image/stream", { cache: "no-store", signal: ctl.signal });
        if (r.status === 401) { clearTimeout(dog); dispatchEvent(new Event("shiel:signedout")); return; }
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const reader = r.body.getReader(), dec = new TextDecoder();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          pet();
          failures = 0;
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n\n")) >= 0) {
            const block = buf.slice(0, i); buf = buf.slice(i + 2);
            const line = block.split("\n").find((l) => l.startsWith("data:"));
            if (line) { try { onSnapshot(JSON.parse(line.slice(5))); } catch (e) { console.error(e); } }
          }
        }
      } catch {}
      clearTimeout(dog);
      failures++;
      await new Promise((res) => { const t = setTimeout(res, Math.min(1000 * 2 ** Math.min(failures, 4), 15000)); wake = () => { clearTimeout(t); res(); }; });
    }
  }
  let wake = () => {};
  // phones drop connections in the background without telling us: start a fresh stream on return
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { streamCtl?.abort(); wake(); } });

  const seenDone = new Set();
  function onSnapshot(d) {
    const prevDl = snap.downloads || [];
    snap = d;
    for (const j of d.jobs) {
      if (j.status === "done" && j.image && !seenDone.has(j.id)) {
        seenDone.add(j.id);
        if (gallery.loaded) { if (addFinished(j) && tab === "gallery") renderGallery(); }
        else if (gallery.loading) gallery.late.push(j);   // the page being fetched may be from before it was saved
      }
    }
    // a LoRA finished downloading: refresh the installed list
    const finishedDl = (d.downloads || []).some((x) => x.status === "done" && prevDl.some((p) => p.id === x.id && p.status === "downloading"));
    if (finishedDl) refreshLoras();
    renderQueue(); renderStage(); updateGenerate();
    if (tab === "loras") renderDownloads();
    gotSnapshot = true;
    if (tiles.size) paintTiles();
  }

  function renderStage() {
    if (!ctl.stage) return;
    const running = snap.jobs.find((j) => j.status === "running");
    const recent = [...snap.jobs].reverse().find((j) => j.status === "done" && j.image);
    if (running || snap.jobs.some((x) => x.status === "queued")) pickedSize = false;
    const j = pickedSize ? null : running || (lastStage && snap.jobs.find((x) => x.id === lastStage.id && x.status !== "queued")) || recent;
    const img = $(".stage-img", ctl.stage), empty = $(".stage-empty", ctl.stage), bar = $(".stage-bar span", ctl.stage);
    const status = $(".stage-status", ctl.stage), actions = $(".stage-actions", ctl.stage);
    const frame = $(".stage-frame", ctl.stage);
    // the status line: plain text, or the lit doorway and a sweeping label while Shiel is drawing
    const say = (t, live) => status.replaceChildren(...(live
      ? [h("span", { class: "door live sm", "aria-hidden": "true" }), h("span", { class: "live-text on-stage", text: t })]
      : t ? [t] : []));
    ctl.stage.classList.toggle("is-empty", !j);
    ctl.stage.classList.toggle("offline", !j && cfg.online === false);
    if (!j) {
      img.hidden = true; empty.hidden = false; bar.style.width = "0"; frame.classList.remove("live");
      frame.style.aspectRatio = `${s.width} / ${s.height}`; frame.style.setProperty("--fr", s.width / s.height);
      say("");
      barHint.textContent = snap.loaded === false && cfg.online !== false ? "The model loads when you generate (about 10 s the first time)." : "";
      status.classList.remove("error");
      actions.innerHTML = ""; lastStage = null;
      return;
    }
    frame.style.aspectRatio = `${j.width} / ${j.height}`; frame.style.setProperty("--fr", j.width / j.height);
    barHint.textContent = "";
    const changedJob = lastStage?.id !== j.id;
    lastStage = j;
    empty.hidden = !!(j.preview_n || j.image) ? true : false;
    if (j.status === "running") {
      frame.classList.add("live");
      if (j.preview_n && img.dataset.n !== `${j.id}:${j.preview_n}`) swapImg(img, `/api/image/jobs/${j.id}/preview?n=${j.preview_n}`, `${j.id}:${j.preview_n}`);
      else if (!j.preview_n && changedJob) { img.hidden = true; empty.hidden = false; }
      const frac = j.phase === "sampling" ? j.step / j.steps : j.phase === "decoding" || j.phase === "saving" ? 1 : 0;
      bar.style.width = `${(frac * 100).toFixed(1)}%`;
      const left = Math.max(0, j.steps - j.step) * jobStepS(j) + 2;
      say({
        loading: "Loading the model…",
        sampling: `Step ${j.step} of ${j.steps} · about ${fmtSecs(left)} left`,
        decoding: "Finishing…", saving: "Saving…",
      }[j.phase] || "Starting…", true);
      actions.innerHTML = "";
      actions.append(stageBtn("Cancel", () => api("POST", `/api/image/jobs/${j.id}/cancel`, {}).catch((e) => toast(e.message, { error: true })), ICON.stop));
    } else {
      frame.classList.remove("live");
      bar.style.width = "0";
      if (j.status === "done" && j.image) {
        const key = `img:${j.image.id}`;
        if (img.dataset.n !== key) swapImg(img, `/api/image/files/${j.image.id}.png`, key);
        say([modelOf(j.model)?.name, `${j.width}×${j.height}`, `seed ${j.seed}`, j.finished && j.started ? fmtSecs(j.finished - j.started) : ""].filter(Boolean).join(" · "));
        actions.innerHTML = "";
        actions.append(
          stageBtn("Open", () => go("view", j.image.id), ICON.open),
          stageBtn("Keep seed", () => { s.seed = j.seed; s.fixedSeed = true; save(); syncControls(); toast(`Seed ${j.seed} kept.`); }, ICON.pin),
          h("a", { class: "stage-btn icon-only", href: `/api/image/files/${j.image.id}.png?download=1`, download: `${j.image.id}.png`, "data-tooltip": "Download", "aria-label": "Download" },
            h("span", { class: "stage-btn-ico", "aria-hidden": "true", html: ICON.down })));
      } else {
        say(j.status === "error" ? (j.error || "The image failed.") : "Canceled.");
        status.classList.toggle("error", j.status === "error");
        actions.innerHTML = "";
        if (!j.preview_n) { img.hidden = true; empty.hidden = false; }
        return;
      }
    }
    status.classList.remove("error");
  }

  function swapImg(img, src, key) {
    const pre = new Image();
    pre.onload = () => { img.src = src; img.dataset.n = key; img.hidden = false; $(".stage-empty", ctl.stage).hidden = true; };
    pre.src = src;
    img.dataset.n = key;  // don't request the same frame twice
  }

  // the engine was unreachable when the config loaded: look again (a GET, it starts nothing)
  async function checkEngine(btn) {
    if (btn) { btn.disabled = true; btn.lastChild.textContent = "Checking…"; }
    try { const d = await api("GET", "/api/image/config"); cfg.online = d.online; }
    catch (e) { toast(e.message, { error: true }); }
    if (btn?.isConnected) { btn.disabled = false; btn.lastChild.textContent = "Check again"; }
    if (cfg.online === false && btn) toast("Still not reachable.");
    renderStage(); updateGenerate();
  }

  function renderQueue() {
    if (!ctl.queue) return;
    const list = $(".queue-list", ctl.queue);
    const jobs = [...snap.jobs].reverse();
    list.innerHTML = "";
    ctl.queue.classList.toggle("is-empty", !jobs.length && !snap.others);
    const waiting = jobs.filter((j) => j.status === "queued").length, active = jobs.some((j) => j.status === "running");
    $(".queue-count", ctl.queue).textContent = waiting ? `${waiting} waiting` : active ? "Running" : "";
    ctl.cancelWaiting.hidden = !waiting;
    ctl.clearFinished.hidden = !jobs.some((j) => ["done", "error", "cancelled"].includes(j.status));
    if (snap.others) list.append(h("li", { class: "q other" }, h("span", { class: "q-text", text: `${snap.others} image${snap.others > 1 ? "s" : ""} from another account ahead in line` })));
    for (const j of jobs) {
      const thumb = j.image ? h("img", { src: `/api/image/files/${j.image.id}.webp`, alt: "", loading: "lazy" })
        : j.status === "running" && j.preview_n ? h("img", { src: `/api/image/jobs/${j.id}/preview?n=${j.preview_n}`, alt: "" })
        : h("span", { class: "q-ph", style: `aspect-ratio:${j.width}/${j.height};${j.width >= j.height ? "width" : "height"}:56%` });
      const state = {
        queued: `Waiting · #${j.position}`, running: j.phase === "sampling" ? `Step ${j.step}/${j.steps}` : "Starting",
        done: "Done", error: "Failed", cancelled: "Canceled",
      }[j.status];
      const stateText = j.status === "error" ? `Failed: ${j.error}` : `${state} · ${j.width}×${j.height}${j.source === "chat" ? " · from chat" : ""}`;
      const li = h("li", { class: `q ${j.status}` },
        h("button", { type: "button", class: "q-thumb", "aria-label": j.image ? "Open image" : "Image not ready", disabled: !j.image || null,
          onclick: () => j.image && go("view", j.image.id) }, thumb,
          j.status === "running" && j.steps ? h("span", { class: "q-bar", "aria-hidden": "true" },
            h("span", { style: `width:${(100 * (j.phase === "sampling" ? j.step / j.steps : j.phase === "decoding" || j.phase === "saving" ? 1 : 0)).toFixed(1)}%` })) : null),
        h("div", { class: "q-text" },
          h("p", { class: "q-prompt", text: j.prompt, title: j.prompt }),
          h("p", { class: "q-state" + (j.status === "error" ? " error" : ""), title: stateText },
            j.status === "running" ? h("span", { class: "door live sm", "aria-hidden": "true" }) : null, stateText)),
        j.status === "queued" || j.status === "running"
          ? iconBtn(ICON.x, "Cancel", () => api("POST", `/api/image/jobs/${j.id}/cancel`, {}).catch((e) => toast(e.message, { error: true })), "q-x")
          : null);
      list.append(li);
    }
  }

  // ---------------------------------------------------------------- Gallery
  function addFinished(j) {
    if (gallery.items.some((x) => x.id === j.image.id)) return false;
    gallery.items.unshift({ id: j.image.id, width: j.image.w, height: j.image.h, prompt: j.prompt, seed: j.seed, loras: j.loras, created: j.finished, _partial: true });
    gallery.total++;
    return true;
  }
  async function loadGallery(reset) {
    if (gallery.loading) return;
    gallery.loading = true; gallery.late = [];
    if (reset) { gallery.items = []; gallery.more = true; }
    try {
      const before = !reset && gallery.items.length ? gallery.items[gallery.items.length - 1].id : "";
      const d = await api("GET", `/api/image/gallery?limit=60${before ? "&before=" + encodeURIComponent(before) : ""}`);
      gallery.items.push(...d.items.filter((x) => !gallery.items.some((y) => y.id === x.id)));
      gallery.more = d.more; gallery.total = d.total; gallery.free = d.free_gb; gallery.loaded = true;
      if (reset) for (const j of gallery.late) addFinished(j);
    } catch (e) { toast(e.message, { error: true }); }
    gallery.loading = false; gallery.late = [];
    renderGallery();
    if (viewing && viewing._pending && !lightbox.hidden) { delete viewing._pending; openViewer(viewing.id); }
  }

  function renderGallery() {
    galleryEl.innerHTML = "";
    barMeta.replaceChildren(gallery.loaded ? `${gallery.total} image${gallery.total === 1 ? "" : "s"}` : "Loading…",
      gallery.loaded && gallery.free != null ? h("span", { class: "img-bar-disk", text: ` · ${gallery.free} GB free on disk` }) : "");
    if (gallery.loaded && !gallery.items.length) {
      galleryEl.append(h("div", { class: "img-empty gal-empty" },
        h("p", { class: "gal-empty-line" }, "No images yet. ", h("span", { class: "dim", text: "Images generated here or in chat appear here." })),
        h("button", { type: "button", class: "btn-ground", onclick: () => go("create") }, "Create an image")));
      return;
    }
    // justified rows: every picture in a row shares one height and keeps its own shape
    const grid = h("div", { class: "gal-grid" });
    for (const it of gallery.items) {
      const meta = [it.model_name, it.width && `${it.width}×${it.height}`, it.source === "chat" ? "from chat" : ""].filter(Boolean).join(" · ");
      grid.append(h("button", { type: "button", class: "gal-item", style: `--ar:${(it.width / it.height).toFixed(4)}`,
        "aria-label": `Open: ${it.prompt}`, onclick: () => go("view", it.id) },
        h("img", { src: `/api/image/files/${it.id}.webp`, alt: "", loading: "lazy", decoding: "async" }),
        h("span", { class: "gal-cap", "aria-hidden": "true" },
          h("span", { class: "gal-prompt", text: it.prompt || "" }),
          meta ? h("span", { class: "gal-meta", text: meta }) : null)));
    }
    galleryEl.append(grid);
    if (gallery.more) galleryEl.append(h("div", { class: "gal-more" }, h("button", { type: "button", class: "btn-ground-quiet", onclick: (e) => { e.currentTarget.disabled = true; e.currentTarget.textContent = "Loading…"; loadGallery(false); } }, "Load more")));
  }

  async function openViewer(id) {
    let it = gallery.items.find((x) => x.id === id);
    if (!it || it._partial) {
      try { it = Object.assign(it || {}, await api("GET", `/api/image/gallery/${encodeURIComponent(id)}`)); delete it._partial; }
      catch (e) { toast(e.message, { error: true }); return; }
    }
    viewing = it;
    if (!gallery.loaded && !gallery.loading) { it._pending = true; loadGallery(true); }
    else delete it._pending;
    const idx = gallery.items.findIndex((x) => x.id === id);
    const prev = idx > 0 ? gallery.items[idx - 1] : null, next = idx >= 0 && idx < gallery.items.length - 1 ? gallery.items[idx + 1] : null;
    const itModel = cfg ? modelOf(it.model || "wai-illustrious-17") : null;   // the deep link can arrive before the config
    const rows = [["Model", it.model_name || itModel?.name || ""], ["Size", `${it.width}×${it.height}`], ["Steps", it.steps], ["CFG", it.cfg],
      ["Sampler", ["flux2", "krea2"].includes(it.scheduler) ? samplerName(it.sampler) : `${samplerName(it.sampler)} · ${it.scheduler}`],
      ["Seed", it.seed], ["Duration", it.duration ? fmtSecs(it.duration) : ""], ["Created", it.created ? new Date(it.created * 1000).toLocaleString() : ""]];
    // made with the explicit-content filter off: say so, in the attention colour
    const unfiltered = it.sfw === false && itModel?.sfw_filter;
    const copyBtn = h("button", { type: "button", class: "btn", onclick: async () => { await copyText(it.prompt); copyBtn.textContent = "Copied"; } }, "Copy prompt");
    lightbox.innerHTML = "";
    lightbox.append(
      h("div", { class: "lb-scrim", onclick: () => closeViewer() }),
      h("div", { class: "lb-main" },
        h("figure", { class: "lb-figure" },
          h("img", { src: `/api/image/files/${it.id}.png`, alt: it.prompt || "", style: `aspect-ratio:${it.width}/${it.height}` })),
        prev ? iconBtn(ICON.left, "Previous image", () => go("view", prev.id), "lb-btn lb-prev", "Previous") : null,
        next ? iconBtn(ICON.right, "Next image", () => go("view", next.id), "lb-btn lb-next", "Next") : null,
        iconBtn(ICON.x, "Close", () => closeViewer(), "lb-btn lb-close")),
      h("aside", { class: "lb-info", "aria-label": "Image details" },
        h("button", { type: "button", class: "btn lb-details-toggle", "aria-expanded": "false", onclick: (e) => {
          const open = e.currentTarget.getAttribute("aria-expanded") !== "true";
          e.currentTarget.setAttribute("aria-expanded", String(open));
          e.currentTarget.closest(".lb-info").classList.toggle("is-open", open);
        } }, "Image details"),
        h("div", { class: "lb-details" },
        h("p", { class: "lb-prompt", text: it.prompt }),
        unfiltered ? h("p", { class: "lb-flags" }, h("span", { class: "tag", text: "Explicit filter off" })) : null,
        it.negative ? h("div", { class: "lb-block" }, h("p", { class: "label", text: "Negative prompt" }), h("p", { class: "lb-neg", text: it.negative })) : null,
        h("dl", { class: "lb-params" }, rows.filter((r) => r[1] !== "" && r[1] != null).map(([k, v]) => h("div", { class: "lb-param" }, h("dt", { text: k }), h("dd", { text: String(v) })))),
        h("div", { class: "lb-block" }, h("p", { class: "label", text: (it.loras || []).length > 1 ? "LoRAs" : "LoRA" }),
          (it.loras || []).length
            ? h("div", { class: "lb-loras" }, it.loras.map((l) => h("span", { class: "chip lb-lora", title: l.name },
              h("span", { class: "lb-lora-name", text: cfg?.loras?.find((x) => x.name === l.name)?.title || l.title || loraLabel(l.name) }), h("span", { class: "lb-lora-w", text: String(l.weight) }))))
            : h("p", { class: "lb-none", text: "None" })),
        h("div", { class: "lb-actions" },
          h("button", { type: "button", class: "btn primary lb-use", onclick: () => reuse(it, true) }, "Use these settings"),
          h("div", { class: "btn-row" },
            h("button", { type: "button", class: "btn", onclick: () => reuse(it, false) }, "Use prompt only"),
            copyBtn,
            h("a", { class: "btn", href: `/api/image/files/${it.id}.png?download=1`, download: `${it.id}.png` }, h("span", { html: ICON.down, class: "btn-ico", "aria-hidden": "true" }), "Download"),
            h("button", { type: "button", class: "btn danger", onclick: () => del(it) }, "Delete"))))));
    lightbox.hidden = false;
    setupViewerGestures($(".lb-figure", lightbox), prev, next);
    document.body.classList.add("img-lb-open");
    $(".lb-close", lightbox)?.focus({ preventScroll: true });
  }
  // Keep gesture state local to the displayed image so navigating resets its zoom.
  function setupViewerGestures(figure, prev, next) {
    const img = $("img", figure), pointers = new Map();
    let scale = 1, x = 0, y = 0, start = null, pinch = null, multi = false;
    function draw() {
      const maxX = Math.max(0, (img.offsetWidth * scale - figure.clientWidth) / 2);
      const maxY = Math.max(0, (img.offsetHeight * scale - figure.clientHeight) / 2);
      x = Math.max(-maxX, Math.min(maxX, x)); y = Math.max(-maxY, Math.min(maxY, y));
      img.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    }
    function zoom(value) { scale = Math.max(1, Math.min(5, value)); draw(); }
    function distance() { const [a, b] = [...pointers.values()]; return Math.hypot(a.x - b.x, a.y - b.y); }
    figure.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse") return;
      figure.setPointerCapture(e.pointerId); pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 1) { start = { x: e.clientX, y: e.clientY, panX: x, panY: y }; multi = false; }
      if (pointers.size === 2) { pinch = { distance: distance(), scale }; multi = true; }
    });
    figure.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2 && pinch?.distance) zoom(pinch.scale * distance() / pinch.distance);
      else if (pointers.size === 1 && start && scale > 1) { x = start.panX + e.clientX - start.x; y = start.panY + e.clientY - start.y; draw(); }
    });
    function end(e) {
      if (!pointers.has(e.pointerId)) return;
      const point = pointers.get(e.pointerId); pointers.delete(e.pointerId);
      if (!pointers.size && !multi && start && scale === 1 && e.type === "pointerup") {
        const dx = point.x - start.x, dy = point.y - start.y;
        if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.3) {
          const target = dx < 0 ? next : prev;
          if (target) go("view", target.id);
        }
      }
      if (pointers.size === 1) { const p = [...pointers.values()][0]; start = { ...p, panX: x, panY: y }; }
      if (!pointers.size) { start = null; pinch = null; }
    }
    figure.addEventListener("pointerup", end); figure.addEventListener("pointercancel", end);
    figure.addEventListener("wheel", (e) => {
      if (e.ctrlKey) { e.preventDefault(); zoom(scale * Math.exp(-e.deltaY * .01)); }
      else if (scale > 1) { e.preventDefault(); x -= e.deltaX; y -= e.deltaY; draw(); }
    }, { passive: false });
    // Safari exposes trackpad pinch through gesture events rather than ctrl-wheel.
    let gestureScale = 1;
    figure.addEventListener("gesturestart", (e) => { e.preventDefault(); gestureScale = scale; });
    figure.addEventListener("gesturechange", (e) => { e.preventDefault(); zoom(gestureScale * e.scale); });
    figure.addEventListener("gestureend", (e) => e.preventDefault());
  }
  function closeViewer(fromRoute) {
    if (lightbox.hidden) return;
    lightbox.hidden = true; lightbox.innerHTML = ""; viewing = null;
    document.body.classList.remove("img-lb-open");
    if (!fromRoute) go("gallery");
  }
  addEventListener("keydown", (e) => {
    if (lightbox.hidden) return;
    if (e.key === "Escape") { e.preventDefault(); closeViewer(); }
    if (e.key === "ArrowLeft") $(".lb-prev", lightbox)?.click();
    if (e.key === "ArrowRight") $(".lb-next", lightbox)?.click();
  });
  function reuse(it, all) {
    s.prompt = it.prompt;
    if (all) {
      const want = it.model || "wai-illustrious-17";   // images from before models could be chosen
      if (want !== s.model) {
        if (cfg.models?.some((m) => m.id === want)) switchModel(want, false);
        else toast(`${it.model_name || "That image’s model"} isn’t installed; using ${mdl().name} instead.`);
      }
      Object.assign(s, { width: it.width, height: it.height, steps: it.steps, cfg: it.cfg, sampler: it.sampler,
        negative: it.negative, quality_tags: it.quality_tags, sfw: it.sfw, seed: it.seed, fixedSeed: true },
        it.scheduler && !["flux2", "krea2"].includes(it.scheduler) ? { scheduler: it.scheduler } : {});
      const have = new Set(fitLoras().map((l) => l.name));
      s.loras = (it.loras || []).filter((l) => have.has(l.name));
      if ((it.loras || []).length > s.loras.length) toast("Some LoRAs from that image aren't installed anymore.");
    }
    save(); buildCreate(); go("create");
  }
  async function del(it) {
    if (!await Dialog.confirm("Delete this image? This can't be undone.", { ok: "Delete", danger: true })) return;
    try {
      await api("DELETE", `/api/image/gallery/${encodeURIComponent(it.id)}`);
      const i = gallery.items.findIndex((x) => x.id === it.id);
      const nextIt = gallery.items[i + 1] || gallery.items[i - 1];
      if (i >= 0) gallery.items.splice(i, 1);
      gallery.total = Math.max(0, gallery.total - 1);
      renderGallery();
      if (nextIt) go("view", nextIt.id); else closeViewer();
      toast("Image deleted.");
    } catch (e) { toast(e.message, { error: true }); }
  }
  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); }
    catch { const ta = h("textarea"); ta.value = t; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
  }

  // ---------------------------------------------------------------- LoRAs
  let civ = { q: "", items: null, loading: false, nsfw: false };
  async function refreshLoras() {
    try {
      const d = await api("GET", "/api/image/loras");
      cfg.loras = d.loras;
      renderActiveLoras();
      if (tab === "loras") renderLoras();
    } catch {}
  }

  function renderLoras() {
    if (!cfg) return;
    lorasEl.innerHTML = "";
    const src = h("input", { type: "text", class: "input civ-src", placeholder: "Paste a civitai.com link or model ID", "aria-label": "Civitai link or model ID" });
    const addBtn = h("button", { type: "submit", class: "btn primary" }, "Download");
    const addForm = h("form", { class: "civ-add", onsubmit: async (e) => {
      e.preventDefault();
      const v = src.value.trim(); if (!v) return;
      addBtn.disabled = true;
      try { const d = await api("POST", "/api/image/loras", { source: v }); src.value = ""; if (d.already) { toast(d.had ? `${d.title} is already installed.` : `${d.title} added to your LoRAs.`); await refreshLoras(); } }
      catch (err) { toast(err.message, { error: true }); }
      addBtn.disabled = false;
    } }, src, addBtn);
    const q = h("input", { type: "search", class: "input", placeholder: "Or search Civitai for a character, style, or look", "aria-label": "Search Civitai", value: civ.q });
    const nsfw = h("label", { class: "civ-nsfw" }, h("input", { type: "checkbox", class: "switch", checked: civ.nsfw || null, onchange: (e) => { civ.nsfw = e.target.checked; } }), "Include NSFW results");
    const searchForm = h("form", { class: "civ-search", onsubmit: (e) => { e.preventDefault(); search(q.value); } }, q, h("button", { type: "submit", class: "btn" }, "Search"), nsfw);
    const installed = h("ul", { class: "lora-installed" });
    const fam = mdl().lora_family, famLabel = mdl().lora_label || "";
    for (const l of cfg.loras) {
      const fits = !fam || l.family === fam;
      const forLabel = cfg.lora_families?.[l.family] || l.base_model || "another model";
      const inUse = s.loras.some((x) => x.name === l.name);
      installed.append(h("li", { class: fits ? "" : "other-family" },
        l.preview ? h("img", { class: "li-thumb", src: `/api/image/loras/${encodeURIComponent(l.name)}/preview`, alt: "", loading: "lazy" }) : h("span", { class: "li-thumb lora-ph" }),
        h("div", { class: "li-text" },
          h("p", { class: "li-title" }, l.url ? h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer", text: l.title }) : l.title),
          h("p", { class: "li-meta", text: [l.base_model, fmtSize(l.size)].filter(Boolean).join(" · ") }),
          l.trigger_words.length
            ? h("p", { class: "li-trigs" }, l.trigger_words.slice(0, 5).map((t) => h("span", { class: "tag", text: t })))
            : h("p", { class: "li-meta", text: "No trigger words listed" })),
        h("div", { class: "li-actions" },
          fits ? h("button", { type: "button", class: "btn small", disabled: inUse || null, onclick: () => {
            s.loras.push({ name: l.name, weight: l.weight ?? 1 }); save(); renderActiveLoras(); go("create"); toast(`Now using ${l.title}.`);
          } }, inUse ? "In use" : "Use it")
            : h("span", { class: "for-other", text: `Made for ${forLabel}` }),
          iconBtn(ICON.trash, `Remove ${l.title}`, async () => {
            if (!await Dialog.confirm(`Remove “${l.title}”? You can download it again from Civitai later.`, { ok: "Remove", danger: true })) return;
            try { await api("DELETE", `/api/image/loras/${encodeURIComponent(l.name)}`); s.loras = s.loras.filter((x) => x.name !== l.name); save(); await refreshLoras(); toast("LoRA removed."); }
            catch (e) { toast(e.message, { error: true }); }
          }, "", "Remove"))));
    }
    lorasEl.append(h("div", { class: "loras-page" },
      h("section", { class: "lora-sec" },
        h("h2", { class: "title" }, "Find a LoRA"),
        h("p", { class: "lora-lead", text: `A LoRA is a small add-on that gives ${mdl().name} a particular style, character, or look. Search Civitai for ${famLabel || "compatible"} LoRAs, or paste a link to one.` + (cfg.civitai_key ? "" : " Some files need a Civitai API key; add one in Settings.") }),
        addForm, h("div", { class: "downloads", "aria-live": "polite" }), searchForm, h("div", { class: "civ-results" })),
      h("section", { class: "lora-sec" },
        h("h2", { class: "title" }, "Your LoRAs ", h("span", { class: "dim", text: String(cfg.loras.length) })),
        cfg.loras.length ? installed : h("p", { class: "lora-lead", text: "No LoRAs yet. Download one above to change the style or draw a specific character." }))));
    renderDownloads();
    renderCivitai();
  }

  const dlBar = (pct, label) => h("progress", { class: "img-progress", max: 100, value: pct.toFixed(0), "aria-label": label });
  function renderDownloads() {
    const box = $(".downloads", lorasEl);
    if (!box) return;
    box.innerHTML = "";
    for (const d of snap.downloads || []) {
      const pct = d.size ? Math.min(100, (100 * d.done_bytes) / d.size) : 0;
      box.append(h("div", { class: `dl-row ${d.status}` },
        h("div", { class: "dl-text" }, h("span", { class: "dl-title", text: d.title }),
          h("span", { class: "dl-meta", text: d.status === "downloading" ? `${Math.round(pct)}% · ${fmtSize(d.done_bytes)} of ${fmtSize(d.size)}` : d.status === "done" ? "Installed" : d.error })),
        d.status === "downloading" ? dlBar(pct, `Downloading ${d.title}`) :
          iconBtn(ICON.x, "Dismiss", () => api("DELETE", `/api/image/downloads/${d.id}`).catch(() => {}))));
    }
    // a search result that is downloading shows its progress on its card
    for (const card of lorasEl.querySelectorAll(".civ-card[data-url]")) {
      const d = (snap.downloads || []).find((x) => x.url === card.dataset.url && x.status === "downloading");
      const slot = card.querySelector(".civ-progress");
      slot.innerHTML = "";
      slot.hidden = !d;
      if (d) {
        const pct = d.size ? Math.min(100, (100 * d.done_bytes) / d.size) : 0;
        slot.append(dlBar(pct, `Downloading ${d.title}`));
        const b = card.querySelector(".civ-act .btn"); b.disabled = true; b.textContent = `Downloading · ${Math.round(pct)}%`;
      }
    }
  }

  async function search(q) {
    civ.q = q.trim(); if (!civ.q) return;
    civ.loading = true; renderCivitai();
    try { civ.items = (await api("GET", `/api/image/civitai/search?q=${encodeURIComponent(civ.q)}${civ.nsfw ? "&nsfw=1" : ""}&family=${encodeURIComponent(mdl().lora_family || "")}`)).items; }
    catch (e) { toast(e.message, { error: true }); civ.items = []; }
    civ.loading = false; renderCivitai();
  }
  function renderCivitai() {
    const box = $(".civ-results", lorasEl);
    if (!box) return;
    box.innerHTML = "";
    if (civ.loading) { box.append(h("p", { class: "civ-note" }, h("span", { class: "live-text", text: "Searching Civitai…" }))); return; }
    if (!civ.items) return;
    if (!civ.items.length) { box.append(h("p", { class: "civ-note", text: `No ${mdl().lora_label || "compatible"} LoRAs match “${civ.q}”. Try a shorter or different search.` })); return; }
    const installed = new Set(cfg.loras.map((l) => l.url));
    for (const r of civ.items) {
      const img = r.thumb ? h("img", { src: `/api/image/civitai/thumb?u=${encodeURIComponent(r.thumb)}`, alt: "", loading: "lazy" }) : h("span", { class: "lora-ph" });
      const have = installed.has(r.url);
      box.append(h("article", { class: "civ-card", "data-url": r.url },
        h("div", { class: "civ-thumb" }, img, r.nsfw ? h("span", { class: "tag signal civ-flag", text: "NSFW" }) : null,
          h("div", { class: "civ-progress", hidden: true })),
        h("div", { class: "civ-text" },
          h("p", { class: "li-title" }, h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", text: r.name })),
          h("p", { class: "li-meta", text: [r.base_model, r.version, r.downloads != null ? `${r.downloads.toLocaleString()} downloads` : ""].filter(Boolean).join(" · ") }),
          r.trigger_words.length ? h("p", { class: "li-trigs" }, r.trigger_words.slice(0, 4).map((t) => h("span", { class: "tag", text: t }))) : null),
        h("div", { class: "civ-act" },
          h("button", { type: "button", class: "btn small" + (have ? "" : " primary"), disabled: have || null, onclick: async (e) => {
            e.target.disabled = true;
            try { await api("POST", "/api/image/loras", { source: r.url }); } catch (err) { toast(err.message, { error: true }); e.target.disabled = false; }
          } }, have ? "Installed" : "Download"))));
    }
    renderDownloads();
  }

  // ---------------------------------------------------------------- chat: the model's generate_image steps
  window.renderImageStep = (st) => st.name === "queue_images" ? renderQueueStep(st)
    : st.name === "danbooru_prompt" ? renderPromptStep(st) : renderGenerateStep(st);

  // ---------------------------------------------------------------- the model's image skill in chat
  // danbooru_prompt: the tags, ready to copy or to take to Image mode.
  function renderPromptStep(st) {
    if (st.running || st.ok === false || !st.prompt) return null;   // the plain step row says what's happening
    const notes = [];
    if (st.changes?.length) notes.push(h("p", { class: "tag-step-note" }, "Corrected to Danbooru's names: ",
      st.changes.map((c) => `${c.from} → ${c.to}`).join(", ")));
    if (st.unknown?.length) notes.push(h("p", { class: "tag-step-note" }, "Not Danbooru tags: ", st.unknown.join(", ")));
    const copyBtn = h("button", { type: "button", class: "btn small", onclick: async () => {
      try { await navigator.clipboard.writeText(st.prompt); copyBtn.textContent = "Copied"; setTimeout(() => { copyBtn.textContent = "Copy"; }, 1500); }
      catch { toast("Couldn't copy.", { error: true }); }
    } }, "Copy");
    return h("div", { class: "tag-step" },
      h("div", { class: "tag-step-head" }, h("span", { text: "Danbooru tags" }), h("span", { class: "tag-step-meta", text: st.summary || "" })),
      h("p", { class: "tag-step-text", text: st.prompt }), ...notes,
      h("div", { class: "tag-step-actions" }, copyBtn,
        h("button", { type: "button", class: "btn small", onclick: () => usePrompt(st.prompt) }, "Use in Image mode")));
  }

  function usePrompt(prompt) {
    if (s) { s.prompt = prompt; save(); syncControls(); }
    else {
      try { const l = JSON.parse(localStorage.getItem("shiel.image.v1")) || {}; l.prompt = prompt; localStorage.setItem("shiel.image.v1", JSON.stringify(l)); } catch {}
      const img = window.Api?.settings?.image;
      if (img && window.Api.setSettings) window.Api.setSettings({ image: { ...img, prompt } });
    }
    nav("image");
  }

  // queue_images: a tile per queued picture, live from the queue stream; pictures the queue has
  // forgotten (finished over half an hour ago, or after a restart) are looked up in the gallery.
  const tiles = new Map();          // job id -> Set of tile elements
  const resolved = new Map();       // job id -> {id, w, h} | null (not found)
  let gotSnapshot = false, lookupT = null;
  function renderQueueStep(st) {
    if (st.running || st.ok === false || !st.jobs?.length) return null;
    ensureStream();
    const grid = h("div", { class: "qstep" });
    for (const j of st.jobs) {
      const a = h("a", { class: "qstep-tile", "data-job": j.id, style: `aspect-ratio:${j.w}/${j.h}` });
      if (!tiles.has(j.id)) tiles.set(j.id, new Set());
      tiles.get(j.id).add(a);
      paintTile(a, j.id);
      grid.append(a);
    }
    return h("figure", { class: "img-step qsteps" }, grid, h("figcaption", {}, h("span", { text: st.summary || "" }),
      h("a", { href: "#image", class: "img-step-dl" }, "Open the queue")), loraLine(st.loras));
  }

  function paintTile(a, id) {
    const j = snap.jobs.find((x) => x.id === id);
    const im = j?.image || resolved.get(id);
    const key = im ? "img:" + im.id : j ? `${j.status}:${j.step}:${j.preview_n}:${j.position}` : resolved.has(id) ? "gone" : "wait";
    if (a.dataset.key === key) return;
    a.dataset.key = key;
    a.innerHTML = "";
    a.className = "qstep-tile";
    if (im) {
      a.href = `#image/view/${encodeURIComponent(im.id)}`;
      a.setAttribute("aria-label", "Open in gallery");
      a.append(h("img", { src: `/api/image/files/${im.id}.webp`, alt: "", loading: "lazy" }));
      return;
    }
    a.removeAttribute("href");
    if (j?.status === "running" && j.preview_n) a.append(h("img", { src: `/api/image/jobs/${j.id}/preview?n=${j.preview_n}`, alt: "" }));
    if (j?.status === "running" && j.steps) a.append(h("div", { class: "stage-bar" }, h("span", { style: `width:${(100 * (j.step || 0) / j.steps).toFixed(1)}%` })));
    const label = !j ? (resolved.has(id) ? "Not in the gallery" : "…")
      : j.status === "queued" ? `#${j.position}` : j.status === "running" ? (j.phase === "sampling" ? `${j.step}/${j.steps}` : "Starting")
      : j.status === "cancelled" ? "Canceled" : j.status === "error" ? "Failed" : "Saving";
    if (j && ["cancelled", "error"].includes(j.status)) a.classList.add("off");
    if (j?.error) a.title = j.error;
    a.append(h("span", { class: "qstep-label", text: label }));
  }

  function paintTiles() {
    const missing = [];
    for (const [id, set] of tiles) {
      for (const a of set) if (!a.isConnected) set.delete(a);
      if (!set.size) { tiles.delete(id); continue; }
      for (const a of set) paintTile(a, id);
      if (gotSnapshot && !resolved.has(id) && !snap.jobs.some((x) => x.id === id)) missing.push(id);
    }
    if (missing.length && !lookupT) lookupT = setTimeout(() => lookupJobs(missing), 50);
  }

  async function lookupJobs(ids) {
    try {
      const r = await api("GET", `/api/image/job-images?ids=${ids.slice(0, 40).map(encodeURIComponent).join(",")}`);
      for (const id of ids.slice(0, 40)) resolved.set(id, r.images?.[id] || null);
    } catch { for (const id of ids) resolved.set(id, null); }
    lookupT = null;
    paintTiles();
  }

  let streaming = false;
  function ensureStream() { if (!streaming) { streaming = true; setTimeout(follow, 0); } }

  window.refreshImageLoras = () => { if (cfg) refreshLoras(); };

  function renderGenerateStep(st) {
    const p = st.progress && typeof st.progress === "object" ? st.progress : null;
    const im = st.image;
    if (!im && !st.running && st.ok !== false) return null;
    if (st.ok === false && !im) return null;  // generic failed step row explains the error
    const fig = h("figure", { class: "img-step" + (st.running ? " live" : "") });
    if (im) {
      fig.style.setProperty("--ar", `${im.w} / ${im.h}`); fig.style.setProperty("--arn", im.w / im.h);
      fig.append(h("a", { href: `#image/view/${encodeURIComponent(im.id)}`, class: "img-step-link", "aria-label": "Open in gallery" },
        h("img", { src: `/api/image/files/${im.id}.webp`, srcset: `/api/image/files/${im.id}.webp 512w, /api/image/files/${im.id}.png 1280w`,
          sizes: "(max-width: 700px) 90vw, 30rem", alt: st.args?.prompt || "Generated image", loading: "lazy" })));
      fig.append(h("figcaption", {}, h("span", { text: st.summary || `${im.w}×${im.h}` }),
        h("a", { href: `/api/image/files/${im.id}.png?download=1`, download: `${im.id}.png`, class: "img-step-dl" }, "Download")),
        loraLine(st.loras));
      return fig;
    }
    const sj = p && snapJob(p.job);
    const w = p?.w || sj?.width || 1, hh = p?.h || sj?.height || 1;
    fig.style.setProperty("--ar", `${w} / ${hh}`); fig.style.setProperty("--arn", w / hh);
    const frame = h("div", { class: "img-step-frame" });
    if (p?.job && p.preview_n) frame.append(h("img", { src: `/api/image/jobs/${p.job}/preview?n=${p.preview_n}`, alt: "" }));
    if (p?.steps) frame.append(h("div", { class: "stage-bar" }, h("span", { style: `width:${(100 * (p.step || 0) / p.steps).toFixed(1)}%` })));
    if (p?.download) frame.append(h("div", { class: "stage-bar" }, h("span", { style: `width:${dlPct(p.download)}%` })));
    fig.append(frame);
    const msg = !p ? "Preparing the image…" : p.download ? loraDownloadText(p.download) : p.status === "queued" ? `Waiting in the image queue${p.position ? ` (#${p.position})` : ""}…`
      : p.phase === "sampling" ? `Drawing · step ${p.step} of ${p.steps}` : p.phase === "loading" ? "Loading the image model…" : "Finishing…";
    fig.append(h("figcaption", {}, h("span", { text: msg })), loraLine(p?.loras));
    return fig;
  };

  // Which LoRAs a chat picture uses, under the picture or its placeholder; one still downloading is marked.
  function loraLine(loras) {
    if (!Array.isArray(loras) || !loras.length) return null;
    const w = (x) => x == null || +x === 1 ? "" : ` ${+(+x).toFixed(2)}`;
    return h("p", { class: "img-step-loras" }, h("span", { class: "img-step-loras-k", text: loras.length > 1 ? "LoRAs" : "LoRA" }),
      ...loras.map((l) => h("span", { class: "lora-chip" + (l.downloading ? " dl" : ""), title: (l.downloading ? "Downloading · " : "") + l.title },
        h("span", { class: "lora-chip-name", text: l.title }), w(l.weight))));
  }
  const dlPct = (d) => d.size ? Math.min(100, Math.round(100 * d.done / d.size)) : 0;
  function loraDownloadText(d) {
    if (!d) return "";
    const amount = d.size ? `${dlPct(d)}% · ${fmtSize(d.done)} of ${fmtSize(d.size)}` : fmtSize(d.done);
    return `Downloading LoRA “${d.title}” · ${amount}`;
  }
  window.loraDownloadText = loraDownloadText;
  const snapJob = (id) => snap.jobs.find((j) => j.id === id);
})();
