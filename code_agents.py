"""Coding agents behind Code mode, and the one interface Frith drives them through.

code_bridge.Hub, codemode.py and static/code.js know nothing about any one agent: everything
agent-specific (transport, session routes, event envelopes, tool names and argument keys,
permission options, models and settings, plugins) lives in an adapter here.

Adapter interface
-----------------
    name, label        "qwen", "Qwen Code"
    description        one plain line for the agent picker
    capabilities       {"resume", "list", "delete", "models", "images": bool,
                        "options": {key: (values...)}}  - the page hides what an agent lacks
                        (no attach button without images, no thinking pill without options["effort"]);
                        resume False: a session can't be continued once its agent stopped
    service            how it is launched: a service name for hostos.restart_service, or None
    ping()             raises AgentDown when the agent can't be reached
    health()           (up, version); never raises

    open(project, prefs, owner=None) -> (sid, cwd)    a new session working in project for owner
                                             (the account that creates it; Frith passes it when known)
    load(sid, project) -> (history, cwd)     an existing session made live again; history is
                                             Frith frames (permission frames already answered
                                             carry "settled": True, so they are shown, not voted on)
    list(project) -> [{"id", "title", "updatedAt", "busy", "live"}]
    delete(sid, project) -> bool             ends it and deletes its history (a session never
                                             saved counts as deleted)
    prompt(sid, blocks)                      blocks: [{"type": "text", "text"}] + refs from attach()
    attach(sid, data, ctype, name) -> ref    {"attachmentId", ...} for a later prompt
    cancel(sid) -> bool
    set_model(sid, model), set_option(sid, key, value)    key from capabilities["options"]
    answer(sid, rid, allow) -> bool          a one-time Allow or Reject; "always" options are never
                                             offered or chosen
    events(sid, stopped)                     iterator of Frith frames, reconnecting as needed, until
                                             the session ends (session_end) or stopped() is true
    normalize(raw_tool) -> code_policy.Intent
  Optional project/plugin hooks: add_project(path) -> True | False (needs a restart) | None (down),
    remove_project(path), plugins(), remove_plugin(name), reload_plugins(project),
    changes_plugins(command) -> bool (an approved command changed the agent's plugins)
  Errors: AgentDown when the agent can't be reached; RuntimeError(message) when it refuses.

Frith frames (what events() and load() yield; the Hub numbers and keeps them, the page draws them)
------------
    {"type": "message_chunk", "text"}              the agent's reply, streamed
    {"type": "thought_chunk", "text"}
    {"type": "user_chunk", "text"[, "file": {"name", "image"}]}    the user's message (replays)
    {"type": "tool", "id", ...}   a tool call or an update to it; only known fields are present:
        kind (code_policy.KINDS or another ACP kind), title, name (the agent's tool name),
        status (pending|in_progress|completed|failed), command, path, description,
        content [{"type": "text", "text"} | {"type": "diff", "path", "oldText", "newText"}],
        locations [{"path", "line"}]
    {"type": "permission", "rid", "tool": {tool fields}, "intent": Intent[, "settled": True]}
    {"type": "resolved", "rid", "allowed": bool}   the agent took an answer (from anyone)
    {"type": "turn_start"}                          a queued prompt started
    {"type": "turn_end", "reason": complete|cancelled|error[, "stop_reason"][, "error"]}
    {"type": "session_end"[, "error": text][, "resumable": False]}   the session stopped; "error" says
                                                    why when it wasn't asked to; resumable False: it can't
                                                    be continued (the agent can't pick a session up again)
    {"type": "notice", "text"}                      something Frith did on the user's behalf, in plain words
    {"type": "bad_frame"}                           something the adapter couldn't read
  The Hub adds its own: busy, prefs, auto_approved, answered, reset, history_trimmed.
"""
import json
import os
import re
import shlex
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import code_policy

READ_TIMEOUT = 45          # qwen serve sends a heartbeat every 15 s


