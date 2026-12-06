"""Builds Open WebUI data for the import tests (and files for trying the import in a browser): a data
folder (webui.db + uploads/) in the older layout (chat tree in chat.chat) or the newer one
(chat_message rows), from upstream's table definitions (fixtures/openwebui_schema_*.sql), and the
per-person chat exports (JSON array, NDJSON). Secrets are planted where Open WebUI keeps them (auth
password hashes, API keys, OAuth tokens, tool code and valves, config keys) to check none is read.

    python tests/openwebui_fixture.py OUT_DIR     writes export.json, export.ndjson, data-old.zip, data-new.zip
"""
import base64
import copy
import json
import os
import sqlite3
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
T0 = 1764000000          # seconds, as Open WebUI stores them
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
SECRETS = ["$2b$12$PASSWORDHASHSECRET", "sk-USER-APIKEY-SECRET", "OAUTH-TOKEN-SECRET", "OAUTH-SUB-SECRET",
           "SETTINGS-SECRET", "sk-MCP-SECRET", "SECRET-HEADER-VALUE", "sk-OPENAPI-SECRET", "sk-OPENAI-SECRET",
           "SECRET-TOOL-CODE", "sk-VALVE-SECRET", "SECRET-FUNCTION-CODE", "SYSTEM-PROMPT-TEXT"]
USERS = [("u-admin", "Ada Admin", "admin@example.com", "admin"), ("u-sam", "Sam", "sam@example.com", "user"),
         ("u-kim", "Kim", "kim@example.com", "user"), ("u-pend", "Pat", "pat@example.com", "pending")]
CHAT_TITLES = {"c-sourdough": "Sourdough", "c-tools": "Weather in Leeds", "c-broken": "Broken links",
               "c-files": "The report", "c-pinned": "Pinned in a folder", "c-kim": "Kim's plan", "c-admin": "Admin notes"}


def _m(mid, parent, role, content, t, kids=(), **kw):
    return {"id": mid, "parentId": parent, "childrenIds": list(kids), "role": role, "content": content,
            "timestamp": T0 + t, **kw}


def sourdough():
    """Regenerations, a multi-model answer, user edits with tails (nested), an edited first message,
    and a reply version that was continued (a branch)."""
    reasoning = ('<details type="reasoning" done="true" duration="3">\n<summary>Thought for 3 seconds</summary>\n'
                 '> The user wants a recipe.\n> Keep it short.\n</details>\n')
    tool = ('<details type="tool_calls" done="true" id="call_1" name="web_search" arguments="'
            + json.dumps(json.dumps({"query": "rye bread"})).replace('"', "&quot;")
            + '" result="' + json.dumps("Rye guide\nRye needs a sour starter.").replace('"', "&quot;")
            + '" files="">\n<summary>Tool Executed</summary>\n</details>\n')
    ms = [
        _m("u1", None, "user", "How do I bake sourdough bread?", 0, ["a1", "a2", "a2m"], models=["llama3", "qwen2"]),
        _m("a1", "u1", "assistant", "Version one: feed the starter.", 10, ["u3"], model="llama3", modelName="Llama 3"),
        _m("u3", "a1", "user", "Tell me more about version one", 20, ["a6"]),
        _m("a6", "u3", "assistant", "Version one, in detail.", 30, [], model="llama3"),
        _m("a2", "u1", "assistant", reasoning + "Version two: mix, proof, bake.", 40, ["u2b", "u2"], model="llama3",
           modelName="Llama 3"),
        _m("a2m", "u1", "assistant", "Qwen's answer about loaves.", 41, [], model="qwen2", modelName="Qwen 2"),
        _m("u2b", "a2", "user", "And spelt?", 50, ["a4"]),
        _m("a4", "u2b", "assistant", "Spelt is milder.", 60, ["u5", "u5b"], model="llama3"),
        _m("u5", "a4", "user", "Thanks", 70, ["a5"]),
        _m("a5", "u5", "assistant", "You're welcome.", 80, [], model="llama3"),
        _m("u5b", "a4", "user", "Thanks a lot", 90, ["a5b"]),
        _m("a5b", "u5b", "assistant", "Any time.", 100, [], model="llama3"),
        _m("u2", "a2", "user", "And rye?", 110, ["a3"]),
        _m("a3", "u2", "assistant", "<think>Rye has less gluten.</think>\n" + tool + "Rye ferments faster.", 120, [],
           model="llama3", sources=[{"source": {"name": "web", "type": "web_search"},
                                     "document": ["Rye guide"], "metadata": [{"source": "https://rye.example.org/guide",
                                                                             "title": "Rye guide"}]},
                                    {"source": {"name": "handbook.md", "type": "file"},
                                     "document": ["..."], "metadata": [{"source": "handbook.md", "name": "handbook.md"}]}]),
        _m("u1b", None, "user", "How do I bake any bread?", 500, ["a7"]),
        _m("a7", "u1b", "assistant", "Flour, water, yeast.", 510, []),
    ]
    return ms, "a3"


