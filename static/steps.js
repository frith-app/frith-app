/* Step groups: a run of tool steps folded into one quiet row ("Ran 3 commands, edited 2 files")
   with a chevron that opens the individual steps. Shared by Chat (web searches, pages read, memory,
   connectors) and Code mode (commands, edits, reads), so both read the same way.

     StepGroup.build(rows, { key, cats, open })  ->  [nodes]

   rows  one per step, in order: { node, cat, running, failed, waiting, what, icon }
           node     the step's own row (a <details class="step">), built by the caller
           cat      the kind of step; it picks the words from `cats`
           what     a few words on what a running step is doing (shown on the right while it runs)
           icon     the step's icon (html), used for the group's icon when the step is first
   cats  { [cat]: (rows, active, alone) => "Ran 3 commands" }, plus `other` for anything unlisted
           rows     the steps of that kind, so a caller can count files rather than steps
           active   one of them is still running (use the -ing form)
           alone    this is the only kind in the group
   open  a Set that remembers which groups the person opened, keyed by `key` (the first step's id)

   A single step is not a group: it comes back as itself. A group with a step waiting on the person
   stays open (and can't be closed) so the question is never hidden. */
(() => {
  const CHEVRON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';

  const make = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many ?? one + "s"}`;

  function build(rows, o) {
    if (rows.length < 2) return rows.map((r) => r.node);
    const by = new Map();
    for (const r of rows) {
      const c = o.cats[r.cat] ? r.cat : "other";
      if (!by.has(c)) by.set(c, []);
      by.get(c).push(r);
    }
    const parts = [];
    for (const [c, rs] of by) {
      const text = o.cats[c](rs, rs.some((r) => r.running), by.size === 1);
      parts.push(parts.length ? text.charAt(0).toLowerCase() + text.slice(1) : text);
    }
    const live = rows.filter((r) => r.running);
    const failed = rows.filter((r) => r.failed).length;
    const forced = rows.some((r) => r.waiting);
    const k = "g:" + o.key;

    const d = make("details", "step step-group" + (live.length ? " live" : "") + (forced ? " waiting" : ""));
    d.open = forced || !!o.open?.has(k);
    d.ontoggle = () => { if (forced) return; if (d.open) o.open?.add(k); else o.open?.delete(k); };
    const sum = make("summary");
    // running: the lit doorway; waiting on you: the first waiting step's own marker; otherwise the first step's icon
    const lead = live.length ? '<span class="door sm live" aria-hidden="true"></span>' : (rows.find((r) => r.waiting) || rows[0]).icon || "";
    sum.innerHTML = lead;
    sum.append(make("span", "step-label" + (live.length ? " live-text" : ""), parts.join(", ")));
    if (failed) sum.append(make("span", "step-fail", `${failed} failed`));
    const chev = make("span", "step-chev"); chev.innerHTML = CHEVRON; chev.setAttribute("aria-hidden", "true");
    sum.append(chev);
    const what = live.length ? live[live.length - 1].what : "";
    if (what) sum.append(make("span", "step-meta", what));
    if (forced) sum.onclick = (e) => e.preventDefault();
    d.append(sum);
    const body = make("div", "step-group-body");
    body.append(...rows.map((r) => r.node));
    d.append(body);
    return [d];
  }

  window.StepGroup = { build, plural };
})();
