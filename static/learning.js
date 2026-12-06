// Suggestions waiting for your OK: notes Frith wants to remember (or forget) when a profile has "Ask me
// before remembering" on, or when one came up while it was reading web pages or apps. Each shows as a
// card under the reply that suggested it (Remember / Edit / Not now) and in the profile's Memory
// settings; a small count on the Settings link says how many are waiting.
(() => {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const MAX_CHARS = 300;

  let list = [];                 // waiting proposals, all profiles: {id, profile, kind, text, flagged, source_chat, source_title, …}
  let total = 0, loaded = false, loading = null;
  const answered = new Map();    // id -> {status: "approved"|"dismissed", kind, usedNow}: answers given on this page
  const asked = new Set();       // ids a reply showed that weren't known yet (fetched once)
  const listeners = new Set();
  const mounts = new Set();      // containers under replies that hold cards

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
    const label = total ? `${total} ${total === 1 ? "note" : "notes"} waiting for your OK` : "";
    if (!total) { b?.remove(); link.removeAttribute("aria-label"); link.removeAttribute("title"); }
    else {
      if (!b) { b = el("span", "learn-badge"); b.setAttribute("aria-hidden", "true"); link.append(b); }
      b.textContent = total > 99 ? "99+" : String(total);
      link.setAttribute("aria-label", `Settings, ${label}`);
      link.title = `${label[0].toUpperCase()}${label.slice(1)}: see Settings, Memory`;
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
    const forget = p.kind === "forget";
    const box = el("div", "learn-card" + (p.flagged ? " flagged" : ""));
    box.dataset.pid = p.id; box.dataset.state = "pending";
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
        ? "This came up while Frith was reading web pages or apps, not from you. Only forget it if you meant to."
        : "This came up while Frith was reading web pages or apps, not from you. Only keep it if it's really about you."));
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
    const fail = (e) => { err.textContent = e.message || "That didn't work. Try again."; err.hidden = false; };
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
      ta.setAttribute("aria-label", "What Frith should remember");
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

  // One plain line where a card was, after it was answered. Approved in a chat: offers to take the
  // memory into this chat now (its next message reads the profile's memory again).
  function doneLine(p, status, opts = {}, focus = false) {
    const forget = p.kind === "forget";
    const line = el("div", "learn-done");
    line.dataset.pid = p.id; line.dataset.state = status;
    line.setAttribute("role", "status"); line.tabIndex = -1;
    const a = answered.get(p.id) || {};
    const msg = el("span", null, status === "dismissed" ? (forget ? "Okay, kept it." : "Okay, not saved.")
      : a.usedNow ? "Frith will use it from your next message in this chat."
      : forget ? "Forgotten. New chats won't see it." : "Saved. Frith will use it in new chats.");
    line.append(msg);
    if (status === "approved" && opts.chatId && !a.usedNow && window.appShell?.useMemoryNow) {
      const now = el("button", "btn-quiet small", "Use in this chat now"); now.type = "button";
      now.onclick = () => {
        window.appShell.useMemoryNow(opts.chatId);
        for (const x of answered.values()) if (x.status === "approved" && x.chat === opts.chatId) x.usedNow = true;
        msg.textContent = "Frith will use it from your next message in this chat.";
        now.remove();
        line.focus();
      };
      line.append(now);
    }
    // the button that was pressed is gone: keep the keyboard here, not back at the top of the page
    if (focus) queueMicrotask(() => { if (line.isConnected && document.activeElement === document.body) line.focus({ preventScroll: true }); });
    return line;
  }

  // ------------------------------------------------------------ under a reply
  // Fills box with a card for each suggestion the reply m made (its remember/forget steps that were
  // queued), or a line if it was answered on this page; nothing once it's been answered elsewhere.
  function mount(box, m, chat) {
    const ids = (m.steps || []).filter((st) => st.proposal?.id).map((st) => st.proposal);
    box._learn = { ids, chatId: chat?.id };
    box.replaceChildren();
    if (!ids.length) { mounts.delete(box); return; }
    mounts.add(box);
    update(box);
    const unknown = ids.filter((p) => !answered.has(p.id) && !list.some((x) => x.id === p.id) && !asked.has(p.id));
    if (unknown.length || !loaded) { for (const p of unknown) asked.add(p.id); refresh(); }
  }

  function wanted(id) {
    if (list.some((x) => x.id === id)) return "pending";
    return answered.get(id)?.status || "none";
  }

  function update(box) {
    const { ids, chatId } = box._learn || { ids: [] };
    const have = new Map([...box.children].map((c) => [Number(c.dataset.pid), c]));
    const out = [];
    for (const step of ids) {
      const state = wanted(step.id), cur = have.get(step.id);
      if (cur && cur.dataset.state === state) { out.push(cur); continue; }
      if (state === "pending") out.push(card(list.find((x) => x.id === step.id), { chatId }));
      else if (state === "approved" || state === "dismissed") out.push(doneLine({ ...step }, state, { chatId }));
      else { const gone = el("span"); gone.hidden = true; gone.dataset.pid = step.id; gone.dataset.state = "none"; out.push(gone); }
    }
    if (out.length !== box.children.length || out.some((c, i) => c !== box.children[i])) box.replaceChildren(...out);
  }

  // a click on the count itself opens Settings at the waiting notes (settings.js asks takeJump)
  let jump = false;
  document.addEventListener("click", (e) => { if (e.target.closest?.(".learn-badge")) jump = true; }, true);

  addEventListener("focus", () => { if (loaded) refresh(); });
  window.Learning = {
    refresh, card, mount,
    takeJump() { const j = jump; jump = false; return j; },
    get total() { return total; },
    forProfile: (pid) => list.filter((p) => p.profile === pid),
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", () => refresh(), { once: true });
  else refresh();
})();