class AgentDown(Exception):
    pass


def _err(r, st):
    return (r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}"


def _dict(v):
    return v if isinstance(v, dict) else {}


# ---------------------------------------------------------------- Qwen Code (`qwen serve`)
class QwenHTTP:
    """HTTP to `qwen serve`: JSON calls, raw uploads and the SSE stream, with its bearer token."""

    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token

    def headers(self, extra=None):
        h = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        h.update(extra or {})
        return h

    def _send(self, req, timeout):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise AgentDown(str(e)) from e
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    def call(self, method, path, body=None, timeout=15, headers=None):
        """Returns (status, parsed JSON or None). Raises AgentDown if the daemon can't be reached."""
        data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
        return self._send(urllib.request.Request(self.base + path, data=data, method=method,
                                                 headers=self.headers(headers)), timeout)

    def upload(self, path, data, ctype, timeout=60, headers=None):
        """POSTs raw bytes. Returns (status, parsed JSON or None)."""
        return self._send(urllib.request.Request(self.base + path, data=data, method="POST",
                                                 headers=self.headers(dict(headers or {}, **{"Content-Type": ctype}))),
                          timeout)

    def stream(self, path, last_id=None):
        h = self.headers({"Accept": "text/event-stream"})
        if last_id:
            h["Last-Event-ID"] = str(last_id)
        req = urllib.request.Request(self.base + path, headers=h)
        try:
            return urllib.request.urlopen(req, timeout=READ_TIMEOUT)
        except urllib.error.HTTPError as e:
            return e  # has .status; 404 means the daemon no longer has this session
        except (urllib.error.URLError, OSError) as e:
            raise AgentDown(str(e)) from e


QWEN_EDIT_TOOLS = {"write_file", "edit", "notebook_edit"}   # Qwen Code's own file editors
_FILE_KEYS = ("file_path", "path", "notebook_path")         # where its file tools name a file
_LOOK_KEYS = ("path", "dir_path", "file_path")              # where its search/fetch tools name a place

# How to read one agent's ACP tool calls: where it names its tool, which of its tools are its own
# file editors, and the rawInput keys of paths, commands and addresses. Agent definitions
# (code_agents.json, "normalize") override any of these; an unknown agent gets ACP's own fields.
QWEN_SPEC = {"tool_name": ["_meta.toolName"], "edit_tools": sorted(QWEN_EDIT_TOOLS), "file_keys": list(_FILE_KEYS),
             "look_keys": list(_LOOK_KEYS), "command_keys": ["command"], "url_keys": ["url"],
             "description_keys": ["description"], "path_keys": ["file_path", "path"]}
ACP_SPEC = {"tool_name": ["name", "_meta.toolName"], "edit_tools": [], "file_keys": list(_FILE_KEYS),
            "look_keys": list(_LOOK_KEYS), "command_keys": ["command", "cmd"], "url_keys": ["url"],
            "description_keys": ["description"], "path_keys": ["file_path", "path"]}


def make_spec(overrides=None, base=ACP_SPEC):
    """A normalize spec: base with an agent definition's overrides (lists of strings only)."""
    spec = {k: list(v) for k, v in base.items()}
    for k, v in (overrides or {}).items():
        if k in spec and isinstance(v, list) and all(isinstance(x, str) for x in v):
            spec[k] = list(v)
    return spec


def _tool_name(tc, spec):
    for key in spec["tool_name"]:
        v = tc
        for part in key.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        if isinstance(v, str) and v:
            return v
    return None


def _command(raw, spec):
    """The shell command in rawInput: a string, or an argv list (joined as the shell would read it)."""
    for k in spec["command_keys"]:
        v = raw.get(k)
        if isinstance(v, str):
            return v
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            return shlex.join(v)
    return None


