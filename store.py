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

# Cross-chat recall: every chat's words (user text, finished replies, the gist) as rows of chat_msgs,
# searched through the full-text index chat_fts. Bump INDEX_VERSION when index_entries changes: the
# startup backfill then indexes every chat again.
INDEX_VERSION = "1"
INDEX_BODY_CHARS = 20000           # per row; the rest of a very long reply isn't searchable
SEARCH_CHATS = 5
SEARCH_SNIPPETS = 2
SEARCH_OUT_CHARS = 1200
WINDOW_CHARS = 1500
CJK = re.compile(r"[⺀-鿿가-힯豈-﫿\U00020000-\U0002fa1f]")


def branch_walk(messages):
    """(message list, path) for each of a chat's message lists: `messages` (the path on screen), then
    the tails kept with each earlier version of an edited user message (m["alts"][k]["tail"]), at any
    depth. path is the version switches that show that list: [{"id": message id, "n": version}].
    Iterative, so a deeply branched chat can't hit the recursion limit; anything malformed is skipped."""
    todo = [(messages, [])]
    while todo:
        lst, path = todo.pop()
        if not isinstance(lst, list):
            continue
        yield lst, path
        for m in lst:
            if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("alts"), list):
                todo.extend((a["tail"], path + [{"id": m.get("id"), "n": a.get("n")}]) for a in m["alts"]
                            if isinstance(a, dict) and isinstance(a.get("tail"), list))


def branch_lists(messages):
    for lst, _ in branch_walk(messages):
        yield lst


def iter_messages(messages):
    """Every message in a chat, including those in the hidden tails of earlier branches."""
    for lst in branch_lists(messages):
        for m in lst:
            if isinstance(m, dict):
                yield m


def index_entries(doc):
    """What of a chat is searchable: [(msg id, role, at, body, path)]. The user's words and the finished
    replies (on screen, earlier versions of a message, and in hidden branch tails), plus the chat's gist.
    Never reasoning, tool calls or tool output."""
    out = []

    def add(mid, role, at, body, path):
        if isinstance(body, str) and body.strip():
            out.append((mid if isinstance(mid, str) else None, role,
                        at if isinstance(at, (int, float)) else None, body[:INDEX_BODY_CHARS], path))
    for lst, path in branch_walk(doc.get("messages")):
        for m in lst:
            if not isinstance(m, dict):
                continue
            role, mid = m.get("role"), m.get("id")
            key = "text" if role == "user" else "content" if role == "assistant" else None
            if not key or (role == "assistant" and m.get("streaming")):
                continue
            add(mid, role, m.get("at"), m.get(key), path)
            for a in m.get("alts") or []:   # earlier versions of this message (their own words)
                if isinstance(a, dict) and a.get(key) != m.get(key):
                    add(mid, role, a.get("at"), a.get(key), path + [{"id": mid, "n": a.get("n")}])
    if isinstance(doc.get("gist"), str):
        add(None, "gist", None, doc["gist"], [])
    return out


def search_terms(query):
    """(terms for the trigram index, short terms for a plain substring match) from what the model asked.
    Each term is matched as a quoted string, so nothing in the query can be read as search syntax.
    A long run of Chinese/Japanese/Korean (written without spaces) is split into overlapping 3-character
    pieces, so a phrase still finds the words it shares with a chat."""
    words = re.findall(r"[^\s\"'“”‘’`,，、。.!?！？;；:：()（）\[\]{}<>《》*^+\-|/\\~]+", str(query or ""))
    long_, short = [], []
    for w in words[:16]:
        if CJK.search(w) and len(w) > 4:
            long_ += [w[i:i + 3] for i in range(0, len(w) - 2)][:8]
        elif len(w) >= 3:
            long_.append(w)
        else:
            short.append(w)
    dedupe = lambda xs: list(dict.fromkeys(x.lower() for x in xs))[:16]  # noqa: E731
    return dedupe(long_), dedupe(short)