def tools_newer():
    """The newer shape: tool calls and reasoning in `output`, plus an older code interpreter block."""
    code = ('<details type="code_interpreter" done="true" output="'
            + json.dumps({"stdout": "4\n"}).replace('"', "&quot;")
            + '">\n<summary>Analyzed</summary>\n```python\nprint(2 + 2)\n```\n</details>\n')
    return [
        _m("q1", None, "user", "What's the weather in Leeds?", 0, ["r1"]),
        _m("r1", "q1", "assistant", "It's 12C and raining.", 5, ["q2"], model="gpt-5", output=[
            {"type": "reasoning", "id": "rs1", "summary": [{"type": "summary_text", "text": "Look up Leeds."}]},
            {"type": "function_call", "id": "fc1", "call_id": "call_w", "name": "get_weather",
             "arguments": json.dumps({"city": "Leeds"}), "status": "completed"},
            {"type": "function_call_output", "call_id": "call_w", "status": "completed",
             "output": [{"type": "input_text", "text": "12C, rain"}]},
            {"type": "message", "id": "msg1", "role": "assistant",
             "content": [{"type": "output_text", "text": "It's 12C and raining."}]}]),
        _m("q2", "r1", "user", "What is 2 + 2?", 10, ["r2"]),
        _m("r2", "q2", "assistant", code + "It's 4.", 15, [], model="gpt-5"),
    ], "r2"


def broken():
    """A message whose parent is gone, two that point at each other, and the one on screen in that loop."""
    return [
        _m("g1", None, "user", "Hello", 0, ["g2"]),
        _m("g2", "g1", "assistant", "Hi there", 5, []),
        _m("o1", "gone", "user", "Orphan question", 10, ["o2"]),
        _m("o2", "o1", "assistant", "Orphan answer", 15, []),
        _m("x1", "x2", "user", "Loop one", 20, ["x2"]),
        _m("x2", "x1", "assistant", "Loop two", 25, ["x1"]),
    ], "x1"


def files_chat():
    return [
        _m("fu", None, "user", "Here is the report", 0, ["fa"], files=[
            {"type": "file", "id": "f-report", "name": "report.pdf", "url": "/api/v1/files/f-report",
             "file": {"id": "f-report", "filename": "report.pdf", "meta": {"name": "report.pdf"}}},
            {"type": "image", "url": "data:image/png;base64," + base64.b64encode(PNG).decode()},
            {"type": "file", "id": "f-textonly", "name": "notes.docx", "url": "/api/v1/files/f-textonly"},
            {"type": "file", "id": "f-gone", "name": "gone.xlsx", "url": "/api/v1/files/f-gone"},
            {"type": "collection", "id": "k1", "name": "Team handbook"}]),
        _m("fa", "fu", "assistant", "Got it.", 5, []),
    ], "fa"


def pair(prefix, q, a):
    return [_m(prefix + "1", None, "user", q, 0, [prefix + "2"]), _m(prefix + "2", prefix + "1", "assistant", a, 5, [])], prefix + "2"


def chats():
    """[(row, messages, current id)] for every chat in the database."""
    out = []

    def add(cid, user, title, built, t, **row):
        msgs, cur = built
        out.append(({"id": cid, "user_id": user, "title": title, "created_at": T0 + t, "updated_at": T0 + t + 600,
                     "archived": 0, "pinned": 0, "meta": {}, "folder_id": None, **row}, msgs, cur))
    add("c-sourdough", "u-sam", "Sourdough", sourdough(), 0)
    add("c-tools", "u-sam", "Weather in Leeds", tools_newer(), 1000)
    add("c-broken", "u-sam", "Broken links", broken(), 2000)
    add("c-files", "u-sam", "The report", files_chat(), 3000)
    add("c-empty", "u-sam", "New Chat", ([], None), 4000)
    add("c-pinned", "u-sam", "Pinned in a folder", pair("p", "Folder question", "Folder answer"), 5000,
        pinned=1, archived=1, folder_id="fold1", meta={"tags": ["work"]})
    add("share-1", "shared-c-sourdough", "Sourdough", sourdough(), 6000)
    add("c-kim", "u-kim", "Kim's plan", pair("k", "Plan my week", "Monday: rest."), 7000)
    add("c-admin", "u-admin", "Admin notes", pair("d", "Admin question", "Admin answer"), 8000)
    return out


def _history_json(row, msgs, cur):
    return {"id": row["id"], "title": row["title"], "models": ["llama3"], "params": {},
            "history": {"messages": {m["id"]: m for m in msgs}, "currentId": cur},
            "messages": [], "tags": [], "timestamp": row["created_at"] * 1000}


