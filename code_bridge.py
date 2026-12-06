"""Bridge between the web UI and Qwen Code's daemon (`qwen serve`) for Code mode.

For every open Code session a background thread follows the daemon's event stream, so
approvals are handled even with no browser open:
- file edits inside the session's project are approved here (code_policy.auto_allow);
- every other permission request waits in `pending` until the user answers on the page.
Frames are kept in memory, numbered `n`, and served to pages from any `n` onwards.
"""
import difflib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import code_policy

EFFORTS = ("none", "low", "medium", "xhigh")   # what Qwen Code offers for the local model
DEFAULT_PREFS = {"mode": "manual", "effort": "xhigh", "unfiltered": False}
CAP = 5000                 # stored frames per session
CHUNKS = ("agent_message_chunk", "agent_thought_chunk", "user_message_chunk")
READ_TIMEOUT = 45          # the daemon sends a heartbeat every 15 s


class DaemonDown(Exception):
    pass


class Daemon:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token

    def headers(self, extra=None):
        h = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        h.update(extra or {})
        return h

    def call(self, method, path, body=None, timeout=15, headers=None):
        """Returns (status, parsed JSON or None). Raises DaemonDown if the daemon can't be reached."""
        data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=self.headers(headers))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise DaemonDown(str(e)) from e
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    def upload(self, path, data, ctype, timeout=60, headers=None):
        """POSTs raw bytes. Returns (status, parsed JSON or None)."""
        req = urllib.request.Request(self.base + path, data=data, method="POST",
                                     headers=self.headers(dict(headers or {}, **{"Content-Type": ctype})))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise DaemonDown(str(e)) from e
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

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
            raise DaemonDown(str(e)) from e


def _diff(tool_call):
    """A unified diff of an edit request's changes (only the changed lines and a little context)."""
    out = []
    for c in tool_call.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "diff":
            old = str(c.get("oldText") or "").splitlines()
            new = str(c.get("newText") or "").splitlines()
            path = str(c.get("path") or "")
            out.extend(difflib.unified_diff(old, new, path, path, n=2, lineterm=""))
    text = "\n".join(out)
    return text[:60000] if text else None


def _ask_text(req):
    """What a permission request asks, in a line: a command, or the tool's title."""
    if req.get("install"):
        return f"Wants to install {req['install']}"
    if req.get("command"):
        return f"Wants to run: {str(req['command'])[:200]}"
    tc = req.get("toolCall") if isinstance(req.get("toolCall"), dict) else {}
    return str(tc.get("title") or "Wants your OK to continue")[:200]


def _update_kind(env):
    if env.get("type") != "session_update":
        return None
    return ((env.get("data") or {}).get("update") or {}).get("sessionUpdate")


