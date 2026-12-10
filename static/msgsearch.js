/* Search inside messages, for the Chat sidebar and Code's session list (GET /api/search).
   The page keeps its instant title filter; this adds an "In messages" group under it.

     const ms = MsgSearch.create({ scope: "chat" | "code", input, onChange, enabled? });
     ms.nodes({ accept(result) -> bool, pick(result) })   // DOM nodes for the group, [] when there are none

   From 2 characters, a search starts 250 ms after the last keystroke; a slower, older answer never replaces
   a newer one, and a failure (offline, signed out, no Code access) just leaves the group out. Text from the
   server is only ever put in with textContent, never as HTML. */
(() => {
  const DELAY = 250, MIN = 2;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  // the snippet as text and <mark> nodes, one mark per word of the query
  function highlight(text, query) {
    const words = [...new Set(query.toLowerCase().split(/\s+/).filter(Boolean))].sort((a, b) => b.length - a.length);
    const frag = document.createDocumentFragment();
    if (!words.length) { frag.append(text); return frag; }
    const re = new RegExp(words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
    // one narrow line: start it just before the first hit, so the hit isn't what the ellipsis cuts off
    const first = text.search(re);
    if (first > 12) text = "…" + text.slice(first - 12);
    let at = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(text))) {
      if (!m[0]) { re.lastIndex++; continue; }
      if (m.index > at) frag.append(text.slice(at, m.index));
      frag.append(el("mark", null, m[0]));
      at = m.index + m[0].length;
    }
    if (at < text.length) frag.append(text.slice(at));
    return frag;
  }

  function create({ scope, input, onChange, enabled }) {
    let timer = 0, seq = 0, ctl = null, found = [];
    const query = () => input.value.trim();
    const reset = () => { clearTimeout(timer); seq++; ctl?.abort(); ctl = null; };

    async function run(q, mine) {
      ctl = new AbortController();
      try {
        const r = await window.Api.req("GET", `/api/search?scope=${scope}&limit=20&q=${encodeURIComponent(q)}`, undefined, { signal: ctl.signal });
        if (mine !== seq || query() !== q) return;      // a newer search, or the words changed meanwhile
        found = Array.isArray(r?.results) ? r.results : [];
      } catch {
        if (mine !== seq) return;
        found = [];                                      // offline or not allowed: quietly nothing
      }
      onChange?.();
    }

    input.addEventListener("input", () => {
      reset();
      const q = query();
      if (q.length < MIN || (enabled && !enabled())) {
        if (found.length) { found = []; onChange?.(); }
        return;
      }
      const mine = seq;
      timer = setTimeout(() => run(q, mine), DELAY);
    });

    function nodes({ accept, pick }) {
      const q = query();
      if (q.length < MIN) return [];
      const rows = found.filter((r) => !accept || accept(r));
      if (!rows.length) return [];
      const out = [el("div", "chat-group", "In messages")];
      for (const r of rows) {
        const a = el("a", "msg-hit");
        a.href = (r.kind === "code" ? "#code=" : "#c=") + r.id;
        a.append(el("span", "msg-hit-title", r.title || (r.kind === "code" ? "Session" : "Chat")));
        const snip = el("span", "msg-hit-snippet");
        snip.append(highlight(r.snippet || "", q));
        a.append(snip);
        a.onclick = (e) => {
          if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          pick(r);
        };
        out.push(a);
      }
      return out;
    }
    return { nodes };
  }

  window.MsgSearch = { create };
})();