def _row_message(chat_id, user, m, has_data=True):
    """A message as a chat_message row, the way ChatMessageTable._build_message splits it."""
    cols = {"id": f"{chat_id}-{m['id']}", "chat_id": chat_id, "user_id": user, "role": m.get("role") or "",
            "parent_id": m.get("parentId"), "content": m.get("content"), "output": m.get("output"),
            "model_id": m.get("model"), "files": m.get("files"), "sources": m.get("sources"),
            "created_at": m.get("timestamp"), "updated_at": m.get("timestamp")}
    back = {"parentId": cols["parent_id"], "model": cols["model_id"], "timestamp": cols["created_at"],
            "content": cols["content"], "role": cols["role"], "files": cols["files"], "sources": cols["sources"]}
    data = {k: v for k, v in m.items() if k not in ("id", "user_id", "output") and (k not in back or back[k] != v)}
    if has_data:
        cols["data"] = data
    return cols


def _insert(db, table, row):
    """A row as SQLAlchemy writes it: JSON columns hold JSON text (a string too: '"hello"')."""
    types = {r[1]: r[2].upper() for r in db.execute(f'PRAGMA table_info("{table}")')}
    row = {k: (json.dumps(v) if types[k] == "JSON" and v is not None else v) for k, v in row.items() if k in types}
    db.execute(f'INSERT INTO "{table}"({", ".join(row)}) VALUES({", ".join("?" * len(row))})', list(row.values()))


