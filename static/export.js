// Transcript export (window.Export): one chat or one Code session as a Markdown or JSON file.
//
//   Export.chat(id, "md" | "json")          the chat menu (app.js), one chat selected
//   Export.codeSession(id, "md" | "json")   the session menu (code.js), one session selected
//   Export.icon                             the menu glyph
//   Export.chatMarkdown(doc, meta), Export.codeMarkdown(items, meta)   the formatters, pure
//
// Where the data comes from (no server changes):
//   chat     GET /api/chats/<id> (Api.getChat): the saved chat as the client loads it. JSON is that document as is,
//            wrapped in { format, exported_at, chat }; Markdown follows the version of each message that is shown.
//   Code     CodeView.transcript(id) (code.js): the session's event replay, the same frames the session view is built
//            from. JSON is { format, exported_at, session, state, frames, transcript } with `transcript` the frames
//            folded into turns (user text, assistant text and thinking, tool steps with their commands, diffs and
//            output); Markdown is rendered from that.
// Markdown: a header (title, date, profile or repository, model or agent), then the turns. Thinking and tool steps
// sit in <details>; Code edits are ```diff blocks and commands are ```sh blocks. Downloads are a Blob behind a
// temporary <a download>, the object URL revoked after 10 s (as exportSkill() in connectors.js does).
(() => {
  "use strict";
  if (window.Export) return;

  const toast = (t, o) => window.appShell?.toast?.(t, o);
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19h14"/></svg>';

  // ---------------------------------------------------------------- small helpers
  const pad = (n) => String(n).padStart(2, "0");
  const day = (t) => { const d = new Date(t); return isNaN(d) ? "" : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
  const when = (t) => { const d = new Date(t); return isNaN(d) ? "" : `${day(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  const stamp = (v) => (typeof v === "number" ? (v < 1e12 ? v * 1000 : v) : Date.parse(v)) || 0;   // seconds, ms or ISO

  // a file name that is safe on every OS: letters, digits, dot, dash, underscore; no leading dot; at most 60 characters
  function safeName(title, fallback) {
    let s = String(title || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^\w.\- ]+/g, " ").trim().replace(/\s+/g, "-").replace(/^[.\-]+|[.\-]+$/g, "");
    s = s.slice(0, 60).replace(/[.\-]+$/, "");
    if (!s || /^(con|prn|aux|nul|com\d|lpt\d)$/i.test(s)) s = fallback;
    return s;
  }

  function download(name, text, type) {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const a = document.createElement("a"); a.href = url; a.download = name; a.hidden = true;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  // a code fence longer than any run of backticks inside, so the text can't close it early
  function fence(lang, text) {
    const t = String(text ?? "").replace(/\s+$/, "");
    let n = 3;
    for (const m of t.matchAll(/`+/g)) n = Math.max(n, m[0].length + 1);
    const f = "`".repeat(n);
    return `${f}${lang}\n${t}\n${f}`;
  }
  const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const oneLine = (s, max = 100) => { const t = String(s ?? "").replace(/\s+/g, " ").trim(); return t.length > max ? t.slice(0, max - 1) + "…" : t; };
  // <details> with a plain-text summary; the body is Markdown, set off by blank lines so it renders
  const details = (summary, body) => `<details>\n<summary>${esc(oneLine(summary, 140))}</summary>\n\n${String(body).replace(/\s+$/, "")}\n\n</details>`;
  const humanize = (n) => String(n || "step").replace(/^mcp__/, "").replace(/__/g, " · ").replace(/[_-]+/g, " ").replace(/^./, (c) => c.toUpperCase());

  // ---------------------------------------------------------------- a line diff, for edits (oldText -> newText)
  function lineDiff(a, b) {
    let s = 0;
    while (s < a.length && s < b.length && a[s] === b[s]) s++;
    let ea = a.length, eb = b.length;
    while (ea > s && eb > s && a[ea - 1] === b[eb - 1]) { ea--; eb--; }
    const x = a.slice(s, ea), y = b.slice(s, eb);
    const out = a.slice(0, s).map((t) => [" ", t]);
    if (x.length * y.length > 4e6) {           // too big for the table: a plain replace
      out.push(...x.map((t) => ["-", t]), ...y.map((t) => ["+", t]));
    } else {
      const w = y.length + 1, L = new Uint32Array((x.length + 1) * w);
      for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--)
        L[i * w + j] = x[i] === y[j] ? L[(i + 1) * w + j + 1] + 1 : Math.max(L[(i + 1) * w + j], L[i * w + j + 1]);
      let i = 0, j = 0;
      while (i < x.length && j < y.length) {
        if (x[i] === y[j]) { out.push([" ", x[i]]); i++; j++; }
        else if (L[(i + 1) * w + j] >= L[i * w + j + 1]) out.push(["-", x[i++]]);
        else out.push(["+", y[j++]]);
      }
      while (i < x.length) out.push(["-", x[i++]]);
      while (j < y.length) out.push(["+", y[j++]]);
    }
    out.push(...a.slice(ea).map((t) => [" ", t]));
    return out;
  }
  // unified-diff text for one { path, oldText, newText } entry, with 3 lines of context around each change
  function unifiedFor(d) {
    const path = d.path || "file";
    const rows = lineDiff(d.oldText ? String(d.oldText).split("\n") : [], String(d.newText ?? "").split("\n"));
    const keep = new Array(rows.length).fill(false);
    rows.forEach((r, i) => { if (r[0] !== " ") for (let k = Math.max(0, i - 3); k <= Math.min(rows.length - 1, i + 3); k++) keep[k] = true; });
    const lines = [`--- ${d.oldText ? "a/" + path : "/dev/null"}`, `+++ b/${path}`];
    let i = 0;
    while (i < rows.length) {
      if (!keep[i]) { i++; continue; }
      lines.push("@@");
      for (; i < rows.length && keep[i]; i++) lines.push(rows[i][0] + rows[i][1]);
    }
    return lines.join("\n");
  }

  // ---------------------------------------------------------------- chat
  function profileName(id) {
    const ps = window.Api?.settings?.profiles;
    return (Array.isArray(ps) && ps.find((p) => p.id === id)?.name) || id || "";
  }

  function stepMarkdown(st) {
    const a = st.args && typeof st.args === "object" ? st.args : {};
    const main = a.query ?? a.url ?? a.path ?? a.name ?? a.command ?? Object.values(a).find((v) => typeof v === "string") ?? "";
    const state = st.ok === false ? " (failed)" : "";
    const parts = [];
    if (Object.keys(a).length) parts.push(fence("json", JSON.stringify(a, null, 2)));
    if (st.summary) parts.push(String(st.summary));
    if (st.error) parts.push(`Error: ${st.error}`);
    if (Array.isArray(st.sources) && st.sources.length)
      parts.push(st.sources.map((s) => `- ${typeof s === "string" ? s : (s.title ? `${s.title}: ${s.url || ""}` : s.url || JSON.stringify(s))}`).join("\n"));
    return details(`${humanize(st.name)}${main ? ": " + oneLine(main, 80) : ""}${state}`, parts.join("\n\n") || "No details.");
  }

  function chatMarkdown(doc, meta = {}) {
    const msgs = Array.isArray(doc?.messages) ? doc.messages : [];
    const title = doc?.title || meta.title || "Chat";
    const lastReply = [...msgs].reverse().find((m) => m.role === "assistant" && m.model);
    const model = doc?.model || lastReply?.model || "";
    const head = [`# ${oneLine(title, 200)}`, ""];
    const facts = [
      ["Date", when(stamp(doc?.created) || stamp(doc?.updated) || Date.now())],
      ["Profile", profileName(doc?.profile)],
      ["Model", model],
    ].filter(([, v]) => v);
    for (const [k, v] of facts) head.push(`- ${k}: ${v}`);
    head.push(`- Exported: ${when(Date.now())}, from Shiel`, "", "---", "");
    const out = [...head];
    for (const m of msgs) {
      if (m.role === "user") {
        out.push("## You", "");
        if (m.text) out.push(m.text, "");
        if (m.files?.length) out.push(m.files.map((f) => `- Attached: ${f.name || "file"}`).join("\n"), "");
      } else if (m.role === "assistant") {
        out.push(`## Assistant${m.model && m.model !== model ? ` (${m.model})` : ""}`, "");
        if (m.reasoning?.trim()) {
          const s = m.thinkMs ? `Thought for ${Math.max(1, Math.round(m.thinkMs / 1000))}s` : "Thinking";
          out.push(details(s, m.reasoning.trim()), "");
        }
        for (const st of m.steps || []) out.push(stepMarkdown(st), "");
        if (m.content) out.push(m.content, "");
        if (m.stopped) out.push("_Stopped._", "");
        if (m.error) out.push(`_Stopped with an error: ${m.error}_`, "");
      }
    }
    return out.join("\n").replace(/\n{3,}/g, "\n\n").replace(/\s+$/, "") + "\n";
  }

  async function exportChat(id, fmt) {
    try {
      const doc = await window.Api.getChat(id);
      const title = doc?.title || window.appShell?.chatTitle?.(id) || "Chat";
      const base = `${safeName(title, "chat")}-${day(stamp(doc?.updated) || stamp(doc?.created) || Date.now())}`;
      if (fmt === "json") {
        const clean = JSON.parse(JSON.stringify(doc, (k, v) => (k.startsWith("_") ? undefined : v)));
        download(`${base}.json`, JSON.stringify({ format: "shiel-chat", version: 1, exported_at: new Date().toISOString(), chat: clean }, null, 2) + "\n", "application/json");
        toast(`Exported ${base}.json`);
      } else {
        download(`${base}.md`, chatMarkdown(doc), "text/markdown");
        toast(`Exported ${base}.md`);
      }
    } catch (e) { toast(e?.message || "Couldn't export this chat.", { error: true, ms: 6000 }); }
  }

  // ---------------------------------------------------------------- Code sessions
  // Frames folded into turns: the same rules as code.js apply(), keeping what a reader of the file needs.
  const TOOL_KEYS = ["title", "kind", "name", "status", "command", "path", "description", "blocked", "parent", "agent", "detail"];
  function fold(frames) {
    const items = [], tools = new Map();
    const last = () => items[items.length - 1];
    const closeUser = () => { const l = last(); if (l?.type === "user") delete l.open; };
    const tool = (id, tc) => {
      let t = tools.get(id);
      if (!t) {
        t = { type: "tool", id, title: "", kind: "", status: "pending", content: [] };
        tools.set(id, t);
        const owner = tc?.parent && tc.parent !== id ? tools.get(tc.parent) : null;
        if (owner) (owner.kids ||= []).push(t); else items.push(t);
      }
      if (tc) {
        for (const k of TOOL_KEYS) if (tc[k]) t[k] = tc[k];
        if (Array.isArray(tc.content) && tc.content.length) t.content = tc.content;
        if (Array.isArray(tc.locations) && tc.locations.length) t.locations = tc.locations;
      }
      return t;
    };
    for (const f of frames) {
      switch (f.type) {
        case "reset": items.length = 0; tools.clear(); break;
        case "user_chunk": {
          let l = last();
          if (!(l?.type === "user" && l.open)) { l = { type: "user", text: "", files: [], open: true }; items.push(l); }
          l.text += f.text || "";
          if (f.file) l.files.push({ name: f.file.name || "File", image: !!f.file.image });
          break;
        }
        case "message_chunk": case "thought_chunk": {
          closeUser();
          let l = last();
          if (l?.type !== "assistant") { l = { type: "assistant", text: "", thought: "" }; items.push(l); }
          if (f.type === "message_chunk") l.text += f.text || ""; else l.thought += f.text || "";
          break;
        }
        case "tool": closeUser(); tool(f.id, f); break;
        case "sub_chunk": { const p = tools.get(f.parent); if (p) p.report = (p.report || "") + (f.text || ""); break; }
        case "permission": { const tc = f.tool || {}; const t = tool(tc.id || f.rid, tc); t.perm = { rid: f.rid, diff: f.diff || "", state: "pending" }; break; }
        case "auto_approved": for (const t of tools.values()) if (t.perm?.rid === f.rid) t.perm.state = "auto"; break;
        case "resolved": for (const t of tools.values()) if (t.perm?.rid === f.rid && t.perm.state !== "auto") t.perm.state = f.allowed ? "allowed" : "rejected"; break;
        case "command_output": closeUser(); items.push({ type: "output", command: f.command || "", text: f.text || "" }); break;
        case "notice": closeUser(); items.push({ type: "note", text: f.text || "" }); break;
        case "turn_end":
          for (const t of tools.values()) {
            if (t.perm?.state === "pending") t.perm.state = "ended";
            if (t.status === "pending" || t.status === "in_progress") t.status = "completed";
          }
          if (f.stop_reason && f.stop_reason !== "end_turn" && f.stop_reason !== "cancelled") items.push({ type: "note", text: `Stopped: ${String(f.stop_reason).replace(/_/g, " ")}.` });
          if (f.reason === "error") items.push({ type: "error", text: f.error ? `Stopped with an error: ${f.error}` : "Stopped with an error." });
          break;
        case "session_end": if (f.error) items.push({ type: "error", text: f.error }); break;
      }
    }
    for (const l of items) delete l.open;
    return items;
  }

  const textOf = (content) => (content || []).map((c) => (c.type === "text" ? c.text || "" : "")).filter(Boolean).join("\n");
  const stateNote = (t) => (t.perm?.state === "rejected" ? " (rejected)" : t.status === "failed" ? " (failed)" : "");

  function toolMarkdown(t, depth = 0) {
    const out = [];
    const diffs = (t.content || []).filter((c) => c.type === "diff");
    let out_text = textOf(t.content).replace(/\n\nIf this command created or rewrote a deliverable file[\s\S]*$/, "");
    const p = t.path || t.locations?.[0]?.path || "";
    let summary;
    if (t.kind === "execute" && t.command) {
      summary = `Ran ${oneLine(t.command, 100)}${stateNote(t)}`;
      out.push(fence("sh", t.command));
      if (out_text.trim()) out.push(fence("", out_text));
    } else if (diffs.length) {
      summary = `${t.perm?.state === "rejected" ? "Didn't edit" : "Edited"} ${diffs.map((d) => d.path).filter(Boolean).join(", ") || p || t.title}${stateNote(t)}`;
      out.push(fence("diff", diffs.map(unifiedFor).join("\n")));
    } else {
      summary = `${t.title || humanize(t.name || t.kind)}${stateNote(t)}`;
      if (t.detail) out.push(fence("", t.detail));
      if (p && !t.detail) out.push(`\`${p}\``);
      if (out_text.trim()) out.push(fence("", out_text.length > 6000 ? out_text.slice(0, 6000) + "\n…" : out_text));
    }
    if (t.blocked) out.push(`Blocked: ${t.blocked}`);
    if (t.report) out.push(t.report.trim());
    for (const k of t.kids || []) out.push(toolMarkdown(k, depth + 1));
    return details(summary, out.join("\n\n") || "No details.");
  }

  function codeMarkdown(items, meta = {}) {
    const s = meta.session || {};
    const title = s.title || meta.title || "Code session";
    const repo = meta.repo || s.project || "";
    const out = [`# ${oneLine(title, 200)}`, ""];
    const facts = [
      ["Date", when(stamp(s.createdAt) || stamp(s.updatedAt) || Date.now())],
      ["Repository", repo],
      ["Agent", s.agent || meta.agent || ""],
      ["Model", s.model || meta.model || ""],
    ].filter(([, v]) => v);
    for (const [k, v] of facts) out.push(`- ${k}: ${v}`);
    out.push(`- Exported: ${when(Date.now())}, from Shiel`, "", "---", "");
    for (const it of items) {
      if (it.type === "user") {
        out.push("## You", "", it.text.trim(), "");
        if (it.files?.length) out.push(it.files.map((f) => `- Attached: ${f.name}`).join("\n"), "");
      } else if (it.type === "assistant") {
        out.push("## Assistant", "");
        if (it.thought.trim()) out.push(details("Thinking", it.thought.trim()), "");
        if (it.text.trim()) out.push(it.text.trim(), "");
      } else if (it.type === "tool") out.push(toolMarkdown(it), "");
      else if (it.type === "output") out.push(details(`Ran ${oneLine(it.command || "a command", 100)}`, [it.command ? fence("sh", it.command) : "", it.text ? fence("", it.text) : ""].filter(Boolean).join("\n\n")), "");
      else if (it.type === "note") out.push(`_${it.text}_`, "");
      else if (it.type === "error") out.push(`_${it.text}_`, "");
    }
    return out.join("\n").replace(/\n{3,}/g, "\n\n").replace(/\s+$/, "") + "\n";
  }

  async function exportCodeSession(id, fmt) {
    try {
      if (!window.CodeView?.transcript) throw new Error("Code isn't available here.");
      const { session, state, frames } = await window.CodeView.transcript(id);
      const items = fold(frames);
      if (!items.length) throw new Error("This session has nothing to export yet.");
      const title = session?.title || "Code session";
      const proj = (window.CodeView.snapshot?.().projects || []).find((p) => p.path === session?.project);
      const repo = proj?.repo || proj?.name || String(session?.project || "").split("/").filter(Boolean).pop() || "";
      const base = `${safeName(title, "session")}-${day(stamp(session?.updatedAt) || Date.now())}`;
      if (fmt === "json") {
        const doc = { format: "shiel-code-session", version: 1, exported_at: new Date().toISOString(), session, repository: repo || null, state, transcript: items, frames };
        download(`${base}.json`, JSON.stringify(doc, null, 2) + "\n", "application/json");
        toast(`Exported ${base}.json`);
      } else {
        download(`${base}.md`, codeMarkdown(items, { session, repo, title, agent: state?.agent, model: state?.prefs?.model }), "text/markdown");
        toast(`Exported ${base}.md`);
      }
    } catch (e) { toast(e?.message || "Couldn't export this session.", { error: true, ms: 6000 }); }
  }

  window.Export = { icon: ICON, chat: exportChat, codeSession: exportCodeSession, chatMarkdown, codeMarkdown, foldFrames: fold, safeName, unifiedDiff: unifiedFor };
})();
