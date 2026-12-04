// Settings page: saved to the account on the server, so every device gets the same.
(() => {
  "use strict";
  const root = document.getElementById("view-settings");
  let account = "";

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

  function section(title, ...children) {
    const s = el("section", "set-section");
    s.append(el("h2", null, title), ...children);
    return s;
  }

  function build() {
    const s = S();
    root.replaceChildren();
    const page = el("div", "settings");

    const head = el("header", "set-head");
    const back = el("a", "icon-btn set-back");
    back.href = "#"; back.setAttribute("aria-label", "Back to chat");
    back.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>';
    back.addEventListener("click", (e) => { e.preventDefault(); history.length > 1 ? history.back() : (location.hash = ""); });
    const h1 = el("h1", null, "Settings");
    const status = el("p", "set-status"); status.setAttribute("role", "status");
    head.append(back, h1, status);
    page.append(head);
    page.append(el("p", "set-intro", "These follow your account to every device you sign in on."));

    // about you
    const name = el("input"); name.type = "text"; name.maxLength = 80; name.autocomplete = "given-name";
    name.value = s.profile?.name || "";
    name.addEventListener("input", () => set("profile", { name: name.value }));
    const about = el("textarea"); about.rows = 4; about.maxLength = 3000;
    about.placeholder = "For example: I'm a designer in New York. I mostly ask about typography, cooking and my Mac.";
    about.value = s.profile?.about || "";
    about.addEventListener("input", () => set("profile", { about: about.value }));
    page.append(section("About you",
      field("What should Qwen call you?", null, name),
      field("What should Qwen know about you?", "Qwen reads this at the start of every chat.", about)));

    // how qwen responds
    const instr = el("textarea"); instr.rows = 4; instr.maxLength = 3000;
    instr.placeholder = "For example: Keep answers short. Use metric units. When I ask about code, show the full function.";
    instr.value = s.instructions || "";
    instr.addEventListener("input", () => window.Api.setSettings({ instructions: instr.value }));
    page.append(section("How Qwen responds", field("Instructions", "Tone, length, format, anything Qwen should always or never do.", instr)));

    // defaults
    const effort = el("select");
    for (const [v, t] of [["off", "Off"], ["low", "Low"], ["high", "High"], ["xhigh", "Max"]]) { const o = el("option", null, t); o.value = v; effort.append(o); }
    effort.value = s.defaults?.effort || "high";
    effort.addEventListener("change", () => set("defaults", { effort: effort.value }));
    const loraRow = sw("Uncensored", "Applies the uncensored adapter and turns SafeSearch off.", !!s.defaults?.lora, (v) => set("defaults", { lora: v }));
    loraRow.hidden = true;
    window.Api.req("GET", "/api/config").then((c) => { loraRow.hidden = !c.lora_available; account = c.user || ""; paintAccount(); }).catch(() => {});
    page.append(section("Replies",
      field("Thinking", "How long Qwen thinks before answering. You can also change this next to the message box.", effort),
      sw("Web", "Search the web, read pages, and show photos and videos.", s.defaults?.web !== false, (v) => set("defaults", { web: v })),
      loraRow));

    // appearance
    const d = s.display || {};
    page.append(section("Appearance",
      labelled("Theme", choice("theme", [["system", "Match device"], ["light", "Light"], ["dark", "Dark"]], d.theme || "system", (v) => set("display", { theme: v }))),
      labelled("Reply text", choice("font", [["serif", "Serif"], ["sans", "Sans serif"]], d.font || "serif", (v) => set("display", { font: v }))),
      labelled("Text size", choice("size", [["s", "Small"], ["m", "Medium"], ["l", "Large"]], d.size || "m", (v) => set("display", { size: v }))),
      sw("Enter sends", "On a keyboard, Enter sends and Shift-Enter starts a new line.", d.enterSends !== false, (v) => set("display", { enterSends: v }))));

    // data
    const exp = el("a", "btn-quiet", "Download all chats");
    exp.href = "/api/export"; exp.setAttribute("download", "");
    const del = el("button", "btn-danger", "Delete all chats");
    del.type = "button";
    del.addEventListener("click", async () => {
      if (!confirm("Delete every chat on every device? This can't be undone.")) return;
      del.disabled = true;
      try { await window.ChatApp.deleteAll(); window.appShell.toast("Deleted all chats."); }
      catch (e) { window.appShell.toast(e.message, { error: true }); }
      finally { del.disabled = false; }
    });
    const acct = el("p", "field-hint account-line");
    const row = el("div", "btn-row"); row.append(exp, del);
    page.append(section("Your data", el("p", "field-hint", "Chats, settings and attachments are stored on your Mac, under your account."), row, acct));

    root.append(page);
    function paintAccount() { acct.textContent = account ? `Signed in as ${account}.` : "Signed in on this Mac without an account (Cloudflare Access is off)."; }
    paintAccount();

    statusEl = status;
  }
  let statusEl = null;
  window.Api.onSettings((_, st) => {
    if (!statusEl) return;
    statusEl.textContent = st.state === "saving" ? "Saving…" : st.state === "saved" ? "Saved" : st.state === "error" ? `Not saved: ${st.msg}` : "";
    statusEl.classList.toggle("error", st.state === "error");
  });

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
      root.querySelector(".set-back")?.focus({ preventScroll: true });
    },
  };
})();