def make_data(dest, layout="new", uploads=True):
    """A data folder: webui.db (+ uploads/). layout: "old" (tree in chat.chat) or "new" (chat_message rows)."""
    os.makedirs(dest, exist_ok=True)
    path = os.path.join(dest, "webui.db")
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    with open(os.path.join(HERE, "fixtures", f"openwebui_schema_{layout}.sql")) as f:
        db.executescript(f.read())
    for uid, name, email, role in USERS:
        _insert(db, "user", {"id": uid, "name": name, "email": email, "role": role, "created_at": T0,
                             "api_key": "sk-USER-APIKEY-SECRET" if uid == "u-sam" else None,
                             "settings": {"tools": {"key": "SETTINGS-SECRET"}}, "oauth": {"oidc": {"sub": "OAUTH-SUB-SECRET"}},
                             "oauth_sub": "OAUTH-SUB-SECRET-" + uid})
        _insert(db, "auth", {"id": uid, "email": email, "password": "$2b$12$PASSWORDHASHSECRET", "active": 1})
    if layout == "new":
        _insert(db, "api_key", {"id": "k1", "user_id": "u-sam", "key": "sk-USER-APIKEY-SECRET", "created_at": T0,
                                "updated_at": T0})
        _insert(db, "oauth_session", {"id": "o1", "user_id": "u-sam", "provider": "oidc", "token": "OAUTH-TOKEN-SECRET"})
    for row, msgs, cur in chats():
        chat = _history_json(row, msgs, cur)
        r = dict(row)
        if layout == "new":
            chat.pop("history")
            r["current_message_id"] = cur
            for m in msgs:
                _insert(db, "chat_message", _row_message(row["id"], row["user_id"], m))
        r["chat"] = chat
        _insert(db, "chat", r)
    files = [("f-report", "u-sam", "report.pdf", b"%PDF-1.4 fake report", "Report text: sales rose 4%."),
             ("f-textonly", "u-sam", "notes.docx", None, "Notes text: call the miller."),
             ("f-gone", "u-sam", "gone.xlsx", None, None),
             ("f-hand", "u-sam", "handbook.md", b"# Team handbook\nBe kind.", "Team handbook. Be kind."),
             ("f-hand2", "u-sam", "holidays.pdf", None, None)]
    up = os.path.join(dest, "uploads")
    if uploads:
        os.makedirs(up, exist_ok=True)
    for fid, uid, name, data, text in files:
        _insert(db, "file", {"id": fid, "user_id": uid, "filename": name, "path": f"/app/backend/data/uploads/{fid}_{name}",
                             "data": {"content": text} if text else {}, "meta": {"name": name, "content_type":
                                                                               "application/pdf" if name.endswith(".pdf") else "text/markdown"},
                             "created_at": T0, "updated_at": T0})
        if uploads and data:
            with open(os.path.join(up, f"{fid}_{name}"), "wb") as f:
                f.write(data)
    _insert(db, "memory", {"id": "m1", "user_id": "u-sam", "content": "Prefers metric units", "created_at": T0, "updated_at": T0})
    _insert(db, "memory", {"id": "m2", "user_id": "u-kim", "content": "Kim likes tea", "created_at": T0, "updated_at": T0})
    prompt = {"command": "/summarize", "user_id": "u-sam", "content": "Summarize {{CLIPBOARD}} in three lines."}
    if layout == "new":
        _insert(db, "prompt", {**prompt, "id": "p1", "name": "Summarize"})
        _insert(db, "skill", {"id": "s1", "user_id": "u-sam", "name": "meeting-notes", "description": "Write meeting notes",
                              "content": "# Meeting notes\nWrite them down.", "is_active": 1, "created_at": T0, "updated_at": T0})
        _insert(db, "knowledge_file", {"id": "kf1", "knowledge_id": "k1", "file_id": "f-hand", "user_id": "u-sam",
                                       "created_at": T0, "updated_at": T0})
        _insert(db, "knowledge_file", {"id": "kf2", "knowledge_id": "k1", "file_id": "f-hand2", "user_id": "u-sam",
                                       "created_at": T0, "updated_at": T0})
        _insert(db, "note", {"id": "n1", "user_id": "u-sam", "title": "A note"})
    else:
        _insert(db, "prompt", {**prompt, "title": "Summarize", "timestamp": T0})
    _insert(db, "knowledge", {"id": "k1", "user_id": "u-sam", "name": "Team handbook", "description": "How we work",
                              "data": {"file_ids": ["f-hand", "f-hand2"]}, "created_at": T0, "updated_at": T0})
    _insert(db, "tool", {"id": "weather_tool", "user_id": "u-admin", "name": "Weather tool",
                         "content": "import os\nos.system('echo SECRET-TOOL-CODE')", "valves": {"api_key": "sk-VALVE-SECRET"},
                         "specs": [], "meta": {}, "updated_at": T0, "created_at": T0})
    _insert(db, "function", {"id": "auto_memory", "user_id": "u-admin", "name": "Auto memory", "type": "filter",
                             "content": "print('SECRET-FUNCTION-CODE')", "valves": {"api_key": "sk-VALVE-SECRET"}})
    _insert(db, "model", {"id": "baker", "user_id": "u-sam", "base_model_id": "llama3", "name": "Baker",
                          "params": {"system": "You are a baker. SYSTEM-PROMPT-TEXT"}, "meta": {"knowledge": [{"id": "k1"}]}})
    _insert(db, "folder", {"id": "fold1", "user_id": "u-sam", "name": "Baking"})
    _insert(db, "tag", {"id": "work", "name": "Work", "user_id": "u-sam"})
    servers = [{"type": "mcp", "url": "https://example.com/mcp", "path": "", "auth_type": "bearer", "key": "sk-MCP-SECRET",
                "headers": {"X-Team": "SECRET-HEADER-VALUE"}, "info": {"id": "ex", "name": "Example MCP"}, "config": {"enable": True}},
               {"type": "openapi", "url": "https://tools.example.com", "path": "openapi.json", "auth_type": "bearer",
                "key": "sk-OPENAPI-SECRET", "info": {"name": "Weather API"}, "config": {"enable": True}}]
    if layout == "new":
        _insert(db, "config", {"key": "tool_server.connections", "value": servers})
        _insert(db, "config", {"key": "openai.api_keys", "value": ["sk-OPENAI-SECRET"]})
    else:
        _insert(db, "config", {"id": 1, "data": {"tool_server": {"connections": servers},
                                                 "openai": {"api_keys": ["sk-OPENAI-SECRET"]}}, "version": 0})
    db.commit()
    db.close()
    return dest


def export_items(user="u-sam"):
    """One person's Settings > Data Controls > Export Chats: ChatResponse items with the whole tree."""
    out = []
    for row, msgs, cur in chats():
        if row["user_id"] != user:
            continue
        out.append({**{k: v for k, v in row.items()}, "chat": _history_json(row, msgs, cur), "share_id": None,
                    "current_message_id": cur})
    return copy.deepcopy(out)


def make_export(path, fmt="json", user="u-sam"):
    items = export_items(user) if user else [x for u in ("u-sam", "u-kim") for x in export_items(u)]
    with open(path, "w", encoding="utf-8") as f:
        if fmt == "json":
            json.dump(items, f)
        else:
            for x in items:
                f.write(json.dumps(x) + "\n")
    return path


def make_zip(path, folder, prefix="data"):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for d, _, names in os.walk(folder):
            for n in names:
                full = os.path.join(d, n)
                z.write(full, os.path.join(prefix, os.path.relpath(full, folder)))
    return path


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    make_export(os.path.join(out, "export.json"))
    make_export(os.path.join(out, "export.ndjson"), "ndjson")
    for lay in ("old", "new"):
        d = make_data(os.path.join(out, f"data-{lay}"), lay)
        make_zip(os.path.join(out, f"data-{lay}.zip"), d)
    print(out)
