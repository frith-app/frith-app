// Image mode snippets: saved pieces of prompt text (quality tags, artist styles, character tags…).
//   ImageSnippets.render(el, { style, onUse })   the Snippets tab (search, category filter, cards, inline form)
//   ImageSnippets.picker(anchor, { onPick, current, field })   a menu under a button: search, grouped list, "Save as snippet"
//   ImageSnippets.list()                         Promise of the cached snippets array
// Backed by /api/image/snippets (shiel/image/snippets.py). Load before image.js; image.js calls it with `?.`.
(() => {
  "use strict";
  if (window.ImageSnippets) return;

  const FALLBACK_CATS = [
    { id: "quality", label: "Quality" }, { id: "style", label: "Style" }, { id: "artist", label: "Artist" },
    { id: "character", label: "Character" }, { id: "scene", label: "Scene" }, { id: "negative", label: "Negative" },
    { id: "other", label: "Other" },
  ];
  const PLACEHOLDER = { tags: "masterpiece, best quality, absurdres", natural: "Soft window light, shallow depth of field" };
  const ICON = {
    copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></svg>',
    edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4"/></svg>',
    trash: '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
    plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  };

  function h(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k === "html") n.innerHTML = v;  // static SVG strings only
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat()) if (c != null && c !== false) n.append(c.nodeType ? c : String(c));
    return n;
  }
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
  const iconBtn = (svg, label, tip, onclick) => h("button", { type: "button", class: "icon-btn", "data-tooltip": tip, "aria-label": label, html: svg, onclick });

  // ---------------------------------------------------------------- cache
  let snippets = [], categories = FALLBACK_CATS, loaded = null, ready = false;
  function load(force) {
    if (force) loaded = null;
    if (!loaded) {
      loaded = api("GET", "/api/image/snippets").then((d) => {
        snippets = Array.isArray(d?.snippets) ? d.snippets : [];
        ready = true;
        if (Array.isArray(d?.categories) && d.categories.length) categories = d.categories;
        return snippets;
      }).catch((e) => { loaded = null; throw e; });
    }
    return loaded;
  }
  const catLabel = (id) => categories.find((c) => c.id === id)?.label || id;
  const byNewest = (a, b) => (b.updated || b.created || 0) - (a.updated || a.created || 0);
  async function create(body) {
    const d = await api("POST", "/api/image/snippets", body);
    snippets = [d.snippet, ...snippets.filter((x) => x.id !== d.snippet.id)];
    return d.snippet;
  }
  async function update(id, body) {
    const d = await api("POST", `/api/image/snippets/${encodeURIComponent(id)}`, body);
    snippets = snippets.map((x) => (x.id === id ? d.snippet : x));
    return d.snippet;
  }
  async function remove(id) {
    await api("DELETE", `/api/image/snippets/${encodeURIComponent(id)}`);
    snippets = snippets.filter((x) => x.id !== id);
  }
  const matches = (s, q) => !q || `${s.name} ${s.text} ${catLabel(s.category)}`.toLowerCase().includes(q);
  const goSnippets = () => { if (typeof window.nav === "function") window.nav("#image/snippets"); else location.hash = "#image/snippets"; };

  // ---------------------------------------------------------------- Snippets tab
  const view = { q: "", cat: "all" };   // kept across render() calls
  let uid = 0;

  function render(el, { style = "tags", onUse } = {}) {
    const ph = PLACEHOLDER[style] || PLACEHOLDER.tags;
    let editing = null;   // null | "new" | snippet id
    const stamp = ++uid;
    el.replaceChildren();
    const page = h("div", { class: "snip" });
    el.append(page);

    const search = h("input", { type: "search", class: "input snip-search", placeholder: "Search snippets", "aria-label": "Search snippets", autocomplete: "off", value: view.q,
      oninput: () => { view.q = search.value.trim().toLowerCase(); paint(); } });
    const seg = h("div", { class: "segmented snip-cats", role: "group", "aria-label": "Category" });
    const newBtn = h("button", { type: "button", class: "btn primary snip-new", onclick: () => { editing = "new"; paint(); focusForm(); } }, "New snippet");
    page.append(h("div", { class: "snip-bar" }, search, newBtn), seg);
    const body = h("div", { class: "snip-body" });
    page.append(body);

    function paintCats() {
      seg.replaceChildren();
      for (const c of [{ id: "all", label: "All" }, ...categories]) {
        seg.append(h("button", { type: "button", "aria-pressed": String(view.cat === c.id), onclick: () => { view.cat = c.id; paintCats(); paint(); } }, c.label));
      }
    }
    const focusForm = () => requestAnimationFrame(() => body.querySelector(".snip-form textarea")?.focus({ preventScroll: false }));

    function form(existing) {
      const name = h("input", { type: "text", class: "input", placeholder: "Name (optional)", maxlength: "80", value: existing?.name || "" });
      const cat = h("select", { class: "input" }, categories.map((c) => h("option", { value: c.id, text: c.label })));
      cat.value = existing?.category || (view.cat !== "all" ? view.cat : "other");
      const text = h("textarea", { class: "input", rows: "4", maxlength: "4000", placeholder: ph, "aria-label": "Snippet text" });
      text.value = existing?.text || "";
      const save = h("button", { type: "submit", class: "btn primary" }, "Save");
      const f = h("form", { class: "snip-card snip-form", novalidate: true, onsubmit: async (e) => {
        e.preventDefault();
        const t = text.value.trim();
        if (!t) { toast("Enter the snippet text.", { error: true }); text.focus(); return; }
        save.disabled = true;
        try {
          const payload = { name: name.value.trim(), category: cat.value, text: t };
          if (existing) await update(existing.id, payload); else await create(payload);
          editing = null; paint();
        } catch (err) { toast(err.message, { error: true }); save.disabled = false; }
      } },
        h("div", { class: "snip-form-row" },
          h("label", { class: "field" }, h("span", { class: "field-label", text: "Name" }), name),
          h("label", { class: "field" }, h("span", { class: "field-label", text: "Category" }), cat)),
        h("label", { class: "field" }, h("span", { class: "field-label", text: "Text" }), text),
        h("div", { class: "btn-row" }, save, h("button", { type: "button", class: "btn", onclick: () => { editing = null; paint(); } }, "Cancel")));
      f.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); editing = null; paint(); } });
      return f;
    }

    function card(s) {
      const copy = async () => {
        try { await navigator.clipboard.writeText(s.text); toast("Copied"); } catch { toast("Couldn't copy to the clipboard.", { error: true }); }
      };
      return h("article", { class: "snip-card" },
        h("div", { class: "snip-head" },
          h("h3", { class: "snip-name", text: s.name }),
          h("span", { class: "tag", text: catLabel(s.category) })),
        h("p", { class: "snip-text", text: s.text }),
        h("div", { class: "snip-actions" },
          h("button", { type: "button", class: "btn small", onclick: () => onUse?.(s.text) }, "Add to prompt"),
          h("span", { class: "snip-spacer" }),
          iconBtn(ICON.copy, `Copy "${s.name}"`, "Copy", copy),
          iconBtn(ICON.edit, `Edit "${s.name}"`, "Edit", () => { editing = s.id; paint(); focusForm(); }),
          iconBtn(ICON.trash, `Delete "${s.name}"`, "Delete", async () => {
            if (!await Dialog.confirm("Delete this snippet?", { title: "Delete snippet", ok: "Delete", danger: true })) return;
            try { await remove(s.id); paint(); } catch (e) { toast(e.message, { error: true }); }
          })));
    }

    function empty(title, line, withBtn) {
      return h("div", { class: "snip-empty" },
        title ? h("h3", { class: "snip-empty-title", text: title }) : null,
        h("p", { text: line }),
        withBtn ? h("button", { type: "button", class: "btn primary", onclick: () => { editing = "new"; paint(); focusForm(); } }, "New snippet") : null);
    }

    function paint() {
      if (stamp !== uid) return;   // a newer render() owns el
      body.replaceChildren();
      const nodes = [];
      if (editing === "new") nodes.push(form(null));
      const shown = snippets.filter((s) => (view.cat === "all" || s.category === view.cat) && matches(s, view.q));
      for (const s of shown) nodes.push(s.id === editing ? form(s) : card(s));
      if (!snippets.length && editing !== "new") nodes.push(empty("No snippets yet", "Save quality tags, artist styles or character tags once, then add them to any prompt.", true));
      else if (!shown.length && editing == null) nodes.push(empty("", "No snippets match.", false));
      body.append(h("div", { class: "snip-list" }, nodes));
    }

    paintCats();
    if (ready) paint(); else body.append(h("p", { class: "snip-note", role: "status", text: "Loading snippets…" }));
    load().then(() => paint()).catch((e) => {
      if (stamp !== uid) return;
      body.replaceChildren(h("div", { class: "snip-empty" }, h("p", { text: e.message || "Couldn't load snippets." }),
        h("button", { type: "button", class: "btn", onclick: () => render(el, { style, onUse }) }, "Try again")));
    });
  }

  // ---------------------------------------------------------------- picker
  let openPicker = null;

  function picker(anchor, { onPick, current, field } = {}) {
    if (openPicker && openPicker.anchor === anchor) { openPicker.close({ restoreFocus: true }); return; }
    openPicker?.close();
    const pop = h("div", { class: "pop pill-menu snip-menu", role: "listbox", "aria-label": "Snippets" });
    anchor.setAttribute("aria-expanded", "true");
    anchor.setAttribute("aria-haspopup", "listbox");
    document.body.append(pop);

    // beside its button, on the side with more room, and never taller than that room: on a phone it must
    // not cover the button that opened it (the visible height leaves out an on-screen keyboard)
    function place() {
      const r = anchor.getBoundingClientRect();
      const pad = 8, gap = 6, vh = Math.min(innerHeight, window.visualViewport ? visualViewport.offsetTop + visualViewport.height : innerHeight);
      const above = r.top - pad - gap, below = vh - r.bottom - pad - gap;
      pop.style.maxHeight = "";
      const natural = pop.offsetHeight;
      const up = above >= natural || above >= below;
      const room = Math.max(160, up ? above : below);
      if (natural > room) pop.style.maxHeight = Math.round(room) + "px";
      const w = pop.offsetWidth, hh = pop.offsetHeight;
      pop.dataset.dir = up ? "up" : "down";
      pop.style.top = Math.round(up ? Math.max(pad, r.top - hh - gap) : Math.min(vh - hh - pad, r.bottom + gap)) + "px";
      pop.style.left = Math.round(Math.max(pad, Math.min(r.left, innerWidth - w - pad))) + "px";
      window.Anim?.origin(pop, r, { up });
    }
    const items = () => [...pop.querySelectorAll('.pill-opt:not([aria-disabled="true"]):not([hidden])')];
    function close({ restoreFocus = false } = {}) {
      if (openPicker !== api) return;
      openPicker = null;
      if (window.Anim) Anim.leave(pop, "pop"); else pop.remove();
      anchor.setAttribute("aria-expanded", "false");
      removeEventListener("pointerdown", onOutside, true);
      removeEventListener("keydown", onKey, true);
      removeEventListener("resize", onEnv);
      removeEventListener("scroll", onScroll, true);
      if (restoreFocus) anchor.focus({ preventScroll: true });
    }
    const onOutside = (e) => { if (!pop.contains(e.target) && !anchor.contains(e.target)) close(); };
    // A phone keyboard opening for the search resizes the window and moves things under it: the menu
    // follows its button then, and closes only when the window turns or the button scrolls out of sight.
    let w0 = innerWidth;
    const follow = () => {
      const r = anchor.getBoundingClientRect();
      if (!r.width || r.bottom < 0 || r.top > innerHeight) close(); else place();
    };
    const onEnv = () => { if (innerWidth !== w0) close(); else follow(); };
    const onScroll = (e) => { if (!pop.contains(e.target)) follow(); };
    function onKey(e) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close({ restoreFocus: true }); return; }
      if (e.key === "Tab") { close(); return; }
      const list = items();
      if (!list.length) return;
      const i = list.indexOf(document.activeElement);
      if (e.target === find && !["ArrowDown", "ArrowUp"].includes(e.key)) return;
      if (e.key === "ArrowDown") { e.preventDefault(); list[i < 0 ? 0 : (i + 1) % list.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); if (i <= 0 && find) find.focus(); else list[i < 0 ? list.length - 1 : (i - 1 + list.length) % list.length].focus(); }
      else if (e.key === "Home") { e.preventDefault(); list[0].focus(); }
      else if (e.key === "End") { e.preventDefault(); list[list.length - 1].focus(); }
    }
    const api = { anchor, close };
    openPicker = api;

    const find = h("input", { type: "search", class: "pill-menu-search", placeholder: "Search snippets", "aria-label": "Search snippets", autocomplete: "off", spellcheck: "false" });
    const listEl = h("div", { class: "snip-menu-list" });
    const footer = h("div", { class: "snip-menu-foot" });
    pop.append(find, listEl, footer);

    const canSave = () => !!String((typeof current === "function" ? current() : "") ?? "").trim();
    function saveItem() {
      const b = h("button", { type: "button", class: "pill-opt action", role: "option", "aria-disabled": canSave() ? null : "true",
        onclick: async () => {
          const text = String(current?.() ?? "").trim();
          if (!text) return;
          close({ restoreFocus: true });
          const name = await Dialog.prompt({ title: "Save as snippet", label: "Name", placeholder: "Name (optional)", ok: "Save" });
          if (name == null) return;
          try { await create({ name, category: field === "negative" ? "negative" : "other", text }); toast("Snippet saved"); }
          catch (e) { toast(e.message, { error: true }); }
        } },
        h("span", { class: "pill-opt-ico", html: ICON.plus }), h("span", { class: "pill-opt-body" }, h("span", { class: "pill-opt-label", text: "Save as snippet" })));
      return b;
    }
    footer.append(h("div", { class: "pill-sep", role: "separator" }), saveItem());

    function fill() {
      const q = find.value.trim().toLowerCase();
      listEl.replaceChildren();
      if (!snippets.length) {
        listEl.append(h("div", { class: "snip-menu-empty" }, h("p", { text: "No snippets yet" }),
          h("button", { type: "button", class: "btn small", onclick: () => { close(); goSnippets(); } }, "Open Snippets")));
        place(); return;
      }
      const order = categories.map((c) => c.id).filter((id) => id !== "negative");
      const ids = field === "negative" ? ["negative", ...order] : [...order, "negative"];
      for (const s of snippets) if (!ids.includes(s.category)) ids.push(s.category);
      let n = 0;
      for (const id of ids) {
        const group = snippets.filter((s) => s.category === id && matches(s, q)).sort(byNewest);
        if (!group.length) continue;
        listEl.append(h("div", { class: "pill-menu-head", role: "presentation", text: catLabel(id) }));
        for (const s of group) {
          n++;
          listEl.append(h("button", { type: "button", class: "pill-opt snip-opt", role: "option", onclick: () => { close({ restoreFocus: true }); onPick?.(s.text); } },
            h("span", { class: "pill-opt-body" },
              h("span", { class: "pill-opt-label", text: s.name }),
              h("span", { class: "pill-opt-desc snip-opt-text", text: s.text }))));
        }
      }
      if (!n) listEl.append(h("div", { class: "pill-menu-note", text: "No matches" }));
      place();
    }
    find.addEventListener("input", fill);
    fill();
    place();
    window.Anim?.enter(pop, "pop");
    w0 = innerWidth;
    addEventListener("pointerdown", onOutside, true);
    addEventListener("keydown", onKey, true);
    addEventListener("resize", onEnv);
    addEventListener("scroll", onScroll, true);
    if (!matchMedia("(pointer: coarse)").matches) find.focus({ preventScroll: true });
    // the list may not be loaded yet (or may have changed): refresh it once it arrives
    load().then(() => { if (openPicker === api) fill(); }).catch((e) => { if (openPicker === api) { listEl.replaceChildren(h("div", { class: "snip-menu-empty" }, h("p", { text: e.message || "Couldn't load snippets." }))); place(); } });
  }

  window.ImageSnippets = { render, picker, list: () => load() };
})();
