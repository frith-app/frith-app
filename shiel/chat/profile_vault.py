"""Profile information kept as Markdown in the account's Obsidian vault (the default since 2026-12-08).

Every account gets its private vault on first use (store.Store.ensure_vault) unless webui.json sets
"obsidian_default": false or an existing vault is connected instead. A profile's information then lives
in the vault, not in settings (layout in shiel/chat/vault.py):
  Shiel/Profiles/<profile>/About.md, Instructions.md, Knowledge/*.md, Memories/m<id>.md

The chat model reads those files on every turn (live), so an edit in Obsidian or in Settings applies to the
next reply. Text a profile still has in settings ("about", "instructions", "notes" from before) is moved into
the vault once (seed) and cleared from settings. Uploaded documents (PDF, Word) stay profile files.

Routes (Settings → Profiles; all JSON; 503 while the vault is unavailable on the host):
  GET    /api/profiles/<p>/vault            {"vault": null} without a vault, else {"vault": {"root", "mode",
                                            "local"}, "folder", "about", "instructions", "knowledge": [...],
                                            "memories": [...]}; each note {"path", "kind", "title", "chars",
                                            "updated", "excerpt"} ("missing" for an About/Instructions not
                                            written yet; "id" for a memory)
  GET    /api/profiles/<p>/vault/note?path= one note with its whole "text" (frontmatter included)
  PUT    /api/profiles/<p>/vault/note       {"path", "text", "base"}: saves the note; base is the "updated"
                                            time it was read at (null for a new About/Instructions). 409
                                            {"error", "current"} if it changed in the vault since
  POST   /api/profiles/<p>/vault/notes      {"title", "text"?}: a new knowledge note -> 201 the note
  DELETE /api/profiles/<p>/vault/note?path= moves a knowledge note, About or Instructions to the vault's
                                            .trash folder (Obsidian's trash); memories are forgotten with
                                            DELETE /api/profiles/<p>/memories/<id>
"""
import re

from shiel.chat import profiles
from shiel.chat import vault as obsidian

ABOUT_CHARS = 6000
INSTRUCTIONS_CHARS = 6000
KNOWLEDGE_CHARS = 16000        # knowledge notes in every prompt; the rest are listed for read_vault_note
LISTED_NOTES = 40
NOTES_SEED = "Notes.md"


def _strip_title(text):
    return re.sub(r"\A# [^\n]*\n+", "", text).strip()


# ---------------------------------------------------------------- moving settings text into the vault
def _seed_into(vault, rel, text, head=""):
    """Creates the note, or adds the text under a rule when the note exists without it."""
    text = text.strip()
    if vault.seed_doc(rel, head + text):
        return
    try:
        old = vault._read(rel)[0]
    except FileNotFoundError:
        vault.seed_doc(rel, head + text)
        return
    if text in old:
        return
    try:
        vault._path(rel).write_text(old.rstrip() + "\n\n---\n\n" + text + "\n", encoding="utf-8", newline="\n")
    except OSError as exc:
        raise obsidian.VaultError("The vault note could not be saved.") from exc


def seed(st, owner, settings):
    """Moves profiles' about, instructions and notes from settings into the vault. Returns the settings
    patch that clears them, or None when there is nothing to move or no vault to move it to."""
    ps = profiles.all_of(settings)
    if not any(p.get(k) for p in ps for k in ("about", "instructions", "notes")):
        return None
    vault = st.vault(owner)
    if not vault:
        return None
    try:
        vault.check_available()
        for p in ps:
            if p.get("about"):
                _seed_into(vault, vault.doc_path(p["id"], "about"), p["about"])
            if p.get("instructions"):
                _seed_into(vault, vault.doc_path(p["id"], "instructions"), p["instructions"])
            if p.get("notes"):
                rel = vault._profile(p["id"]) / "Knowledge" / NOTES_SEED
                _seed_into(vault, rel, p["notes"], '---\ntitle: "Notes"\ntype: knowledge\n---\n\n# Notes\n\n')
    except obsidian.VaultError:
        return None
    return {"profiles": [{**p, "about": "", "instructions": "", "notes": ""} for p in ps]}


def prepare(st, owner, settings, auto=True):
    """ensure_settings' step: the default vault (auto) and the move out of settings. A settings patch or None."""
    if auto:
        st.ensure_vault(owner)
    return seed(st, owner, settings)


