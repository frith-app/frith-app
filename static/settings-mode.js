// Settings, Simple | Technical (window.SettingsMode). The choice is the one stored in localStorage "shiel.view",
// the same one the setup wizard, the welcome dialog and the chat page use, so it is one setting everywhere.
//
//   Simple     opens on Appearance and tucks the developer sections behind one "Advanced" row in the menu.
//   Technical  shows every section, as before.
//
// Nothing is removed: the Advanced sections are still pages, still reachable by link (#settings/code) and by
// search, and the menu opens Advanced by itself when one of them is the open page. settings.js calls two hooks:
//   entries(list)           before it draws the menu: regroups the developer entries under "Advanced" in Simple
//   attach(nav, main, root) after it drew the page: the switch, the collapsed Advanced group, the start section
(() => {
  "use strict";
  if (window.SettingsMode) return;

  const KEY = "shiel.view";
  // Image (Civitai key, LoRAs), Code (project folders, plugins), Coding agents (API keys for other tools), Obsidian Vault
  const ADVANCED = new Set(["Image", "Code", "Coding agents", "Obsidian Vault"]);
  const START = "appearance";   // theme and text size: no jargon, and what people open Settings for

  let picking = false;   // true while this switch announces its own change (it redraws itself)
  const mode = () => { try { return localStorage.getItem(KEY) === "technical" ? "technical" : "simple"; } catch { return "simple"; } };
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const HINT = {
    simple: "Everyday settings. Tools for developers are under Advanced.",
    technical: "Every setting, including tools for developers.",
  };

  function entries(list) {
    if (mode() !== "simple") return list;
    const adv = list.filter((e) => ADVANCED.has(e[1])).map(([, label, sec, desc]) => ["Advanced", label, sec, desc]);
    return [...list.filter((e) => !ADVANCED.has(e[1])), ...adv];
  }

  function control(onPick) {
    const wrap = el("div", "set-mode");
    const seg = el("div", "segmented");
    seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "Detail level");
    const hint = el("p", "field-hint", HINT[mode()]);
    const paint = () => {
      for (const b of seg.children) b.setAttribute("aria-pressed", String(b.dataset.v === mode()));
      hint.textContent = HINT[mode()];
    };
    for (const [v, text] of [["simple", "Simple"], ["technical", "Technical"]]) {
      const b = el("button", null, text); b.type = "button"; b.dataset.v = v;
      b.addEventListener("click", () => {
        if (mode() === v) return;
        try { localStorage.setItem(KEY, v); } catch { /* private mode: the change lasts until reload */ }
        picking = true;
        try { dispatchEvent(new Event("shiel:view")); } finally { picking = false; }   // app.js and the other pages follow
        paint();
        onPick();
      });
      seg.append(b);
    }
    paint();
    wrap.append(seg, hint);
    return wrap;
  }

  // The "Advanced" menu group: its label becomes a row that opens and closes the entries below it.
  function collapsible(nav) {
    const head = [...nav.querySelectorAll("li.set-group")].find((g) => g.querySelector(".set-group-label")?.textContent === "Advanced");
    if (!head) return;
    const items = [];
    for (let n = head.nextElementSibling; n && !n.classList.contains("set-group"); n = n.nextElementSibling) {
      if (n.classList.contains("set-item")) items.push(n);
    }
    const label = head.querySelector(".set-group-label");
    const toggle = el("button", "set-adv-toggle"); toggle.type = "button";
    toggle.append(el("span", "set-group-label", "Advanced"), el("span", "set-adv-chev"));
    label.replaceWith(toggle);
    let open = false;
    const show = (instant) => {
      if (open) return;
      open = true; toggle.setAttribute("aria-expanded", "true");
      for (const li of items) {
        delete li.dataset.collapsed;
        if (!instant && !li.hidden) window.Disclose?.open(li);
      }
    };
    const hide = () => {
      if (!open) return;
      open = false; toggle.setAttribute("aria-expanded", "false");
      for (const li of items) {
        if (window.Disclose && !li.hidden) window.Disclose.close(li, () => { if (!open) li.dataset.collapsed = "1"; });
        else li.dataset.collapsed = "1";
      }
    };
    for (const li of items) li.dataset.collapsed = "1";
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => (open ? hide() : show(false)));
    // opening a section that lives here (a link, a search hit, #settings/code) opens the group with it
    const reveal = () => { if (items.some((li) => li.querySelector('button[aria-current="true"]'))) show(true); };
    new MutationObserver(reveal).observe(nav, { attributes: true, subtree: true, attributeFilter: ["aria-current"] });
    reveal();
  }

  function attach(nav, main, root) {
    const page = main.closest(".settings");
    const switcher = control(() => {
      // redraw with the other mode, staying on the same section
      const cur = root.__nav?.current()?.dataset.sec;
      const level = page?.dataset.level;
      window.SettingsView?.open();
      const pg = cur && root.querySelector(`.set-page[data-sec="${cur}"]`);
      if (pg && root.__nav) root.__nav.select(pg, level === "page");
    });
    const intro = main.querySelector(".set-intro");
    if (intro) intro.after(switcher); else main.prepend(switcher);
    if (mode() !== "simple") return;
    collapsible(nav);
    const start = main.querySelector(`.set-page[data-sec="${START}"]`);
    const open = nav.current?.();
    if (start && open && !open.hidden && open.dataset.sec !== START) nav.select(start, false);
  }

  // another page (setup, welcome, chat in another tab) changed it while Settings is open
  function follow() {
    const root = document.getElementById("view-settings");
    const sw = root?.querySelector(".set-mode");
    if (!sw) return;
    for (const b of sw.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.v === mode()));
    sw.querySelector(".field-hint").textContent = HINT[mode()];
    if (!root.hidden) { window.SettingsView?.open(); }
  }
  addEventListener("storage", (e) => { if (e.key === KEY) follow(); });
  addEventListener("shiel:view", () => { if (!picking) follow(); });   // the welcome dialog, same window

  window.SettingsMode = { entries, attach, mode };
})();