def normalize_acp(tc, spec=QWEN_SPEC):
    """An ACP ToolCall (with the agent's own tool name and rawInput keys, per spec) as an Intent."""
    tc = _dict(tc)
    kind = tc.get("kind") if tc.get("kind") in code_policy.KINDS else "other"
    raw = _dict(tc.get("rawInput"))
    tool = _tool_name(tc, spec)
    paths = []
    if kind in code_policy.FILE_KINDS:
        locs = tc.get("locations") or []
        for loc in locs if isinstance(locs, list) else [None]:
            paths.append(loc.get("path") if isinstance(loc, dict) else None)
        paths += [raw[k] for k in spec["file_keys"] if k in raw]
        content = tc.get("content") or []
        for c in content if isinstance(content, list) else [{"path": None}]:
            if isinstance(c, dict) and "path" in c:
                paths.append(c["path"])
    elif kind in ("fetch", "think", "search"):
        paths = [raw[k] for k in spec["look_keys"] if k in raw]
    command = _command(raw, spec) if kind == "execute" else None
    url = next((raw[k] for k in spec["url_keys"] if isinstance(raw.get(k), str)), None)
    return code_policy.Intent(kind=kind, paths=paths, command=command, url=url,
                              install=code_policy.install_target(command) if command else None,
                              trust=bool(command) and code_policy.grants_trust(command),
                              builtin=kind == "edit" and tool in spec["edit_tools"],
                              title=str(tc.get("title") or ""), tool=tool)


def normalize_qwen(tc):
    """A Qwen Code toolCall (ACP ToolCall + Qwen's _meta.toolName and rawInput keys) as an Intent."""
    return normalize_acp(tc, QWEN_SPEC)


def _content(items):
    out = []
    for c in items:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "content" and _dict(c.get("content")).get("type") == "text":
            out.append({"type": "text", "text": str(c["content"].get("text") or "")})
        elif c.get("type") == "diff":
            out.append({"type": "diff", "path": str(c.get("path") or ""), "oldText": c.get("oldText"),
                        "newText": c.get("newText")})
    return out


def qwen_tool(tc, tid):
    """A Frith tool frame from a Qwen tool_call / tool_call_update / permission toolCall."""
    return acp_tool(tc, tid, QWEN_SPEC)


def acp_tool(tc, tid, spec):
    """A Frith tool frame from an ACP tool_call / tool_call_update / permission toolCall."""
    tc = _dict(tc)
    f = {"type": "tool", "id": tid}
    for k in ("title", "kind", "status"):
        if tc.get(k) and isinstance(tc[k], str):
            f[k] = tc[k]
    name = _tool_name(tc, spec)
    if name:
        f["name"] = name
    raw = _dict(tc.get("rawInput"))
    cmd = _command(raw, spec)
    if cmd:
        f["command"] = cmd
    for k, keys in (("path", spec["path_keys"]), ("description", spec["description_keys"])):
        v = next((raw[x] for x in keys if raw.get(x)), None)
        if isinstance(v, str):
            f[k] = v
    meta = _dict(tc.get("_meta"))
    if isinstance(tc.get("content"), list) and tc["content"]:
        f["content"] = _content(tc["content"])
    if isinstance(tc.get("locations"), list) and tc["locations"]:
        f["locations"] = [{"path": loc.get("path"), "line": loc.get("line")} for loc in tc["locations"] if isinstance(loc, dict)]
    life = _dict(meta.get("toolLifecycle"))
    if life.get("phase") == "ended":
        f["status"] = "completed" if "success" in (life.get("executionStatus"), life.get("outcome")) else "failed"
    return f


def _user_file(c):
    uri = c.get("uri") or _dict(c.get("resource")).get("uri") or ""
    name = c.get("name") or c.get("attachmentId") or os.path.basename(str(uri).rstrip("/")) \
        or ("Image" if c.get("type") == "image" else "File")
    return {"name": str(name), "image": c.get("type") == "image" or str(c.get("mimeType") or "").startswith("image/")}


_TURN_END = {"turn_complete": "complete", "turn_cancelled": "cancelled", "turn_error": "error"}


