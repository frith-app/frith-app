// A short welcome for an account's first visit: a card (not a full page) listing what the app can
// do beyond plain chat. It lists only what this account can use (Unfiltered if it has that profile,
// Code and API keys if the server lets it), and shows once per account: closing it stores
// "welcomed" in the account's settings. window.Welcome.show() opens it again.
(() => {
  "use strict";
  const LOCAL = "frith.welcomed";   // per-browser copy (per account), in case saving to the account fails
  const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ICONS = {
    unlock: svg('<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 017.7-1.5"/>'),
    image: svg('<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M20.5 16l-5-5-8 8"/>'),
    code: svg('<path d="M8.5 8L4.5 12l4 4M15.5 8l4 4-4 4M13.5 5.5l-3 13"/>'),
    import: svg('<path d="M12 4v10M8 10l4 4 4-4"/><path d="M4.5 14v3.5a2 2 0 002 2h11a2 2 0 002-2V14"/>'),
  };

  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") e.className = v;
      else if (k === "html") e.innerHTML = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v);
    }
    for (const kid of kids) if (kid != null && kid !== false) e.append(kid);
    return e;
  }

  // What to list, from /api/config and the account's settings.
  function features(cfg, settings) {
    const list = [];
    const hostLabel = cfg?.host === "server" ? "this server" : "this Mac";
    const ps = Array.isArray(settings.profiles) ? settings.profiles : [];
    const spicy = ps.find((p) => p.lora > 0);
    if (spicy) list.push({
      icon: "unlock", title: "Unfiltered mode",
      text: `Pick ${spicy.name || "Unfiltered"} in the sidebar or next to the message box. Replies come without the usual refusals, web search turns SafeSearch off, and image prompts aren't filtered.`,
      // the sidebar's profile switch does the rest (a new chat if the open one is in another profile)
      actions: [[`Switch to ${spicy.name || "Unfiltered"}`, () => {
        window.appShell?.setMode("chat");
        document.querySelector(`#profileModes [data-id="${CSS.escape(spicy.id)}"]`)?.click();
      }]],
    });
    list.push({
      icon: "image", title: "Image generation",
      text: "Describe an image in the Image tab, or ask for one in chat. Add LoRAs and adjust size and steps in its settings.",
      actions: [["Open Image", () => window.appShell?.setMode("image")]],
    });
    list.push({
      icon: "import", title: "Coming from another app?",
      text: "Import your chats, memories, and skills from Hermes Agent or Open WebUI. Imported memories and skills wait for your review before Frith uses them.",
      actions: [["Import data", () => window.Importer?.open()]],
    });
    if (cfg.code || cfg.api_access) {
      const parts = [], actions = [];
      if (cfg.code) {
        parts.push(`The Code tab runs a coding agent in a project folder on ${hostLabel}: it reads, edits, and runs code, and asks for approval before making changes outside the project.`);
        actions.push(["Open Code", () => window.appShell?.setMode("code")]);
      }
      if (cfg.api_access) {
        parts.push(`${cfg.code ? "You can also connect" : "Connect"} Claude Code, Cursor, Cline, or Qwen Code to this model with your own API key.`);
        actions.push(["Get your API key", () => window.appShell?.openSettings()]);
      }
      list.push({ icon: "code", title: "Coding agents", text: parts.join(" "), actions });
    }
    return list;
  }

  let dlg = null;
  function show(cfg, settings) {
    if (dlg?.open) return;
    dlg?.remove();
    const name = (settings.profile?.name || "").trim();
    const close = () => dlg.close();
    const items = features(cfg || {}, settings || {});
    dlg = h("dialog", { class: "welcome", "aria-labelledby": "welcomeTitle", "aria-describedby": "welcomeLead" },
      ...["light", "dark"].map((t) => h("img", { class: `welcome-mark brand-${t}`, src: `frith-mark-${t}.svg`, alt: "", width: "216", height: "216" })),
      // two-tone: the greeting quiet, the name in ink ("Welcome to Frith" / "Welcome, Sam")
      h("h2", { id: "welcomeTitle", class: "display" },
        h("span", { class: "dim" }, name ? "Welcome," : "Welcome to"), " ", name || "Frith"),
      h("div", { class: "frith-def welcome-def", "aria-label": "Definition of Frith" },
        h("div", { class: "frith-def-head" },
          h("span", { class: "frith-def-word" }, "frith"),
          h("span", { class: "frith-def-phon" }, "/frɪθ/"),
          h("span", { class: "frith-def-pos" }, "noun · Old English")),
        h("p", { class: "frith-def-gloss" }, "Peace, protection, sanctuary.")),
      h("p", { class: "welcome-lead", id: "welcomeLead" },
        `Running ${cfg?.model || "your model"} privately on ${cfg?.host === "server" ? "this server" : "this Mac"}. It can search the web and read attachments. Here is what else it can do:`),
      h("ul", { class: "welcome-list" }, ...items.map((f) => h("li", null,
        h("span", { class: "welcome-ico", html: ICONS[f.icon] }),
        h("div", { class: "welcome-text" },
          h("h3", null, f.title),
          h("p", null, f.text),
          f.actions?.length ? h("div", { class: "welcome-actions" }, ...f.actions.map(([label, run]) =>
            h("button", { type: "button", class: "welcome-link", onclick: () => { close(); run(); } }, label))) : null)))),
      h("div", { class: "welcome-foot" },
        h("button", { type: "button", class: "btn-primary", onclick: close, autofocus: "" }, "Start chatting")));
    // a click on the backdrop (outside the card) closes it, like Escape does
    dlg.addEventListener("click", (e) => { if (e.target === dlg) close(); });
    dlg.addEventListener("close", markSeen, { once: true });
    document.body.append(dlg);
    dlg.showModal();
  }

  let who = "";
  function markSeen() {
    try { localStorage.setItem(LOCAL + ":" + who, "1"); } catch {}
    window.Api.req("PUT", "/api/settings", { welcomed: Date.now() }).catch((e) => console.warn("welcome", e));
  }

  async function start() {
    let cfg, settings;
    try {
      [cfg, settings] = await Promise.all([window.Api.req("GET", "/api/config"), window.Api.req("GET", "/api/settings")]);
    } catch { return; }  // signed out or offline: try again on the next visit
    who = cfg.user || "";
    let seenHere = false;
    try { seenHere = localStorage.getItem(LOCAL + ":" + who) === "1"; } catch {}
    if (settings.welcomed) return;
    // seen in this browser, but saving that to the account failed: save it now rather than show it again
    if (seenHere) { markSeen(); return; }
    show(cfg, settings);
  }

  window.Welcome = {
    async show() {
      const [cfg, settings] = await Promise.all([window.Api.req("GET", "/api/config"), window.Api.req("GET", "/api/settings")]);
      who = cfg.user || "";
      show(cfg, settings);
    },
  };
  start();
})();
