// `@` file mentions for a composer (window.Mentions.attach). Typing `@` followed by part of a file name, with the caret
// right after it, opens the same kind of popover as the "/" menu (connectors.js attachSlash); picking a row
// puts `@path/to/file ` into the message, and the agent reads that path as the file the person means.
//
//   const m = Mentions.attach(input, form, { project, disabled, changed, idPrefix, slashMenuId })
//
//   project()      the project folder to list (Code: the session's project); nothing is offered while it is empty
//   disabled()     true while the composer takes no input (an ended session)
//   changed()      optional: project-relative paths the session changed, listed first under "Changed"
//   idPrefix       element ids ("mention" -> "mentionMenu"); slashMenuId: the "/" menu, never open together with this one
//
// The files come from GET /api/code/files?project=&q=&limit= (codemode.py, code_files.py), through CodeRoute so a
// desktop-local project asks the local Code service. Typing is debounced; an older answer never replaces a newer one.
// Keys: ArrowUp/Down move, Enter or Tab pick, Esc closes. Rows pick on click, never on press, and the press itself
// is held back so a tap keeps the caret and the phone's keyboard in the message box.
(() => {
  "use strict";
  if (window.Mentions) return;
  const TRIGGER = /(?:^|\s)@([^\s@]*)$/;
  const FILE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4"/></svg>';
  const nativeValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

  function attach(input, form, opts = {}) {
    const box = form?.querySelector(".box");
    if (!input || !box) return { close() {}, update() {} };
    const idPrefix = opts.idPrefix || "mention";
    const menuId = `${idPrefix}Menu`;
    const narrow = matchMedia("(max-width: 860px)");
    const menu = el("div", "slash-menu pop mention-menu");
    menu.id = menuId; menu.hidden = true;
    menu.setAttribute("role", "listbox"); menu.setAttribute("aria-label", "Files");
    box.prepend(menu);
    let items = [], active = 0, shown = false, q = "", timer = 0, seq = 0, ctrl = null;

    // the "@query" the caret is in: its text and where it starts, or null
    function target() {
      if (opts.disabled?.() || !opts.project?.()) return null;
      const v = nativeValue.get.call(input);
      const caret = input.selectionStart ?? v.length;
      const m = TRIGGER.exec(v.slice(0, caret));
      return m ? { q: m[1], at: caret - m[1].length - 1, caret } : null;
    }
    const slashOpen = () => { const s = opts.slashMenuId && document.getElementById(opts.slashMenuId); return !!(s && !s.hidden); };

    function update() {
      const t = target();
      if (!t || slashOpen()) return close();
      q = t.q.toLowerCase();
      clearTimeout(timer);
      timer = setTimeout(fetchFiles, shown ? 90 : 140);
    }
    async function fetchFiles() {
      const mine = ++seq;
      ctrl?.abort();
      ctrl = new AbortController();
      const project = opts.project?.();
      if (!project) return close();
      const url = `/api/code/files?project=${encodeURIComponent(project)}&q=${encodeURIComponent(q)}&limit=50`;
      let files;
      try {
        const r = await window.Api.req("GET", window.CodeRoute?.path(url) || url, undefined, { signal: ctrl.signal });
        files = Array.isArray(r?.files) ? r.files : [];
      } catch { if (mine === seq) close(); return; }   // an old request, a closed menu or an error: say nothing
      if (mine !== seq || !target()) return;
      const changed = (opts.changed?.() || []).filter((p) => !q || p.toLowerCase().includes(q)).slice(0, 8);
      const seen = new Set(changed);
      const rows = changed.map((p) => ({ path: p, group: "Changed" }))
        .concat(files.filter((f) => !seen.has(f.path)).map((f) => ({ ...f, group: "Files" })));
      items = rows.map((r) => {
        const cut = r.path.lastIndexOf("/");
        return { path: r.path, name: r.name || r.path.slice(cut + 1), dir: r.dir ?? (cut < 0 ? "" : r.path.slice(0, cut)), group: r.group };
      });
      active = Math.min(active, Math.max(items.length - 1, 0));
      paint();
    }

    function nameNode(name) {
      const n = el("span", "slash-name");
      const at = q ? name.toLowerCase().indexOf(q) : -1;
      if (at < 0) n.append(name);
      else n.append(name.slice(0, at), el("span", "slash-tok", name.slice(at, at + q.length)), name.slice(at + q.length));
      return n;
    }
    function paint() {
      if (!items.length) {
        if (!q) return close();   // a project with no files has nothing to say yet
        const none = el("div", "slash-none");
        none.append(el("p", null, `No file matches “@${q}”.`), el("p", "slash-none-hint", "Keep typing, or send the message as it is."));
        menu.replaceChildren(none);
        input.removeAttribute("aria-activedescendant");
      } else {
        const groups = [];
        let g = null;
        items.forEach((it, i) => {
          if (!g || g.kind !== it.group) {
            g = el("div", "slash-group"); g.kind = it.group; g.setAttribute("role", "group"); g.setAttribute("aria-label", it.group);
            const lab = el("div", "slash-kind", it.group); lab.setAttribute("aria-hidden", "true");
            g.append(lab); groups.push(g);
          }
          const o = el("div", "slash-item" + (i === active ? " active" : ""));
          o.id = `${idPrefix}-${i}`; o.setAttribute("role", "option"); o.setAttribute("aria-selected", String(i === active));
          const ic = el("span", "slash-ico glyph"); ic.innerHTML = FILE;
          const tx = el("span", "slash-text");
          tx.append(nameNode(it.name), el("span", "slash-desc", it.dir || "Project root"));
          o.append(ic, tx);
          // click picks, a press never does: a finger that lands on a row and scrolls the list must scroll it
          o.addEventListener("mousedown", (e) => e.preventDefault());
          o.addEventListener("click", () => choose(i));
          o.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" && active !== i) setActive(i); });
          g.append(o);
        });
        menu.replaceChildren(...groups);
        input.setAttribute("aria-activedescendant", `${idPrefix}-${active}`);
      }
      const fresh = !shown;
      menu.hidden = false; shown = true;
      fit();
      if (fresh) { window.Anim?.origin(menu, input.getBoundingClientRect(), { up: true }); window.Anim?.enter(menu, "pop"); }
      input.setAttribute("aria-controls", menuId);
      document.getElementById(`${idPrefix}-${active}`)?.scrollIntoView({ block: "nearest" });
    }
    // Phones: the menu sits right above the text itself and is never taller than the visible room under the view's top
    // (the on-screen keyboard shrinks visualViewport, not the layout).
    function fit() {
      menu.style.bottom = ""; menu.style.maxHeight = "";
      const cb = menu.offsetParent;
      if (!narrow.matches || !cb) return;
      const gap = 8, pr = cb.getBoundingClientRect(), ir = input.getBoundingClientRect();
      const view = input.closest(".view");
      const bar = [...(view?.querySelectorAll(".chat-title, .code-session") ?? [])].find((b) => !b.hidden && b.offsetParent);
      const top = Math.max(view?.getBoundingClientRect().top ?? 0, bar ? bar.getBoundingClientRect().bottom + 4 : 0, window.visualViewport?.offsetTop ?? 0);
      const at = ir.top - pr.top < 24 ? pr.top : ir.top;
      menu.style.bottom = Math.round(pr.bottom - at + gap) + "px";
      const css = parseFloat(getComputedStyle(menu).maxHeight) || Infinity;
      menu.style.maxHeight = Math.round(Math.max(120, Math.min(css, at - gap - top))) + "px";
    }
    function setActive(i) {
      document.getElementById(`${idPrefix}-${active}`)?.classList.remove("active");
      document.getElementById(`${idPrefix}-${active}`)?.setAttribute("aria-selected", "false");
      active = i;
      const o = document.getElementById(`${idPrefix}-${active}`);
      o?.classList.add("active"); o?.setAttribute("aria-selected", "true");
      input.setAttribute("aria-activedescendant", `${idPrefix}-${active}`);
      o?.scrollIntoView({ block: "nearest" });
    }
    function close() {
      clearTimeout(timer); seq++; ctrl?.abort();
      if (!shown) return;
      shown = false; items = []; active = 0;
      if (window.Anim) window.Anim.leave(menu, "pop", { then: () => { menu.hidden = true; menu.inert = false; } });
      else menu.hidden = true;
      input.removeAttribute("aria-activedescendant");
    }
    function choose(i) {
      const it = items[i], t = target();
      if (!it || !t) return;
      const v = nativeValue.get.call(input);
      const ins = `@${it.path} `;
      const after = v.slice(t.caret).replace(/^\s?/, "");   // the space the mention brings stands in for one already there
      close();
      nativeValue.set.call(input, v.slice(0, t.at) + ins + after);
      const at = t.at + ins.length;
      input.setSelectionRange(at, at);
      input.dispatchEvent(new Event("input", { bubbles: true }));   // the box's height and the send button follow
      input.focus({ preventScroll: true });
    }
    input.addEventListener("input", () => update());
    input.addEventListener("click", () => update());
    input.addEventListener("keyup", (e) => { if (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "Home" || e.key === "End") update(); });
    input.addEventListener("blur", () => setTimeout(close, 120));
    window.visualViewport?.addEventListener("resize", () => { if (shown) fit(); });
    // capture on the form: runs before the message box's own Enter-to-send
    form.addEventListener("keydown", (e) => {
      if (!shown || e.target !== input || e.isComposing) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (!items.length) { if (e.key === "Enter") close(); return; }   // nothing to pick: Enter sends as usual
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault(); e.stopPropagation();
        setActive((active + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length);
      } else if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault(); e.stopPropagation(); choose(active);
      }
    }, true);
    return { close, update };
  }
  window.Mentions = { attach };
})();