class Session:
    def __init__(self, sid, project, client_id, cap=CAP):
        self.id = sid
        self.epoch = secrets.token_hex(6)   # a new copy of the session starts a new numbering
        self.project = project
        self.client_id = client_id
        self.cap = cap
        self.frames = []
        self.n = 0
        self.last_id = 0              # daemon event id, for Last-Event-ID
        self.pending = {}             # requestId -> permission_request data (+ "install")
        self.answers = {}             # requestId -> who answered from the page
        self.cond = threading.Condition()
        self.alive = True
        self.closed = False
        self.busy = False
        self.reported = ()            # the last state told to on_activity (() = nothing yet)
        self.seeding = False          # replaying history: no activity reports
        self.prefs = dict(DEFAULT_PREFS)
        self.applied = {}             # what the daemon was last told (effort, model)
        self.attachments = {}         # attachmentId -> reference from the daemon

    # -- buffer
    def add(self, env):
        with self.cond:
            self.n += 1
            f = dict(env)
            f["n"] = self.n
            self.frames.append(f)
            if len(self.frames) > self.cap:
                self._compact()
            self.cond.notify_all()
            return f

    def _compact(self):
        """Merges runs of text chunks in the older half; if still too long, drops the oldest frames."""
        half = len(self.frames) // 2
        old, out = self.frames[:half], []
        for f in old:
            k = _update_kind(f)
            prev = out[-1] if out else None
            if k in CHUNKS and prev is not None and _update_kind(prev) == k \
                    and (f["data"]["update"].get("content") or {}).get("type") == "text" \
                    and (prev["data"]["update"].get("content") or {}).get("type") == "text":
                merged = json.loads(json.dumps(prev))
                merged["data"]["update"]["content"]["text"] += f["data"]["update"]["content"].get("text", "")
                merged["n"] = f["n"]   # a reader that had reached f has everything in merged
                out[-1] = merged
            else:
                out.append(f)
        self.frames = out + self.frames[half:]
        if len(self.frames) > self.cap:
            keep = self.frames[len(self.frames) - (self.cap * 3 // 4):]
            marker = {"type": "history_trimmed", "n": keep[0]["n"] - 1}
            self.frames = [marker] + keep

    def last_reply(self, limit=400):
        """The text of the agent's messages since the last user message, for a notification."""
        with self.cond:
            frames = list(self.frames)
        out = []
        for f in reversed(frames):
            k = _update_kind(f)
            if k == "user_message_chunk" or f.get("type") == "busy":
                break
            if k == "agent_message_chunk":
                c = f["data"]["update"].get("content") or {}
                if c.get("type") == "text":
                    out.append(c.get("text") or "")
        text = "".join(reversed(out)).strip()
        return text[-limit:] if len(text) > limit else text

    def since(self, n):
        """Frames with number > n (a merged frame counts as its last chunk's number)."""
        with self.cond:
            return [f for f in self.frames if f["n"] > n]

    def wait(self, n, timeout):
        with self.cond:
            if not self.frames or self.frames[-1]["n"] <= n:
                self.cond.wait(timeout)
        return self.since(n)


def clean_prefs(raw, base=None, ceiling=None):
    """Valid session settings from a page's request, on top of base, the mode no higher than ceiling."""
    out = _renamed(dict(base or DEFAULT_PREFS))
    if isinstance(raw, dict):
        raw = _renamed(dict(raw))
        if raw.get("mode") in code_policy.MODES:
            out["mode"] = raw["mode"]
        if raw.get("effort") in EFFORTS:
            out["effort"] = raw["effort"]
        if isinstance(raw.get("unfiltered"), bool):
            out["unfiltered"] = raw["unfiltered"]
    if ceiling:
        out["mode"] = code_policy.clamp_mode(out.get("mode"), ceiling)
    return out


def _renamed(prefs):
    """Prefs saved before the rename called the unfiltered switch "uncensored"."""
    if "uncensored" in prefs:
        prefs.setdefault("unfiltered", prefs.pop("uncensored"))
    return prefs


class MemoryPrefs:
    def __init__(self):
        self.d = {}

    def get(self, sid):
        return self.d.get(sid)

    def put(self, sid, prefs):
        self.d[sid] = dict(prefs)


class Hub:
    def __init__(self, daemon, on_install=None, retry=(1.0, 10.0), prefs=None, models=None, on_activity=None,
                 ceiling=None):
        self.daemon = daemon
        self.on_install = on_install
        self.on_activity = on_activity   # (session, state, detail): "running" | "waiting" | "done" | "error" | None
        self.ceiling = ceiling           # session id -> highest permission mode its owner may use (None: no cap)
        self.prefs = prefs or MemoryPrefs()
        self.models = dict({"normal": "qwen4-35b-a3b", "unfiltered": "qwen4-35b-a3b-unfiltered"}, **(models or {}))
        self.retry = retry
        self.sessions = {}
        self.lock = threading.Lock()
        self.opening = {}             # session id -> lock, so one open/load runs at a time

    # -- sessions
    def _cap(self, sid):
        return self.ceiling(sid) if self.ceiling else None

    def open_new(self, project, prefs=None, ceiling=None):
        """A new session; ceiling is its creator's highest permission mode (it has no owner on record yet)."""
        st, r = self.daemon.call("POST", "/session", {"cwd": project, "sessionScope": "thread"})
        if st != 200 or not isinstance(r, dict) or not r.get("sessionId"):
            raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
        self.prefs.put(r["sessionId"], clean_prefs(prefs, ceiling=ceiling))
        return self._start(r["sessionId"], r.get("workspaceCwd") or project, r.get("clientId"), ceiling=ceiling)

    def open(self, sid, project):
        """The bridge's Session for sid, loading it in the daemon if it isn't live."""
        with self.lock:
            gate = self.opening.setdefault(sid, threading.Lock())
        with gate:
            with self.lock:
                s = self.sessions.get(sid)
            if s and s.alive and not s.closed:
                return s
            return self._load(sid, project)

    def _load(self, sid, project):
        st, r = self.daemon.call("POST", f"/session/{sid}/load", {"cwd": project}, timeout=60)
        if st not in (200, 201) or not isinstance(r, dict):
            raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
        history = [e for e in (r.get("compactedReplay") or []) + (r.get("liveJournal") or []) if isinstance(e, dict)]
        last = r.get("lastEventId") if isinstance(r.get("lastEventId"), int) else 0
        return self._start(sid, r.get("workspaceCwd") or project, r.get("clientId"), history, last)

    def _start(self, sid, project, client_id, history=(), last_id=0, ceiling=None):
        s = Session(sid, project, client_id)
        # a mode saved before its owner's cap was lowered doesn't outlive the cap
        s.prefs = clean_prefs(self.prefs.get(sid), ceiling=ceiling or self._cap(sid))
        with self.lock:
            old = self.sessions.get(sid)
        if old:
            old.closed = True        # its follower stops before this copy votes on anything
            with old.cond:
                old.cond.notify_all()
            # pages following the old copy keep their place: numbering continues, and
            # "reset" tells them to redraw from the history that follows
            s.n = old.n
            s.add({"type": "reset"})
        self._seed(s, history, last_id)
        with self.lock:
            self.sessions[sid] = s
        threading.Thread(target=self._follow, args=(s,), daemon=True, name=f"code-{sid[:8]}").start()
        try:
            self._apply(s)
        except (DaemonDown, RuntimeError):
            pass   # tried again before the next prompt
        return s

    def get(self, sid):
        with self.lock:
            return self.sessions.get(sid)

    def close_all(self):
        with self.lock:
            for s in self.sessions.values():
                s.closed = True

    # -- settings
    def _hdr(self, s):
        return {"X-Qwen-Client-Id": s.client_id} if s and s.client_id else None

    def _apply(self, s):
        """Tells the daemon the session's model and reasoning effort, when they changed."""
        model = self.models["unfiltered" if s.prefs.get("unfiltered") else "normal"]
        if s.applied.get("model") != model:
            st, r = self.daemon.call("POST", f"/session/{s.id}/model", {"modelId": model}, headers=self._hdr(s))
            if st != 200:
                raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
            s.applied["model"] = model
            s.applied.pop("effort", None)    # a model switch can reset the effort
        effort = s.prefs.get("effort")
        if effort and s.applied.get("effort") != effort:
            st, r = self.daemon.call("POST", f"/session/{s.id}/config-option",
                                     {"configId": "reasoning_effort", "value": effort}, headers=self._hdr(s))
            if st != 200:
                raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
            s.applied["effort"] = effort

    def set_prefs(self, sid, raw):
        """Changes a session's permission mode, effort or unfiltered switch. Requests already
        waiting that the new mode allows go ahead now."""
        s = self.get(sid)
        prefs = clean_prefs(raw, (s.prefs if s else self.prefs.get(sid)) or DEFAULT_PREFS, self._cap(sid))
        self.prefs.put(sid, prefs)
        if not s:
            return prefs
        s.prefs = prefs
        s.add({"type": "prefs", "prefs": prefs})
        with s.cond:
            waiting = list(s.pending.items())
        for rid, req in waiting:
            if not code_policy.decide(req.get("toolCall") or {}, s.project, prefs["mode"]):
                continue
            with s.cond:
                if s.pending.pop(rid, None) is None:
                    continue          # answered meanwhile
            if not self._vote(s, rid, req.get("options"), True):
                with s.cond:
                    s.pending[rid] = req
                continue
            s.add({"type": "auto_approved", "requestId": rid, "mode": prefs["mode"]})
            if req.get("install") and self.on_install:
                try:
                    self.on_install(s.id, req.get("command"), req["install"], "allowed")
                except Exception:  # noqa: BLE001
                    pass
        if waiting:
            self._settled(s)
        self._apply(s)
        return prefs

    def attach(self, sid, data, ctype, name):
        """Stores a file with the daemon for the session's next prompt. Returns its reference."""
        s = self.get(sid)
        if not s:
            raise RuntimeError("This session isn't open.")
        q = urllib.parse.urlencode({"name": name})
        st, r = self.daemon.upload(f"/session/{sid}/attachments?{q}", data, ctype, headers=self._hdr(s))
        if st not in (200, 201) or not isinstance(r, dict) or not r.get("attachmentId"):
            raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
        ref = {k: r[k] for k in ("type", "attachmentId", "mimeType", "size") if k in r}
        with s.cond:
            s.attachments[ref["attachmentId"]] = ref
        return dict(ref, name=name)

    # -- actions
    def prompt(self, sid, text, attachments=()):
        s = self.get(sid)
        hdr = self._hdr(s)
        if s:
            self._apply(s)
        blocks = [{"type": "text", "text": text}] if text else []
        for aid in attachments or ():
            ref = s.attachments.get(aid) if s else None
            if not ref:
                raise RuntimeError("An attachment wasn't uploaded. Attach it again.")
            blocks.append(ref)
        if not blocks:
            raise RuntimeError("Write a message first.")
        st, r = self.daemon.call("POST", f"/session/{sid}/prompt", {"prompt": blocks}, headers=hdr)
        if st not in (200, 202):
            raise RuntimeError((r or {}).get("error") if isinstance(r, dict) else f"daemon answered {st}")
        if s:
            s.busy = True
            s.add({"type": "busy", "busy": True})
            self._report(s, "running")
        return r or {}

    def delete(self, sid, project):
        """Ends the session if it is live, then deletes its history in its project. A session
        that was never saved (no message yet) has nothing to delete and counts as deleted."""
        with self.lock:
            s = self.sessions.pop(sid, None)
        if s:
            s.closed = True
            with s.cond:
                s.cond.notify_all()
        self.daemon.call("DELETE", f"/session/{sid}", timeout=15)
        ws = urllib.parse.quote(project, safe="")
        st, r = self.daemon.call("POST", f"/workspaces/{ws}/sessions/delete", {"sessionIds": [sid]}, timeout=30)
        r = r if isinstance(r, dict) else {}
        return st == 200 and (sid in (r.get("removed") or []) or sid in (r.get("notFound") or []))

    def cancel(self, sid):
        st, r = self.daemon.call("POST", f"/session/{sid}/cancel", {})
        return st in (200, 202, 204)

    def answer(self, sid, rid, allow, who):
        s = self.get(sid)
        if not s:
            return False
        with s.cond:
            req = s.pending.get(rid)
        if not req:
            return False
        if not self._vote(s, rid, req.get("options"), allow):
            return False
        with s.cond:
            s.answers[rid] = who
        s.add({"type": "answered", "requestId": rid, "allow": bool(allow), "by": who})
        self._settled(s, rid)
        return True

    def _vote(self, s, rid, options, allow):
        opt = code_policy.pick_option(options, allow)
        if not opt:
            return False
        hdr = {"X-Qwen-Client-Id": s.client_id} if s.client_id else None
        st, _ = self.daemon.call("POST", f"/session/{s.id}/permission/{rid}",
                                 {"outcome": {"outcome": "selected", "optionId": opt}}, headers=hdr)
        return st == 200

    def _settled(self, s, rid=None):
        """A request was answered (rid, if it may still be listed as pending): once nothing else
        waits, the session is working again."""
        with s.cond:
            left = any(k != rid for k in s.pending)
        if not left:
            self._report(s, "running" if s.busy else None)

    def _report(self, s, state, detail=None):
        if state in ("running", None) and s.reported == state:
            return        # nothing new (an answer and its confirmation both say "working again")
        if self.on_activity and not s.seeding:
            s.reported = state
            try:
                self.on_activity(s, state, detail)
            except Exception:  # noqa: BLE001  (notifications must never stop approvals)
                pass

    def _seed(self, s, history, last_id):
        """Replays a loaded session's history. Requests already answered are shown, not voted on."""
        s.seeding = True
        try:
            self._seed_frames(s, history)
        finally:
            s.seeding = False
        s.last_id = last_id
        with s.cond:
            waiting = list(s.pending.values())
        if waiting:       # still waiting for an answer after a restart, so its turn is running
            s.busy = True
            self._report(s, "waiting", {"text": _ask_text(waiting[-1])})

    def _seed_frames(self, s, history):
        resolved = {(e.get("data") or {}).get("requestId") for e in history if e.get("type") == "permission_resolved"}
        for env in history:
            d = env.get("data") or {}
            if env.get("type") == "permission_request" and d.get("requestId") in resolved:
                s.add(env)
                if code_policy.decide(d.get("toolCall") or {}, s.project, s.prefs.get("mode")):
                    s.add({"type": "auto_approved", "requestId": d["requestId"]})
                continue
            self._handle(s, {k: v for k, v in env.items() if k != "id"})

    # -- event stream
    def _follow(self, s):
        delay = self.retry[0]
        while not s.closed:
            try:
                resp = self.daemon.stream(f"/session/{s.id}/events", s.last_id)
            except DaemonDown:
                resp = None
            if resp is not None:
                if resp.status in (401, 403, 404):
                    s.alive = False
                    s.add({"type": "session_ended"})
                    return
                delay = self.retry[0]
                try:
                    self._read(s, resp)
                except (OSError, ValueError):
                    pass
                finally:
                    resp.close()
            if s.closed or not s.alive:
                return
            time.sleep(delay)
            delay = min(delay * 2, self.retry[1])

    def _read(self, s, resp):
        data = []
        for raw in resp:
            if s.closed:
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
                        self._handle(s, env)
                    except Exception:  # noqa: BLE001  (an odd frame must not stop approvals for the session)
                        s.add({"type": "bad_frame"})
                    if not s.alive:
                        return

    def _handle(self, s, env):
        if isinstance(env.get("id"), int):
            if env["id"] <= s.last_id:
                return  # already have it (replay after reconnect)
            s.last_id = env["id"]
        t = env.get("type")
        d = env.get("data") or {}
        if t == "permission_request":
            rid, tc = d.get("requestId"), d.get("toolCall") or {}
            mode = s.prefs.get("mode")
            if rid and code_policy.decide(tc, s.project, mode) and self._vote(s, rid, d.get("options"), True):
                s.add(env)
                s.add({"type": "auto_approved", "requestId": rid, "mode": mode})
                cmd = (tc.get("rawInput") or {}).get("command") if isinstance(tc, dict) and tc.get("kind") == "execute" else None
                target = code_policy.install_target(cmd) if isinstance(cmd, str) else None
                if target and self.on_install:    # full access installs still go in the install log
                    try:
                        self.on_install(s.id, cmd, target, "allowed")
                    except Exception:  # noqa: BLE001
                        pass
                return
            if not isinstance(tc, dict):
                tc = {}
            raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
            cmd = raw.get("command") if tc.get("kind") == "execute" else None
            target = code_policy.install_target(cmd) if cmd else None
            env = dict(env)
            if target:
                env["install"] = target
            if cmd and code_policy.grants_trust(cmd):
                env["trust"] = True
            diff = _diff(tc)
            if diff:
                env["diff"] = diff
            with s.cond:
                s.pending[rid] = dict(d, install=target, command=cmd)
            s.busy = True     # requests only come in a turn (and a session picked up mid-turn didn't see it start)
            s.add(env)
            self._report(s, "waiting", {"text": _ask_text(s.pending[rid])})
            return
        if t == "permission_resolved":
            rid = d.get("requestId")
            with s.cond:
                req = s.pending.pop(rid, None)
            # also when it was taken off the list already (a mode change approved it)
            self._settled(s)
            if req and req.get("install") and self.on_install:
                opt = ((d.get("outcome") or {}).get("optionId"))
                kinds = {o.get("optionId"): o.get("kind", "") for o in req.get("options") or []}
                outcome = "allowed" if kinds.get(opt, "").startswith("allow") else "rejected"
                try:
                    self.on_install(s.id, req.get("command"), req["install"], outcome)
                except Exception:  # noqa: BLE001  (a logging failure must not stop the stream)
                    pass
        elif t in ("session_died", "session_closed"):
            s.alive = False
            self._report(s, None)
        elif t in ("turn_complete", "turn_cancelled", "turn_error"):
            s.busy = False
            s.add(env)
            if t == "turn_complete":
                self._report(s, "done", {"text": s.last_reply()})
            elif t == "turn_error":
                err = d.get("error") or d.get("message")
                self._report(s, "error", {"text": f"Stopped with an error: {err}" if err else "Stopped with an error."})
            else:
                self._report(s, None)
            return
        elif t in ("pending_prompt_started",):
            s.busy = True
            self._report(s, "running")
        s.add(env)
