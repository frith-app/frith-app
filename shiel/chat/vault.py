"""A host-local Obsidian vault. Markdown is read on demand and written in place.

Each Shiel profile keeps its information as Markdown under Shiel/Profiles/<profile>/ in the vault:
  About.md          what the user told Shiel about themselves
  Instructions.md   how Shiel should respond
  Knowledge/*.md    reference notes (Knowledge/index.md is kept by Shiel and listed nowhere)
  Memories/m<id>.md one remembered fact each, with "created" frontmatter
The chat model reads these on every turn (shiel/chat/profile_vault.py), so edits made in Obsidian or on the
Settings page apply to the next reply.
"""
import json
import os
import re
import secrets
import stat
import time
from datetime import date
from itertools import islice
from pathlib import Path


MANAGED = Path("Shiel", "Profiles")
PROFILE_DOCS = {"about": "About.md", "instructions": "Instructions.md"}
DOC_CHARS = 200_000            # largest note the Settings editor saves
TRASH = Path(".trash")         # Obsidian's own "Move to Obsidian trash" folder
NOTE_CHARS = 12000
READ_BYTES = 256 * 1024
SEARCH_BYTES = 16 * 1024
SEARCH_ENTRIES = 1500
MEMORY_FILE = re.compile(r"m(\d{1,15})\.md\Z")
MEMORY_META = re.compile(r"\A---\ncreated: (\d{1,12}(?:\.\d{1,9})?)\n---\n\n")
MEMORY_LINKS = re.compile(r"\n\nRelated: .*\Z", re.S)
INDEX = "index.md"
RELATED = 5
NOTE_CAP = 4 * 12000


class VaultError(ValueError):
    pass


class VaultConflict(VaultError):
    """The note changed on disk (in Obsidian, say) since the editor opened it."""
    def __init__(self, current):
        super().__init__("This note changed in the vault since you opened it.")
        self.current = current


FRONTMATTER = re.compile(r"\A---\n.*?\n---\n+", re.S)


def body_of(text):
    """A note's text without YAML frontmatter."""
    return FRONTMATTER.sub("", text, count=1)


def title_of(rel, text):
    meta = FRONTMATTER.match(text)
    if meta:
        found = re.search(r'(?m)^title: (.+)$', meta[0])
        if found:
            raw = found[1].strip()
            try:
                value = json.loads(raw) if raw.startswith('"') else raw
            except ValueError:
                value = raw
            if isinstance(value, str) and value.strip():
                return value.strip()[:120]
    heading = next((line[2:].strip() for line in body_of(text).splitlines() if line.startswith("# ")), "")
    return (heading or rel.stem)[:120]


def excerpt_of(text, limit=160):
    """A one-line preview: the note's words without its title, frontmatter or Markdown marks."""
    body = MEMORY_LINKS.sub("", body_of(text))
    lines = [line for line in body.splitlines() if line.strip() and not line.startswith("# ")
             and not re.fullmatch(r"\s*\|?[-:| ]+\|?\s*", line)]
    out = " ".join(lines)
    out = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", out)
    out = re.sub(r"\[\[([^\]]+)\]\]", lambda m: m[1].rsplit("/", 1)[-1], out)
    out = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", out)
    out = re.sub(r"(?m)(^|\s)(#{1,6}|>|[-*+]|\d+\.)\s+", r"\1", out)
    out = re.sub(r"(\*\*|__|~~|`)(?=\S)(.+?)(?<=\S)\1", r"\2", out)
    out = re.sub(r"(?<![\w*])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*])", r"\2", out)
    out = out.replace("|", " ")
    return " ".join(out.split())[:limit]


def relative(value, *, root=False):
    """Vault references are portable, slash-separated paths with no hidden components."""
    if root and value == ".":
        return Path(".")
    if not isinstance(value, str) or len(value) > 1024 or any(c in value for c in "\\:\x00"):
        raise VaultError("Use a path relative to the vault, with forward slashes.")
    if any(not part or part.startswith(".") or part != part.rstrip(" .") for part in value.split("/")):
        raise VaultError("Use a path relative to the vault, with forward slashes.")
    return Path(value)


