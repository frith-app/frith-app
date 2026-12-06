"""Per-account storage for the Qwen web UI: settings, chats, uploaded files and memories.

An account is the Cloudflare Access email of the request ("local" when Access is off).
Everything lives under ./data: app.db (sqlite) and files/<account-hash>/<file-id>.

Chats are stored as whole JSON documents with a revision counter. A write must name
the revision it was based on; a stale write is refused so one device never silently
overwrites another's changes (the caller gets the current document back instead).
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time

CHAT_ID = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
FILE_ID = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
MAX_CHAT_BYTES = 24 * 1024 * 1024
MAX_SETTINGS_BYTES = 256 * 1024
MEMORY_CHARS = 300
MAX_MEMORIES = 200
OLD_UNFILTERED_ID = "uncensored"   # the Unfiltered profile's id before the rename; Store moves it once


def chat_profile(doc):
    """The profile id a chat belongs to. Chats from before profiles had a per-reply Unfiltered
    switch: they count as "unfiltered" if their latest finished reply used it, else the first profile (None)."""
    if isinstance(doc.get("profile"), str):
        return doc["profile"]
    replies = [m for m in doc.get("messages") or [] if isinstance(m, dict) and m.get("role") == "assistant"
               and not m.get("streaming")]
    return "unfiltered" if replies and replies[-1].get("lora") else None


class Conflict(Exception):
    def __init__(self, current):
        self.current = current


def owner_key(email):
    return (email or "local").strip().lower()


class Store:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, mode=0o700, exist_ok=True)
        os.umask(0o077)  # chats and uploads are private to this user account
        self.files_dir = os.path.join(root, "files")
        os.makedirs(self.files_dir, mode=0o700, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(root, "app.db"), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                owner TEXT PRIMARY KEY, doc TEXT NOT NULL, updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS chats (
                owner TEXT NOT NULL, id TEXT NOT NULL, doc TEXT NOT NULL, title TEXT,
                created REAL, updated REAL, pinned INTEGER DEFAULT 0, rev INTEGER NOT NULL,
                PRIMARY KEY (owner, id));
            CREATE TABLE IF NOT EXISTS files (
                owner TEXT NOT NULL, id TEXT NOT NULL, name TEXT, mime TEXT, kind TEXT,
                size INTEGER, created REAL, meta TEXT, PRIMARY KEY (owner, id));
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, profile TEXT NOT NULL,
                text TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS memories_owner ON memories(owner, profile);
            CREATE TABLE IF NOT EXISTS code_installs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, at REAL NOT NULL,
                session TEXT, command TEXT, target TEXT, outcome TEXT);
            CREATE TABLE IF NOT EXISTS code_sessions (
                session_id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS code_sessions_owner ON code_sessions(owner);
        """)
        if "profile" not in [r[1] for r in self.db.execute("PRAGMA table_info(chats)")]:
            self.db.execute("ALTER TABLE chats ADD COLUMN profile TEXT")
        # chats from before profiles: file them under the profile they'll continue with
        for owner, cid, raw in self.db.execute("SELECT owner, id, doc FROM chats WHERE profile IS NULL").fetchall():
            try:
                pid = chat_profile(json.loads(raw))
            except ValueError:
                continue
            if pid:
                self.db.execute("UPDATE chats SET profile=? WHERE owner=? AND id=?", (pid, owner, cid))
        self._rename_profile(OLD_UNFILTERED_ID, "unfiltered")

    def _rename_profile(self, old, new):
        """Moves settings, chats and memories filed under profile id old to new (once; then a no-op)."""
        with self.lock:
            for owner, raw in self.db.execute("SELECT owner, doc FROM settings WHERE doc LIKE ?",
                                              (f'%"{old}"%',)).fetchall():
                try:
                    doc = json.loads(raw)
                except ValueError:
                    continue
                for p in doc.get("profiles") or []:
                    if isinstance(p, dict) and p.get("id") == old:
                        p["id"] = new
                        if p.get("name") == old.capitalize():
                            p["name"] = new.capitalize()
                d = doc.get("defaults")
                if isinstance(d, dict) and d.get("profile") == old:
                    d["profile"] = new
                self.db.execute("UPDATE settings SET doc=? WHERE owner=?", (json.dumps(doc, ensure_ascii=False), owner))
            for owner, cid, raw in self.db.execute("SELECT owner, id, doc FROM chats WHERE profile=?", (old,)).fetchall():
                try:
                    doc = json.loads(raw)
                except ValueError:
                    doc = None
                if isinstance(doc, dict) and doc.get("profile") == old:
                    doc["profile"] = new
                    raw = json.dumps(doc, ensure_ascii=False)
                self.db.execute("UPDATE chats SET profile=?, doc=? WHERE owner=? AND id=?", (new, raw, owner, cid))
            self.db.execute("UPDATE memories SET profile=? WHERE profile=?", (new, old))

    # ------------------------------------------------------------ settings
    def get_settings(self, owner):
        with self.lock:
            row = self.db.execute("SELECT doc, updated FROM settings WHERE owner=?", (owner,)).fetchone()
        doc = json.loads(row[0]) if row else {}
        doc["_updated"] = row[1] if row else 0
        return doc

    def put_settings(self, owner, patch):
        """Merges top-level keys of patch into the stored settings (a None value deletes the key)."""
        with self.lock:
            cur = self.get_settings(owner)
            cur.pop("_updated", None)
            for k, v in patch.items():
                if k.startswith("_"):
                    continue
                if v is None:
                    cur.pop(k, None)
                else:
                    cur[k] = v
            raw = json.dumps(cur, ensure_ascii=False)
            if len(raw) > MAX_SETTINGS_BYTES:
                raise ValueError("settings are too large")
            now = time.time()
            self.db.execute("INSERT INTO settings(owner, doc, updated) VALUES(?,?,?) "
                            "ON CONFLICT(owner) DO UPDATE SET doc=excluded.doc, updated=excluded.updated",
                            (owner, raw, now))
        cur["_updated"] = now
        return cur

    # ------------------------------------------------------------ chats
    def list_chats(self, owner):
        with self.lock:
            rows = self.db.execute("SELECT id, title, created, updated, pinned, rev, profile FROM chats WHERE owner=? "
                                   "ORDER BY updated DESC", (owner,)).fetchall()
        return [{"id": r[0], "title": r[1], "created": r[2], "updated": r[3], "pinned": bool(r[4]), "rev": r[5],
                 "profile": r[6]} for r in rows]

    def get_chat(self, owner, chat_id):
        with self.lock:
            row = self.db.execute("SELECT doc, rev FROM chats WHERE owner=? AND id=?", (owner, chat_id)).fetchone()
        if not row:
            return None
        doc = json.loads(row[0])
        doc["rev"] = row[1]
        return doc

    def _write(self, owner, doc, rev):
        doc["rev"] = rev
        raw = json.dumps(doc, ensure_ascii=False)
        if len(raw) > MAX_CHAT_BYTES:
            raise ValueError("this chat is too large to save")
        self.db.execute(
            "INSERT INTO chats(owner, id, doc, title, created, updated, pinned, rev, profile) VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(owner, id) DO UPDATE SET doc=excluded.doc, title=excluded.title, "
            "updated=excluded.updated, pinned=excluded.pinned, rev=excluded.rev, profile=excluded.profile",
            (owner, doc["id"], raw, doc.get("title"), doc.get("created"), doc.get("updated"),
             1 if doc.get("pinned") else 0, rev, chat_profile(doc)))
        return doc

    def put_chat(self, owner, doc, base_rev):
        """Saves a client's version of a chat. base_rev is the revision it was edited from
        (None/0 for a new chat). Raises Conflict(current) when the stored chat has moved on."""
        if not isinstance(doc, dict) or not CHAT_ID.match(str(doc.get("id", ""))):
            raise ValueError("bad chat id")
        if not isinstance(doc.get("messages"), list):
            raise ValueError("chat has no message list")
        doc = {k: v for k, v in doc.items() if k != "rev"}
        doc.setdefault("created", time.time() * 1000)
        doc["updated"] = doc.get("updated") or time.time() * 1000
        with self.lock:
            cur = self.get_chat(owner, doc["id"])
            if cur is not None and (base_rev or 0) != cur["rev"]:
                raise Conflict(cur)
            return self._write(owner, doc, (cur["rev"] if cur else 0) + 1)

    def update_chat(self, owner, chat_id, fn):
        """Server-side change: fn(doc) edits the stored chat in place. Returns the new doc or None."""
        with self.lock:
            cur = self.get_chat(owner, chat_id)
            if cur is None:
                return None
            if fn(cur) is False:
                return cur
            return self._write(owner, cur, cur["rev"] + 1)

    def delete_chat(self, owner, chat_id):
        with self.lock:
            self.db.execute("DELETE FROM chats WHERE owner=? AND id=?", (owner, chat_id))

    def delete_all_chats(self, owner):
        with self.lock:
            self.db.execute("DELETE FROM chats WHERE owner=?", (owner,))

    # ------------------------------------------------------------ memories (per account and profile)
    def list_memories(self, owner, profile):
        with self.lock:
            rows = self.db.execute("SELECT id, text, created FROM memories WHERE owner=? AND profile=? ORDER BY id",
                                   (owner, profile)).fetchall()
        return [{"id": r[0], "text": r[1], "created": r[2]} for r in rows]

    def get_memory(self, owner, profile, mid):
        with self.lock:
            r = self.db.execute("SELECT id, text, created FROM memories WHERE owner=? AND profile=? AND id=?",
                                (owner, profile, mid)).fetchone()
        return {"id": r[0], "text": r[1], "created": r[2]} if r else None

    def add_memory(self, owner, profile, text):
        """Saves a note (an existing one with the same words is returned instead). ValueError if empty or full."""
        text = re.sub(r"\s+", " ", str(text or "")).strip()[:MEMORY_CHARS]
        if not text:
            raise ValueError("the memory is empty")
        key = text.lower()
        with self.lock:
            mems = self.list_memories(owner, profile)
            for m in mems:
                if m["text"].lower() == key:
                    return m
            if len(mems) >= MAX_MEMORIES:
                raise ValueError(f"memory is full ({MAX_MEMORIES} notes); forget something first")
            now = time.time()
            cur = self.db.execute("INSERT INTO memories(owner, profile, text, created) VALUES(?,?,?,?)",
                                  (owner, profile, text, now))
        return {"id": cur.lastrowid, "text": text, "created": now}

    def delete_memory(self, owner, profile, mid):
        with self.lock:
            cur = self.db.execute("DELETE FROM memories WHERE owner=? AND profile=? AND id=?", (owner, profile, mid))
        return cur.rowcount > 0

    def clear_memories(self, owner, profile):
        with self.lock:
            self.db.execute("DELETE FROM memories WHERE owner=? AND profile=?", (owner, profile))

    # ------------------------------------------------------------ Code mode installs
    def add_install(self, owner, session, command, target, outcome):
        """Records an answered install request in Code mode (what, when, which session, allowed or not)."""
        with self.lock:
            self.db.execute("INSERT INTO code_installs(owner, at, session, command, target, outcome) VALUES(?,?,?,?,?,?)",
                            (owner, time.time(), session, str(command)[:2000], str(target)[:300], outcome))

    def list_installs(self, owner, limit=100):
        with self.lock:
            rows = self.db.execute("SELECT at, session, command, target, outcome FROM code_installs WHERE owner=? "
                                   "ORDER BY id DESC LIMIT ?", (owner, int(limit))).fetchall()
        return [dict(zip(("at", "session", "command", "target", "outcome"), r)) for r in rows]

    # ------------------------------------------------------------ Code mode session owners
    # A Code session belongs to the account that created it. Kept here, not in memory, so it
    # survives restarts; a later "share" feature can add a grants table keyed by session_id.
    def code_session_owner(self, sid):
        with self.lock:
            r = self.db.execute("SELECT owner FROM code_sessions WHERE session_id=?", (sid,)).fetchone()
        return r[0] if r else None

    def code_session_owners(self, sids):
        """{session id: owner} for those of sids that have one (one indexed lookup per batch)."""
        sids = [s for s in dict.fromkeys(sids) if isinstance(s, str)]
        out = {}
        with self.lock:
            for i in range(0, len(sids), 500):
                part = sids[i:i + 500]
                out.update(self.db.execute("SELECT session_id, owner FROM code_sessions WHERE session_id IN (%s)"
                                           % ",".join("?" * len(part)), part).fetchall())
        return out

    def claim_code_session(self, sid, owner, project=None):
        """Records owner for sid unless it already has one. Returns the owner now on record."""
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO code_sessions(session_id, owner, project, created) VALUES(?,?,?,?)",
                            (sid, owner_key(owner), project, time.time()))
            return self.code_session_owner(sid)

    def forget_code_session(self, sid):
        with self.lock:
            self.db.execute("DELETE FROM code_sessions WHERE session_id=?", (sid,))

    # ------------------------------------------------------------ files
    def _owner_dir(self, owner):
        d = os.path.join(self.files_dir, hashlib.sha256(owner.encode()).hexdigest()[:20])
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d

    def save_file(self, owner, name, mime, kind, data, meta=None, text=None):
        fid = secrets.token_urlsafe(12)
        d = self._owner_dir(owner)
        with open(os.path.join(d, fid), "wb") as f:
            f.write(data)
        if text is not None:
            with open(os.path.join(d, fid + ".txt"), "w", encoding="utf-8") as f:
                f.write(text)
        info = {"id": fid, "name": name, "mime": mime, "kind": kind, "size": len(data),
                "created": time.time(), **(meta or {})}
        with self.lock:
            self.db.execute("INSERT INTO files(owner, id, name, mime, kind, size, created, meta) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (owner, fid, name, mime, kind, len(data), info["created"], json.dumps(meta or {})))
        return info

    def get_file(self, owner, fid):
        if not FILE_ID.match(fid or ""):
            return None
        with self.lock:
            r = self.db.execute("SELECT id, name, mime, kind, size, created, meta FROM files "
                                "WHERE owner=? AND id=?", (owner, fid)).fetchone()
        if not r:
            return None
        info = {"id": r[0], "name": r[1], "mime": r[2], "kind": r[3], "size": r[4], "created": r[5],
                **json.loads(r[6] or "{}")}
        info["path"] = os.path.join(self._owner_dir(owner), fid)
        return info

    def file_text(self, owner, fid):
        f = self.get_file(owner, fid)
        if not f:
            return None
        try:
            with open(f["path"] + ".txt", encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return None

    def read_file_bytes(self, owner, fid):
        f = self.get_file(owner, fid)
        if not f:
            return None, None
        with open(f["path"], "rb") as fh:
            return f, fh.read()
