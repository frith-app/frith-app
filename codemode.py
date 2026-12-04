"""Code mode: the web UI's routes for Qwen Code (`qwen serve`, service local.qwen4.code).

Routes live under /api/code/ and are open only to the emails in `code_users` (webui.json),
or to the local account when Cloudflare Access is off. See code_bridge.py for how sessions
and approvals work, and docs/superpowers/specs/2026-12-04-code-mode-design.md.
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse

import code_bridge
import code_policy

DEFAULT_DAEMON = "http://127.0.0.1:4170"
SERVICE = "local.qwen4.code"
PING_S = 15

_cfg = {}
_store = None
_home = os.path.expanduser("~")
_hub = None
_owners = {}          # session id -> account that opened it (for the install log)
_lock = threading.Lock()


def configure(cfg, store, home=None, reopen=False):
    global _cfg, _store, _home, _hub
    shutdown()
    _cfg, _store = dict(cfg), store
    _home = os.path.realpath(home or os.path.expanduser("~"))
    _hub = None
    if reopen:
        # after a web UI restart, follow live sessions again so approvals don't stall
        threading.Thread(target=lambda: _safe(reopen_live, hub(), projects(), _list_sessions),
                         daemon=True, name="code-reopen").start()


def _safe(fn, *a):
    try:
        fn(*a)
    except (code_bridge.DaemonDown, RuntimeError, OSError):
        pass


def reopen_live(h, project_list, list_fn):
    for p in project_list:
        for item in list_fn(p):
            if item.get("live"):
                try:
                    h.open(item["id"], p)
                except (code_bridge.DaemonDown, RuntimeError):
                    pass


def stream_start(s, start, epoch):
    """Where a page's event stream starts, and whether the page must redraw from scratch:
    a page that followed another copy of the session (different epoch, or numbers beyond
    this copy's) gets everything again after a reset."""
    if (epoch and epoch != s.epoch) or start > s.n:
        return 0, True
    return start, False


def shutdown():
    global _hub
    if _hub:
        _hub.close_all()
    _hub = None


def allowed(email, cfg):
    if email is None:
        return not cfg.get("require_access")
    return email.strip().lower() in {u.strip().lower() for u in cfg.get("code_users") or []}


def code_home():
    return os.path.expanduser(_cfg.get("code_home") or "~/.config/qwen-code")


def _token():
    try:
        with open(os.path.join(code_home(), "server-token")) as f:
            return f.read().strip()
    except OSError:
        return ""


def hub():
    global _hub
    with _lock:
        if _hub is None:
            daemon = code_bridge.Daemon(_cfg.get("code_daemon") or DEFAULT_DAEMON, _token())
            _hub = code_bridge.Hub(daemon, on_install=_logged_install)
        return _hub


def _logged_install(sid, command, target, outcome):
    if _store:
        _store.add_install(_owners.get(sid, "local"), sid, command, target, outcome)
    if outcome == "allowed" and command and re.search(r"\bqwen\s+mcp\s+(add|remove)\b", command):
        threading.Thread(target=_reload_after_tool, args=(sid,), daemon=True).start()


def _reload_after_tool(sid, timeout=120):
    """After an approved `qwen mcp add/remove` finishes, make the daemon pick up the new plugin list."""
    s = hub().get(sid)
    if not s:
        return
    n0 = s.n
    end = time.time() + timeout
    while time.time() < end:
        for f in s.wait(n0, 5):
            n0 = f["n"]
            up = (f.get("data") or {}).get("update") or {}
            if up.get("sessionUpdate") == "tool_call_update" and up.get("status") in ("completed", "failed"):
                _reload_plugins(s.project)
                return


def _reload_plugins(project=None):
    try:
        hub().daemon.call("POST", "/workspace/mcp/reload", {"cwd": project} if project else {}, timeout=30)
    except code_bridge.DaemonDown:
        pass


# ---------------------------------------------------------------- projects
def projects():
    try:
        with open(os.path.join(code_home(), "projects.json")) as f:
            got = json.load(f)
        if isinstance(got, list) and all(isinstance(p, str) for p in got) and got:
            return [os.path.expanduser(p) for p in got]
    except (OSError, ValueError):
        pass
    return [os.path.join(_home, "Qwen Code")]


def _save_projects(paths):
    p = os.path.join(code_home(), "projects.json")
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(paths, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def _restart_service():
    if _cfg.get("code_service", SERVICE) is None:
        return
    shutdown()
    try:
        subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{_cfg.get('code_service', SERVICE)}"],
                       timeout=20, check=False, capture_output=True)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _project_arg(p):
    """The registered project matching p, or None."""
    if not isinstance(p, str):
        return None
    real = os.path.realpath(os.path.expanduser(p))
    for q in projects():
        if os.path.realpath(q) == real:
            return q
    return None


_REMOTE = re.compile(r"(?:github\.com[:/])([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def _git(path, *args):
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def repo_info(path):
    """{"repo": "owner/name" for a GitHub remote (else the remote's last part), "branch": ...}, None when not a repo."""
    url = _git(path, "config", "--get", "remote.origin.url")
    repo = None
    if url:
        m = _REMOTE.search(url)
        repo = m.group(1) if m else re.sub(r"\.git$", "", url.rstrip("/").split("/")[-1].split(":")[-1]) or None
    branch = _git(path, "symbolic-ref", "--short", "-q", "HEAD") if (url or _git(path, "rev-parse", "--git-dir")) else None
    return {"repo": repo, "branch": branch}


def list_all(project_list, list_fn):
    """Sessions of every project, newest first, each tagged with its project. A project whose
    list fails is skipped (the others still show)."""
    out = []
    for p in project_list:
        try:
            out.extend(dict(i, project=p) for i in list_fn(p))
        except (RuntimeError, code_bridge.DaemonDown):
            continue
    return sorted(out, key=lambda i: str(i.get("updatedAt") or ""), reverse=True)


# ---------------------------------------------------------------- plugins
def _settings_path():
    return os.path.join(code_home(), "settings.json")


def _read_settings():
    try:
        with open(_settings_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def plugins():
    out = []
    for name, c in (_read_settings().get("mcpServers") or {}).items():
        if isinstance(c, dict):
            out.append({"name": name, "command": c.get("command") or c.get("url") or c.get("httpUrl") or "",
                        "args": c.get("args") or [], "trust": c.get("trust") is True})
    return out


def _remove_plugin(name):
    s = _read_settings()
    servers = s.get("mcpServers") or {}
    if name not in servers:
        return False
    del servers[name]
    s["mcpServers"] = servers
    tmp = _settings_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _settings_path())
    return True


# ---------------------------------------------------------------- sessions
def _session_item(it):
    sid = it.get("sessionId") or it.get("id")
    return {"id": sid, "title": it.get("displayName") or it.get("title") or "New session",
            "updatedAt": it.get("updatedAt") or it.get("createdAt"),
            "busy": bool(it.get("hasActivePrompt")), "live": bool(it.get("live") or it.get("clientCount"))}


def _list_sessions(project):
    st, r = hub().daemon.call("GET", "/workspace/" + urllib.parse.quote(project, safe="") + "/sessions?limit=50")
    if st != 200:
        raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
    if isinstance(r, dict):
        items = r.get("sessions") or r.get("items") or r.get("data") or []
    else:
        items = r if isinstance(r, list) else []
    return [_session_item(i) for i in items if isinstance(i, dict) and (i.get("sessionId") or i.get("id"))]


def _session(sid, project):
    s = hub().get(sid)
    if s and s.alive:
        return s
    p = _project_arg(project)
    if not p:
        return None
    return hub().open(sid, p)


def _events(h, s, start, epoch=None):
    start, reset = stream_start(s, start, epoch)
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.send_header("Cache-Control", "no-cache, no-transform")
    h.send_header("X-Accel-Buffering", "no")
    for k, v in getattr(h, "SECURITY", {}).items():
        h.send_header(k, v)
    h.end_headers()
    n = start
    try:
        h.wfile.write(f": connected\n\n".encode())
        h.wfile.write(f"event: state\ndata: {json.dumps(dict(_state(s), reset=reset))}\n\n".encode())
        h.wfile.flush()
        while not s.closed:
            new = s.wait(n, PING_S)
            out = []
            for f in new:
                out.append(f"id: {f['n']}\ndata: {json.dumps(f, default=str)}\n\n")
                n = f["n"]
            h.wfile.write("".join(out).encode() if out else b": ping\n\n")
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass
    finally:
        h.close_connection = True


def _state(s):
    with s.cond:
        pending = [{"requestId": k, "install": v.get("install")} for k, v in s.pending.items()]
    return {"id": s.id, "epoch": s.epoch, "project": s.project, "alive": s.alive, "busy": s.busy, "pending": pending}


# ---------------------------------------------------------------- routes
def handle(h, method, path, query, email, owner, read_json):
    """Routes /api/code/*. Returns True if it handled the request."""
    if not path.startswith("/api/code/"):
        return False
    if not allowed(email, _cfg):
        h._json(403, {"error": "Code mode isn't available for this account."})
        return True
    sub = path[len("/api/code/"):]
    q1 = lambda k: (query.get(k) or [None])[0]  # noqa: E731

    def body_obj():
        b = read_json()
        if b is not None and not isinstance(b, dict):
            h._json(400, {"error": "Request body must be a JSON object."})
            return None
        return b
    try:
        if method == "GET" and sub == "status":
            return _status(h) or True
        if method == "GET" and sub == "sessions" and q1("project") == "all":
            hub().daemon.call("GET", "/health", timeout=3)   # raises DaemonDown -> 503 when it's down
            return h._json(200, {"sessions": list_all(projects(), _list_sessions)}) or True
        if method == "GET" and sub == "sessions":
            p = _project_arg(q1("project"))
            if not p:
                return h._json(400, {"error": "That folder isn't a Code project."}) or True
            return h._json(200, {"sessions": _list_sessions(p)}) or True
        if method == "POST" and sub == "sessions":
            body = body_obj()
            if body is None:
                return True
            p = _project_arg(body.get("project"))
            if not p:
                return h._json(400, {"error": "That folder isn't a Code project."}) or True
            s = hub().open_new(p)
            _owners[s.id] = owner
            return h._json(200, {"id": s.id, "project": s.project}) or True
        m = re.fullmatch(r"sessions/([\w-]{8,80})", sub)
        if m and method == "DELETE":
            p = _project_arg(q1("project"))
            if not p:
                return h._json(400, {"error": "That folder isn't a Code project."}) or True
            ok = hub().delete(m.group(1), p)
            return (h._json(200, {"ok": True}) if ok else
                    h._json(409, {"error": "Qwen Code couldn't delete this session. Stop it first, then try again."})) or True
        m = re.fullmatch(r"sessions/([\w-]{8,80})/(events|prompt|cancel|answer|state)", sub)
        if m:
            sid, action = m.groups()
            _owners[sid] = owner
            if method == "GET" and action == "events":
                s = _session(sid, q1("project"))
                if not s:
                    return h._json(404, {"error": "No such Code session."}) or True
                try:
                    start = max(0, int(q1("from") or 0))
                except ValueError:
                    start = 0
                return _events(h, s, start, q1("epoch")) or True
            if method == "GET" and action == "state":
                s = hub().get(sid)
                return (h._json(200, _state(s)) if s else h._json(404, {"error": "Not open."})) or True
            if method == "POST":
                body = body_obj()
                if body is None:
                    return True
                if action == "prompt":
                    text = str(body.get("text") or "").strip()
                    if not text:
                        return h._json(400, {"error": "Write a message first."}) or True
                    if not _session(sid, body.get("project")):
                        return h._json(404, {"error": "No such Code session."}) or True
                    return h._json(200, hub().prompt(sid, text[:100000])) or True
                if action == "cancel":
                    return h._json(200, {"ok": hub().cancel(sid)}) or True
                if action == "answer":
                    ok = hub().answer(sid, str(body.get("requestId") or ""), bool(body.get("allow")), email or "local")
                    return (h._json(200, {"ok": True}) if ok else
                            h._json(409, {"error": "This request was already answered or has ended."})) or True
        if method == "GET" and sub == "plugins":
            return h._json(200, {"plugins": plugins(), "installs": _store.list_installs(owner, 50) if _store else []}) or True
        m = re.fullmatch(r"plugins/([\w.@/-]{1,200})", sub)
        if m and method == "DELETE":
            if not _remove_plugin(m.group(1)):
                return h._json(404, {"error": "No such plugin."}) or True
            _reload_plugins()
            return h._json(200, {"ok": True}) or True
        if method == "PUT" and sub == "projects":
            body = body_obj()
            if body is None:
                return True
            return _put_projects(h, body.get("projects")) or True
        return h._json(404, {"error": "Not found."}) or True
    except code_bridge.DaemonDown:
        return h._json(503, {"error": "Code mode isn't running right now. It may still be starting; try again in a moment."}) or True
    except RuntimeError as e:
        return h._json(502, {"error": f"Qwen Code refused: {e}"}) or True


def _status(h):
    up, version = False, None
    try:
        st, r = hub().daemon.call("GET", "/health", timeout=3)
        up = st == 200
        if up:
            st2, caps = hub().daemon.call("GET", "/capabilities", timeout=3)
            version = (caps or {}).get("version") if isinstance(caps, dict) else None
    except code_bridge.DaemonDown:
        pass
    h._json(200, {"up": up, "version": version,
                  "projects": [dict({"path": p, "name": os.path.basename(p.rstrip("/")) or p}, **repo_info(p))
                               for p in projects()]})


def _put_projects(h, paths):
    if not isinstance(paths, list) or not paths or len(paths) > 20:
        return h._json(400, {"error": "Keep between 1 and 20 projects."})
    clean = []
    for p in paths:
        err = code_policy.check_project(p, _home)
        if err:
            return h._json(400, {"error": f"{p}: {err}"})
        real = os.path.realpath(os.path.expanduser(p))
        if real not in clean:
            clean.append(real)
    for a in clean:   # Qwen Code won't start with one project inside another
        for b in clean:
            if a != b and os.path.commonpath([a, b]) == a:
                return h._json(400, {"error": f"{b} is inside {a}. Projects can't be inside each other."})
    _save_projects(clean)
    _restart_service()
    h._json(200, {"projects": clean})