def _snippet(body, terms, width=80):
    """About `width` characters of body around the first term it contains, on one line."""
    flat = re.sub(r"\s+", " ", body).strip()
    low = flat.lower()
    hits = [i for i in (low.find(t) for t in terms) if i >= 0]
    at = min(hits) if hits else 0
    start = max(0, at - width // 3)
    end = min(len(flat), start + width)
    start = max(0, end - width)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def _day(ms):
    try:
        return time.strftime("%Y-%m-%d", time.localtime(float(ms) / 1000))
    except (TypeError, ValueError, OverflowError, OSError):
        return "date unknown"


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
            CREATE TABLE IF NOT EXISTS chat_msgs (
                rowid INTEGER PRIMARY KEY, owner TEXT NOT NULL, profile TEXT, chat_id TEXT NOT NULL,
                msg_id TEXT, role TEXT NOT NULL, at REAL, body TEXT NOT NULL, path TEXT);
            CREATE INDEX IF NOT EXISTS chat_msgs_chat ON chat_msgs(owner, chat_id);
            CREATE TABLE IF NOT EXISTS chat_index (
                owner TEXT NOT NULL, chat_id TEXT NOT NULL, hash TEXT, PRIMARY KEY (owner, chat_id));
        """)
        self.fts = self._make_fts()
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

    def _make_fts(self):
        """The full-text index over chat_msgs.body, kept in step by triggers. Tokenizer: trigram (any
        3 characters in a row), because users write in Chinese as well as English: unicode61 would read
        a whole unspaced Chinese sentence as one word, and porter stemming is English-only. Trigram finds
        any word of 3+ characters in any script, and substrings ("invoice" in "invoices"); terms of 1-2
        characters fall back to a plain substring match (search_chats). Without FTS5 trigram support
        (SQLite < 3.34) search still works by substring alone."""
        try:
            self.db.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS chat_fts USING fts5(
                    body, content='chat_msgs', content_rowid='rowid', tokenize='trigram case_sensitive 0');
                CREATE TRIGGER IF NOT EXISTS chat_msgs_ai AFTER INSERT ON chat_msgs BEGIN
                    INSERT INTO chat_fts(rowid, body) VALUES (new.rowid, new.body); END;
                CREATE TRIGGER IF NOT EXISTS chat_msgs_ad AFTER DELETE ON chat_msgs BEGIN
                    INSERT INTO chat_fts(chat_fts, rowid, body) VALUES ('delete', old.rowid, old.body); END;
                CREATE TRIGGER IF NOT EXISTS chat_msgs_au AFTER UPDATE ON chat_msgs BEGIN
                    INSERT INTO chat_fts(chat_fts, rowid, body) VALUES ('delete', old.rowid, old.body);
                    INSERT INTO chat_fts(rowid, body) VALUES (new.rowid, new.body); END;
            """)
            return True
        except sqlite3.OperationalError as e:
            import sys
            sys.stderr.write(f"store: no full-text index ({e}); chat search uses substring matching\n")
            return False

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
            self.db.execute("UPDATE chat_msgs SET profile=? WHERE profile=?", (new, old))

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
        self.index_chat(owner, doc)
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
            self.db.execute("DELETE FROM chat_msgs WHERE owner=? AND chat_id=?", (owner, chat_id))
            self.db.execute("DELETE FROM chat_index WHERE owner=? AND chat_id=?", (owner, chat_id))

    def delete_all_chats(self, owner):
        with self.lock:
            self.db.execute("DELETE FROM chats WHERE owner=?", (owner,))
            self.db.execute("DELETE FROM chat_msgs WHERE owner=?", (owner,))
            self.db.execute("DELETE FROM chat_index WHERE owner=?", (owner,))

    # ------------------------------------------------------------ cross-chat search
    def index_chat(self, owner, doc):
        """Brings a chat's rows in chat_msgs (and so chat_fts) up to date with doc. Skipped when the
        searchable text and profile are unchanged since the last time (a hash), so the many saves that
        only touch titles, pins, steps or streaming state cost one small lookup. Never raises: search
        is a convenience and must not stop a chat from saving (the backfill retries a failed one)."""
        cid = doc.get("id")
        try:
            entries = index_entries(doc)
            prof = chat_profile(doc)
            digest = INDEX_VERSION + ":" + hashlib.sha1(json.dumps(
                [prof, entries], ensure_ascii=False, default=str).encode()).hexdigest()
            with self.lock:
                row = self.db.execute("SELECT hash FROM chat_index WHERE owner=? AND chat_id=?", (owner, cid)).fetchone()
                if row and row[0] == digest:
                    return False
                self.db.execute("SAVEPOINT idx")
                try:
                    self.db.execute("DELETE FROM chat_msgs WHERE owner=? AND chat_id=?", (owner, cid))
                    self.db.executemany(
                        "INSERT INTO chat_msgs(owner, profile, chat_id, msg_id, role, at, body, path) VALUES(?,?,?,?,?,?,?,?)",
                        [(owner, prof, cid, mid, role, at, body, json.dumps(path) if path else None)
                         for mid, role, at, body, path in entries])
                    self.db.execute("INSERT INTO chat_index(owner, chat_id, hash) VALUES(?,?,?) "
                                    "ON CONFLICT(owner, chat_id) DO UPDATE SET hash=excluded.hash", (owner, cid, digest))
                    self.db.execute("RELEASE idx")
                except BaseException:
                    self.db.execute("ROLLBACK TO idx")
                    self.db.execute("RELEASE idx")
                    raise
            return True
        except Exception as e:  # noqa: BLE001
            import sys
            sys.stderr.write(f"store: couldn't index chat {cid}: {type(e).__name__}: {e}\n")
            return False

    def backfill_index(self, batch=25, pause=0.05, should_stop=None):
        """Indexes chats that aren't yet (or were by an older INDEX_VERSION), a batch at a time with the
        lock let go in between, so it can run in a thread at startup without holding up requests. Each
        chat is indexed in one transaction: interrupted, it starts again where it was. Returns how many."""
        done = 0
        stale = INDEX_VERSION + ":%"
        while not (should_stop and should_stop()):
            with self.lock:
                rows = self.db.execute(
                    "SELECT c.owner, c.id FROM chats c LEFT JOIN chat_index i ON i.owner=c.owner AND i.chat_id=c.id "
                    "WHERE i.hash IS NULL OR i.hash NOT LIKE ? LIMIT ?", (stale, batch)).fetchall()
            if not rows:
                break
            progressed = False
            for owner, cid in rows:
                with self.lock:
                    doc = self.get_chat(owner, cid)
                    if doc is None:
                        continue
                    if self.index_chat(owner, doc):
                        progressed = True
                    else:   # unreadable: mark it so the loop moves on (a later save indexes it)
                        self.db.execute("INSERT INTO chat_index(owner, chat_id, hash) VALUES(?,?,?) ON CONFLICT(owner, chat_id) "
                                        "DO UPDATE SET hash=excluded.hash", (owner, cid, INDEX_VERSION + ":failed"))
                done += 1
            if pause:
                time.sleep(pause)
            if not progressed and len(rows) < batch:
                break
        return done

    def _scope_sql(self, profiles):
        """WHERE clause for chats of a profile. profiles: (profile id, is the account's first profile,
        all profile ids). Chats filed under no profile, or one since deleted, continue with the first."""
        pid, first, known = profiles
        if not first:
            return "m.profile = ?", [pid]
        known = [k for k in known if k] or [pid]
        return (f"(m.profile = ? OR m.profile IS NULL OR m.profile NOT IN ({','.join('?' * len(known))}))",
                [pid, *known])

    def search_chats(self, owner, profiles, query, exclude_chat=None):
        """The chats of one owner and profile that best match query, ranked by bm25: up to SEARCH_CHATS
        of {"id", "title", "date", "hits": [{"msg", "role", "path", "snippet"}]} (SEARCH_SNIPPETS each)."""
        long_, short = search_terms(query)
        if not long_ and not short:
            return []
        scope, sargs = self._scope_sql(profiles)
        base = ("FROM chat_msgs m JOIN chats c ON c.owner=m.owner AND c.id=m.chat_id "
                f"WHERE m.owner=? AND {scope} AND m.chat_id != ?")
        args = [owner, *sargs, exclude_chat or ""]
        rows = []
        with self.lock:
            if long_ and self.fts:
                # each term quoted (a " inside doubled), joined by OR: no user text is read as FTS syntax
                match = " OR ".join('"' + t.replace('"', '""') + '"' for t in long_)
                rows = self.db.execute(
                    "SELECT m.chat_id, m.msg_id, m.role, m.body, m.path, c.title, c.updated "
                    f"FROM chat_fts JOIN chat_msgs m ON m.rowid = chat_fts.rowid "
                    f"JOIN chats c ON c.owner=m.owner AND c.id=m.chat_id "
                    f"WHERE chat_fts MATCH ? AND m.owner=? AND {scope} AND m.chat_id != ? "
                    "ORDER BY bm25(chat_fts) LIMIT 200", [match, *args]).fetchall()
            # short words (two Chinese characters, "AI") are too short for the trigram index; without
            # the index at all, every word goes this way
            terms = short if self.fts else long_ + short
            if not rows and terms:
                like = " OR ".join("m.body LIKE ? ESCAPE '\\'" for _ in terms)
                esc = ["%" + re.sub(r"([\\%_])", r"\\\1", t) + "%" for t in terms]
                rows = self.db.execute(f"SELECT m.chat_id, m.msg_id, m.role, m.body, m.path, c.title, c.updated "
                                       f"{base} AND ({like}) ORDER BY c.updated DESC LIMIT 200", args + esc).fetchall()
        terms = long_ + short
        out, by_id = [], {}
        for cid, mid, role, body, path, title, updated in rows:
            hit = by_id.get(cid)
            if hit is None:
                if len(out) >= SEARCH_CHATS:
                    continue
                hit = by_id[cid] = {"id": cid, "title": title or "Untitled chat", "date": _day(updated), "hits": []}
                out.append(hit)
            if len(hit["hits"]) < SEARCH_SNIPPETS and all(h["msg"] != mid or h["role"] != role for h in hit["hits"]):
                hit["hits"].append({"msg": mid, "role": role, "path": json.loads(path) if path else [],
                                    "snippet": _snippet(body, terms)})
        return out

    def chat_window(self, owner, profiles, chat_id, around_msg=None, chars=WINDOW_CHARS):
        """About `chars` characters of one chat of this owner and profile, around message around_msg
        (else from the start), in the branch that holds it. None if there's no such chat for them."""
        scope, sargs = self._scope_sql(profiles)
        with self.lock:
            ok = self.db.execute(f"SELECT 1 FROM chats m WHERE m.owner=? AND m.id=? AND {scope}",
                                 [owner, chat_id, *sargs]).fetchone()
            doc = self.get_chat(owner, chat_id) if ok else None
        if doc is None:
            return None
        lists = list(branch_walk(doc.get("messages")))
        lst, path = lists[0] if lists else ([], [])
        if around_msg:
            lst, path = next(((l, p) for l, p in lists if any(isinstance(m, dict) and m.get("id") == around_msg for m in l)),
                             (lst, path))
        entries = [(m.get("id"), m.get("role"), m.get("text") if m.get("role") == "user" else m.get("content"))
                   for m in lst if isinstance(m, dict) and m.get("role") in ("user", "assistant") and not m.get("streaming")]
        entries = [(i, r, re.sub(r"\n{3,}", "\n\n", t).strip()) for i, r, t in entries if isinstance(t, str) and t.strip()]
        at = next((k for k, e in enumerate(entries) if e[0] == around_msg), 0)
        each = max(200, chars // 3)
        clip = lambda t: t if len(t) <= each else t[:each - 1].rstrip() + "…"  # noqa: E731
        line = lambda e: f"[{'user' if e[1] == 'user' else 'you (assistant)'}, msg={e[0]}] {clip(e[2])}"  # noqa: E731
        lo = hi = at
        picked = [line(entries[at])] if entries else []
        used = len(picked[0]) if picked else 0
        while entries and (lo > 0 or hi < len(entries) - 1):
            grew = False
            for side in (1, -1):
                k = hi + 1 if side > 0 else lo - 1
                if 0 <= k < len(entries):
                    t = line(entries[k])
                    if used + len(t) > chars:
                        continue
                    used += len(t)
                    grew = True
                    if side > 0:
                        hi = k
                        picked.append(t)
                    else:
                        lo = k
                        picked.insert(0, t)
            if not grew:
                break
        return {"id": chat_id, "title": doc.get("title") or "Untitled chat", "date": _day(doc.get("updated")),
                "path": path, "msg": around_msg if around_msg and entries and entries[at][0] == around_msg else None,
                "gist": doc.get("gist") if isinstance(doc.get("gist"), str) else None,
                "text": "\n".join(picked), "more_before": lo > 0, "more_after": hi < len(entries) - 1}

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
