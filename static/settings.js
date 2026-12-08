// Settings page: saved to the account on the server, so every device gets the same.
(() => {
  "use strict";
  const root = document.getElementById("view-settings");
  let account = "";
  let loraAvailable = false;
  let editing = null;   // id of the profile open in the editor

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const S = () => window.Api.settings;
  const set = (key, patch) => window.Api.setSettings({ [key]: { ...(S()[key] || {}), ...patch } });

  function field(label, hint, control) {
    const f = el("div", "field");
    const id = "set-" + Math.random().toString(36).slice(2, 8);
    control.id = id;
    const l = el("label", "field-label", label); l.htmlFor = id;
    f.append(l);
    if (hint) { const h = el("p", "field-hint", hint); h.id = id + "-hint"; control.setAttribute("aria-describedby", h.id); f.append(h); }
    f.append(control);
    return f;
  }

  function choice(name, options, value, onChange) {
    const g = el("div", "segmented");
    g.setAttribute("role", "radiogroup");
    for (const [v, text] of options) {
      const lab = el("label");
      const r = el("input"); r.type = "radio"; r.name = name; r.value = v; r.checked = v === value;
      r.addEventListener("change", () => r.checked && onChange(v));
      lab.append(r, el("span", null, text));
      g.append(lab);
    }
    return g;
  }

  function sw(label, hint, checked, onChange) {
    const row = el("label", "switch-row");
    const text = el("span", "switch-text");
    text.append(el("span", "field-label", label));
    if (hint) text.append(el("span", "field-hint", hint));
    const input = el("input"); input.type = "checkbox"; input.className = "switch"; input.checked = checked;
    input.setAttribute("role", "switch");
    input.addEventListener("change", () => onChange(input.checked));
    row.append(text, input);
    return row;
  }

  const h2 = (title) => el("h2", "heading", title);
  function section(title, ...children) {
    const s = el("section", "set-section");
    s.append(h2(title), ...children);
    return s;
  }

  // ------------------------------------------------------------ section nav
  // One page per entry. Wide: a rail beside the page. Narrow: two levels, like a phone's Settings app:
  // the menu (the rail drawn as grouped rows) and, after tapping a row, that section alone with a back
  // button to the menu. `page.dataset.level` is "menu" or "page"; CSS decides which one narrow shows.
  // Entries whose section is hidden (Code and Coding agents show only for some accounts) drop out.
  function sectionNav(entries, page, onChange) {
    const nav = el("nav", "set-nav");
    nav.setAttribute("aria-label", "Settings sections");
    const list = el("ul");
    nav.append(list);
    let current = entries[0][2];
    const items = [];
    let lastGroup = null, groupEl = null;
    for (const [group, label, sec, desc] of entries) {
      if (group !== lastGroup) {
        lastGroup = group;
        groupEl = el("li", "set-group"); groupEl.setAttribute("role", "presentation");
        groupEl.append(el("span", "set-group-label", group));
        list.append(groupEl);
        items.push({ groupEl, members: [] });
      }
      const b = el("button"); b.type = "button";
      const text = el("span", "set-text"); text.append(el("span", "set-name", label));
      if (desc) text.append(el("span", "set-desc", desc));   // narrow menu only: what's inside
      b.append(text, el("span", "set-chev"));
      b.addEventListener("click", () => select(sec, true));
      const li = el("li", "set-item"); li.append(b);
      list.append(li);
      const it = { sec, li, b, label };
      items[items.length - 1].members.push(it);
      sec.classList.add("set-page");
    }
    const flat = () => items.flatMap((g) => g.members);
    function select(sec, toPage) {
      if (sec.hidden) sec = flat().find((it) => !it.sec.hidden)?.sec || sec;
      current = sec;
      for (const it of flat()) {
        const on = it.sec === sec;
        it.sec.dataset.current = on ? "true" : "false";
        if (on) it.b.setAttribute("aria-current", "true"); else it.b.removeAttribute("aria-current");
        if (on) onChange?.(it.label);
      }
      if (toPage) { page.dataset.level = "page"; page.scrollTop = 0; }
    }
    nav.select = (sec, toPage = true) => select(sec, toPage);
    nav.current = () => current;
    nav.attach = () => select(current, false);
    function sync() {
      for (const g of items) {
        for (const it of g.members) it.li.hidden = it.sec.hidden;
        const vis = g.members.filter((it) => !it.sec.hidden);   // the card's rounded ends go on the visible rows
        g.members.forEach((it) => { it.li.classList.toggle("first", it === vis[0]); it.li.classList.toggle("last", it === vis[vis.length - 1]); });
        g.groupEl.hidden = g.members.every((it) => it.sec.hidden);
      }
      if (current.hidden) select(current, false);
    }
    const watch = new MutationObserver(sync);
    for (const it of flat()) watch.observe(it.sec, { attributes: true, attributeFilter: ["hidden"] });
    sync();
    return nav;
  }

  // The view draws one tile (.settings), which scrolls. Inside: the section rail (or, narrow, a strip
  // of pills) and a column with a sticky header ("Settings" + the current section) and the sections.
  let builtFrom = 0;   // the settings' save time when the page was built (0: not loaded from the server yet)
  function build() {
    const s = S();
    builtFrom = s._updated || 0;
    root.replaceChildren();
    const page = el("div", "settings");
    page.dataset.level = "menu";
    let pageName = "";   // the open page's name; the open profile group's name replaces it narrow
    const retitle = () => { where.textContent = page.dataset.sub ? page.dataset.subLabel : pageName; };
    page.addEventListener("subchange", retitle);
    page.addEventListener("scroll", () => page.classList.toggle("scrolled", page.scrollTop > 2), { passive: true });   // a hairline under the header
    const narrow = () => page.clientWidth < 44 * parseFloat(getComputedStyle(document.documentElement).fontSize);
    const layout = el("div", "set-layout");
    const col = el("div", "set-col");
    const main = el("div", "set-main");

    const head = el("header", "set-head");
    const back = el("a", "icon-btn set-back");
    back.href = "#"; back.setAttribute("aria-label", "Back to chat"); back.dataset.tooltip = "Back";
    back.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>';
    // narrow, inside a section: back goes up to the menu; otherwise back to the chat
    back.addEventListener("click", (e) => {
      e.preventDefault();
      if (page.dataset.sub && narrow()) { delete page.dataset.sub; page.dispatchEvent(new Event("subchange")); page.scrollTop = 0; }
      else if (page.dataset.level === "page" && narrow()) { page.dataset.level = "menu"; page.scrollTop = 0; nav.querySelector("[aria-current]")?.focus({ preventScroll: true }); }
      else window.nav.back("");
    });
    const h1 = el("h1", "title");
    const root1 = el("span", "set-title-root", "Settings");
    const where = el("span", "set-title-where");   // the open section; shown beside Settings when wide, instead of it when narrow
    h1.append(root1, where);
    const status = el("p", "set-status"); status.setAttribute("role", "status");
    head.append(back, h1, status);
    col.append(head, main);
    main.append(el("p", "set-intro", "Synced across every device signed into your account."));

    // account
    const name = el("input"); name.type = "text"; name.maxLength = 80; name.autocomplete = "given-name";
    name.value = s.profile?.name || "";
    name.addEventListener("input", () => set("profile", { name: name.value }));
    const authBox = el("div", "auth-account"); authBox.hidden = true;
    const profiles = profilesSection();
    profiles.querySelector(".profile-tabs").before(field("Your name", "What Shiel calls you.", name));
    const memoryGraph = memoryGraphSection();
    const codeSec = el("section", "set-section"); codeSec.hidden = true;
    main.append(profiles, memoryGraph, codeSec);

    // defaults
    const effort = el("select");
    for (const [v, t] of [["off", "Off"], ["low", "Low"], ["high", "High"], ["xhigh", "Max"]]) { const o = el("option", null, t); o.value = v; effort.append(o); }
    effort.value = s.defaults?.effort || "high";
    effort.addEventListener("change", () => set("defaults", { effort: effort.value }));
    const agents = agentsSection();
    window.Api.req("GET", "/api/config").then((c) => {
      account = c.user || ""; paintAccount(c.auth_mode);
      if (c.version) { verText.textContent = "Shiel " + c.version; checkUpd.hidden = false; }
      if (c.auth_mode === "builtin") loadAuthAccount(authBox);
      if (c.api_access) agents.load();
      if (c.code) codeSection(codeSec);
      if (c.admin) adminItem.hidden = adminGroup.hidden = false;
      if (loraAvailable !== !!c.lora_available) { loraAvailable = !!c.lora_available; root.querySelectorAll(".adapter-row").forEach((r) => { r.hidden = !loraAvailable; }); }
    }).catch(() => {});
    const MID_DESC = {
      queue: "Add your message to the queue above the composer and send it automatically when the current reply finishes.",
      steer: "Send at the next safe step: lets a running tool finish, stops extra steps or streaming, and continues with your message.",
      interrupt: "Stop the current reply immediately and send your new message right away.",
    };
    const midMode = ["queue", "steer", "interrupt"].includes(s.defaults?.midSession) ? s.defaults.midSession : "queue";
    const midHint = el("p", "field-hint", MID_DESC[midMode]);
    const midChoice = choice("midSession", [["queue", "Queue"], ["steer", "Steer"], ["interrupt", "Interrupt"]], midMode, (v) => {
      midHint.textContent = MID_DESC[v] || MID_DESC.queue;
      set("defaults", { midSession: v });
    });
    const midField = labelled("When sending while replying", midChoice);
    midField.insertBefore(midHint, midChoice);
    const isMac = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");
    const modKey = isMac ? "⌘" : "Ctrl+";
    const altKey = isMac ? "⌥" : "Alt+";
    const midShortcuts = el("p", "field-hint",
      `Shortcuts while replying: Enter follows the mode above · ${altKey}Enter queues · Shift+${altKey}Enter steers · ${modKey}Enter interrupts and sends now · ↑ edits the last queued message · Esc stops the reply.`);
    const replies = section("Replies",
      field("Thinking", "How long Shiel thinks before answering. You can also change this next to the message box.", effort),
      sw("Web search", "Search the web, read pages, and show photos and videos.", s.defaults?.web !== false, (v) => set("defaults", { web: v })),
      el("h3", null, "Mid-session messaging"),
      midField,
      sw("Hold queue when stopped", "Keep queued messages waiting if you stop a reply early instead of sending the next one right away.", s.defaults?.pauseQueueOnStop !== false, (v) => set("defaults", { pauseQueueOnStop: v })),
      sw("Up arrow edits queue", "Pressing the up arrow in an empty message box pulls the last queued message back to edit.", s.defaults?.upArrowEditsQueue !== false, (v) => set("defaults", { upArrowEditsQueue: v })),
      midShortcuts);
    const notes = notificationsSection();
    const openCx = el("button", "btn-quiet", "Open Connectors");
    openCx.type = "button";
    openCx.addEventListener("click", () => window.Connectors?.open());
    const cxRow = el("div", "btn-row"); cxRow.append(openCx);
    const connectorsSec = section("Connectors",
      el("p", "field-hint", "Apps, skills, and plugins Shiel can use in your chats. Private to your account — type / in the message box to use one."),
      cxRow);
    connectorsSec.append(skillsWaiting());
    main.append(replies, connectorsSec, notes);

    // appearance
    const d = s.display || {};
    const appearance = section("Appearance",
      labelled("Theme", choice("theme", [["system", "Match device"], ["light", "Light"], ["dark", "Dark"]], d.theme || "system", (v) => set("display", { theme: v }))),
      labelled("Reply text size", choice("size", [["xs", "Compact"], ["s", "Small"], ["m", "Medium"], ["l", "Large"]], d.size || "m", (v) => set("display", { size: v }))),
      sw("Enter sends", "On a keyboard, Enter sends and Shift-Enter starts a new line.", d.enterSends !== false, (v) => set("display", { enterSends: v })),
      sw("Show technical details", "Show generation speed (tokens/sec) below each reply.", d.techDetails === true, (v) => set("display", { techDetails: v })));
    main.append(appearance, agents);

    // data
    const exp = el("a", "btn-quiet", "Download all chats");
    exp.href = "/api/export"; exp.setAttribute("download", "");
    const del = el("button", "btn-danger", "Delete all chats");
    del.type = "button";
    del.addEventListener("click", async () => {
      if (!await Dialog.confirm("Delete every chat on every device? This can't be undone.", { ok: "Delete", danger: true })) return;
      del.disabled = true;
      try { await window.ChatApp.deleteAll(); window.appShell.toast("Deleted all chats."); }
      catch (e) { window.appShell.toast(e.message, { error: true }); }
      finally { del.disabled = false; }
    });
    const acct = el("p", "field-hint account-line");
    const ver = el("p", "field-hint app-version", "");
    const verText = el("span"), updState = el("span", "update-state");
    // asks GitHub (through the server) only when pressed; nothing checks on its own
    const checkUpd = el("button", "link check-updates", "Check for updates");
    checkUpd.type = "button"; checkUpd.hidden = true;
    checkUpd.addEventListener("click", async () => {
      checkUpd.disabled = true; updState.textContent = "Checking…";
      try {
        const r = await window.Api.req("GET", "/api/update-check");
        updState.textContent = "";
        if (r.error) updState.textContent = r.error;
        else if (r.update_available && r.latest) {
          updState.append("Shiel " + r.latest + " is available — run ", el("code", null, "shiel update"));
          if (r.url) {
            const a = el("a", null, "Release notes"); a.href = r.url; a.target = "_blank"; a.rel = "noopener noreferrer";
            updState.append(" · ", a);
          }
        } else updState.textContent = "Up to date";
      } catch (e) { updState.textContent = e.message || "Couldn't check for updates."; }
      finally { checkUpd.disabled = false; }
    });
    ver.append(verText, " ", checkUpd, " ", updState);
    const row = el("div", "btn-row"); row.append(exp, del);
    const image = imageSection();
    const vault = vaultSection();
    const importSec = window.Importer ? window.Importer.section() : el("section");
    main.append(importSec);
    const data = section("Data", el("p", "field-hint", "Chats, settings, and attachments are stored on this server under your account."), row, acct);
    data.append(authBox);
    data.append(ver);
    main.append(image, vault, data);

    const nav = sectionNav([
      ["Account", "Profiles", profiles, "Your name, plus each profile's instructions, knowledge and memory"], ["Account", "Memory graph", memoryGraph, "Everything Shiel remembers, drawn as a graph, coloured by profile"], ["Account", "Notifications", notes, "Which events alert you, in the app or on this device"],
      ["Shiel", "Replies", replies, "Thinking level, web search, and mid-session queue"], ["Shiel", "Appearance", appearance, "Theme, text size, Enter to send, technical details"], ["Shiel", "Connectors", connectorsSec, "Apps, skills and plugins Shiel can use"], ["Shiel", "Image", image, "Civitai key for downloading LoRAs"],
      ["Developer", "Code", codeSec, "Project folders, GitHub repos and plugins"], ["Developer", "Coding agents", agents, "An API key to use Shiel from other coding tools"],
      ["Data", "Obsidian Vault", vault, "Connect a vault or create a private one on the Shiel host"],
      ["Data", "Import", importSec, "Bring chats over from another app"], ["Data", "Data", data, "Download or delete your chats, sign-in details and the app version"]],
    page, (label) => { pageName = label; delete page.dataset.sub; retitle(); });
    // admins get a link out to the dashboard at the end of the menu
    const adminGroup = el("li", "set-group"); adminGroup.setAttribute("role", "presentation"); adminGroup.hidden = true;
    const adminItem = el("li", "set-item first last"); adminItem.hidden = true;
    const adminLink = el("a", "set-link", "Admin dashboard");
    adminLink.href = "/admin"; adminLink.target = "_blank"; adminLink.rel = "noopener";
    adminLink.append(el("span", "set-ext"));
    adminItem.append(adminLink);
    nav.querySelector("ul").append(adminGroup, adminItem);
    layout.append(nav, col);
    page.append(layout);
    root.append(page);
    root.__nav = nav;
    nav.attach();
    function paintAccount(mode) {
      acct.textContent = account
        ? `Signed in as ${account}.`
        : (mode === "local" || !mode ? "Local mode (authentication is off)." : "");
    }
    paintAccount();

    statusEl = status;
  }

  function vaultSection() {
    const status = el("p", "field-hint", "Loading vault settings…");
    status.setAttribute("role", "status");
    const form = el("form", "vault-form");
    form.hidden = true;
    const mode = el("select");
    const create = el("option", null, "Create a private vault"); create.value = "managed";
    const connect = el("option", null, "Connect an existing vault"); connect.value = "existing";
    mode.append(create, connect);
    const path = el("input"); path.type = "text"; path.maxLength = 4096;
    const folders = el("textarea"); folders.rows = 3; folders.maxLength = 32000;
    const instructions = el("input"); instructions.type = "text"; instructions.maxLength = 1024;
    const modeField = field("Vault setup", "Shiel copies your existing memories to the vault you choose.", mode);
    const pathField = field("Vault folder on the Shiel host", "Use this folder when opening the vault in Obsidian.", path);
    const folderField = field("Read folders", "Enter one vault-relative folder per line. Use a single dot for the whole vault. Leave blank to read the active profile’s saved notes only.", folders);
    const noteField = field("Instructions note", "Optional Markdown path inside a read folder, such as Instructions.md. Applies to every profile.", instructions);
    const pathRow = el("div", "browse-row");
    path.replaceWith(pathRow);
    const pathBrowse = window.Browse.attach(path, { kind: "folder", title: "Choose your Obsidian vault folder" });
    pathRow.append(path, pathBrowse);
    const row = el("div", "btn-row");
    const save = el("button", "btn-primary"); save.type = "submit";
    row.append(save);
    form.append(modeField, pathField, folderField, noteField, row);
    const sec = section("Obsidian Vault", status, form);
    let state;

    function paintMode() {
      const existing = mode.value === "existing";
      pathField.hidden = !existing && !state.connection;
      folderField.hidden = !existing;
      noteField.hidden = !existing && !state.connection;
      save.textContent = state.connection ? "Save vault settings" : existing ? "Connect vault" : "Create private vault";
    }

    function show(result) {
      state = result;
      const c = result.connection;
      connect.disabled = !(result.local_path || result.host_path || c?.mode === "existing");
      mode.value = c?.mode || "managed";
      modeField.hidden = !!c;
      path.value = c?.path || result.host_path || "";
      path.readOnly = !!c || !result.local_path;
      pathBrowse.disabled = path.readOnly;
      folders.value = (c?.folders || []).join("\n");
      instructions.value = c?.instructions || "";
      status.textContent = result.issue || (c ? "Vault connected. Shiel saves new notes and memories in the Shiel folder."
        : connect.disabled ? "Create a private vault, or ask the host operator to make an existing vault available."
          : "Create a private vault or connect a vault already on the Shiel host.");
      form.hidden = false;
      paintMode();
    }

    mode.onchange = paintMode;
    form.onsubmit = async (event) => {
      event.preventDefault();
      save.disabled = true;
      try {
        const result = await window.Api.req("POST", "/api/vault", {
          mode: mode.value, path: path.value.trim(), folders: folders.value.split("\n").map((line) => line.trim()).filter(Boolean),
          instructions: instructions.value.trim(),
        });
        show(result);
      } catch (e) { status.textContent = e.message || "Couldn't save the vault settings."; }
      finally { save.disabled = false; }
    };
    window.Api.req("GET", "/api/vault").then(show, (e) => { status.textContent = e.message || "Couldn't load the vault settings."; });
    return sec;
  }

  // ---------------------------------------------------------------- built-in auth controls (Settings -> Account)
  async function loadAuthAccount(host) {
    let me;
    try { me = await window.Api.req("GET", "/api/auth/me"); }
    catch { return; }
    host.hidden = false;
    const toast = (m, o) => window.appShell?.toast ? window.appShell.toast(m, o) : null;
    const fmtAgo = (t) => {
      if (!t) return "—";
      const s = Math.max(0, Date.now() / 1000 - t);
      if (s < 60) return "just now";
      if (s < 3600) return `${Math.round(s / 60)} min ago`;
      if (s < 86400) return `${Math.round(s / 3600)} h ago`;
      return `${Math.round(s / 86400)} d ago`;
    };

    const signoutRow = el("div", "auth-row");
    const who = el("div", "auth-meta");
    who.append(el("span", "field-label", "Signed in as"), el("span", "field-hint", me.user.email));
    const outBtn = el("button", "btn-quiet", "Sign out");
    outBtn.type = "button";
    outBtn.addEventListener("click", async () => {
      outBtn.disabled = true;
      try {
        await window.Api.req("POST", "/api/auth/logout", {});
        location.href = "/login";
      } catch (e) { toast(e.message, { error: true }); outBtn.disabled = false; }
    });
    signoutRow.append(who, outBtn);

    // Password change / set
    const pwBlock = el("div", "auth-sub");
    const pwHead = el("div", "auth-row");
    const pwMeta = el("div", "auth-meta");
    pwMeta.append(
      el("span", "field-label", "Password"),
      el("span", "field-hint", me.user.has_password ? "Used to sign in directly without SSO." : "Not set. Add one if you want to sign in without SSO."),
    );
    const pwToggle = el("button", "btn-quiet small", me.user.has_password ? "Change password" : "Set a password");
    pwToggle.type = "button";
    pwHead.append(pwMeta, pwToggle);

    const pwForm = el("form", "auth-pw-form"); pwForm.hidden = true;
    const curIn = el("input", "input"); curIn.type = "password"; curIn.autocomplete = "current-password"; curIn.placeholder = "Current password";
    const newIn = el("input", "input"); newIn.type = "password"; newIn.autocomplete = "new-password"; newIn.placeholder = "New password (at least 10 characters)"; newIn.minLength = 10; newIn.required = true;
    const repIn = el("input", "input"); repIn.type = "password"; repIn.autocomplete = "new-password"; repIn.placeholder = "Confirm new password"; repIn.minLength = 10; repIn.required = true;
    if (me.user.has_password) pwForm.append(curIn);
    pwForm.append(newIn, repIn);
    const pwSave = el("button", "btn-primary small", "Save password"); pwSave.type = "submit";
    const pwCancel = el("button", "btn-quiet small", "Cancel"); pwCancel.type = "button";
    pwCancel.addEventListener("click", () => { pwForm.hidden = true; pwForm.reset(); });
    const pwBtns = el("div", "btn-row"); pwBtns.append(pwSave, pwCancel);
    pwForm.append(pwBtns);
    pwToggle.addEventListener("click", () => { pwForm.hidden = !pwForm.hidden; if (!pwForm.hidden) (me.user.has_password ? curIn : newIn).focus(); });
    pwForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (newIn.value !== repIn.value) { toast("Passwords don't match.", { error: true }); return; }
      pwSave.disabled = true;
      try {
        await window.Api.req("POST", "/api/auth/password", {
          current_password: me.user.has_password ? curIn.value : "",
          new_password: newIn.value,
        });
        toast("Password saved. Other devices were signed out.");
        await loadAuthAccount(host);
      } catch (err) { toast(err.message, { error: true }); pwSave.disabled = false; }
    });
    pwBlock.append(pwHead, pwForm);

    const children = [signoutRow, pwBlock];

    // Connected SSO accounts
    const linked = new Map((me.identities || []).map((i) => [i.provider, i]));
    const allPids = [...new Set([...(me.providers || []).map((p) => p.id), ...linked.keys()])];
    if (allPids.length) {
      const ssoBlock = el("div", "auth-sub");
      ssoBlock.append(el("span", "field-label", "Connected sign-in accounts"));
      const pNames = new Map((me.providers || []).map((p) => [p.id, p.name]));
      const enabledSet = new Set((me.providers || []).map((p) => p.id));
      for (const pid of allPids) {
        const id = linked.get(pid);
        const pname = id?.name || pNames.get(pid) || pid;
        const row = el("div", "auth-row");
        const meta = el("div", "auth-meta");
        meta.append(
          el("span", "auth-item-title", pname),
          el("span", "field-hint", id ? (id.username ? `@${id.username}` + (id.email ? ` · ${id.email}` : "") : (id.email || "Linked")) : "Not linked"),
        );
        if (id) {
          const btn = el("button", "btn-quiet small", "Unlink");
          btn.type = "button";
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await window.Api.req("DELETE", `/api/auth/identities/${encodeURIComponent(pid)}`);
              toast(`Unlinked ${pname}.`);
              await loadAuthAccount(host);
            } catch (err) { toast(err.message, { error: true }); btn.disabled = false; }
          });
          row.append(meta, btn);
        } else if (enabledSet.has(pid)) {
          const a = el("a", "btn-quiet small", `Link ${pname}`);
          a.href = `/auth/sso/${encodeURIComponent(pid)}?action=link`;
          row.append(meta, a);
        }
        ssoBlock.append(row);
      }
      children.push(ssoBlock);
    }

    // Active sessions
    const sessBlock = el("div", "auth-sub");
    const sessHead = el("div", "auth-row");
    sessHead.append(el("span", "field-label", `Active sessions (${(me.sessions || []).length})`));
    if ((me.sessions || []).length > 1) {
      const revOthers = el("button", "btn-quiet small", "Sign out other devices");
      revOthers.type = "button";
      revOthers.addEventListener("click", async () => {
        revOthers.disabled = true;
        try {
          await window.Api.req("POST", "/api/auth/sessions/revoke-others", {});
          toast("Signed out other devices.");
          await loadAuthAccount(host);
        } catch (err) { toast(err.message, { error: true }); revOthers.disabled = false; }
      });
      sessHead.append(revOthers);
    }
    sessBlock.append(sessHead);
    for (const s of me.sessions || []) {
      const row = el("div", "auth-row");
      const meta = el("div", "auth-meta");
      const top = el("div", "auth-sess-top");
      top.append(el("span", "auth-item-title", s.device || "Browser"));
      if (s.current) top.append(el("span", "tag ok", "This device"));
      const detail = [s.ip, `last seen ${fmtAgo(s.last_seen)}`].filter(Boolean).join(" · ");
      meta.append(top, el("span", "field-hint", detail));
      const rev = el("button", "btn-quiet small", "Sign out");
      rev.type = "button";
      rev.addEventListener("click", async () => {
        rev.disabled = true;
        try {
          const r = await window.Api.req("DELETE", `/api/auth/sessions/${encodeURIComponent(s.id)}`);
          if (r.self) { location.href = "/login"; return; }
          toast("Session signed out.");
          await loadAuthAccount(host);
        } catch (err) { toast(err.message, { error: true }); rev.disabled = false; }
      });
      row.append(meta, rev);
      sessBlock.append(row);
    }
    children.push(sessBlock);

    host.replaceChildren(...children);
  }
  let statusEl = null;
  window.Api.onSettings((cur, st) => {
    if (!statusEl) return;
    // opened before the account's settings had loaded (a fresh browser landing on #settings):
    // build again once they arrive, unless something was already changed here
    if (!builtFrom && cur._updated && !root.hidden && st.state === "idle") {
      const lvl = root.querySelector(".settings")?.dataset.level;
      build(); if (lvl) root.querySelector(".settings").dataset.level = lvl;
      return;
    }
    statusEl.textContent = st.state === "saving" ? "Saving…" : st.state === "saved" ? "Saved" : st.state === "error" ? `Not saved: ${st.msg}` : "";
    statusEl.classList.toggle("error", st.state === "error");
  });

  // Imported skills and commands wait here (account-wide, not per profile) until the person adds them.
  function skillsWaiting() {
    const waiting = el("div", "mem-waiting cx-waiting");
    const head = el("h3", "mem-waiting-head");
    const ul = el("ul", "mem-waiting-list");
    waiting.append(head, ul);
    function paint() {
      const ps = window.Learning?.forAccount() || [];
      const ids = new Set(ps.map((x) => String(x.id)));
      const kept = [...ul.children].filter((li) => ids.has(li.dataset.pid) || li.querySelector(".learn-done"));
      const have = new Set(kept.map((li) => li.dataset.pid));
      waiting.hidden = !ps.length && !kept.length;
      head.textContent = ps.length ? `Pending skills (${ps.length})` : "No pending skills.";
      ul.replaceChildren(...kept, ...ps.filter((x) => !have.has(String(x.id))).map((x) => {
        const li = el("li"); li.dataset.pid = String(x.id);
        li.append(window.Learning.card(x));
        return li;
      }));
    }
    const off = window.Learning?.on(() => { if (!waiting.isConnected) { off?.(); return; } paint(); });
    paint();
    return waiting;
  }

  // ------------------------------------------------------------ notifications
  // Per device: each browser or Home Screen app subscribes on its own (static/notify.js).
  function notificationsSection() {
    const P = window.Push;
    const sec = el("section", "set-section");
    const state = el("p", "notify-state");
    const steps = el("ol", "notify-steps");
    const btns = el("div", "btn-row");
    const toggle = el("button", "btn-primary"); toggle.type = "button";
    const test = el("button", "btn-quiet", "Send a test"); test.type = "button";
    btns.append(toggle, test);
    // what notifies you, per event: a card in the app, a system notification while you're away, both
    const hasCode = document.querySelector('.modes [data-mode="code"]')?.hidden === false;
    const EVENTS = [
      ["waiting", "Approval requests", "A Code session requests permission to run a command, edit a file, or install a package.", hasCode],
      ["chat", "Chat replies", "A reply finished while you were in another chat or away.", true],
      ["code", "Code tasks", "A Code session finished its turn.", hasCode],
      ["image", "Images", "Your images are ready.", true],
    ].filter((e) => e[3]);
    const all0 = P?.allPrefs?.() || { inapp: {}, system: {} };
    const grid = el("table", "notify-grid");
    const head = el("tr");
    head.append(el("th", null, "Notify me about"), el("th", null, "In app"), el("th", null, "System"));
    for (const th of head.children) th.scope = "col";
    grid.append(el("thead"));
    grid.firstChild.append(head);
    const body = el("tbody");
    const systemSwitches = [];
    const swCell = (channel, key, label) => {
      const td = el("td");
      const input = el("input"); input.type = "checkbox"; input.className = "switch"; input.setAttribute("role", "switch");
      input.checked = all0[channel]?.[key] !== false;
      input.setAttribute("aria-label", `${label}: ${channel === "inapp" ? "in the app" : "system notification"}`);
      input.addEventListener("change", async () => {
        try { await P.setPref(channel, key, input.checked); }
        catch (e) { input.checked = !input.checked; window.appShell.toast(e.message, { error: true }); }
      });
      if (channel === "system") systemSwitches.push(input);
      td.append(input);
      return td;
    };
    for (const [key, label, hint] of EVENTS) {
      const tr = el("tr");
      const name = el("td", "notify-event");
      name.append(el("span", "field-label", label), el("span", "field-hint", hint));
      tr.append(name, swCell("inapp", key, label), swCell("system", key, label));
      body.append(tr);
    }
    grid.append(body);
    const gridNote = el("p", "field-hint");
    sec.append(h2("Notifications"),
      el("p", "field-hint", "In-app banners show pending approvals and finished tasks. System notifications reach this device even when the app is closed. Configured per device."),
      state, steps, btns, grid, gridNote);

    let isOn = false;   // known before a click: Safari asks for permission only straight from the tap
    function stepsFor(lines) {
      steps.replaceChildren(...lines.map((t) => el("li", null, t)));
      steps.hidden = !lines.length; steps.classList.toggle("single", lines.length === 1);
    }
    function systemColumn(on, why) {
      for (const i of systemSwitches) i.disabled = !on;
      gridNote.textContent = on ? "" : why;
      gridNote.hidden = on;
    }
    async function paint() {
      stepsFor([]);
      test.hidden = true; toggle.hidden = false; toggle.disabled = false;
      systemColumn(false, "Turn on system notifications above to choose which ones this device gets.");
      if (!P || (!P.supported && !P.needsInstall)) {
        state.textContent = "This browser can't show notifications from websites."; state.dataset.state = "off";
        systemColumn(false, "System notifications aren't available in this browser.");
        toggle.hidden = true; return;
      }
      if (P.needsInstall) {
        state.textContent = "On iPhone and iPad, notifications work in the Shiel app on your Home Screen (iOS 16.4 or later)."; state.dataset.state = "attention";
        stepsFor(["In Safari, tap the Share button.", "Choose Add to Home Screen, then Add.",
          "Open Shiel from your Home Screen and come back here to turn notifications on."]);
        systemColumn(false, "System notifications need the Home Screen app.");
        toggle.hidden = true; return;
      }
      const st = await P.status();
      if (st.permission === "denied") {
        state.textContent = "Notifications are blocked for this site."; state.dataset.state = "attention";
        stepsFor([P.isIOS ? "Open the Settings app, then Notifications, then Shiel, and allow notifications."
          : "Allow notifications for this site in your browser's site settings, then reload the page."]);
        systemColumn(false, "System notifications are blocked for this site.");
        toggle.hidden = true; return;
      }
      isOn = st.on;
      state.textContent = st.on ? "System notifications are on for this device." : "System notifications are off for this device.";
      state.dataset.state = st.on ? "on" : "off";
      toggle.textContent = st.on ? "Turn off" : "Turn on notifications";
      toggle.className = st.on ? "btn-quiet" : "btn-primary";
      test.hidden = !st.on;
      systemColumn(st.on, "Turn on system notifications above to choose which ones this device gets.");
    }
    toggle.addEventListener("click", async () => {
      toggle.disabled = true;
      try {
        if (isOn) { await P.disable(); window.appShell.toast("Notifications are off for this device."); }
        else { await P.enable(); window.appShell.toast("Notifications are on for this device."); }
      } catch (e) { window.appShell.toast(e.message, { error: true, ms: 7000 }); }
      paint();
    });
    test.addEventListener("click", async () => {
      test.disabled = true;
      try { await P.test(); window.appShell.toast("Sent. It can take a few seconds to arrive."); }
      catch (e) { window.appShell.toast(e.message, { error: true }); }
      finally { test.disabled = false; }
    });
    paint();
    return sec;
  }

  // ------------------------------------------------------------ coding agents
  // Shown only to accounts the server lets use the model API (/api/config says api_access): admins in
  // api_key_viewers see the shared key, accounts in api_users a key of their own that they can replace.
  async function copy(text, done) {
    try { await navigator.clipboard.writeText(text); window.appShell.toast(done); }
    catch { window.appShell.toast("Couldn't copy. Show the value, then select and copy it.", { error: true }); }
  }

  function copyField(label, hint, value, secret = false) {
    const f = el("div", "field");
    f.append(el("span", "field-label", label));
    if (hint) f.append(el("p", "field-hint", hint));
    const row = el("div", "copy-row");
    const v = el("code", "copy-value");
    let shown = !secret;
    const paint = () => { v.textContent = shown ? value : "•".repeat(24); v.classList.toggle("masked", !shown); };
    paint();
    row.append(v);
    if (secret) {
      const t = el("button", "btn-quiet", "Show"); t.type = "button"; t.setAttribute("aria-pressed", "false");
      t.setAttribute("aria-label", `Show ${label.toLowerCase()}`);
      t.onclick = () => { shown = !shown; paint(); t.textContent = shown ? "Hide" : "Show"; t.setAttribute("aria-pressed", String(shown)); };
      row.append(t);
    }
    const c = el("button", "btn-quiet", "Copy"); c.type = "button"; c.setAttribute("aria-label", `Copy ${label.toLowerCase()}`);
    c.onclick = () => copy(value, `Copied ${label.toLowerCase()}.`);
    row.append(c);
    f.append(row);
    return f;
  }

  function agentsSection() {
    const sec = el("section", "set-section");
    sec.hidden = true;
    const body = el("div", "agent-fields");
    const intro = el("p", "field-hint", "Use the model from Claude Code, Cursor, and other coding tools. Private to your account. Anyone with this key can use the model, so keep it secret.");
    sec.append(h2("Coding agents"), intro, body);
    let loaded = false;
    sec.load = async () => {
      if (loaded) return;
      loaded = true; sec.hidden = false;
      body.replaceChildren(el("p", "field-hint", "Loading…"));
      let info;
      try { info = await window.Api.req("GET", "/api/api-key"); }
      catch (e) { loaded = false; body.replaceChildren(el("p", "field-hint", `Couldn't load the key: ${e.message}`)); return; }
      paint(info);
    };
    function paint(info) {
      if (info.own) intro.textContent = "Use the model from Claude Code, Cursor, and other coding tools. This key is unique to your account: keep it secret, and generate a new one if it's exposed.";
      const fields = [];
      if (info.url) fields.push(copyField("Address", `Tools that speak the OpenAI API need ${info.url}/v1. Tools that speak the Anthropic API use it as is.`, info.url));
      fields.push(copyField("API key", "Send it as a bearer token, or as x-api-key for the Anthropic API.", info.key, true));
      const models = info.models?.length ? info.models : info.model ? [info.model] : [];
      if (models.length === 1) fields.push(copyField("Model", null, models[0]));
      else if (models.length > 1) {
        const box = el("div", "field");
        box.append(el("span", "field-label", "Models"),
          el("p", "field-hint", "The same model under different names: pick one in your tool. Names that turn on an adapter, like -unfiltered, work with OpenAI-API tools such as Qwen Code, Cursor, and Cline, not with Claude Code."));
        for (const m of models) {
          const row = el("div", "copy-row");
          const c = el("button", "btn-quiet", "Copy"); c.type = "button"; c.setAttribute("aria-label", `Copy ${m}`);
          c.onclick = () => copy(m, `Copied ${m}.`);
          row.append(el("code", "copy-value", m), c);
          box.append(row);
        }
        fields.push(box);
      }
      if (info.url) {
        const env = [`ANTHROPIC_BASE_URL=${info.url}`, `ANTHROPIC_AUTH_TOKEN=${info.key}`]
          .concat(info.model ? [`ANTHROPIC_MODEL=${info.model}`, `ANTHROPIC_SMALL_FAST_MODEL=${info.model}`] : []);
        const cc = el("button", "btn-quiet", "Copy Claude Code setup"); cc.type = "button";
        cc.onclick = () => copy(`export ${env.join(" ")}`, "Copied. Paste it into a terminal, then run claude.");
        const box = el("div", "field");
        const row = el("div", "btn-row"); row.append(cc);
        box.append(el("span", "field-label", "Claude Code"),
          el("p", "field-hint", "Copies an export line with the address, key, and model. Paste it into a terminal before running claude."), row);
        fields.push(box);
      }
      if (info.own) {
        const box = el("div", "field");
        const row = el("div", "btn-row");
        const b = el("button", "btn-quiet", "Generate new key"); b.type = "button";
        b.onclick = async () => {
          if (!await Dialog.confirm("Generate a new API key? The current key stops working immediately, and any tools using it will need the new key.", { ok: "Generate", danger: true })) return;
          b.disabled = true;
          try { paint(await window.Api.req("POST", "/api/api-key", {})); window.appShell.toast("New key generated. The old key no longer works."); }
          catch (e) { b.disabled = false; window.appShell.toast(`Couldn't generate a new key: ${e.message}`, { error: true }); }
        };
        row.append(b);
        const made = info.created ? `Created ${new Date(info.created * 1000).toLocaleDateString(undefined, { dateStyle: "medium" })}. ` : "";
        box.append(el("span", "field-label", "Rotate key"),
          el("p", "field-hint", `${made}Generating a new key replaces the current one immediately.`), row);
        fields.push(box);
      }
      body.replaceChildren(...fields);
    }
    return sec;
  }

  // ------------------------------------------------------------ image: Civitai API key
  // The key is sent once, checked with Civitai by the server and kept in a file on the Mac;
  // the page only ever learns whether there is one and its last 4 characters.
  function imageSection() {
    const input = el("input"); input.type = "password"; input.id = "set-civitai-key";
    input.autocomplete = "off"; input.spellcheck = false; input.setAttribute("autocapitalize", "off");
    const save = el("button", "btn-quiet", "Save"); save.type = "button";
    const remove = el("button", "btn-danger", "Remove key"); remove.type = "button";
    const label = el("label", "field-label", "Civitai API key"); label.htmlFor = input.id;
    const hint = el("p", "field-hint", "Image mode uses this key to find and download LoRAs that require a Civitai account. Stored on the server and never shown again. ");
    hint.id = "civitai-key-hint";
    const link = el("a", null, "Get a key on civitai.com"); link.href = "https://civitai.com/user/account";
    link.target = "_blank"; link.rel = "noopener noreferrer";
    hint.append(link, ".");
    const status = el("p", "field-hint"); status.id = "civitai-key-status"; status.setAttribute("role", "status");
    input.setAttribute("aria-describedby", `${hint.id} ${status.id}`);
    const row = el("div", "mem-add key-row"); row.append(input, save);
    const f = el("div", "field"); f.append(label, hint, row, status);
    const btns = el("div", "btn-row"); btns.append(remove); btns.style.display = "none";

    function paint(st, note) {
      const where = st.set ? `A key ending in ${st.hint} is saved.` : "No key saved.";
      status.textContent = note ? `${note} ${where}` : where;
      input.placeholder = st.set ? "Paste a new key to replace it" : "Paste your key";
      btns.style.display = st.set ? "" : "none";  // no empty row below the field
    }
    async function submit() {
      const key = input.value.trim();
      if (!key) { input.focus(); return; }
      save.disabled = true; status.textContent = "Checking the key with Civitai…";
      try {
        const st = await window.Api.req("POST", "/api/image/civitai-key", { key });
        input.value = "";
        paint(st, !st.checked ? "Saved, but Civitai couldn't be reached to check it."
          : st.user ? `Saved. Authenticated as ${st.user}.` : "Saved. Civitai accepted the key.");
      } catch (e) { status.textContent = e.message; }
      finally { save.disabled = false; }
    }
    save.onclick = submit;
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); submit(); } });
    remove.onclick = async () => {
      if (!await Dialog.confirm("Remove the Civitai API key? Downloads that require a Civitai account will stop working.", { ok: "Remove", danger: true })) return;
      try { paint(await window.Api.req("DELETE", "/api/image/civitai-key")); }
      catch (e) { status.textContent = e.message; }
    };
    status.textContent = "Loading…";
    window.Api.req("GET", "/api/image/civitai-key").then((st) => paint(st)).catch((e) => { status.textContent = e.message; });
    return section("Image", f, btns);
  }

  // ------------------------------------------------------------ profiles
  const profilesList = () => (Array.isArray(S().profiles) ? S().profiles : []);
  const setProfile = (pid, patch) => window.Api.setSettings({ profiles: profilesList().map((p) => (p.id === pid ? { ...p, ...patch } : p)) });
  const MAX_PROFILES = 8, KNOWLEDGE_CHARS = 24000, MAX_MEMORIES = 200;

  function profilesSection() {
    const sec = el("section", "set-section");
    sec.append(h2("Profiles"),
      el("p", "field-hint", "Each profile has its own chats, instructions, knowledge, and memory. Switch between them at the top of the chat list; a chat keeps the profile it started with."));
    const tabs = el("div", "profile-tabs"), editor = el("div", "profile-editor");
    sec.append(tabs, editor);

    // A profile's settings come in three groups. Wide: collapsible rows (Personal info starts open).
    // Narrow: a menu of rows; picking one shows only that group, and the header's back arrow returns.
    const openGroups = new Set();
    const pageEl = () => root.querySelector(".settings");
    const isNarrow = () => { const pg = pageEl(); return !!pg && pg.clientWidth < 44 * parseFloat(getComputedStyle(document.documentElement).fontSize); };
    function group(key, title, summary, children) {
      const g = el("section", "pf-group"); g.dataset.group = key;
      const head = el("button", "pf-head"); head.type = "button";
      const text = el("span", "pf-text"); text.append(el("span", "pf-title", title), el("span", "pf-sum", summary));
      head.append(text, el("span", "pf-chev"));
      const body = el("div", "pf-body"); body.append(...children);
      const setOpen = (on) => { g.classList.toggle("open", on); head.setAttribute("aria-expanded", String(on)); if (on) openGroups.add(key); else openGroups.delete(key); };
      setOpen(openGroups.has(key));
      g.openGroup = () => {
        if (isNarrow()) enter(key, title); else setOpen(true);
      };
      head.addEventListener("click", () => { if (isNarrow()) enter(key, title); else setOpen(!g.classList.contains("open")); });
      g.append(head, body);
      return g;
    }
    function enter(key, title) {
      const pg = pageEl(); if (!pg) return;
      pg.dataset.sub = key; pg.dataset.subLabel = title; pg.scrollTop = 0;
      pg.dispatchEvent(new Event("subchange"));
    }

    function paintTabs() {
      const ps = profilesList();
      // first open: the profile with notes waiting for your OK, if any (the Settings link's count leads here)
      if (!ps.some((p) => p.id === editing)) editing = (ps.find((p) => window.Learning?.forProfile(p.id).length) || ps[0])?.id || null;
      const g = choice("profile-tab", ps.map((p) => [p.id, p.name || "Untitled"]), editing, (v) => { editing = v; paintTabs(); paintEditor(); });
      g.setAttribute("aria-label", "Profile to edit");
      const add = el("button", "btn-quiet", "New profile"); add.type = "button";
      add.hidden = ps.length >= MAX_PROFILES;
      add.onclick = () => {
        const id = "p" + Math.random().toString(36).slice(2, 8);
        window.Api.setSettings({ profiles: [...ps, { id, name: "New profile", lora: 0, about: "", instructions: "", notes: "", files: [], memory: true, review: true }] }, { now: true });
        editing = id; paintTabs(); paintEditor();
        editor.querySelector("input")?.select();
      };
      tabs.replaceChildren(g, add);
    }

    function paintEditor() {
      const p = profilesList().find((x) => x.id === editing);
      editor.replaceChildren();
      if (!p) return;
      const id = p.id;

      const nm = el("input"); nm.type = "text"; nm.maxLength = 40; nm.value = p.name || "";
      nm.addEventListener("input", () => { setProfile(id, { name: nm.value }); clearTimeout(nm.t); nm.t = setTimeout(paintTabs, 300); });
      const lora = sw("Unfiltered adapter", "Applies the unfiltered adapter to replies, turns SafeSearch off for web searches, and allows unfiltered image prompts.",
        p.lora > 0, (v) => setProfile(id, { lora: v ? 1 : 0 }));
      lora.classList.add("adapter-row"); lora.hidden = !loraAvailable;
      const about = el("textarea"); about.rows = 3; about.maxLength = 3000; about.value = p.about || "";
      about.placeholder = "Background, role, or interests you want Shiel to keep in mind.";
      about.addEventListener("input", () => setProfile(id, { about: about.value }));
      const instr = el("textarea"); instr.rows = 3; instr.maxLength = 3000; instr.value = p.instructions || "";
      instr.placeholder = "Tone, length, format, or rules Shiel should follow.";
      instr.addEventListener("input", () => setProfile(id, { instructions: instr.value }));

      const groups = el("div", "pf-groups");
      groups.append(
        group("info", "Personal info", "Name, unfiltered adapter, what Shiel knows about you, and your instructions", [field("Name", null, nm), lora,
          field("What should Shiel know about you?", "Shiel reads this at the start of every chat with this profile.", about),
          field("Instructions", "Tone, length, format, anything Shiel should always or never do.", instr)]),
        group("knowledge", "Knowledge", "Notes and documents Shiel reads in every chat", knowledgeFields(p)),
        group("memory", "Memory", "What Shiel remembers across chats, and what it suggests remembering", memoryFields(p)));
      editor.append(groups);

      if (profilesList().length > 1) {
        const del = el("button", "btn-danger", `Delete ${p.name || "this profile"}`); del.type = "button";
        del.onclick = async () => {
          const rest = profilesList().filter((x) => x.id !== id);
          if (!await Dialog.confirm(`Delete the ${p.name} profile and everything it remembers? Its chats stay, and continue with ${rest[0].name}. This can't be undone.`, { ok: "Delete", danger: true })) return;
          del.disabled = true;
          try {
            await window.Api.deleteProfile(id); editing = null; paintTabs(); paintEditor(); window.appShell.toast(`Deleted ${p.name}.`);
            document.dispatchEvent(new CustomEvent("shiel:memory-cleared", { detail: { profile: id } }));   // its memories went with it
          }
          catch (e) { del.disabled = false; window.appShell.toast(e.message, { error: true }); }
        };
        const row = el("div", "btn-row profile-delete"); row.append(del);
        editor.append(row);
      }
    }

    function knowledgeFields(p) {
      const id = p.id;
      const notes = el("textarea"); notes.rows = 5; notes.maxLength = 12000; notes.value = p.notes || "";
      notes.placeholder = "Facts, references, or context Shiel should have in every chat with this profile.";
      notes.addEventListener("input", () => setProfile(id, { notes: notes.value }));

      const box = el("div", "field");
      const lab = el("span", "field-label", "Documents");
      const hint = el("p", "field-hint");
      const list = el("ul", "kn-files");
      const pick = el("input"); pick.type = "file"; pick.multiple = true; pick.hidden = true;
      pick.accept = ".pdf,.docx,.txt,.md,.markdown,.csv,.json,.html,.xml,.yaml,.yml,text/*,application/pdf";
      const addBtn = el("button", "btn-quiet", "Add documents"); addBtn.type = "button";
      addBtn.onclick = () => pick.click();
      const files = () => profilesList().find((x) => x.id === id)?.files || [];
      function paint() {
        const fs = files();
        list.replaceChildren(...fs.map((f) => {
          const li = el("li");
          const a = el("a", null, f.name); a.href = window.Api.fileUrl(f.id); a.target = "_blank"; a.rel = "noopener";
          const size = el("span", "kn-size", f.chars ? `${f.chars.toLocaleString()} characters` : "");
          const rm = el("button", "icon-btn", ""); rm.type = "button"; rm.setAttribute("aria-label", `Remove ${f.name}`); rm.dataset.tooltip = "Remove";
          rm.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
          rm.onclick = () => { setProfile(id, { files: files().filter((x) => x.id !== f.id) }); paint(); };
          li.append(a, size, rm);
          return li;
        }));
        const total = fs.reduce((n, f) => n + (f.chars || 0), 0);
        hint.textContent = total > KNOWLEDGE_CHARS
          ? `Shiel sees the first ${KNOWLEDGE_CHARS.toLocaleString()} characters in every chat and reads the rest when it needs to.`
          : "PDF, Word, and text files. Included in every chat under this profile; large files use more context.";
        addBtn.hidden = fs.length >= 10;
      }
      pick.addEventListener("change", async () => {
        const chosen = [...pick.files]; pick.value = "";
        addBtn.disabled = true; addBtn.textContent = "Adding…";
        for (const file of chosen) {
          try {
            const f = await window.Api.upload(file, file.name);
            if (f.kind !== "document") { window.appShell.toast(`${file.name} isn't a document (PDF, Word, or text).`, { error: true }); continue; }
            setProfile(id, { files: [...files(), { id: f.id, name: f.name, kind: "document", chars: f.chars }].slice(0, 10) });
          } catch (e) { window.appShell.toast(`${file.name}: ${e.message}`, { error: true }); }
        }
        addBtn.disabled = false; addBtn.textContent = "Add documents";
        paint();
      });
      paint();
      const row = el("div", "btn-row"); row.append(addBtn, pick);
      box.append(lab, hint, list, row);
      return [field("Notes", null, notes), box];
    }

    function memoryFields(p) {
      const id = p.id;
      const box = el("div", "memory-box");
      const list = el("ul", "mem-list");
      const count = el("p", "field-hint");
      const input = el("input", "input"); input.type = "text"; input.maxLength = 300; input.placeholder = "Add something for Shiel to remember";
      input.setAttribute("aria-label", "New memory");
      const add = el("button", "btn-quiet", "Add"); add.type = "button";
      const clear = el("button", "btn-danger", "Forget everything"); clear.type = "button";
      let mems = [];
      function paint() {
        list.replaceChildren(...mems.map((m) => {
          const li = el("li");
          const rm = el("button", "icon-btn", ""); rm.type = "button"; rm.setAttribute("aria-label", `Forget: ${m.text}`); rm.dataset.tooltip = "Forget";
          rm.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
          rm.onclick = async () => {
            try {
              await window.Api.deleteMemory(id, m.id);
              mems = mems.filter((x) => x.id !== m.id); paint();
              document.dispatchEvent(new CustomEvent("shiel:memory-forgotten", { detail: { profile: id, id: m.id } }));
            }
            catch (e) { window.appShell.toast(e.message, { error: true }); }
          };
          li.append(el("span", null, m.text), rm);
          return li;
        }));
        count.textContent = mems.length ? `${mems.length} of ${MAX_MEMORIES} notes. Shiel reads them at the start of every chat with this profile.`
          : "No memories yet. Ask Shiel to remember something in chat, or add one below.";
        clear.hidden = !mems.length;
      }
      async function submit() {
        const text = input.value.trim();
        if (!text) return;
        add.disabled = true;
        try {
          const m = await window.Api.addMemory(id, text);
          if (!mems.some((x) => x.id === m.id)) mems.push(m);
          input.value = ""; paint();
          document.dispatchEvent(new CustomEvent("shiel:memory-written", { detail: { profile: id, memory: m } }));
        }
        catch (e) { window.appShell.toast(e.message, { error: true }); }
        finally { add.disabled = false; }
      }
      add.onclick = submit;
      input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); submit(); } });
      clear.onclick = async () => {
        if (!await Dialog.confirm(`Forget everything the ${p.name} profile remembers? This can't be undone.`, { ok: "Forget", danger: true })) return;
        try {
          await window.Api.clearMemories(id); mems = []; paint();
          document.dispatchEvent(new CustomEvent("shiel:memory-cleared", { detail: { profile: id } }));
        }
        catch (e) { window.appShell.toast(e.message, { error: true }); }
      };
      const addRow = el("div", "mem-add"); addRow.append(input, add);
      const tools = el("div", "btn-row"); tools.append(clear);

      // "Ask me before remembering": what Shiel wants to remember waits here (and under its reply)
      const ask = sw("Ask me before remembering", "Shiel suggests what to remember or forget, and nothing changes until you approve. Suggestions triggered by web pages or apps always require approval.",
        p.review === true, (v) => setProfile(id, { review: v }));
      const waiting = el("div", "mem-waiting");
      const waitHead = el("h4", "mem-waiting-head");
      const waitList = el("div", "mem-waiting-list");
      waiting.append(waitHead, waitList);
      const seen = new Map();   // every suggestion shown here, so an answered one keeps its line
      function paintWaiting() {
        const ps = window.Learning?.forProfile(id) || [];
        for (const x of ps) seen.set(x.id, { id: x.id, kind: x.kind, text: x.text });
        window.Learning?.fill(waitList, [...seen.values()], { source: true, onDone: (pp, status, result) => {
          if (status !== "approved") return;
          if (pp.kind === "memory" && result?.id && !mems.some((m) => m.id === result.id)) mems.push(result);
          if (pp.kind === "forget") mems = mems.filter((m) => String(m.id) !== String(pp.target_id));
          paint();
        } });
        waiting.hidden = !ps.length && !waitList.childElementCount;
        waitHead.textContent = ps.length ? `Pending review (${ps.length})` : "Nothing pending review.";
      }
      const off = window.Learning?.on(() => { if (!waiting.isConnected) { off?.(); return; } paintWaiting(); });
      paintWaiting();

      box.append(ask, waiting, count, list, addRow, tools);
      box.hidden = p.memory === false;
      const toggle = sw("Remember across chats", "Shiel saves what you tell it about yourself and recalls it in later chats with this profile. Other profiles never see it.",
        p.memory !== false, (v) => { setProfile(id, { memory: v }); box.hidden = !v; });
      count.textContent = "Loading…";
      window.Api.listMemories(id).then((r) => { mems = r; paint(); }).catch((e) => { count.textContent = `Couldn't load memories: ${e.message}`; });
      return [toggle, box];
    }

    paintTabs(); paintEditor();
    return sec;
  }

  // ------------------------------------------------------------ memory graph
  // Settings → Memory graph: the universal graph of every profile's memories,
  // coloured by profile (graph/shiel-graph.js; memories don't store links —
  // edges are text similarity). The section is rebuilt whenever Settings is
  // rebuilt: the generation counter quiets the old listeners, and the old
  // view (canvas included) is destroyed so nothing piles up.
  let mgGen = 0, mgView = null, mgUnwatch = null;

  function memoryGraphSection() {
    const gen = ++mgGen;
    mgView?.destroy(); mgView = null;
    mgUnwatch?.(); mgUnwatch = null;
    const sec = el("section", "set-section");
    sec.append(h2("Memory graph"),
      el("p", "field-hint", "Everything Shiel remembers across your profiles, drawn as a graph. Dots and lines are coloured by profile; click a profile in the legend to show or hide it."));
    const root = el("div", "mg-root");
    sec.append(root);
    if (!window.ShielGraph || !window.ShielMemoryGraph) {
      root.append(el("p", "field-hint", "The graph is still loading — open this page again in a moment."));
      return sec;
    }
    const M = window.ShielMemoryGraph;
    M.applyChrome(root, M.resolvedTheme());

    const bar = el("div", "mg-bar");
    const search = el("input", "input"); search.type = "search"; search.autocomplete = "off";
    search.placeholder = "Search memories"; search.setAttribute("aria-label", "Search memories");
    let listOn = false;
    const viewSeg = choice(`mg-view-${gen}`, [["graph", "Graph"], ["list", "List"]], "graph", (v) => setView(v === "list"));
    bar.append(search, viewSeg);

    const legend = el("div", "mg-legend");
    const toolbar = el("div", "mg-toolbar");
    const seg = (values, labels, titles, active, onPick) => {
      const g = el("div", "sg-segment");
      const btns = values.map((v, i) => {
        const b = el("button", "sg-btn" + (v === active ? " is-active" : ""), labels[i]);
        b.type = "button"; b.title = titles[i];
        b.addEventListener("click", () => {
          for (const o of btns) o.classList.toggle("is-active", o === b);
          onPick(v);
        });
        g.append(b);
        return b;
      });
      return g;
    };

    const graphBox = el("div", "mg-graph");
    const listBox = el("div", "mg-listwrap"); listBox.hidden = true;
    const stats = el("p", "mg-stats"); stats.setAttribute("role", "status");
    root.append(bar, legend, toolbar, graphBox, listBox, stats);

    let view = null, data = { nodes: [], links: [], profiles: [] };
    let matchCount = null, paused = false, pendingFocus = null;

    // After unhiding, the component's ResizeObserver and the first draw land a
    // couple of frames later, and fit/focus need the real canvas size by then.
    function afterPaint(fn, depth = 3) {
      requestAnimationFrame(() => {
        if (gen !== mgGen) return;
        if (depth > 0) afterPaint(fn, depth - 1);
        else fn();
      });
    }

    function focusNode(id) {
      pendingFocus = id;
      setView(false);
    }

    function setView(list) {
      if (gen !== mgGen) return;
      listOn = list;
      for (const r of viewSeg.querySelectorAll("input")) r.checked = (r.value === "list") === list;
      listBox.hidden = !list;
      graphBox.hidden = list;
      if (list) renderList();
      else afterPaint(() => {
        view?.fitToView({ animate: true });
        if (pendingFocus) { const id = pendingFocus; pendingFocus = null; view?.focus(id); }
      });
    }

    function renderLegend() {
      const hidden = view.getHiddenFolders();
      const counts = new Map();
      for (const n of data.nodes) counts.set(n.folder, (counts.get(n.folder) || 0) + 1);
      legend.textContent = "";
      for (const item of view.palette.legend(view.getTheme())) {
        const real = item.folders || [item.folder];
        const isOff = real.every((f) => hidden.has(f));
        const chip = el("button", "sg-chip" + (isOff ? " is-off" : ""));
        chip.type = "button";
        chip.title = `Show or hide ${item.folder}`;
        const dot = el("span", "sg-chip-dot"); dot.style.background = item.color;
        const count = real.reduce((s, f) => s + (counts.get(f) || 0), 0);
        chip.append(dot, document.createTextNode(`${item.folder} · ${count}`));
        chip.addEventListener("click", () => {
          const target = !isOff;   // a fully hidden chip brings its folders back
          for (const f of real) if (view.getHiddenFolders().has(f) !== target) view.toggleFolder(f);
          renderLegend(); renderStats();
        });
        legend.append(chip);
      }
    }

    function renderStats() {
      const s = view.getStats();
      let t = `${s.nodes} of ${s.totalNodes} memories · ${s.links} links`;
      if (s.otherFolders.length) t += ` · ${s.otherFolders.length} profile${s.otherFolders.length === 1 ? "" : "s"} in Other`;
      if (matchCount != null) t += ` · ${matchCount} match${matchCount === 1 ? "" : "es"}`;
      stats.textContent = t;
    }

    // The accessible table companion (and the relief rendering of the graph).
    function renderList() {
      const degree = new Map(data.nodes.map((n) => [n.id, 0]));
      for (const l of data.links) {
        degree.set(l.source, (degree.get(l.source) || 0) + 1);
        degree.set(l.target, (degree.get(l.target) || 0) + 1);
      }
      const hidden = view.getHiddenFolders();
      const theme = view.getTheme();
      const table = el("table", "sg-list");
      const head = el("tr");
      for (const h of ["Memory", "Profile", "Links", ""]) head.append(el("th", null, h));
      const body = el("tbody");
      const sorted = [...data.nodes].sort((a, b) =>
        String(a.folder).localeCompare(String(b.folder)) || String(a.label).localeCompare(String(b.label)));
      for (const n of sorted) {
        const tr = el("tr");
        if (hidden.has(n.folder)) tr.style.opacity = "0.45";
        const tdT = el("td");
        const btn = el("button", "list-title", n.label); btn.type = "button";
        btn.title = n.meta?.text || n.label;
        btn.addEventListener("click", () => focusNode(n.id));
        tdT.append(btn);
        const tdF = el("td");
        const dot = el("span", "sg-chip-dot mg-dot"); dot.style.background = view.palette.colorFor(n.folder, theme);
        tdF.append(dot, document.createTextNode(n.folder));
        const tdL = el("td", "num", String(degree.get(n.id) || 0)); tdL.style.textAlign = "right";
        const tdA = el("td");
        const focusBtn = el("button", "sg-btn", "Focus"); focusBtn.type = "button";
        focusBtn.addEventListener("click", () => focusNode(n.id));
        tdA.append(focusBtn);
        tr.append(tdT, tdF, tdL, tdA);
        body.append(tr);
      }
      const thead = el("thead"); thead.append(head);
      table.append(thead, body);
      listBox.replaceChildren(table);
    }

    async function refresh() {
      if (gen !== mgGen) return;
      let r = null;
      try { r = await M.loadAll(); } catch { /* offline: keep what's drawn */ }
      if (gen !== mgGen || !r) return;
      data = r;
      if (!view) {
        view = window.ShielGraph.createGraphView(graphBox, {
          mode: "full", palette: M.paletteFor(), theme: M.resolvedTheme(),
        });
        mgView = view;
        view.on("search", (e) => { matchCount = e.query ? e.matchCount : null; renderStats(); });
        mgUnwatch = M.watchTheme((t) => {
          if (gen !== mgGen) return;   // this section was rebuilt; the old one is gone
          view.setTheme(t); M.applyChrome(root, t);
          renderLegend(); if (listOn) renderList();
        });
        view.setData(data, { prewarmTicks: 120, fit: false });
        requestAnimationFrame(() => { if (gen === mgGen) view.fitToView({ animate: false }); });
      } else {
        // A refresh re-reads the server; existing nodes keep their places.
        view.setData(data, { reheat: 0.4, prewarmTicks: 0 });
      }
      renderLegend(); renderStats(); if (listOn) renderList();
    }

    // -- write-in events (settings.js, learning.js and the graph module's users) --
    const onWritten = (e) => {
      if (gen !== mgGen || !view) return;
      const d = e.detail || {};
      const prof = data.profiles.find((p) => p.id === d.profile);
      if (!prof || !d.memory) return;
      const node = M.nodeFor(prof, d.memory);
      const links = M.linksFor(node, data.nodes);
      view.ingest({ memory: node, links });
      data.nodes = data.nodes.filter((n) => n.id !== node.id).concat([node]);
      data.links = data.links.filter((l) => l.source !== node.id && l.target !== node.id).concat(links);
      renderLegend(); renderStats(); if (listOn) renderList();
    };
    const onGone = (e) => {   // forgotten or cleared: drop the node(s), keep the rest of the layout
      if (gen !== mgGen || !view) return;
      const d = e.detail || {};
      const ids = e.type === "shiel:memory-cleared"
        ? new Set(data.nodes.filter((n) => n.meta?.profileId === d.profile).map((n) => n.id))
        : new Set([`${d.profile}:m${d.id}`]);
      if (!ids.size) return;
      data.nodes = data.nodes.filter((n) => !ids.has(n.id));
      data.links = data.links.filter((l) => !ids.has(l.source) && !ids.has(l.target));
      view.setData(data, { reheat: 0.35, prewarmTicks: 0 });
      renderLegend(); renderStats(); if (listOn) renderList();
    };
    document.addEventListener("shiel:memory-written", onWritten);
    document.addEventListener("shiel:memory-forgotten", onGone);
    document.addEventListener("shiel:memory-cleared", onGone);

    // -- toolbar --
    toolbar.append(
      seg(["auto", "all", "off"], ["Auto", "All", "Off"], ["Node labels: only the important ones", "Node labels: every node", "Node labels: off"], "auto", (v) => view?.setLabelMode(v)),
      seg(["source", "target", "neutral"], ["Source", "Target", "Neutral"],
        ["Edge colour: from each link's source", "Edge colour: from each link's target", "Edge colour: neutral grey"], "source", (v) => view?.setEdgeColorMode(v)));
    const physics = el("button", "sg-btn", "Pause physics"); physics.type = "button";
    physics.setAttribute("aria-pressed", "false");
    physics.addEventListener("click", () => {
      paused = !paused;
      view?.setPhysicsPaused(paused);
      physics.textContent = paused ? "Resume physics" : "Pause physics";
      physics.setAttribute("aria-pressed", String(paused));
      physics.classList.toggle("is-active", paused);
    });
    const btn = (label, title, fn) => {
      const b = el("button", "sg-btn", label); b.type = "button"; b.title = title;
      b.addEventListener("click", fn);
      return b;
    };
    toolbar.append(physics, el("span", "mg-spacer"),
      btn("Fit", "Fit the graph to the view", () => view?.fitToView({ animate: true })),
      btn("−", "Zoom out", () => view?.zoomBy(1 / 1.25)),
      btn("+", "Zoom in", () => view?.zoomBy(1.25)),
      btn("Refresh", "Reload the memories from the server", refresh));

    search.addEventListener("input", () => view?.search(search.value));
    search.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); view?.focusFirstMatch(); }
    });

    refresh();
    return sec;
  }

  // ------------------------------------------------------------ Code mode
  async function codeSection(sec) {
    const api = window.Api.req;
    let status, plug;
    try { [status, plug] = await Promise.all([api("GET", "/api/code/status"), api("GET", "/api/code/plugins")]); }
    catch (e) { sec.hidden = false; sec.replaceChildren(h2("Code"), el("p", "field-hint", e.message)); return; }
    sec.hidden = false;
    let paths = status.projects.filter((p) => !p.container && !p.self).map((p) => p.path);
    const projList = el("ul", "code-set-list");
    const addIn = el("input"); addIn.type = "text"; addIn.placeholder = "~/Projects/my-app"; addIn.autocapitalize = "off"; addIn.spellcheck = false;
    const addBtn = el("button", "btn-quiet", "Add"); addBtn.type = "button";
    const save = el("button", "btn-primary", "Save projects"); save.type = "button"; save.disabled = true;
    const paintProjects = () => {
      projList.replaceChildren(...paths.map((p) => {
        const info = status.projects.find((x) => x.path === p);
        const li = el("li"); li.append(el("span", "code-set-path", info?.label ? `${info.label} · ${p}` : p));
        if (info?.who) li.append(el("span", "field-hint code-set-who", info.who));
        const rm = el("button", "btn-quiet small", "Remove"); rm.type = "button"; rm.disabled = paths.length < 2 && !status.projects.some((x) => x.container || x.self);
        if (info && !info.manage) rm.disabled = true;
        rm.addEventListener("click", () => { paths = paths.filter((x) => x !== p); save.disabled = false; paintProjects(); });
        li.append(rm); return li;
      }));
    };
    addBtn.addEventListener("click", () => {
      const v = addIn.value.trim(); if (!v || paths.includes(v)) return;
      paths = [...paths, v]; addIn.value = ""; save.disabled = false; paintProjects();
    });
    addIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addBtn.click(); } });
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await api("PUT", "/api/code/projects", { projects: paths });
        paths = r.projects; paintProjects();
        window.appShell.toast("Saved. Code mode is restarting with these projects.");
      } catch (e) { window.appShell.toast(e.message, { error: true }); save.disabled = false; }
    });
    paintProjects();
    const addRow = el("div", "code-set-add field"); addRow.append(addIn, window.Browse.attach(addIn, { kind: "folder", title: "Choose a project folder" }), addBtn); addIn.setAttribute("aria-label", "Folder to add");

    // GitHub repos: cloned into throwaway containers on the Mac, added and removed on their own
    let repos = status.projects.filter((p) => p.container);
    const repoList = el("ul", "code-set-list");
    const repoIn = el("input"); repoIn.type = "text"; repoIn.placeholder = "owner/name or github.com link"; repoIn.autocapitalize = "off"; repoIn.spellcheck = false;
    repoIn.setAttribute("aria-label", "GitHub repository to add");
    const repoBtn = el("button", "btn-quiet", "Add"); repoBtn.type = "button";
    const paintRepos = (cloning = []) => {
      const rows = repos.map((p) => {
        const li = el("li");
        const t = el("span", "code-set-path"); t.append(el("strong", null, p.label || p.repo || p.name), el("span", "field-hint", ` ${[p.label && p.repo, p.branch].filter(Boolean).join(" · ")}`));
        const rm = el("button", "btn-danger small", "Remove"); rm.type = "button";
        rm.addEventListener("click", async () => {
          if (!await Dialog.confirm(`Remove ${p.repo || p.name}? Its container and any unpushed changes will be deleted.`, { ok: "Remove", danger: true })) return;
          rm.disabled = true;
          try { await api("DELETE", "/api/code/repos?path=" + encodeURIComponent(p.path)); repos = repos.filter((x) => x !== p); paintRepos(); }
          catch (e) { window.appShell.toast(e.message, { error: true }); rm.disabled = false; }
        });
        li.append(t, rm); return li;
      });
      for (const j of cloning) rows.push(el("li", "field-hint", j.state === "error" ? `${j.repo}: couldn't clone (${j.error})` : `${j.repo}: cloning…`));
      repoList.replaceChildren(...(rows.length ? rows : [el("li", "field-hint", "None yet.")]));
    };
    const pollRepos = async () => {
      for (let i = 0; i < 450; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        let s; try { s = await api("GET", "/api/code/status"); } catch { continue; }
        repos = s.projects.filter((p) => p.container); paintRepos(s.cloning || []);
        if (!(s.cloning || []).some((j) => j.state === "cloning")) return;
      }
    };
    repoBtn.addEventListener("click", async () => {
      const v = repoIn.value.trim(); if (!v) return;
      repoBtn.disabled = true;
      try { const r = await api("POST", "/api/code/repos", { repo: v }); repoIn.value = ""; paintRepos([{ repo: r.repo, state: "cloning" }]); pollRepos(); }
      catch (e) { window.appShell.toast(e.message, { error: true }); }
      finally { repoBtn.disabled = false; }
    });
    repoIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); repoBtn.click(); } });
    paintRepos(status.cloning || []);
    const repoRow = el("div", "code-set-add field"); repoRow.append(repoIn, repoBtn);

    // Admins only: the web UI's own folder as a project, to have Qwen Code work on this app
    let selfRow = null;
    if (status.admin && status.self_dir) {
      selfRow = sw("Work in Shiel's own folder",
        `Adds ${status.self_dir} as a project, so Shiel can change this app itself in Code mode. Only admins see it. Changes to its code take effect when Shiel restarts.`,
        status.projects.some((p) => p.self), async (v) => {
          const input = selfRow.querySelector("input"); input.disabled = true;
          try {
            await api("PUT", "/api/code/self", { on: v });
            window.appShell.toast(v ? `Added. Select “${status.self_dir.split("/").filter(Boolean).pop()} (this app)” in Code mode.` : "Removed Shiel's folder from Code mode.");
          } catch (e) { input.checked = !v; window.appShell.toast(e.message, { error: true }); }
          finally { input.disabled = false; }
        });
    }

    const plugList = el("ul", "code-set-list");
    const paintPlugins = (items) => {
      if (!items.length) { plugList.replaceChildren(el("li", "field-hint", "None yet. Ask Shiel in Code mode to find one for something it can't do.")); return; }
      plugList.replaceChildren(...items.map((p) => {
        const li = el("li");
        const t = el("span", "code-set-path"); t.append(el("strong", null, p.name), el("span", "field-hint", ` ${[p.command, ...(p.args || [])].join(" ")}`));
        if (p.trust) t.append(el("span", "code-warn", " Trusted: its tools run without asking you."));
        const rm = el("button", "btn-danger small", "Remove"); rm.type = "button";
        rm.addEventListener("click", async () => {
          if (!await Dialog.confirm(`Remove the plugin “${p.name}”? Code mode will stop using it immediately.`, { ok: "Remove", danger: true })) return;
          rm.disabled = true;
          try { await api("DELETE", "/api/code/plugins/" + encodeURIComponent(p.name)); paintPlugins(items.filter((x) => x !== p)); }
          catch (e) { window.appShell.toast(e.message, { error: true }); rm.disabled = false; }
        });
        li.append(t, rm); return li;
      }));
    };
    paintPlugins(plug.plugins || []);
    const log = el("ul", "code-set-log");
    for (const i of (plug.installs || []).slice(0, 10)) {
      const li = el("li");
      li.append(el("span", "code-set-when", new Date(i.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })),
        el("span", null, `${i.outcome === "allowed" ? "Allowed" : "Declined"}: ${i.target}`));
      li.title = i.command;
      log.append(li);
    }
    // admins: whether coding agents run in the sandbox, and what it covers
    const sb = status.sandbox;
    const sbNote = sb ? el("p", "field-hint code-set-sandbox",
      (sb.on ? `Sandbox on (${sb.backend === "seatbelt" ? "macOS sandbox" : "bubblewrap"}, network: ${{ off: "none", model: "model only", all: "open" }[sb.network]}). `
             : "Not sandboxed. ") + sb.detail +
      " It covers agents that run one process per session (Qwen Code, private, and other agent-protocol agents); the shared Qwen Code service isn't sandboxed per session. See the Linux guide in the Shiel docs.") : null;
    sec.replaceChildren(h2("Code"),
      el("p", "field-hint", status.up ? "Qwen Code is running." : "Qwen Code isn't running right now."),
      ...(sbNote ? [sbNote] : []),
      el("h3", null, "Projects"),
      el("p", "field-hint", "Local folders Shiel can access in Code mode. Folders you add are private until shared via the people button in Code mode. Saving restarts Code mode (active sessions stop; history is preserved)."),
      projList, addRow, el("div", "btn-row", null),
      ...(selfRow ? [selfRow] : []),
      el("h3", null, "GitHub repos"),
      el("p", "field-hint", "Repositories cloned into isolated temporary containers (never into your local folders). Pushes use the server's GitHub credentials. Removing a repo deletes its container."),
      repoList, repoRow,
      el("h3", null, "Plugins"),
      el("p", "field-hint", "MCP servers and tools installed in Code mode."), plugList,
      ...(log.childNodes.length ? [el("h3", null, "Recent installs"), log] : []));
    sec.querySelector(".btn-row").append(save);
  }

  function labelled(text, control) {
    const f = el("div", "field");
    const l = el("span", "field-label", text);
    const id = "lbl-" + Math.random().toString(36).slice(2, 8);
    l.id = id; control.setAttribute("aria-labelledby", id);
    f.append(l, control);
    return f;
  }

  window.SettingsView = {
    open() {
      // rebuild each time so values come from the latest settings (another device may have changed them)
      build();
      root.scrollTop = 0;
      // came from the count of things waiting for your OK: go to them
      if (window.Learning?.takeJump()) pending = pending || ".mem-waiting:not([hidden])";
      if (pending) { const sel = pending; pending = null; requestAnimationFrame(() => goTo(sel)); }
    },
    // Opens Settings (or stays) and brings the first element matching selector into view.
    show(selector) {
      if (!root.hidden && root.querySelector(".settings")) { goTo(selector); return; }
      pending = selector;
      window.appShell?.openSettings();
    },
  };
  let pending = null;
  function goTo(sel) {
    const w = root.querySelector(sel) || root.querySelector(".mem-waiting:not([hidden])");
    if (!w) return;
    const pg = w.closest(".set-page");
    if (pg && root.__nav) root.__nav.select(pg, true);
    w.closest(".pf-group")?.openGroup();
    w.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    const h = w.matches("h2, h3, [tabindex]") ? w : w.querySelector("h2, h3, .mem-waiting-head");
    if (h) { if (!h.hasAttribute("tabindex")) h.tabIndex = -1; h.focus({ preventScroll: true }); }
  }
})();
