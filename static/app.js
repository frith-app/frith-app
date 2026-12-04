(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const els = {
    drawer: $("#drawer"), scrim: $("#scrim"), chatList: $("#chatList"), userLine: $("#userLine"),
    thread: $("#thread"), messages: $("#messages"), empty: $("#empty"),
    form: $("#composer"), input: $("#input"), send: $("#send"), effort: $("#effort"),
    lora: $("#loraToggle"), web: $("#webToggle"), file: $("#fileInput"), attachments: $("#attachments"),
    dot: $("#statusDot"), model: $("#modelName"),
  };
  const STORE = "qwen.chats.v1", SETTINGS = "qwen.settings.v1";
  const coarse = matchMedia("(pointer: coarse)").matches;

  let chats = load(STORE, []);
  let settings = Object.assign({ effort: "high", lora: false, web: true }, load(SETTINGS, {}));
  let current = null;          // chat object
  let pending = [];            // data URLs waiting to be sent
  const followers = new Map();  // assistant message -> follower state
  let loraAvailable = false;

  function load(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
  }
  function saveSettings() { localStorage.setItem(SETTINGS, JSON.stringify(settings)); }
  function saveChats() {
    try { localStorage.setItem(STORE, JSON.stringify(chats)); }
    catch {
      // Out of browser storage: drop images from other chats, then try again.
      for (const c of chats) if (c !== current) for (const m of c.messages) if (m.images?.length) { m.images = []; m.imagesDropped = true; }
      try { localStorage.setItem(STORE, JSON.stringify(chats)); } catch { console.warn("Chat history is too large to save."); }
    }
  }
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);

  // ---------------------------------------------------------------- icons
  const icon = {
    copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    retry: '<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0113.7-5.6L20 8.5M20 4v4.5h-4.5M20 12a8 8 0 01-13.7 5.6L4 15.5M4 20v-4.5h4.5"/></svg>',
    chevron: '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>',
    x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>',
    page: '<svg viewBox="0 0 24 24"><path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4M10 12h5M10 16h5"/></svg>',
    warn: '<svg viewBox="0 0 24 24"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.01"/></svg>',
    trash: '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
  };

  // ---------------------------------------------------------------- server status
  async function refreshConfig() {
    try {
      const r = await fetch("/api/config", { cache: "no-store" });
      const c = await r.json();
      els.dot.className = "status-dot " + (c.online ? "on" : "off");
      els.dot.title = c.online ? "Model is running" : "Model server is not responding";
      els.model.textContent = c.model || "Qwen";
      loraAvailable = !!c.lora_available;
      els.lora.hidden = !loraAvailable;
      els.userLine.textContent = c.user ? `Signed in as ${c.user}` : "";
    } catch {
      els.dot.className = "status-dot off";
    }
  }

  // ---------------------------------------------------------------- chat list
  function renderList() {
    const now = Date.now(), day = 864e5;
    const groups = [["Today", []], ["Previous 7 days", []], ["Older", []]];
    for (const c of [...chats].sort((a, b) => b.updated - a.updated)) {
      const age = now - c.updated;
      groups[age < day ? 0 : age < 7 * day ? 1 : 2][1].push(c);
    }
    els.chatList.innerHTML = "";
    for (const [label, list] of groups) {
      if (!list.length) continue;
      const h = document.createElement("div");
      h.className = "chat-group"; h.textContent = label;
      els.chatList.append(h);
      for (const c of list) {
        const row = document.createElement("div");
        row.className = "chat-item" + (current && c.id === current.id ? " active" : "");
        const a = document.createElement("a");
        a.href = "#c=" + c.id; a.textContent = c.title || "New chat";
        const del = document.createElement("button");
        del.className = "del"; del.type = "button"; del.innerHTML = icon.trash;
        del.setAttribute("aria-label", `Delete chat "${c.title}"`);
        del.onclick = () => deleteChat(c.id);
        row.append(a, del);
        els.chatList.append(row);
      }
    }
  }

  function deleteChat(id) {
    const c = chats.find((x) => x.id === id);
    if (!c || !confirm(`Delete "${c.title}"? This can't be undone.`)) return;
    chats = chats.filter((x) => x.id !== id);
    saveChats();
    if (current?.id === id) newChat(); else renderList();
  }

  function openChat(id) {
    const c = chats.find((x) => x.id === id);
    if (!c) return newChat();
    current = c;
    renderThread(); renderList(); closeDrawer(); updateBusy();
    scrollToBottom(true);
  }

  function newChat() {
    current = null;
    if (location.hash) history.replaceState(null, "", location.pathname);
    renderThread(); renderList(); closeDrawer(); updateBusy();
    els.input.focus({ preventScroll: true });
  }

  // ---------------------------------------------------------------- thread rendering
  function renderThread() {
    els.messages.innerHTML = "";
    const msgs = current?.messages || [];
    els.empty.hidden = msgs.length > 0;
    msgs.forEach((m, i) => els.messages.append(renderMessage(m, i === msgs.length - 1)));
  }

  function renderMessage(m, isLast) {
    const wrap = document.createElement("div");
    wrap.className = "msg " + m.role;
    if (m.role === "user") {
      if (m.images?.length) {
        const imgs = document.createElement("div");
        imgs.className = "imgs";
        for (const src of m.images) { const im = new Image(); im.src = src; im.alt = "Attached image"; imgs.append(im); }
        wrap.append(imgs);
      }
      const b = document.createElement("div");
      b.className = "bubble";
      b.textContent = m.text + (m.imagesDropped ? "\n[images removed to save space]" : "");
      wrap.append(b);
      return wrap;
    }
    fillAssistant(wrap, m, isLast);
    return wrap;
  }

  function fillAssistant(wrap, m, isLast) {
    wrap.innerHTML = "";
    if (m.reasoning) {
      const d = document.createElement("details");
      d.className = "thinking" + (m.thinkingLive ? " live" : "");
      if (m.thinkingOpen) d.open = true;
      d.ontoggle = () => { m.thinkingOpen = d.open; };
      const secs = m.thinkMs ? Math.max(1, Math.round(m.thinkMs / 1000)) : 0;
      const label = m.thinkingLive ? "Thinking" : secs ? `Thought for ${secs}s` : "Thoughts";
      d.innerHTML = `<summary>${icon.chevron}<span>${label}</span></summary>`;
      const t = document.createElement("div");
      t.className = "thoughts"; t.textContent = m.reasoning.trim();
      d.append(t);
      wrap.append(d);
    }
    if (m.steps?.length) wrap.append(renderSteps(m.steps));
    const body = document.createElement("div");
    body.className = "body" + (m.streaming ? " pending" : "");
    body.innerHTML = window.renderMarkdown(m.content || "");
    wrap.append(body);
    if (m.reconnecting) {
      const n = document.createElement("p");
      n.className = "note"; n.textContent = m.reconnecting;
      wrap.append(n);
    }
    if (m.error) {
      const e = document.createElement("p");
      e.className = "error"; e.textContent = m.error;
      wrap.append(e);
    }
    if (!m.streaming) {
      const a = document.createElement("div");
      a.className = "actions";
      if (m.content) a.append(actionBtn(icon.copy, "Copy reply", (btn) => copy(m.content, btn)));
      if (isLast) a.append(actionBtn(icon.retry, "Retry", retry));
      if (m.tps) { const s = document.createElement("span"); s.className = "stat"; s.textContent = `${m.tps.toFixed(0)} tok/s`; a.append(s); }
      if (m.lora) { const t = document.createElement("span"); t.className = "tag"; t.textContent = "Uncensored"; a.append(t); }
      if (m.stopped) { const s = document.createElement("span"); s.className = "stat"; s.textContent = "Stopped"; a.append(s); }
      wrap.append(a);
    }
  }

  const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return u; } };

  function renderSteps(steps) {
    const box = document.createElement("div");
    box.className = "steps";
    for (const st of steps) {
      const d = document.createElement("details");
      d.className = "step" + (st.running ? " live" : "") + (st.ok === false ? " failed" : "");
      const sum = document.createElement("summary");
      const label = document.createElement("span");
      label.className = "step-label";
      if (st.name === "web_search") {
        sum.innerHTML = st.ok === false ? icon.warn : icon.search;
        label.textContent = `${st.running ? "Searching" : "Searched"} “${st.args?.query || ""}”`;
      } else if (st.name === "fetch_url") {
        sum.innerHTML = st.ok === false ? icon.warn : icon.page;
        label.textContent = `${st.running ? "Reading" : "Read"} ${host(st.args?.url || "")}`;
      } else {
        sum.innerHTML = icon.page;
        label.textContent = st.name;
      }
      sum.append(label);
      const meta = document.createElement("span");
      meta.className = "step-meta";
      meta.textContent = st.running ? "" : st.ok === false ? (st.error || "failed") : (st.summary || "");
      sum.append(meta);
      d.append(sum);
      if (st.sources?.length) {
        const ul = document.createElement("ul");
        ul.className = "sources";
        for (const src of st.sources) {
          const li = document.createElement("li");
          const a = document.createElement("a");
          a.href = /^https?:/i.test(src.url) ? src.url : "#";
          a.target = "_blank"; a.rel = "noopener noreferrer";
          a.textContent = src.title || src.url;
          const h = document.createElement("span");
          h.textContent = host(src.url);
          li.append(a, h);
          ul.append(li);
        }
        d.append(ul);
      } else {
        sum.classList.add("bare");
      }
      box.append(d);
    }
    return box;
  }

  function actionBtn(svg, label, fn) {
    const b = document.createElement("button");
    b.type = "button"; b.innerHTML = svg; b.title = label; b.setAttribute("aria-label", label);
    b.onclick = () => fn(b);
    return b;
  }

  async function copy(text, btn) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
    }
    if (btn) {
      const old = btn.innerHTML;
      btn.innerHTML = btn.dataset.copy !== undefined ? "Copied" : icon.check;
      setTimeout(() => { btn.innerHTML = old; }, 1400);
    }
  }

  els.messages.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (b) copy(b.closest(".code").querySelector("code").textContent, b);
  });

  // ---------------------------------------------------------------- scrolling
  let stick = true;
  els.thread.addEventListener("scroll", () => {
    const t = els.thread;
    stick = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
  }, { passive: true });
  function scrollToBottom(force) {
    if (force || stick) els.thread.scrollTop = els.thread.scrollHeight;
  }

  // ---------------------------------------------------------------- sending
  function apiMessages(msgs) {
    const out = [];
    for (const m of msgs) {
      if (m.role === "user") {
        if (m.images?.length) {
          out.push({ role: "user", content: [
            ...m.images.map((url) => ({ type: "image_url", image_url: { url } })),
            { type: "text", text: m.text },
          ] });
        } else out.push({ role: "user", content: m.text });
      } else if (m.content) {
        const a = { role: "assistant", content: m.content };
        if (m.reasoning) a.reasoning_content = m.reasoning;
        out.push(a);
      }
    }
    return out;
  }

  const lastMsg = (chat) => chat?.messages[chat.messages.length - 1];
  const chatBusy = (chat) => { const m = lastMsg(chat); return !!(m && m.role === "assistant" && m.streaming); };

  async function submit() {
    if (chatBusy(current)) { stop(lastMsg(current)); return; }
    const text = els.input.value.trim();
    if (!text && !pending.length) return;
    if (!current) {
      current = { id: uid(), title: (text || "Image").replace(/\s+/g, " ").slice(0, 60), created: Date.now(), updated: Date.now(), messages: [] };
      chats.push(current);
      history.replaceState(null, "", "#c=" + current.id);
    }
    current.messages.push({ role: "user", text, images: pending });
    pending = []; renderAttachments();
    els.input.value = ""; autosize();
    await generate();
  }

  function retry() {
    if (!current || chatBusy(current)) return;
    if (lastMsg(current)?.role === "assistant") current.messages.pop();
    generate();
  }

  function friendly(err) {
    return err.message === "Failed to fetch" || err.message === "Load failed" || err.name === "TypeError"
      ? "Couldn't reach the server. Check your connection and try again."
      : err.message;
  }

  // Starts a reply as a job on the server. The server keeps writing it even if
  // this page closes; follow() streams it and reconnects whenever it can.
  async function generate() {
    const chat = current;
    const msgs = apiMessages(chat.messages);
    const useLora = loraAvailable && settings.lora;
    const m = { role: "assistant", content: "", reasoning: "", streaming: true, lora: useLora, seen: 0 };
    chat.messages.push(m);
    chat.updated = Date.now();
    renderThread(); renderList(); scrollToBottom(true); updateBusy();

    const body = { messages: msgs, reasoning_effort: settings.effort };
    if (settings.effort === "off") Object.assign(body, { temperature: 0.7, top_p: 0.8, presence_penalty: 1.5 });
    if (loraAvailable) body.lora = [{ id: 0, scale: useLora ? 1.0 : 0.0 }];
    body.web = settings.web;

    try {
      const r = await fetch("/api/jobs", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!r.ok) {
        let msg = `The server returned ${r.status}.`;
        try { msg = (await r.json()).error || msg; } catch {}
        throw new Error(msg);
      }
      m.jobId = (await r.json()).id;
      saveChats();
    } catch (err) {
      m.streaming = false; m.error = friendly(err);
      saveChats(); paintMsg(chat, m); updateBusy(); refreshConfig();
      return;
    }
    follow(chat, m);
  }

  function paintMsg(chat, m) {
    if (current !== chat) return;
    const idx = chat.messages.indexOf(m);
    const node = els.messages.children[idx];
    if (!node) return;
    fillAssistant(node, m, idx === chat.messages.length - 1);
    scrollToBottom();
  }

  function apply(m, ev) {
    if (ev.r) { m.reasoning += ev.r; if (!m.content) m.thinkingLive = true; }
    if (ev.c) { m.thinkingLive = false; m.content += ev.c; }
    if (ev.think_ms) { m.thinkMs = ev.think_ms; m.thinkingLive = false; }
    if (ev.tps) m.tps = ev.tps;
    if (ev.tool) { (m.steps ||= []).push({ ...ev.tool, running: true }); m.thinkingLive = false; }
    if (ev.tool_done) {
      const st = (m.steps || []).find((x) => x.id === ev.tool_done.id);
      if (st) Object.assign(st, ev.tool_done, { running: false });
    }
    if (ev.done) {
      m.streaming = false; m.thinkingLive = false;
      if (ev.status === "cancelled") m.stopped = true;
      if (ev.status === "error") m.error = ev.error || "The model stopped with an error.";
    }
  }

  const sleep = (ms, f) => new Promise((res) => { const t = setTimeout(res, ms); f.wake = () => { clearTimeout(t); res(); }; });

  async function follow(chat, m) {
    if (followers.has(m) || !m.jobId) return;
    const f = { stopped: false, fetchCtl: null, wake: null };
    followers.set(m, f);
    let raf = 0, failures = 0, lastSave = Date.now();
    const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paintMsg(chat, m); }); };

    while (m.streaming && !f.stopped) {
      f.fetchCtl = new AbortController();
      try {
        const r = await fetch(`/api/jobs/${m.jobId}/events?from=${m.seen || 0}`, { signal: f.fetchCtl.signal, cache: "no-store" });
        if (r.status === 404) {
          apply(m, { done: true, status: "error", error: "This reply was lost because the server restarted. Retry to write it again." });
          break;
        }
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const reader = r.body.getReader();
        const dec = new TextDecoder();
        let buf = "", id = null;
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          if (failures || m.reconnecting) { failures = 0; m.reconnecting = null; schedule(); }
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n")) >= 0) {
            const line = buf.slice(0, i).trimEnd();
            buf = buf.slice(i + 1);
            if (line.startsWith("id:")) id = parseInt(line.slice(3), 10);
            else if (line.startsWith("data:")) {
              let ev; try { ev = JSON.parse(line.slice(5)); } catch { continue; }
              apply(m, ev);
              m.seen = (id ?? m.seen) + 1;
              schedule();
            }
          }
          if (Date.now() - lastSave > 2000) { saveChats(); lastSave = Date.now(); }
        }
        if (m.streaming) throw new Error("stream ended early");
      } catch (err) {
        if (f.stopped) break;
        if (err.name === "AbortError") continue;  // woken by reconnectAll(): retry now
        failures++;
        m.reconnecting = failures > 3
          ? "Can't reach the server. Still trying — the reply keeps being written on your Mac. If this lasts, reload the page."
          : "Reconnecting…";
        schedule();
        await sleep(Math.min(1000 * 2 ** (failures - 1), 15000), f);
      }
    }
    followers.delete(m);
    if (raf) cancelAnimationFrame(raf);
    m.reconnecting = null;
    delete m.thinkingOpen;
    chat.updated = Date.now();
    saveChats();
    paintMsg(chat, m);
    if (current === chat) updateBusy();
    if (m.error) refreshConfig();
  }

  async function stop(m) {
    const f = followers.get(m);
    try {
      const r = await fetch(`/api/jobs/${m.jobId}/cancel`, { method: "POST" });
      if (r.ok) return;  // the follower receives the "cancelled" event and finishes
    } catch {}
    // Server unreachable: stop following here; the reply may still finish on the server.
    if (f) { f.stopped = true; f.fetchCtl?.abort(); f.wake?.(); }
    m.streaming = false; m.stopped = true;
    saveChats(); paintMsg(current, m); updateBusy();
  }

  // Phones suspend background tabs and drop their connections; reconnect at once on return.
  function reconnectAll() {
    for (const f of followers.values()) { f.fetchCtl?.abort(); f.wake?.(); }
  }
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") reconnectAll(); });
  addEventListener("online", reconnectAll);
  addEventListener("pageshow", (e) => { if (e.persisted) reconnectAll(); });

  function updateBusy() {
    const b = chatBusy(current);
    els.send.classList.toggle("busy", b);
    els.send.setAttribute("aria-label", b ? "Stop" : "Send");
    updateSend();
  }
  function updateSend() {
    els.send.disabled = !chatBusy(current) && !els.input.value.trim() && !pending.length;
  }

  // ---------------------------------------------------------------- composer
  function autosize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, innerHeight * 0.4) + "px";
  }
  els.input.addEventListener("input", () => { autosize(); updateSend(); });
  els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !coarse) { e.preventDefault(); submit(); }
  });
  els.form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });

  els.effort.value = settings.effort;
  els.effort.addEventListener("change", () => { settings.effort = els.effort.value; saveSettings(); });

  const paintWeb = () => els.web.setAttribute("aria-pressed", String(settings.web));
  paintWeb();
  els.web.addEventListener("click", () => { settings.web = !settings.web; saveSettings(); paintWeb(); });

  const paintLora = () => els.lora.setAttribute("aria-pressed", String(settings.lora));
  paintLora();
  els.lora.addEventListener("click", () => { settings.lora = !settings.lora; saveSettings(); paintLora(); });

  // images: downscale on the device before sending
  els.file.addEventListener("change", async () => {
    for (const f of els.file.files) {
      try { pending.push(await downscale(f, 1536)); } catch { console.warn("Couldn't read", f.name); }
    }
    els.file.value = "";
    renderAttachments(); updateSend();
  });
  els.input.addEventListener("paste", async (e) => {
    const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith("image/"));
    if (!files.length) return;
    e.preventDefault();
    for (const f of files) pending.push(await downscale(f, 1536));
    renderAttachments(); updateSend();
  });

  async function downscale(file, max) {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", 0.85);
  }

  function renderAttachments() {
    els.attachments.hidden = !pending.length;
    els.attachments.innerHTML = "";
    pending.forEach((src, i) => {
      const t = document.createElement("div");
      t.className = "thumb";
      const im = new Image(); im.src = src; im.alt = `Attachment ${i + 1}`;
      const x = document.createElement("button");
      x.type = "button"; x.innerHTML = icon.x; x.setAttribute("aria-label", `Remove attachment ${i + 1}`);
      x.onclick = () => { pending.splice(i, 1); renderAttachments(); updateSend(); };
      t.append(im, x);
      els.attachments.append(t);
    });
  }

  // ---------------------------------------------------------------- drawer
  function openDrawer() { els.drawer.classList.add("open"); els.scrim.hidden = false; }
  function closeDrawer() { els.drawer.classList.remove("open"); els.scrim.hidden = true; }
  $("#openDrawer").onclick = openDrawer;
  $("#closeDrawer").onclick = closeDrawer;
  els.scrim.onclick = closeDrawer;
  $("#newChatTop").onclick = newChat;
  $("#newChatSide").onclick = newChat;
  addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  // ---------------------------------------------------------------- routing
  function route() {
    const id = location.hash.match(/^#c=([\w]+)/)?.[1];
    if (id) { if (current?.id !== id) openChat(id); }
    else if (current) newChat();
  }
  addEventListener("hashchange", route);

  // ---------------------------------------------------------------- start
  // drop chats left with no messages
  chats = chats.filter((c) => c.messages?.length);
  for (const c of chats) for (const m of c.messages) {
    delete m.reconnecting;
    if (m.streaming && !m.jobId) { m.streaming = false; m.stopped = true; delete m.thinkingLive; }
  }
  renderList();
  route();
  if (!current) renderThread();
  for (const c of chats) for (const m of c.messages) if (m.streaming && m.jobId) follow(c, m);
  updateBusy();
  refreshConfig();
  setInterval(refreshConfig, 60000);
  autosize(); updateSend();
})();