class _Live:
    """What the adapter keeps for one live copy of a session."""

    def __init__(self, client_id):
        self.client_id = client_id
        self.last_id = 0          # daemon event id, for Last-Event-ID
        self.options = {}         # requestId -> the request's permission options


class QwenAdapter:
    """Qwen Code's daemon (`qwen serve`, HTTP + SSE), one per Frith; see deploy/frith-code.sh."""
    name = "qwen"
    label = "Qwen Code"
    description = "The standard helper, always on and shared by everyone here."
    capabilities = {"resume": True, "list": True, "delete": True, "models": True, "images": True,
                    "options": {"effort": ("none", "low", "medium", "xhigh")}}
    _OPTION_IDS = {"effort": "reasoning_effort"}
    _PLUGIN_CMD = re.compile(r"\bqwen\s+mcp\s+(add|remove)\b")

    def __init__(self, base=None, token="", home=None, service=None, http=None, retry=(1.0, 10.0)):
        self.http = http or QwenHTTP(base, token)
        self.home = home            # QWEN_HOME: settings.json (plugins) lives here
        self.service = service
        self.retry = retry
        self.live = {}
        self.lock = threading.Lock()

    normalize = staticmethod(normalize_qwen)

    # -- helpers
    def _st(self, sid):
        with self.lock:
            return self.live.get(sid)

    def _hdr(self, sid):
        live = self._st(sid)
        return {"X-Qwen-Client-Id": live.client_id} if live and live.client_id else None

    def _begin(self, sid, client_id):
        live = _Live(client_id)
        with self.lock:
            self.live[sid] = live
        return live

    # -- health
    def ping(self):
        self.http.call("GET", "/health", timeout=3)

    def health(self):
        try:
            st, _ = self.http.call("GET", "/health", timeout=3)
            if st != 200:
                return False, None
            _, caps = self.http.call("GET", "/capabilities", timeout=3)
            return True, caps.get("version") if isinstance(caps, dict) else None
        except AgentDown:
            return False, None

    # -- sessions
    def open(self, project, prefs=None, owner=None):
        st, r = self.http.call("POST", "/session", {"cwd": project, "sessionScope": "thread"})
        if st != 200 or not isinstance(r, dict) or not r.get("sessionId"):
            raise RuntimeError(_err(r, st))
        self._begin(r["sessionId"], r.get("clientId"))
        return r["sessionId"], r.get("workspaceCwd") or project

    def load(self, sid, project):
        st, r = self.http.call("POST", f"/session/{sid}/load", {"cwd": project}, timeout=60)
        if st not in (200, 201) or not isinstance(r, dict):
            raise RuntimeError(_err(r, st))
        live = self._begin(sid, r.get("clientId"))
        envs = [e for e in (r.get("compactedReplay") or []) + (r.get("liveJournal") or []) if isinstance(e, dict)]
        settled = {_dict(e.get("data")).get("requestId") for e in envs if e.get("type") == "permission_resolved"}
        history = []
        for env in envs:
            try:
                history.extend(self._convert(live, env, settled, dedupe=False))
            except Exception:  # noqa: BLE001  (one odd entry must not lose the rest)
                history.append({"type": "bad_frame"})
        live.last_id = r.get("lastEventId") if isinstance(r.get("lastEventId"), int) else 0
        return history, r.get("workspaceCwd") or project

    def list(self, project):
        st, r = self.http.call("GET", "/workspace/" + urllib.parse.quote(project, safe="") + "/sessions?limit=50")
        if st != 200:
            raise RuntimeError(_err(r, st))
        if isinstance(r, dict):
            items = r.get("sessions") or r.get("items") or r.get("data") or []
        else:
            items = r if isinstance(r, list) else []
        out = []
        for it in items:
            sid = isinstance(it, dict) and (it.get("sessionId") or it.get("id"))
            if sid:
                out.append({"id": sid, "title": it.get("displayName") or it.get("title") or "New session",
                            "updatedAt": it.get("updatedAt") or it.get("createdAt"),
                            "busy": bool(it.get("hasActivePrompt")), "live": bool(it.get("live") or it.get("clientCount"))})
        return out

    def delete(self, sid, project):
        with self.lock:
            self.live.pop(sid, None)
        self.http.call("DELETE", f"/session/{sid}", timeout=15)
        ws = urllib.parse.quote(project, safe="")
        st, r = self.http.call("POST", f"/workspaces/{ws}/sessions/delete", {"sessionIds": [sid]}, timeout=30)
        r = _dict(r)
        return st == 200 and (sid in (r.get("removed") or []) or sid in (r.get("notFound") or []))

    def prompt(self, sid, blocks):
        st, r = self.http.call("POST", f"/session/{sid}/prompt", {"prompt": blocks}, headers=self._hdr(sid))
        if st not in (200, 202):
            raise RuntimeError(_err(r, st))
        return r or {}

    def attach(self, sid, data, ctype, name):
        q = urllib.parse.urlencode({"name": name})
        st, r = self.http.upload(f"/session/{sid}/attachments?{q}", data, ctype, headers=self._hdr(sid))
        if st not in (200, 201) or not isinstance(r, dict) or not r.get("attachmentId"):
            raise RuntimeError(_err(r, st))
        return {k: r[k] for k in ("type", "attachmentId", "mimeType", "size") if k in r}

    def cancel(self, sid):
        st, _ = self.http.call("POST", f"/session/{sid}/cancel", {})
        return st in (200, 202, 204)

    def set_model(self, sid, model):
        st, r = self.http.call("POST", f"/session/{sid}/model", {"modelId": model}, headers=self._hdr(sid))
        if st != 200:
            raise RuntimeError(_err(r, st))

    def set_option(self, sid, key, value):
        st, r = self.http.call("POST", f"/session/{sid}/config-option",
                               {"configId": self._OPTION_IDS.get(key, key), "value": value}, headers=self._hdr(sid))
        if st != 200:
            raise RuntimeError(_err(r, st))

    def answer(self, sid, rid, allow):
        live = self._st(sid)
        opt = code_policy.pick_option(live.options.get(rid) if live else None, allow)
        if not opt:
            return False
        st, _ = self.http.call("POST", f"/session/{sid}/permission/{rid}",
                               {"outcome": {"outcome": "selected", "optionId": opt}}, headers=self._hdr(sid))
        return st == 200

    # -- events
    def events(self, sid, stopped):
        live = self._st(sid) or self._begin(sid, None)
        delay = self.retry[0]
        while not stopped():
            try:
                resp = self.http.stream(f"/session/{sid}/events", live.last_id)
            except AgentDown:
                resp = None
            if resp is not None:
                if resp.status in (401, 403, 404):
                    yield {"type": "session_end"}
                    return
                delay = self.retry[0]
                try:
                    yield from self._read(live, resp, stopped)
                except (OSError, ValueError):
                    pass
                finally:
                    resp.close()
            if stopped():
                return
            time.sleep(delay)
            delay = min(delay * 2, self.retry[1])

    def _read(self, live, resp, stopped):
        data = []
        for raw in resp:
            if stopped():
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line == "" and data:
                try:
                    env = json.loads("\n".join(data))
                except ValueError:
                    env = None
                data = []
                if isinstance(env, dict):
                    try:
                        frames = self._convert(live, env)
                    except Exception:  # noqa: BLE001  (an odd frame must not stop approvals for the session)
                        frames = [{"type": "bad_frame"}]
                    yield from frames

    def _convert(self, live, env, settled=(), dedupe=True):
        """Frith frames for one Qwen envelope ({"id", "type", "data"})."""
        if dedupe and isinstance(env.get("id"), int):
            if env["id"] <= live.last_id:
                return []   # already have it (replay after reconnect)
            live.last_id = env["id"]
        t, d = env.get("type"), env.get("data")
        d = d if isinstance(d, dict) else {}
        if t == "session_update":
            u = d.get("update") if isinstance(d.get("update"), dict) else d
            su, c = u.get("sessionUpdate"), _dict(u.get("content"))
            text = str(c.get("text") or "") if c.get("type") == "text" else ""
            if su == "agent_message_chunk":
                return [{"type": "message_chunk", "text": text}]
            if su == "agent_thought_chunk":
                return [{"type": "thought_chunk", "text": text}]
            if su == "user_message_chunk":
                f = {"type": "user_chunk", "text": text}
                if c.get("type") and c.get("type") != "text":
                    f["file"] = _user_file(c)
                return [f]
            if su in ("tool_call", "tool_call_update"):
                return [qwen_tool(u, u.get("toolCallId"))]
            return []
        if t == "permission_request":
            rid, tc = d.get("requestId"), _dict(d.get("toolCall"))
            live.options[rid] = d.get("options") if isinstance(d.get("options"), list) else []
            f = {"type": "permission", "rid": rid, "tool": qwen_tool(tc, tc.get("toolCallId") or rid),
                 "intent": normalize_qwen(tc)}
            if rid in settled:
                f["settled"] = True
            return [f]
        if t == "permission_resolved":
            rid = d.get("requestId")
            opt = _dict(d.get("outcome")).get("optionId")
            opts = live.options.pop(rid, None)
            if opts is not None:
                kinds = {o.get("optionId"): str(o.get("kind") or "") for o in opts if isinstance(o, dict)}
                allowed = kinds.get(opt, "").startswith("allow")
            else:
                allowed = str(opt or "").startswith("proceed")
            return [{"type": "resolved", "rid": rid, "allowed": allowed}]
        if t in ("session_died", "session_closed"):
            return [{"type": "session_end"}]
        if t in _TURN_END:
            f = {"type": "turn_end", "reason": _TURN_END[t]}
            if isinstance(d.get("stopReason"), str):
                f["stop_reason"] = d["stopReason"]
            if t == "turn_error":
                err = d.get("error") or d.get("message")
                err = err.get("message") if isinstance(err, dict) else err
                f["error"] = str(err) if err else None
            return [f]
        if t == "pending_prompt_started":
            return [{"type": "turn_start"}]
        return []

    # -- projects and plugins
    def add_project(self, path):
        try:
            st, _ = self.http.call("POST", "/workspaces", {"cwd": path}, timeout=30)
        except AgentDown:
            return None     # it reads projects.json when it starts
        return st in (200, 201)

    def remove_project(self, path):
        try:
            # A project the daemon started with can't be dropped while it runs (409); it is left out at its next start.
            self.http.call("DELETE", "/workspaces/" + urllib.parse.quote(path, safe=""), timeout=30)
        except AgentDown:
            pass

    def _settings_path(self):
        return os.path.join(self.home or os.path.expanduser("~/.config/qwen-code"), "settings.json")

    def _read_settings(self):
        try:
            with open(self._settings_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def plugins(self):
        out = []
        for name, c in (self._read_settings().get("mcpServers") or {}).items():
            if isinstance(c, dict):
                out.append({"name": name, "command": c.get("command") or c.get("url") or c.get("httpUrl") or "",
                            "args": c.get("args") or [], "trust": c.get("trust") is True})
        return out

    def remove_plugin(self, name):
        s = self._read_settings()
        servers = s.get("mcpServers") or {}
        if name not in servers:
            return False
        del servers[name]
        s["mcpServers"] = servers
        tmp = self._settings_path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._settings_path())
        return True

    def reload_plugins(self, project=None):
        try:
            self.http.call("POST", "/workspace/mcp/reload", {"cwd": project} if project else {}, timeout=30)
        except AgentDown:
            pass

    def changes_plugins(self, command):
        return bool(command) and bool(self._PLUGIN_CMD.search(command))