def _words(text):
    return {w.removesuffix("s") for w in re.findall(r"\w{5,}", text.casefold())}


def _link(rel, label):
    return f"[[{rel.with_suffix('').as_posix()}|{re.sub(r'[][|]', '', label).strip()[:60]}]]"


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0)
                                             & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _within(path, parent):
    return path == parent or parent in path.parents


def overlaps(a, b):
    if _within(a, b) or _within(b, a):
        return True
    for folder, other in ((a, b), (b, a)):
        for candidate in (other, *other.parents):
            try:
                if folder.samefile(candidate):
                    return True
            except OSError:
                continue
    return False


class Vault:
    def __init__(self, doc):
        self.doc = doc
        self.root = Path(doc["path"])
        self.folders = [Path(p) for p in doc["folders"]]

    def _path(self, rel, *, mkdir=False):
        """Check ancestors, including on writes and when the linked folder goes offline."""
        try:
            if not self.root.is_dir() or self.root.resolve(strict=True) != self.root:
                raise VaultError("The Obsidian vault is unavailable on the Shiel host.")
            path = self.root
            for part in rel.parts:
                path /= part
                if mkdir:
                    path.mkdir(mode=0o700, exist_ok=True)
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    break
                if _linked(info):
                    raise VaultError("Linked files and folders are outside Shiel's vault access.")
            return self.root / rel
        except (OSError, RuntimeError) as exc:
            raise VaultError("The Obsidian vault could not be accessed on the Shiel host.") from exc

    def _read(self, rel, limit=READ_BYTES):
        path = self._path(rel)
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(path, flags)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise VaultError("Only regular Markdown files can be read.")
                return file.read(limit).decode("utf-8-sig", errors="replace"), info.st_mtime
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise VaultError("The vault note could not be read.") from exc

    def _write(self, rel, text):
        self._path(rel.parent, mkdir=True)
        path = self._path(rel)
        try:
            file = path.open("x", encoding="utf-8", newline="\n")
        except FileExistsError:
            raise
        except OSError as exc:
            raise VaultError("The vault note could not be saved.") from exc
        try:
            with file:
                file.write(text)
        except (OSError, UnicodeError) as exc:
            path.unlink(missing_ok=True)
            raise VaultError("The vault note could not be saved.") from exc

    def _profile(self, profile):
        if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9_-]{1,24}", profile):
            raise VaultError("Invalid Shiel profile.")
        return MANAGED / profile

    def _readable(self, rel, profile):
        own_notes = self._profile(profile) / "Knowledge"
        # Case-fold the reserved prefix on filesystems that resolve case aliases.
        if tuple(p.casefold() for p in rel.parts[:len(MANAGED.parts)]) == tuple(p.casefold() for p in MANAGED.parts):
            return _within(rel, own_notes)
        return any(_within(rel, folder) for folder in self.folders)

    def validate(self):
        for folder in self.folders:
            if not self._path(folder).is_dir():
                raise VaultError(f"Read folder does not exist in the vault: {folder.as_posix()}")
        if self.doc.get("instructions"):
            self.instructions()
        self._path(MANAGED, mkdir=True)

    def check_available(self):
        if not self._path(MANAGED).is_dir():
            raise VaultError("The Shiel folder in the Obsidian vault is unavailable.")

    def instructions(self):
        if not self.doc.get("instructions"):
            return ""
        rel = relative(self.doc["instructions"])
        if rel.suffix.lower() != ".md" or not self._readable(rel, "normal") or _within(rel, MANAGED):
            raise VaultError("The instructions note must be a Markdown file in a selected read folder.")
        try:
            return self._read(rel, 12000)[0].strip()[:3000]
        except FileNotFoundError as exc:
            raise VaultError("The selected instructions note is missing.") from exc

    def read_note(self, profile, ref, start):
        self.check_available()
        rel = relative(ref)
        if rel.suffix.lower() != ".md" or not self._readable(rel, profile):
            raise VaultError("That Markdown note is outside the selected read folders.")
        try:
            text, _ = self._read(rel)
        except FileNotFoundError as exc:
            raise VaultError("That vault note no longer exists.") from exc
        return {"path": rel.as_posix(), "text": text[start:start + 8000],
                "next_start": start + 8000 if start + 8000 < len(text) else None}

    def search(self, profile, query):
        self.check_available()
        words = re.findall(r"\w+", str(query or "")[:200].casefold())[:8]
        if not words:
            raise VaultError("Enter a keyword to search the vault.")
        own_notes = self._profile(profile) / "Knowledge"
        stack = [*self.folders, own_notes]
        seen, hits, remaining = set(), [], SEARCH_ENTRIES
        while stack and remaining:
            folder = stack.pop()
            if folder in seen or (folder != Path(".") and not self._readable(folder, profile)):
                continue
            seen.add(folder)
            try:
                with os.scandir(self._path(folder)) as entries:
                    for entry in entries:
                        remaining -= 1
                        if remaining == 0:
                            break
                        rel = folder / entry.name
                        if entry.name.startswith("."):
                            continue
                        try:
                            if _linked(entry.stat(follow_symlinks=False)):
                                continue
                        except FileNotFoundError:
                            continue
                        if not self._readable(rel, profile):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(rel)
                        elif rel.suffix.lower() == ".md" and entry.is_file(follow_symlinks=False) and rel not in seen:
                            seen.add(rel)
                            try:
                                text = self._read(rel, SEARCH_BYTES)[0]
                            except (VaultError, FileNotFoundError):
                                continue
                            name, folded = rel.as_posix().casefold(), text.casefold()
                            score = sum(3 * (word in name) + (word in folded) for word in words)
                            if score:
                                at = min((i for word in words if (i := folded.find(word)) >= 0), default=0)
                                hits.append((score, rel.as_posix(), " ".join(text[max(0, at - 40):at + 140].split())))
            except (FileNotFoundError, NotADirectoryError, PermissionError):
                continue
        hits.sort(key=lambda hit: (-hit[0], hit[1]))
        return {"notes": [{"path": path, "excerpt": excerpt} for _, path, excerpt in hits[:8]],
                "scan_limited": remaining == 0}

    def _related(self, profile, text, skip, memories=True):
        """Wikilinks to this profile's notes (and memories) that share several words with text."""
        mine, folder, scored = _words(text), self._profile(profile) / "Knowledge", []
        try:
            for path in islice(self._path(folder).iterdir(), SEARCH_ENTRIES):
                rel = folder / path.name
                if path.suffix != ".md" or path.name == INDEX or rel == skip or path.is_symlink():
                    continue
                try:
                    body = self._read(rel, SEARCH_BYTES)[0]
                except (VaultError, FileNotFoundError):
                    continue
                title = next((l[2:] for l in body.splitlines() if l.startswith("# ")), path.stem)
                scored.append((len(mine & _words(body)), rel, title))
        except (FileNotFoundError, NotADirectoryError):
            pass
        for m in self.memories(profile) if memories else ():
            rel = self._memory_dir(profile) / f"m{m['id']}.md"
            if rel != skip:
                scored.append((len(mine & _words(m["text"])), rel, f"m{m['id']}"))
        scored.sort(key=lambda hit: (-hit[0], hit[1].as_posix()))
        return [_link(rel, title) for n, rel, title in scored[:RELATED] if n >= 3]

    def _index(self, profile, rel, title):
        """Best effort: list the note in its folder's index, so no note is an orphan."""
        try:
            path = self._path(self._profile(profile) / "Knowledge" / INDEX)
            fresh = not path.exists()
            with path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(("# Knowledge index\n\n" if fresh else "") + f"- {_link(rel, title)}\n")
        except (VaultError, OSError):
            pass

    def save_note(self, profile, title, text):
        self.check_available()
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:55] or "note"
        rel = self._profile(profile) / "Knowledge" / f"{slug}-{secrets.token_hex(4)}.md"
        today = date.today().isoformat()
        body = (f"---\ntitle: {json.dumps(title)}\ntype: knowledge\ncreated: {today}\nupdated: {today}\n---\n\n"
                f"# {title}\n\n{text}\n")
        if related := self._related(profile, f"{title} {text}", rel):
            body += "\n## Related\n" + "".join(f"- {link}\n" for link in related)
        self._write(rel, body)
        self._index(profile, rel, title)
        return rel.as_posix()

    def append_note(self, profile, ref, text):
        self.check_available()
        rel = relative(ref)
        if rel.suffix.lower() != ".md" or not _within(rel, self._profile(profile) / "Knowledge"):
            raise VaultError("Only notes Shiel saved for this profile can be added to.")
        try:
            old = self._read(rel)[0]
        except FileNotFoundError as exc:
            raise VaultError("That vault note no longer exists.") from exc
        if old.startswith("---\n"):
            old = re.sub(r"(?m)^updated: .*$", f"updated: {date.today().isoformat()}", old, count=1)
        new = f"{old.rstrip()}\n\n{text}\n"
        if len(new) > NOTE_CAP:
            raise VaultError("That note is full. Save a new note that links to it instead.")
        try:
            self._path(rel).write_text(new, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise VaultError("The vault note could not be saved.") from exc
        return rel.as_posix()

    def _memory_dir(self, profile):
        return self._profile(profile) / "Memories"

    def memories(self, profile):
        self.check_available()
        folder = self._memory_dir(profile)
        memories = []
        try:
            for path in self._path(folder).iterdir():
                match = MEMORY_FILE.fullmatch(path.name)
                if not match or path.is_symlink():
                    continue
                try:
                    text, created = self._read(folder / path.name, 4096)
                except FileNotFoundError:
                    continue
                meta = MEMORY_META.match(text)
                if meta:
                    text, created = text[meta.end():], float(meta[1])
                if text := " ".join(MEMORY_LINKS.sub("", text).split())[:300]:
                    memories.append({"id": int(match[1]), "text": text, "created": created})
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise VaultError("The vault memories could not be read.") from exc
        return sorted(memories, key=lambda m: (m["created"], m["id"]))

    def save_memory(self, profile, memory):
        self.check_available()
        rel = self._memory_dir(profile) / f"m{memory['id']}.md"
        links = self._related(profile, memory["text"], rel, memories=False)
        self._write(rel, f"---\ncreated: {memory['created']:.6f}\n---\n\n{memory['text']}\n"
                         + (f"\nRelated: {', '.join(links)}\n" if links else ""))

    def remove_memory(self, profile, mid):
        self.check_available()
        try:
            self._path(self._memory_dir(profile) / f"m{int(mid)}.md").unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise VaultError("The vault memory could not be removed.") from exc
        return True

    # ------------------------------------------------------------ profile documents (Settings → Profiles)
    def doc_kind(self, profile, ref):
        """(relative path, kind) for a note the profile page may open: "about", "instructions", "knowledge"
        or "memory". Anything else in or outside the profile's folder is refused."""
        base = self._profile(profile)
        rel = relative(ref)
        if rel.suffix != ".md" or not _within(rel, base) or rel == base:
            raise VaultError("Only this profile's notes can be opened here.")
        sub = rel.relative_to(base).parts
        if len(sub) == 1:
            kind = next((k for k, name in PROFILE_DOCS.items() if name == sub[0]), None)
        elif len(sub) == 2 and sub[0] == "Knowledge" and sub[1] != INDEX:
            kind = "knowledge"
        elif len(sub) == 2 and sub[0] == "Memories" and MEMORY_FILE.fullmatch(sub[1]):
            kind = "memory"
        else:
            kind = None
        if not kind:
            raise VaultError("Only this profile's notes can be opened here.")
        return rel, kind

    def _info(self, rel, kind, text, mtime):
        info = {"path": rel.as_posix(), "kind": kind, "title": title_of(rel, text), "chars": len(text),
                "updated": mtime, "excerpt": excerpt_of(text)}
        if kind == "memory":
            info["id"] = int(MEMORY_FILE.fullmatch(rel.name)[1])
        return info

    def doc_path(self, profile, kind):
        return self._profile(profile) / PROFILE_DOCS[kind]

    def profile_doc(self, profile, kind, limit=READ_BYTES):
        """About.md or Instructions.md without frontmatter, "" if there is none."""
        try:
            text = self._read(self.doc_path(profile, kind), limit)[0]
        except FileNotFoundError:
            return ""
        return body_of(text).strip()

    def knowledge(self, profile, limit=SEARCH_ENTRIES):
        """[(relative path, text, mtime)] of the profile's knowledge notes, by path."""
        folder, out = self._profile(profile) / "Knowledge", []
        try:
            names = sorted(p.name for p in islice(self._path(folder).iterdir(), limit))
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as exc:
            raise VaultError("The vault notes could not be read.") from exc
        for name in names:
            rel = folder / name
            if not name.endswith(".md") or name == INDEX or name.startswith("."):
                continue
            try:
                text, mtime = self._read(rel)
            except (FileNotFoundError, VaultError):
                continue
            out.append((rel, text, mtime))
        return out

    def listing(self, profile):
        """Everything the profile page lists, newest knowledge first."""
        self.check_available()
        out = {"folder": self._profile(profile).as_posix(), "knowledge": [], "memories": []}
        for kind in PROFILE_DOCS:
            rel = self.doc_path(profile, kind)
            try:
                text, mtime = self._read(rel)
                out[kind] = self._info(rel, kind, text, mtime)
            except FileNotFoundError:
                out[kind] = {"path": rel.as_posix(), "kind": kind, "title": rel.stem, "chars": 0, "updated": None,
                             "excerpt": "", "missing": True}
        out["knowledge"] = sorted((self._info(rel, "knowledge", text, mtime) for rel, text, mtime in self.knowledge(profile)),
                                  key=lambda n: -(n["updated"] or 0))
        folder = self._memory_dir(profile)
        for m in self.memories(profile):
            out["memories"].append({"path": (folder / f"m{m['id']}.md").as_posix(), "kind": "memory", "id": m["id"],
                                    "title": m["text"][:80], "excerpt": m["text"], "created": m["created"]})
        return out

    def read_doc(self, profile, ref):
        self.check_available()
        rel, kind = self.doc_kind(profile, ref)
        try:
            text, mtime = self._read(rel)
        except FileNotFoundError:
            if kind in PROFILE_DOCS:   # not written yet: opens empty and is created on save
                return {"path": rel.as_posix(), "kind": kind, "title": rel.stem, "text": "", "updated": None,
                        "missing": True}
            raise VaultError("That vault note no longer exists.") from None
        return {**self._info(rel, kind, text, mtime), "text": text}

    def write_doc(self, profile, ref, text, base=None):
        """Saves the whole note. base is the "updated" time the editor read; a note changed since then (or
        created meanwhile, for base None) raises VaultConflict carrying the note as it is now."""
        self.check_available()
        rel, kind = self.doc_kind(profile, ref)
        if not isinstance(text, str) or len(text) > DOC_CHARS:
            raise VaultError(f"A note can hold up to {DOC_CHARS:,} characters.")
        text = text.replace("\r\n", "\n")
        if text and not text.endswith("\n"):
            text += "\n"
        self._path(rel.parent, mkdir=True)
        path = self._path(rel)
        try:
            info = path.lstat()
        except FileNotFoundError:
            info = None
        except OSError as exc:
            raise VaultError("The vault note could not be saved.") from exc
        if info is not None:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise VaultError("Only regular Markdown files can be saved.")
            if base is None or abs(info.st_mtime - float(base)) > 1e-3:
                raise VaultConflict(self.read_doc(profile, ref))
        elif base is not None and kind not in PROFILE_DOCS:
            raise VaultError("That vault note no longer exists.")
        # Write beside it and rename over it, so Obsidian and sync tools never see half a note.
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            with tmp.open("x", encoding="utf-8", newline="\n") as file:
                file.write(text)
            os.replace(tmp, path)
        except (OSError, UnicodeError) as exc:
            tmp.unlink(missing_ok=True)
            raise VaultError("The vault note could not be saved.") from exc
        return self.read_doc(profile, ref)

    def create_note(self, profile, title, text=""):
        title = " ".join(str(title or "").split())[:100]
        if not title:
            raise VaultError("Give the note a title.")
        return self.read_doc(profile, self.save_note(profile, title, str(text or "").strip()))

    def trash_doc(self, profile, ref):
        """Moves a note to the vault's .trash folder (Obsidian's own trash) and drops its index line."""
        self.check_available()
        rel, kind = self.doc_kind(profile, ref)
        if kind == "memory":
            raise VaultError("Forget memories from the Memory list.")
        source = self._path(rel)
        try:
            info = source.lstat()
        except FileNotFoundError:
            raise VaultError("That vault note no longer exists.") from None
        if not stat.S_ISREG(info.st_mode):
            raise VaultError("Only regular Markdown files can be moved to the trash.")
        self._path(TRASH, mkdir=True)
        stem = f"{rel.stem}"
        target = self._path(TRASH / rel.name)
        while target.exists():
            target = self._path(TRASH / f"{stem} {time.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}.md")
        try:
            os.replace(source, target)
        except OSError as exc:
            raise VaultError("The vault note could not be moved to the trash.") from exc
        if kind == "knowledge":
            index = self._profile(profile) / "Knowledge" / INDEX
            try:
                old = self._read(index)[0]
                link = f"[[{rel.with_suffix('').as_posix()}|"
                new = "".join(line for line in old.splitlines(keepends=True) if link not in line)
                if new != old:
                    self._path(index).write_text(new, encoding="utf-8", newline="\n")
            except (FileNotFoundError, VaultError, OSError):
                pass
        return True

    def seed_doc(self, rel, text):
        """Writes a note only if there is none yet. True if written."""
        try:
            self._write(rel, text.rstrip() + "\n")
        except FileExistsError:
            return False
        return True


def _tool(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


TOOLS = [
    _tool("search_vault", "Search the user's Obsidian notes by keyword. Returns note paths and short reference excerpts.",
          {"query": {"type": "string"}}, ["query"]),
    _tool("read_vault_note", "Read a Markdown note from a vault search result. Use next_start to continue a long note.",
          {"path": {"type": "string"}, "start": {"type": "integer"}}, ["path"]),
    _tool("save_vault_note", "Create a Markdown note in the active profile's Obsidian folder when the user asks to save knowledge, "
                             "or pass path (a Shiel note from an earlier save) to add text to it instead of duplicating it. "
                             "Search first, and link related notes in the text as [[vault/path/without .md|label]]. Shiel adds "
                             "frontmatter, an index entry and links to similar notes and memories itself. Requires approval.",
          {"title": {"type": "string"}, "text": {"type": "string", "maxLength": NOTE_CHARS}, "path": {"type": "string"}},
          ["title", "text"]),
]
TOOL_NAMES = {tool["function"]["name"] for tool in TOOLS}
READ_TOOLS = {"search_vault", "read_vault_note"}


def run_tool(vault, profile, name, args, approve):
    try:
        if name == "search_vault":
            results = vault.search(profile, args.get("query"))
            count = len(results["notes"])
            summary = f"{count} note" if count == 1 else f"{count} notes"
        elif name == "read_vault_note":
            start = args.get("start", 0)
            if type(start) is not int or start < 0:
                raise VaultError("The start offset must be a non-negative integer.")
            results = vault.read_note(profile, args.get("path"), start)
            summary = results["path"]
        else:
            title, text, path = args.get("title"), args.get("text"), args.get("path")
            if not isinstance(text, str) or not (isinstance(title, str) or isinstance(path, str)):
                raise VaultError("A note needs a title and Markdown text.")
            title, text = " ".join(str(title or "").split()), text.strip()
            if path is not None:
                relative(path)
            if (not title and path is None) or len(title) > 100 or not text or len(text) > NOTE_CHARS:
                raise VaultError(f"A note needs a title of up to 100 characters and up to {NOTE_CHARS} characters of text.")
            decision = approve({"app": "Obsidian", "tool": "Save note", "name": name, "once_only": True,
                                "args": (f"Add to {path}" if path else title) + f"\n\n{text}"})
            if decision != "once":
                return "The user did not approve saving this note.", {"ok": False, "error": "not approved"}
            summary = vault.append_note(profile, path, text) if path else vault.save_note(profile, title, text)
            results = {"saved": summary}
        return json.dumps(results, ensure_ascii=False), {"ok": True, "summary": summary}
    except (VaultError, OSError) as exc:
        message = str(exc) if isinstance(exc, VaultError) else "The Obsidian vault operation failed."
        return f"Error: {message}", {"ok": False, "error": message}