# ---------------------------------------------------------------- what the model reads on every turn
def knowledge_text(vault, pid):
    """The profile's knowledge notes for the prompt: whole notes within KNOWLEDGE_CHARS (by path, so the
    prompt stays the same while nothing changes), then the paths of the rest for read_vault_note."""
    blocks, rest, budget = [], [], KNOWLEDGE_CHARS
    for rel, text, _ in vault.knowledge(pid):
        body = obsidian.body_of(text).strip()
        title = obsidian.title_of(rel, text).replace('"', "'")
        if not body:
            continue
        if budget <= 0:
            rest.append(f"- {rel.as_posix()} ({title})")
            continue
        shown = body[:budget]
        budget -= len(shown)
        note = ""
        if len(shown) < len(body):
            start = len(text) - len(obsidian.body_of(text)) + len(shown)
            note = f"\n[Cut short. Read the rest with read_vault_note path={rel.as_posix()} start={start}.]"
        blocks.append(f'<note path="{rel.as_posix()}" title="{title}">\n{shown}{note}\n</note>')
    out = "\n".join(blocks)
    if rest:
        out += ("\n\nMore knowledge notes (read them with read_vault_note when relevant):\n"
                + "\n".join(rest[:LISTED_NOTES]) + (f"\n- and {len(rest) - LISTED_NOTES} more" if len(rest) > LISTED_NOTES else ""))
    return out


def live(st, owner, prof):
    """The profile with its about, instructions and notes read from the vault now. Without a vault, as it is;
    with one that is unavailable, as it is plus "vault_unavailable"."""
    vault = st.vault(owner) if owner else None
    if not vault or not prof:
        return prof
    pid = prof["id"]
    try:
        vault.check_available()
        about = _strip_title(vault.profile_doc(pid, "about"))[:ABOUT_CHARS]
        instructions = _strip_title(vault.profile_doc(pid, "instructions"))[:INSTRUCTIONS_CHARS]
        notes = knowledge_text(vault, pid)
    except obsidian.VaultError:
        return {**prof, "vault_unavailable": True}
    return {**prof, "about": about, "instructions": instructions, "notes": notes, "vault": True}


# ---------------------------------------------------------------- routes
ROUTE = re.compile(r"^/api/profiles/([\w-]+)/vault(/note|/notes)?$")


def handle(h, st, method, path, q, owner, settings, local=False):
    """Serves the routes above on handler h. True if the path was one of them."""
    m = ROUTE.match(path)
    if not m:
        return False
    pid, sub = m.group(1), m.group(2) or ""
    if not any(p["id"] == pid for p in profiles.all_of(settings)):
        h._json(404, {"error": "No such profile."})
        return True
    vault = st.vault(owner)
    if not vault:
        if method == "GET" and not sub:
            h._json(200, {"vault": None})
        else:
            h._json(404, {"error": "This account has no Obsidian vault."})
        return True
    ref = (q.get("path") or [""])[0]
    try:
        if method == "GET" and not sub:
            out = vault.listing(pid)
            out["vault"] = {"root": str(vault.root), "mode": vault.doc.get("mode"), "local": bool(local)}
            h._json(200, out)
        elif method == "GET" and sub == "/note":
            h._json(200, vault.read_doc(pid, ref))
        elif method == "PUT" and sub == "/note":
            body = h._json_body(obsidian.DOC_CHARS * 4 + 4096)
            if body is None:
                return True
            if not isinstance(body, dict):
                h._json(400, {"error": "Send the note as an object."})
                return True
            base = body.get("base")
            if base is not None and (isinstance(base, bool) or not isinstance(base, (int, float))):
                h._json(400, {"error": "base must be the note's updated time."})
                return True
            h._json(200, vault.write_doc(pid, body.get("path"), body.get("text"), base))
        elif method == "POST" and sub == "/notes":
            body = h._json_body(obsidian.NOTE_CHARS * 4 + 4096)
            if body is None:
                return True
            body = body if isinstance(body, dict) else {}
            text = body.get("text") or ""
            if not isinstance(text, str) or len(text) > obsidian.NOTE_CHARS:
                h._json(400, {"error": f"A new note can start with up to {obsidian.NOTE_CHARS:,} characters."})
                return True
            h._json(201, vault.create_note(pid, body.get("title"), text))
        elif method == "DELETE" and sub == "/note":
            vault.trash_doc(pid, ref)
            h._json(200, {"ok": True})
        else:
            h._json(405, {"error": "Method not allowed."})
    except obsidian.VaultConflict as c:
        h._json(409, {"error": str(c), "current": c.current})
    except obsidian.VaultError as e:
        unavailable = "unavailable" in str(e) or "could not be accessed" in str(e)
        h._json(503 if unavailable else 400, {"error": str(e)})
    return True
