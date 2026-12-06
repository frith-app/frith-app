// In-app dialogs: the app's own confirm / prompt, so nothing ever opens the browser's or the
// system's native alert box. Promise-based, built on <dialog> (focus trap, Esc, backdrop) and the
// shared .field / .btn-* styles.
//
//   if (!await Dialog.confirm("Delete this chat?", { title: "Delete chat", ok: "Delete", danger: true })) return;
//   const repo = await Dialog.prompt({ title: "Add GitHub repo", label: "Repository", placeholder: "owner/name",
//                                      hint: "…", ok: "Clone", validate: (v) => v.includes("/") ? "" : "Use owner/name." });
//
// prompt resolves to the trimmed string, or null when cancelled.
(() => {
  "use strict";
  if (window.Dialog) return;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  let uid = 0;

  function open({ title, message, field, ok = "OK", cancel = "Cancel", danger = false, validate = null, confirmOnly = false }) {
    return new Promise((resolve) => {
      const d = el("dialog", "dlg");
      const form = el("form", "dlg-card"); form.method = "dialog"; form.noValidate = true;
      const head = el("h2", "dlg-title", title || ""); head.id = `dlgT${++uid}`;
      d.setAttribute("aria-labelledby", head.id);
      d.setAttribute("role", confirmOnly ? "alertdialog" : "dialog");
      if (title) form.append(head);
      if (message) form.append(el("p", "dlg-msg", message));

      let input = null, err = null;
      if (field) {
        const lab = el("label", "field");
        lab.append(el("span", "field-label", field.label || ""));
        if (field.hint) lab.append(el("span", "field-hint", field.hint));
        input = field.multiline ? el("textarea") : el("input");
        if (!field.multiline) input.type = field.type || "text";
        input.value = field.value || ""; input.placeholder = field.placeholder || "";
        input.autocomplete = "off"; input.autocapitalize = "off"; input.spellcheck = false;
        if (field.type === "url") input.inputMode = "url";
        err = el("span", "dlg-err"); err.hidden = true; err.setAttribute("role", "alert");
        input.addEventListener("input", () => { err.hidden = true; lab.classList.remove("error"); input.removeAttribute("aria-invalid"); });
        lab.append(input, err);
        form.append(lab);
      }

      const acts = el("div", "btn-row dlg-acts");
      const no = el("button", "btn-quiet", cancel); no.type = "button";
      const yes = el("button", danger ? "btn-danger" : "btn-primary", ok); yes.type = "submit";
      acts.append(no, yes);
      form.append(acts);
      d.append(form);

      let done = false;
      const finish = (v) => {
        if (done) return; done = true;
        d.close();
        d.remove();
        try { prev?.focus?.({ preventScroll: true }); } catch {}
        resolve(v);
      };
      no.onclick = () => finish(confirmOnly ? false : null);
      d.addEventListener("cancel", (e) => { e.preventDefault(); finish(confirmOnly ? false : null); });
      d.addEventListener("mousedown", (e) => { if (e.target === d) finish(confirmOnly ? false : null); });
      form.onsubmit = (e) => {
        e.preventDefault();
        if (!input) return finish(true);
        const v = input.value.trim();
        const bad = validate ? validate(v) : (v ? "" : "Enter a value.");
        if (bad) {
          err.textContent = bad; err.hidden = false;
          input.closest(".field").classList.add("error"); input.setAttribute("aria-invalid", "true");
          input.focus();
          return;
        }
        finish(v);
      };

      const prev = document.activeElement;
      document.body.append(d);
      d.showModal();
      // a destructive confirm focuses Cancel, so a stray Enter never deletes anything
      (input || (danger ? no : yes)).focus();
      input?.select();
    });
  }

  window.Dialog = {
    confirm(message, opts = {}) {
      return open({ message, ok: "OK", ...opts, confirmOnly: true });
    },
    prompt(opts = {}) {
      const { label, placeholder, hint, value, type, multiline, ...rest } = opts;
      return open({ ok: "OK", ...rest, field: { label, placeholder, hint, value, type, multiline } });
    },
  };
})();
