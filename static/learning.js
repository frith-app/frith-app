// Suggestions waiting for your OK: notes Shiel wants to remember (or forget) when a profile has "Ask me
// before remembering" on, or when one came up while it was reading web pages or apps. Each shows as a
// card under the reply that suggested it (Remember / Edit / Not now) and in the profile's Memory
// settings; a small count on the Settings link says how many are waiting. Two or more (or a review the
// model asked for with review_memories) share one Memory changes card: Keep or Forget per note, one Save.
(() => {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const MAX_CHARS = 300;
  const EDIT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>';   // as app.js

  // reminders and routines waiting to be confirmed share the proposals queue; Settings → Routines lists them
  const isRoutine = (p) => p?.kind === "routine" || p?.kind === "reminder";
  let list = [];                 // waiting proposals, all profiles: {id, profile, kind, text, flagged, source_chat, source_title, …}
  let total = 0, loaded = false, loading = null;
  const answered = new Map();    // id -> {status: "approved"|"dismissed", kind, usedNow}: answers given on this page
  const asked = new Set();       // ids a reply showed that weren't known yet (fetched once)
  const listeners = new Set();
  const mounts = new Set();      // containers under replies that hold cards
  const choices = new Map();     // id -> {keep, text, error}: picked on a Memory Changes card, not saved yet
  let saves = 0;                 // numbers each Save of such a card, so its rows share one line afterwards

  async function refresh() {
    if (loading) return loading;
    loading = (async () => {
      try {
        const r = await window.Api.listProposals();
        list = r.proposals || [];
        total = r.total || list.length;
        loaded = true;
        emit();
      } catch { /* offline or signed out: the counts stay as they were */ }
      finally { loading = null; }
    })();
    return loading;
  }

  function emit() {
    paintBadge();
    for (const box of [...mounts]) { if (box.isConnected) update(box); else mounts.delete(box); }
    for (const fn of listeners) try { fn(); } catch (e) { console.error(e); }
  }

  function drop(id) {
    list = list.filter((p) => p.id !== id);
    total = list.length;
  }

  // ------------------------------------------------------------ the count on the Settings link
  function paintBadge() {
    const link = document.querySelector(".drawer .account");
    if (!link) return;
    let b = link.querySelector(".learn-badge");
    const skills = list.filter((p) => p.kind === "skill").length;
    const other = list.some((p) => isRoutine(p));
    const what = skills === total ? (total === 1 ? "skill" : "skills") : skills || other ? "suggestions" : total === 1 ? "note" : "notes";
    const label = total ? `${total} ${what} pending review` : "";
    if (!total) { b?.remove(); link.removeAttribute("aria-label"); }
    else {
      if (!b) { b = el("span", "learn-badge"); b.setAttribute("aria-hidden", "true"); link.append(b); }
      b.textContent = total > 99 ? "99+" : String(total);
      link.setAttribute("aria-label", `Settings, ${label}`);
    }
    // phones: the list button carries a dot, since the Settings link is inside the closed sidebar
    document.getElementById("openDrawer")?.classList.toggle("has-learn", total > 0);
  }

  // ------------------------------------------------------------ answering
  async function approve(p, text) {
    const r = await window.Api.approveProposal(p.id, text);
    drop(p.id);
    answered.set(p.id, { status: "approved", kind: p.kind });
    // the reply's step line now says what was kept (app.js)
    if (r?.chat) window.appShell?.proposalAnswered?.(r.chat, p.id);
    return r;
  }
  async function dismiss(p) {
    let r = null;
    try { r = await window.Api.dismissProposal(p.id); }
    catch (e) { if (e.status !== 404) throw e; }   // already answered somewhere else
    if (r?.chat) window.appShell?.proposalAnswered?.(r.chat, p.id);
    drop(p.id);
    answered.set(p.id, { status: "dismissed", kind: p.kind });
  }

  // ------------------------------------------------------------ a card
  // p: a waiting proposal. opts.chatId: the chat it's shown in (offers "Use in this chat now" once
  // approved); opts.source: say which chat it came from, as a link; opts.onDone(p, status, result).
  function card(p, opts = {}) {
    if (p.kind === "skill") return skillCard(p, opts);
    if (isRoutine(p) && window.Routines) return window.Routines.card(p, opts);   // a reminder or routine to confirm (routines.js)
    const forget = p.kind === "forget";
    const box = el("div", "learn-card" + (p.flagged ? " flagged" : ""));
    box.dataset.pid = p.id; box.dataset.state = "pending"; box.dataset.key = p.id + ":pending";
    const qid = "learn-q-" + p.id;
    box.setAttribute("role", "group"); box.setAttribute("aria-labelledby", qid);
    const head = el("p", "learn-q");
    head.id = qid;
    const dot = el("span", "learn-dot"); dot.setAttribute("aria-hidden", "true");
    head.append(dot, forget ? "Forget this?" : "Remember this for next time?");
    const text = el("p", "learn-text", p.text || "");
    box.append(head, text);
    if (p.flagged) {
      box.append(el("p", "learn-caution", forget
        ? "This came up while Shiel was reading reference material. Only forget it if you meant to."
        : "This came up while Shiel was reading reference material. Only keep it if it's really about you."));
    }
    const origin = p.payload?.origin;
    if (origin?.label) {   // brought in from another app (importer.py): not something said here
      const part = Array.isArray(origin.part) ? `, part ${origin.part[0]} of ${origin.part[1]}` : "";
      box.append(el("p", "learn-src", `Imported from ${origin.label}${origin.file ? ` (${origin.file}${part})` : part}`));
      if (!p.flagged) box.append(el("p", "learn-caution", `This came from ${origin.label}, not from what you said here. Keep it only if it's still right about you.`));
    }
    if (opts.source && p.source_chat) {
      const src = el("p", "learn-src", "From ");
      // the chat's name as the sidebar has it now (it may have been named or renamed since this was loaded)
      const a = el("a", null, window.appShell?.chatTitle?.(p.source_chat) || p.source_title || "a chat");
      a.href = "#c=" + encodeURIComponent(p.source_chat);
      src.append(a);
      box.append(src);
    }
    const err = el("p", "learn-err"); err.setAttribute("role", "alert"); err.hidden = true;
    const acts = el("div", "btn-row learn-acts");
    box.append(acts, err);
    const button = (cls, label, fn) => { const b = el("button", cls + " small", label); b.type = "button"; b.onclick = fn; return b; };
    const fail = (e) => { err.textContent = e.message || "Request failed. Try again."; err.hidden = false; };
    const busy = (on) => { for (const b of acts.querySelectorAll("button")) b.disabled = on; box.setAttribute("aria-busy", String(on)); };

    async function yes(edited) {
      err.hidden = true; busy(true);
      try {
        const r = await approve(p, edited);
        box.dataset.state = "approved";
        answered.get(p.id).chat = opts.chatId;
        box.replaceWith(doneLine(p, "approved", opts, true));
        opts.onDone?.(p, "approved", r.result);
        emit();
      } catch (e) { busy(false); fail(e); }
    }
    async function no() {
      err.hidden = true; busy(true);
      try {
        await dismiss(p);
        box.dataset.state = "dismissed";
        box.replaceWith(doneLine(p, "dismissed", opts, true));
        opts.onDone?.(p, "dismissed");
        emit();
      } catch (e) { busy(false); fail(e); }
    }
    function showActions() {
      acts.replaceChildren(button("btn-primary", forget ? "Forget" : "Remember", () => yes()),
        ...(forget ? [] : [button("btn-quiet", "Edit", edit)]), button("btn-quiet", "Not now", no));
    }
    function edit() {
      const ta = el("textarea", "learn-edit");
      ta.value = p.text || ""; ta.maxLength = MAX_CHARS; ta.rows = 2;
      ta.setAttribute("aria-label", "What Shiel should remember");
      const left = el("span", "learn-count");
      left.setAttribute("aria-live", "polite");
      const count = () => { const n = MAX_CHARS - ta.value.length; left.textContent = n < 60 ? `${n} characters left` : ""; };
      const grow = () => { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + "px"; };
      ta.addEventListener("input", () => { count(); grow(); });
      const cancel = () => { ta.replaceWith(text); left.remove(); showActions(); acts.querySelector("button")?.focus(); };
      const save = () => { const v = ta.value.trim(); if (!v) { fail(new Error("Write something to remember, or choose Not now.")); return; } yes(v); };
      ta.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancel(); }
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); save(); }
      });
      text.replaceWith(ta);
      acts.replaceChildren(button("btn-primary", "Save", save), button("btn-quiet", "Cancel", cancel), left);
      count(); grow(); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
    }
    showActions();
    return box;
  }

  // An imported skill or command (importer.py): its name, where it came from, its instructions to read
  // first, then Add / Not now. Nothing is installed or switched on before Add.
  function skillCard(p, opts = {}) {
    const pl = p.payload || {};
    const command = pl.skill_kind === "command";
    const box = el("div", "learn-card learn-skill");
    box.dataset.pid = p.id; box.dataset.state = "pending";
    const qid = "learn-q-" + p.id;
    box.setAttribute("role", "group"); box.setAttribute("aria-labelledby", qid);
    const head = el("p", "learn-q"); head.id = qid;
    const dot = el("span", "learn-dot"); dot.setAttribute("aria-hidden", "true");
    head.append(dot, command ? "Add this command?" : "Add this skill?");
    box.append(head, el("p", "learn-text", (command ? "/" : "") + (pl.name || "skill")));
    if (pl.description) box.append(el("p", "learn-desc", pl.description));
    const o = pl.origin || {};
    box.append(el("p", "learn-src", `Imported from ${o.label || "another app"}${o.hub?.identifier ? `, which got it from ${o.hub.identifier}` : ""}`));
    box.append(el("p", "learn-caution", command
      ? "A command's text goes to Shiel as your message when you use it. Read it first."
      : "Shiel follows a skill's instructions when it uses it. Read them first, and only add skills you trust."));
    const d = el("details", "learn-more");
    d.append(el("summary", null, command ? "Show the text" : "Show the instructions"));
    const pre = el("pre", "learn-body", (pl.body || "") + (pl.body_chars > (pl.body || "").length ? `\n… and ${(pl.body_chars - pl.body.length).toLocaleString()} more characters` : ""));
    pre.tabIndex = 0;
    d.append(pre);
    if (pl.files?.length) d.append(el("p", "learn-src", `Also brings: ${pl.files.join(", ")}`));
    box.append(d);
    const err = el("p", "learn-err"); err.setAttribute("role", "alert"); err.hidden = true;
    const acts = el("div", "btn-row learn-acts");
    box.append(acts, err);
    const busy = (on) => { for (const b of acts.querySelectorAll("button")) b.disabled = on; box.setAttribute("aria-busy", String(on)); };
    const fail = (e) => { err.textContent = e.message || "Request failed. Try again."; err.hidden = false; };
    const button = (cls, label, fn) => { const b = el("button", cls + " small", label); b.type = "button"; b.onclick = fn; return b; };
    acts.append(
      button("btn-primary", command ? "Add command" : "Add skill", async () => {
        err.hidden = true; busy(true);
        try { const r = await approve(p); box.replaceWith(doneLine(p, "approved", opts, true)); opts.onDone?.(p, "approved", r.result); emit(); }
        catch (e) { busy(false); fail(e); }
      }),
      button("btn-quiet", "Not now", async () => {
        err.hidden = true; busy(true);
        try { await dismiss(p); box.replaceWith(doneLine(p, "dismissed", opts, true)); opts.onDone?.(p, "dismissed"); emit(); }
        catch (e) { busy(false); fail(e); }
      }));
    return box;
  }

  // One plain line where a card was, after it was answered. Approved in a chat: offers to take the
  // memory into this chat now (its next message reads the profile's memory again).
  function doneLine(p, status, opts = {}, focus = false) {
    const forget = p.kind === "forget";
    const line = el("div", "learn-done");
    line.dataset.pid = p.id; line.dataset.state = status; line.dataset.key = p.id + ":" + status;
    line.setAttribute("role", "status"); line.tabIndex = -1;
    const a = answered.get(p.id) || {};
    if (p.kind === "skill") {
      const name = p.payload?.name || "The skill";
      line.append(el("span", null, status === "dismissed" ? `${name} wasn't added.` : `Added ${name}. Enabled in Connectors; type / to use it.`));
      if (focus) queueMicrotask(() => { if (line.isConnected && document.activeElement === document.body) line.focus({ preventScroll: true }); });
      return line;
    }
    const msg = el("span", null, status === "dismissed" ? (forget ? "Kept." : "Not saved.")
      : a.usedNow ? "Shiel will use it from your next message in this chat."
      : forget ? "Forgotten. New chats won't see it." : "Saved. Shiel will use it in new chats.");
    line.append(msg);
    if (status === "approved" && !a.usedNow) offerNow(line, msg, opts.chatId, "Shiel will use it from your next message in this chat.");
    // the button that was pressed is gone: keep the keyboard here, not back at the top of the page
    if (focus) queueMicrotask(() => { if (line.isConnected && document.activeElement === document.body) line.focus({ preventScroll: true }); });
    return line;
  }

  function offerNow(line, msg, chatId, said) {
    if (!chatId || !window.appShell?.useMemoryNow) return;
    const now = el("button", "btn-quiet small", "Use in this chat now"); now.type = "button";
    now.onclick = () => {
      window.appShell.useMemoryNow(chatId);
      for (const x of answered.values()) if (x.status === "approved" && x.chat === chatId) x.usedNow = true;
      msg.textContent = said;
      now.remove();
      line.focus();
    };
    line.append(now);
  }

  // ------------------------------------------------------------ the Memory Changes card
  // Keep and Forget say whether the note is in memory after Save. A new note starts on Keep, a suggested
  // forget on Forget; one that came up while reading outside material starts on "change nothing".
  const isBatch = (ps) => ps.length > 1 || ps.some((p) => p.payload?.suggest === "keep");
  function choice(p) {
    let c = choices.get(p.id);
    if (!c) {
      const keep = p.flagged ? p.kind === "forget" : p.kind === "memory" || p.payload?.suggest === "keep";
      choices.set(p.id, (c = { keep, text: null, error: "" }));
    }
    return c;
  }

  // What a Save did, from [{kind, status}] (also the reply's step line, app.js)
  function summary(rows) {
    const done = (kind) => rows.filter((r) => r.kind === kind && r.status === "approved").length;
    const parts = [["saved", done("memory")], ["forgot", done("forget")]].filter(([, n]) => n).map(([w, n]) => `${w} ${n}`);
    return parts.length ? `Memory updated: ${parts.join(", ")}.` : "No changes to memory.";
  }

  function batch(ps, opts = {}) {
    const uid = "mc-" + ps[0].id + "-" + Math.random().toString(36).slice(2, 7);
    const box = el("div", "learn-card learn-batch");
    box.dataset.state = "pending"; box.dataset.key = batchKey(ps);
    box.setAttribute("role", "group"); box.setAttribute("aria-labelledby", uid);
    const title = el("p", "learn-q"); title.id = uid;
    const dot = el("span", "learn-dot"); dot.setAttribute("aria-hidden", "true");
    title.append(dot, "Memory changes");
    box.append(title);
    // where they came from: said once if it's one chat, per note only if they differ
    const fromLine = (p) => {
      const src = el("p", "learn-src", "From ");
      const a = el("a", null, window.appShell?.chatTitle?.(p.source_chat) || p.source_title || "a chat");
      a.href = "#c=" + encodeURIComponent(p.source_chat);
      src.append(a);
      return src;
    };
    const oneSource = ps.every((p) => p.source_chat === ps[0].source_chat);
    if (opts.source && oneSource && ps[0].source_chat) box.append(fromLine(ps[0]));
    if (ps.some((p) => p.flagged)) {
      box.append(el("p", "learn-caution", "Some of these came up while Shiel was reading reference material. They're set to change nothing unless you choose otherwise."));
    } else if (ps.some((p) => p.payload?.origin?.label)) {
      box.append(el("p", "learn-caution", "Some of these came from another app. Keep only what's still right about you."));
    }
    const cols = el("div", "mc-cols"); cols.setAttribute("aria-hidden", "true");
    cols.append(el("span", null, "Keep"), el("span", null, "Forget"));
    const ul = el("ul", "mc-list");
    box.append(cols, ul);

    for (const p of ps) {
      const c = choice(p);
      const li = el("li", "mc-row"); li.dataset.pid = p.id;
      const shown = () => c.text ?? p.text ?? "";
      const radios = [true, false].map((keep) => {
        const label = el("label", "mc-pick " + (keep ? "keep" : "forget"));
        const input = el("input");
        input.type = "radio"; input.name = `${uid}-${p.id}`; input.checked = c.keep === keep;
        input.setAttribute("aria-label", `${keep ? "Keep" : "Forget"} "${shown()}"`);
        input.onchange = () => { c.keep = keep; };
        label.append(input);
        return label;
      });
      const note = el("div", "mc-note");
      const words = el("span", "mc-text", shown());
      const line = el("div", "mc-line");   // the note, then "New" and the pencil beside it
      line.append(words);
      note.append(line);
      if (p.kind === "memory") {   // not saved yet: the words can still be changed
        const tag = el("span", "tag", "New");
        const pencil = el("button", "icon-btn"); pencil.type = "button";
        pencil.innerHTML = EDIT_ICON;
        pencil.dataset.tooltip = "Edit";
        const name = () => pencil.setAttribute("aria-label", `Edit "${shown()}"`);
        name();
        pencil.onclick = () => {
          const ta = el("textarea", "learn-edit");
          const before = c.text;
          ta.value = shown(); ta.maxLength = MAX_CHARS; ta.rows = 1;
          ta.setAttribute("aria-label", "What Shiel should remember");
          const grow = () => { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + "px"; };
          let open = true;
          const close = (focus) => {
            if (!open) return;
            open = false;   // replacing the focused field fires blur, which must not close it twice
            words.textContent = shown(); name();
            ta.replaceWith(words);
            tag.hidden = pencil.hidden = false;
            if (focus) pencil.focus();
          };
          ta.addEventListener("input", () => {
            c.text = ta.value.trim() || null;
            c.keep = true; radios[0].firstChild.checked = true;
            grow();
          });
          ta.addEventListener("keydown", (e) => {
            if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); c.text = before; close(true); }
            if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); close(true); }
          });
          ta.addEventListener("blur", () => close(false));
          words.replaceWith(ta);
          tag.hidden = pencil.hidden = true;
          grow(); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
        };
        line.append(tag, pencil);
      }
      const origin = p.payload?.origin;
      if (origin?.label) note.append(el("p", "learn-src", `Imported from ${origin.label}`));
      if (opts.source && !oneSource && p.source_chat) note.append(fromLine(p));
      if (c.error) note.append(el("p", "learn-err", c.error));
      li.append(radios[0], note, radios[1]);
      ul.append(li);
    }

    const foot = el("div", "btn-row learn-acts mc-foot");
    const err = el("p", "learn-err"); err.setAttribute("role", "alert"); err.hidden = true;
    const failed = ps.filter((p) => choices.get(p.id)?.error).length;
    if (failed) { err.textContent = `${failed} ${failed === 1 ? "note wasn't" : "notes weren't"} saved.`; err.hidden = false; }
    const save = el("button", "btn-primary small mc-save", "Save"); save.type = "button";
    save.addEventListener("pointerdown", (e) => e.preventDefault());   // an open edit stays put under the click
    save.onclick = async () => {
      const busy = (on) => { for (const b of box.querySelectorAll("button, input, textarea")) b.disabled = on; box.setAttribute("aria-busy", String(on)); };
      const decisions = ps.map((p) => {
        const c = choice(p);
        return { id: p.id, keep: c.keep, ...(p.kind === "memory" && c.keep && c.text != null && c.text !== p.text ? { text: c.text } : {}) };
      });
      err.hidden = true; busy(true);
      try {
        const r = await window.Api.decideProposals(decisions, opts.chatId);
        const n = ++saves;
        for (const d of r.done) { answered.set(d.id, { status: d.status, kind: d.kind, batch: n, chat: opts.chatId }); drop(d.id); choices.delete(d.id); }
        for (const id of r.gone) { drop(id); choices.delete(id); }
        for (const f of r.failed) { const c = choices.get(f.id); if (c) c.error = f.error; }
        const ids = r.done.map((d) => d.id);
        for (const doc of r.chats) window.appShell?.proposalAnswered?.(doc, ids);
        for (const d of r.done) opts.onDone?.(d, d.status, d.memory);
        box.dataset.key = "";   // rebuilt below with whatever is still waiting
        emit();
        // the pressed button is gone: keep the keyboard here, not back at the top of the page
        queueMicrotask(() => { if (document.activeElement === document.body) document.querySelector(`[data-key="done:${n}"]`)?.focus({ preventScroll: true }); });
      } catch (e) { busy(false); err.textContent = e.message || "Request failed. Try again."; err.hidden = false; }
    };
    foot.append(err, save);
    box.append(foot);
    return box;
  }
  const batchKey = (ps) => "batch:" + ps.map((p) => p.id + (choices.get(p.id)?.error ? "!" : "")).join(",");

  // One plain line for everything a Save answered
  function batchLine(n, rows, opts = {}) {
    const line = el("div", "learn-done");
    line.dataset.key = "done:" + n; line.dataset.state = "approved";
    line.setAttribute("role", "status"); line.tabIndex = -1;
    const said = summary(rows);
    const msg = el("span", null, said);
    line.append(msg);
    if (rows.some((r) => r.status === "approved") && !rows.some((r) => r.usedNow)) {
      offerNow(line, msg, opts.chatId, "Shiel will use these from your next message in this chat.");
    }
    return line;
  }

  // ------------------------------------------------------------ under a reply, and in Settings
  // the suggestions a reply's step made: one for remember/forget, many for review_memories
  // (a schedule step's reminder or routine draws its own card where the step is: routines.js)
  const rowsOf = (st) => (st.name === "schedule" ? [] : st.proposal ? [st.proposal] : st.proposals || []).filter((p) => p?.id && !isRoutine(p));

  // Fills box with the cards for these suggestions ({id, kind, text}), or lines for those answered on this
  // page; nothing for one answered elsewhere. opts: as card's.
  function fill(box, ids, opts = {}) {
    box._learn = { ids, opts };
    update(box);
  }

  // The same for the suggestions the reply m made (its memory steps that were queued).
  function mount(box, m, chat) {
    const ids = [...new Map((m.steps || []).flatMap(rowsOf).map((p) => [p.id, p])).values()];
    box.replaceChildren();
    if (!ids.length) { mounts.delete(box); return; }
    mounts.add(box);
    fill(box, ids, { chatId: chat?.id });
    const unknown = ids.filter((p) => !answered.has(p.id) && !list.some((x) => x.id === p.id) && !asked.has(p.id));
    if (unknown.length || !loaded) { for (const p of unknown) asked.add(p.id); refresh(); }
  }

  function update(box) {
    const { ids, opts } = box._learn || { ids: [], opts: {} };
    const have = new Map([...box.children].map((c) => [c.dataset.key, c]));
    const waiting = [], batches = new Map();
    for (const step of ids) {
      const p = list.find((x) => x.id === step.id), a = answered.get(step.id);
      if (p) waiting.push(p);
      else if (a?.batch) batches.set(a.batch, [...(batches.get(a.batch) || []), a]);
    }
    const together = waiting.length > 0 && (isBatch(waiting) || batches.size > 0);
    const out = [...batches].map(([n, rows]) => have.get("done:" + n) || batchLine(n, rows, opts));
    for (const step of ids) {
      const p = list.find((x) => x.id === step.id), a = answered.get(step.id);
      if (p) { if (!together) out.push(have.get(p.id + ":pending") || card(p, opts)); }
      else if (a && !a.batch) out.push(have.get(step.id + ":" + a.status) || doneLine({ ...step }, a.status, opts));
    }
    if (together) out.push(have.get(batchKey(waiting)) || batch(waiting, opts));
    if (out.length !== box.children.length || out.some((c, i) => c !== box.children[i])) box.replaceChildren(...out);
  }

  // a click on the count itself opens Settings at the waiting notes (settings.js asks takeJump)
  let jump = false;
  document.addEventListener("click", (e) => { if (e.target.closest?.(".learn-badge")) jump = true; }, true);

  addEventListener("focus", () => { if (loaded) refresh(); });
  window.Learning = {
    refresh, card, mount, fill, summary,
    takeJump() { const j = jump; jump = false; return j; },
    jump() { jump = true; },
    get total() { return total; },
    forProfile: (pid) => list.filter((p) => p.profile === pid && p.kind !== "skill" && !isRoutine(p)),
    forRoutines: () => list.filter(isRoutine),   // Settings → Routines
    forAccount: () => list.filter((p) => p.kind === "skill"),
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", () => refresh(), { once: true });
  else refresh();
})();
