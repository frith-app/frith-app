// Settings -> Account: the "Two-step sign-in" row and its dialogs (security spec L0.7, section 4).
//
//   TwoFactor.mount(container, me)   draws the row into `container` from /api/auth/me ({ user, two_factor }).
//   TwoFactor.open()                 the enrollment flow on its own (the enroll-required banner uses it);
//                                    resolves true once two-step sign-in is on.
//
// Turn on: password -> key and link for the authenticator app -> a code -> ten recovery codes, shown once.
// No QR code (no library ships); the key is shown in groups of four and "Open in authenticator app" is an
// otpauth:// link that works on a phone. Built on Stepup.form (stepup.js): in-app dialogs only.
(() => {
  "use strict";
  if (window.TwoFactor) return;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const toast = (m, o) => { if (window.appShell?.toast) window.appShell.toast(m, o); };
  const api = (method, path, body) => window.Api.req(method, path, body);
  const group4 = (s) => String(s || "").replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim();

  async function copy(text, done) {
    try { await navigator.clipboard.writeText(text); toast(done); }
    catch { toast("Couldn't copy. Select the text and copy it.", { error: true }); }
  }
  const codesOf = (r) => r?.recovery_codes || r?.codes || r?.recovery || [];

  function textBlob(codes) {
    const body = ["Shiel recovery codes", "Each code works once. Keep them somewhere safe.", "", ...codes, ""].join("\n");
    return new Blob([body], { type: "text/plain" });
  }

  // The ten codes, with Copy and Download, until the person says they saved them.
  async function showRecovery(codes, title) {
    let url = "";
    await window.Stepup.form({
      title: title || "Save your recovery codes",
      message: "Each code works once, if you lose your phone. They won't be shown again.",
      ok: "I saved these", cancel: false, locked: true,
      build(card) {
        const list = el("ul", "stepup-codes"); list.setAttribute("aria-label", "Recovery codes");
        for (const c of codes) list.append(el("li", null, c));
        const links = el("div", "stepup-links");
        const cp = el("button", "btn-quiet small", "Copy"); cp.type = "button";
        cp.onclick = () => copy(codes.join("\n"), "Recovery codes copied.");
        const dl = el("a", "btn-quiet small", "Download .txt");
        url = URL.createObjectURL(textBlob(codes));
        dl.href = url; dl.download = "shiel-recovery-codes.txt";
        links.append(cp, dl);
        card.append(list, links);
      },
    });
    if (url) setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  // Resolves true when enrolled, false when the person backed out.
  async function open(me) {
    try { me = me || await api("GET", "/api/auth/me"); } catch (e) { toast(e.message, { error: true }); return false; }
    const hasPw = !!me?.user?.has_password;
    let secret = null;
    const begin = async (password) => {
      try { return await api("POST", "/api/auth/2fa/begin", hasPw ? { password } : {}); }
      catch (e) {
        if (e.status === 403 && e.data?.error === "reauth_required") throw e;
        throw new Error(hasPw ? "That password didn't work. Try again." : e.message);
      }
    };
    if (hasPw) {
      secret = await window.Stepup.form({
        title: "Turn on two-step sign-in",
        message: "Enter your password to start. You'll need an authenticator app on your phone.",
        fields: [{ name: "password", type: "password", label: "Password", autocomplete: "current-password" }],
        ok: "Continue",
        submit: (v) => begin(v.password),
      });
    } else {
      try { secret = await begin(); } catch (e) { toast(e.message, { error: true }); return false; }
    }
    if (!secret) return false;

    const res = await window.Stepup.form({
      title: "Add Shiel to your authenticator app",
      message: "Open your authenticator app and add an account with this key, then enter the 6-digit code it shows.",
      fields: [{ name: "code", kind: "code", label: "6-digit code" }],
      ok: "Turn on", noFocus: true,
      build(card) {
        const box = el("div", "stepup-key");
        const key = el("span", "stepup-key-text", group4(secret.secret)); key.setAttribute("aria-label", "Setup key");
        const cp = el("button", "btn-quiet small", "Copy"); cp.type = "button";
        cp.onclick = () => copy(String(secret.secret || "").replace(/\s+/g, ""), "Key copied.");
        box.append(key, cp);
        card.append(box);
        if (secret.otpauth_uri) {
          const a = el("a", "btn-quiet small stepup-open", "Open in authenticator app");
          a.href = secret.otpauth_uri;
          const row = el("div", "stepup-links"); row.append(a);
          card.append(row);
        }
      },
      submit: async (v) => {
        try { return await api("POST", "/api/auth/2fa/confirm", { code: v.code }); }
        catch (e) { throw new Error("That code didn't work. Try the newest code in your app."); }
      },
    });
    if (!res) return false;
    dispatchEvent(new Event("shiel:2fa-changed"));
    await showRecovery(codesOf(res));
    toast("Two-step sign-in is on.");
    return true;
  }

  async function regenerate(me, refresh) {
    const res = await window.Stepup.form({
      title: "Make new recovery codes",
      message: "The old codes stop working. Enter a code from your app to continue.",
      fields: [{ name: "code", kind: "code", label: "6-digit code" }],
      ok: "Make new codes",
      submit: async (v) => {
        try { return await api("POST", "/api/auth/2fa/recovery/regenerate", { code: v.code }); }
        catch (e) { throw new Error(e.status === 403 && e.data?.error ? e.message : "That code didn't work. Try the newest code in your app."); }
      },
    });
    if (!res) return;
    await showRecovery(codesOf(res), "Your new recovery codes");
    refresh();
  }

  async function disable(me, refresh) {
    const hasPw = !!me?.user?.has_password;
    const fields = [];
    if (hasPw) fields.push({ name: "password", type: "password", label: "Password", autocomplete: "current-password" });
    fields.push({ name: "code", kind: "code", label: "6-digit code" });
    const res = await window.Stepup.form({
      title: "Turn off two-step sign-in",
      message: "Signing in from outside this computer will need only your password.",
      fields, recoveryToggle: true, ok: "Turn off",
      submit: async (v) => {
        const body = v.code ? { code: v.code } : { recovery: v.recovery };
        if (hasPw) body.password = v.password;
        try { return await api("POST", "/api/auth/2fa/disable", body); }
        catch (e) { throw new Error(e.status === 409 ? "Your account has to keep two-step sign-in on." : "That didn't work. Check your password and code, then try again."); }
      },
    });
    if (!res) return;
    dispatchEvent(new Event("shiel:2fa-changed"));
    toast("Two-step sign-in is off.");
    refresh();
  }

  function mount(container, me) {
    const draw = (m) => {
      const tf = m?.two_factor || {};
      const on = !!tf.enabled;
      container.replaceChildren();
      const row = el("div", "auth-row");
      const meta = el("div", "auth-meta");
      const status = on ? "On" : (tf.required ? "Required" : "Off");
      const hint = on
        ? `Sign-ins from other devices ask for a code from your authenticator app.${typeof tf.recovery_left === "number" ? ` ${tf.recovery_left} recovery ${tf.recovery_left === 1 ? "code" : "codes"} left.` : ""}`
        : (tf.required ? "Turn this on to use Code and admin settings from other devices." : "Add a code from your phone to sign-ins from other devices.");
      const label = el("span", "field-label"); label.append("Two-step sign-in ", el("span", "tag", status));
      meta.append(label, el("span", "field-hint", hint));
      const acts = el("div", "btn-row");
      const refresh = async () => { try { draw(await api("GET", "/api/auth/me")); } catch {} };
      if (!on) {
        const b = el("button", "btn-quiet small", "Turn on"); b.type = "button";
        b.onclick = async () => { b.disabled = true; try { if (await open(m)) await refresh(); } finally { b.disabled = false; } };
        acts.append(b);
      } else {
        const r = el("button", "btn-quiet small", "New recovery codes"); r.type = "button";
        r.onclick = () => regenerate(m, refresh);
        acts.append(r);
        if (!tf.required) {
          const o = el("button", "btn-quiet small", "Turn off"); o.type = "button";
          o.onclick = () => disable(m, refresh);
          acts.append(o);
        }
      }
      row.append(meta, acts);
      container.append(row);
    };
    draw(me);
  }

  window.TwoFactor = { mount, open };
})();
