"""Native Claude Code adapter for Code mode (`claude -p --input-format stream-json --output-format stream-json`).

Implements the adapter interface in code_agents.py directly against the Claude Code CLI
without an external Node ACP wrapper, while reusing code_acp.Pool, code_acp.Journal,
code_sandbox.Box, code_policy, and code_subagents.

Features supported:
- Per-session sandboxed processes (`seatbelt` on macOS, `bwrap` on Linux) with isolated HOME
- Shiel's policy gate (`plan`, `manual`, `auto`, `full`) via `--permission-prompt-tool stdio`
  and `permissions.ask` covering every built-in tool
- Thinking effort (`--effort low|medium|high|xhigh|max`), live model switching, fallback model
- Subagent orchestration (`scout`/`builder`/`checker` via `--agents`, `--forward-subagent-text`)
- Rewind (file checkpointing via `rewind_files` + conversation truncation) and session Fork
- Prompt suggestions (`--prompt-suggestions`), hook lifecycle events (`--include-hook-events`),
  per-session cost/budget caps (`--max-budget-usd`), and `--restricted` mode
- Connectors & MCP servers (`--mcp-config`, `--strict-mcp-config`, `--plugin-dir`)
"""
import atexit
import base64
import collections
import copy
import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
import uuid
import weakref

from shiel.code import code_acp
from shiel.code import code_agents
from shiel.code import code_policy
from shiel.code import code_sandbox
from shiel.code import code_subagents
import hostos
from shiel.code.code_agents import AgentDown

MAX_LINE = code_acp.MAX_LINE
STDERR_KEEP = code_acp.STDERR_KEEP
_PASS_ENV = ("USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL")
_LIVE = weakref.WeakSet()

# Every built-in tool asks through `can_use_tool` so code_policy.decide() is the sole gate.
_ASK_TOOLS = [
    "Bash", "PowerShell", "Read", "Glob", "Grep", "LS",
    "Edit", "Write", "MultiEdit", "NotebookEdit",
    "WebFetch", "WebSearch", "Agent", "Task", "Skill",
    "AskUserQuestion", "EnterPlanMode", "ExitPlanMode",
    "CronCreate", "CronDelete", "ScheduleWakeup", "Monitor",
]


def resolve_command(command=None):
    """Locate the `claude` CLI executable."""
    if isinstance(command, str) and command.strip():
        c = os.path.expanduser(command.strip())
        if os.path.isabs(c):
            return c if os.path.isfile(c) and os.access(c, os.X_OK) else None
        found = shutil.which(c, path=_search_path())
        if found:
            return found
    for cand in ("~/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        p = os.path.expanduser(cand)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which("claude", path=_search_path())


def _search_path():
    dirs = hostos.node_dirs() + hostos.tool_dirs() + [os.path.expanduser("~/.local/bin")]
    return os.pathsep.join(dict.fromkeys(d for d in dirs if d))


def _is_local(creds):
    """True when the model is ours (Shiel's proxy, or a server on this computer), so nobody is billed for it."""
    if creds.get("provider") == "proxy":
        return True
    host = urllib.parse.urlsplit(str(creds.get("anthropic_url") or "")).hostname or ""
    return host in ("localhost", "::1") or host.startswith("127.")


def _path_for(cmd):
    dirs = [os.path.dirname(cmd)] + sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin")), reverse=True)
    return os.pathsep.join(dict.fromkeys(dirs + hostos.node_dirs() + hostos.tool_path().split(os.pathsep)))


# ---------------------------------------------------------------- stdio JSON stream
class _StreamProc:
    """Bidirectional line-delimited JSON process for `claude -p --input-format stream-json --output-format stream-json`."""

    def __init__(self, argv, env, cwd, on_message, on_exit):
        self.argv, self.env, self.cwd = argv, env, cwd
        self.on_message, self.on_exit = on_message, on_exit
        self.lock = threading.Lock()
        self.wlock = threading.Lock()
        self.waiting = {}          # request_id -> callback(response_dict, error)
        self.err = collections.deque()
        self.err_n = 0
        self.why = None
        self.dead = False
        self.proc = None
        self.err_reader = None

    def start(self):
        self.proc = subprocess.Popen(
            self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=self.env, cwd=self.cwd, start_new_session=True, bufsize=0,
        )
        self.err_reader = threading.Thread(target=self._read_err, daemon=True, name="claude-err")
        threading.Thread(target=self._read, daemon=True, name="claude-out").start()
        self.err_reader.start()

    @property
    def alive(self):
        return not self.dead and self.proc is not None and self.proc.poll() is None

    def stderr_tail(self, n=300):
        text = b"".join(self.err).decode("utf-8", "replace").strip()
        lines = [x for x in text.splitlines() if x.strip()]
        return lines[-1][:n] if lines else ""

    def send(self, msg):
        line = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self.wlock:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()

    def control(self, payload, callback=None, timeout=30):
        """Send a control_request. With callback=None, waits synchronously and returns its response dict."""
        rid = "shiel_" + secrets.token_hex(8)
        msg = {"type": "control_request", "request_id": rid, "request": payload}
        if callback is not None:
            with self.lock:
                if self.dead:
                    callback(None, AgentDown(self.stderr_tail() or "Claude Code isn't running."))
                    return
                self.waiting[rid] = callback
            try:
                self.send(msg)
            except (OSError, ValueError) as e:
                with self.lock:
                    cb = self.waiting.pop(rid, None)
                if cb:
                    cb(None, AgentDown(str(e)))
            return None
        done, box = threading.Event(), {}

        def cb(res, err):
            box["r"], box["e"] = res, err
            done.set()

        self.control(payload, callback=cb)
        if not done.wait(timeout):
            with self.lock:
                self.waiting.pop(rid, None)
            raise RuntimeError(f"Claude Code didn't answer {payload.get('subtype') or 'request'} in time.")
        if box.get("e") is not None:
            raise box["e"]
        return box.get("r") or {}

    def respond_control(self, request_id, response_payload=None, error=None):
        if error:
            msg = {"type": "control_response", "response": {"subtype": "error", "request_id": request_id, "error": str(error)}}
        else:
            msg = {"type": "control_response", "response": {"subtype": "success", "request_id": request_id,
                                                            "response": response_payload if response_payload is not None else {}}}
        try:
            self.send(msg)
            return True
        except (OSError, ValueError):
            return False

    def _read(self):
        out = self.proc.stdout
        try:
            while True:
                line = out.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE and not line.endswith(b"\n"):
                    self.err.append(b"\nShiel: Claude Code sent a message too large to read.\n")
                    self._kill()
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._dispatch(msg)
        except (OSError, ValueError):
            pass
        finally:
            self._ended()

    def _dispatch(self, msg):
        if msg.get("type") == "control_response":
            resp = msg.get("response") if isinstance(msg.get("response"), dict) else {}
            rid = resp.get("request_id")
            with self.lock:
                cb = self.waiting.pop(rid, None)
            if cb:
                if resp.get("subtype") == "error":
                    cb(None, RuntimeError(str(resp.get("error") or "Claude Code refused.")))
                else:
                    cb(resp.get("response") if isinstance(resp.get("response"), dict) else {}, None)
            return
        try:
            self.on_message(msg)
        except Exception:  # noqa: BLE001
            pass

    def _read_err(self):
        try:
            for chunk in iter(lambda: self.proc.stderr.read1(4096) if hasattr(self.proc.stderr, "read1")
                              else self.proc.stderr.read(4096), b""):
                self.err.append(chunk)
                self.err_n += len(chunk)
                while self.err_n > STDERR_KEEP and len(self.err) > 1:
                    self.err_n -= len(self.err.popleft())
        except (OSError, ValueError):
            pass
        finally:
            self._close(self.proc.stderr)

    @staticmethod
    def _close(f):
        try:
            f.close()
        except (OSError, ValueError):
            pass

    def _ended(self):
        with self.lock:
            self.dead = True
            waiting, self.waiting = self.waiting, {}
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._kill()
        if self.err_reader:
            self.err_reader.join(1)
        code = self.proc.poll()
        self._close(self.proc.stdout)
        self._close(self.proc.stdin)
        for cb in waiting.values():
            cb(None, AgentDown(self.stderr_tail() or "Claude Code stopped."))
        self.on_exit(code)

    def _signal(self, sig):
        try:
            os.killpg(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _kill(self):
        self._signal(signal.SIGKILL)

    def stop(self, why, grace=2.0):
        self.why = self.why or why
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        for sig, wait in ((None, grace), (signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0)):
            if sig:
                self._signal(sig)
            try:
                self.proc.wait(timeout=wait)
                break
            except subprocess.TimeoutExpired:
                continue
        self._signal(signal.SIGKILL)


# ---------------------------------------------------------------- session state
class _Sess:
    def __init__(self, sid, meta):
        self.sid, self.meta = sid, meta
        self.agent_sid = meta.get("agent_sid")
        self.q = collections.deque()
        self.cond = threading.Condition()
        self.gen = 0
        self.proc = None
        self.prompting = False
        self.ended = False
        self.perms = {}            # perm_rid -> (control_request_id, tool_input, tool_name)
        self.tools = {}            # tool_use_id -> merged dict
        self.tasks = {}            # task_id -> running background task; replaced whole, never edited in place
        self.stream_blocks = {}    # (msg_id, index) -> {"id", "name", "json_buf", "parent"}
        self.streamed_text = set() # (msg_id, index) that already streamed deltas
        self.files = {}            # attachmentId -> {"media_type", "data", "name"}
        self.last = time.time()
        self.start_lock = threading.Lock()
        self.tmp = None
        self.relay = None
        self.plan = None
        self.call_usage = False
        self.ctx_prompt = self.ctx_used = 0   # the main conversation's last request, not the session's total
        self.ctx_model = None
        self.local = False       # a local model: Claude Code's price estimate means nothing
        self.model = meta.get("model")
        self.effort = meta.get("effort") or "xhigh"
        self.mode = meta.get("mode") or "manual"
        self.restricted = bool(meta.get("restricted"))
        self.last_user_uuid = None
        self.last_turn_uuid = None
        self.user_uuids = list(meta.get("user_uuids") or [])
        self.resume_session = bool(meta.get("resume_session"))
        self.fork_from = meta.get("fork_from")        # (src_agent_sid, at_uuid) on first launch of a fork
        self.resume_at = meta.get("resume_at")


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t or 0))


# ---------------------------------------------------------------- adapter
class ClaudeAdapter:
    """Native Claude Code adapter behind the code_agents.py interface."""

    name = "claude"
    label = "Claude Code"
    description = "Dedicated per-session Claude Code process with sandbox isolation, plan mode, rewind, fork, and subagents."
    reports_usage = True
    capabilities = {
        "resume": True,
        "list": True,
        "delete": True,
        "models": True,
        "images": True,
        "rewind": True,
        "fork": True,
        "plan": True,
        "suggestions": True,
        "restricted": True,
        "budget": True,
        "options": {"effort": ("low", "medium", "high", "xhigh", "max")},
    }
    service = None
    _PLUGIN_CMD = re.compile(r"\bclaude\s+mcp\s+(add|remove)\b")

    def __init__(self, state_dir, *, command=None, credentials=None, pool=None, sandbox=None,
                 cfg_fn=None, connectors_fn=None):
        self.state_dir = os.path.join(state_dir, self.name)
        self.command = command
        self.credentials = credentials      # owner -> {"anthropic_url", "api_key", "auth_token", "oauth_token", "model", "fallback_model", "max_budget_usd", ...}
        self.pool = pool or code_acp.Pool()
        self.sandbox = sandbox or code_sandbox.Box(code_sandbox.settings({}))
        self.cfg_fn = cfg_fn or (lambda: {})
        self.connectors_fn = connectors_fn  # owner -> {"mcp_servers": {...}, "plugin_dirs": [...]}
        self.journal = code_acp.Journal(os.path.join(self.state_dir, "journal"))
        self.sessions = {}
        self.lock = threading.Lock()
        self._version = None
        code_policy.guard([".claude", ".mcp.json"])
        self.pool.watch(self)
        _LIVE.add(self)

    normalize = staticmethod(code_agents.normalize_claude)

    # -- health
    def ping(self):
        if not resolve_command(self.command):
            raise AgentDown("Claude Code isn't installed on this computer.")

    def health(self):
        cmd = resolve_command(self.command)
        if not cmd:
            return False, None
        if self._version is None:
            try:
                r = subprocess.run(
                    [cmd, "--version"], capture_output=True, text=True, timeout=15,
                    env={"PATH": _path_for(cmd), "HOME": os.path.expanduser("~")},
                )
                self._version = (r.stdout or "").strip().splitlines()[0][:40] if r.stdout.strip() else ""
            except (OSError, subprocess.TimeoutExpired):
                self._version = ""
        return True, self._version or None

    # -- helpers
    def home(self, owner):
        h = hashlib.sha256(str(owner or "local").encode()).hexdigest()[:16]
        d = os.path.join(self.state_dir, "users", h)
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d

    def _mcp_path(self, owner):
        return os.path.join(self.home(owner), "mcp-servers.json")

    def _settings_path(self, owner):
        return os.path.join(self.home(owner), "settings.json")

    def _sess(self, sid):
        with self.lock:
            s = self.sessions.get(sid)
            if s:
                return s
        try:
            meta = self.journal.meta(sid)
        except ValueError:
            meta = None
        if not meta:
            return None
        with self.lock:
            return self.sessions.setdefault(sid, _Sess(sid, meta))

    def _live(self, sid):
        s = self._sess(sid)
        if not s:
            raise RuntimeError("This session isn't here any more.")
        return s

    def _emit(self, s, frame, journal=True, queue=True):
        if journal:
            self.journal.append(s.sid, frame)
        if queue:
            with s.cond:
                s.q.append(frame)
                s.cond.notify_all()

    def _write_settings(self, owner, prefs=None):
        home = self.home(owner)
        spath = self._settings_path(owner)
        doc = {
            "permissions": {"ask": list(_ASK_TOOLS)},
            "includeCoAuthoredBy": False,
        }
        tmp = spath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, spath)

        # Merge Shiel's user-installed MCP servers + account Connectors into a strict MCP config file
        mpath = self._mcp_path(owner)
        existing = self._read_mcp_file(mpath)
        servers = dict(existing.get("mcpServers") or {})
        conn = self.connectors_fn(owner) if self.connectors_fn else {}
        if isinstance(conn, dict) and isinstance(conn.get("mcp_servers"), dict):
            for k, v in conn["mcp_servers"].items():
                if k not in servers and isinstance(v, dict):
                    servers[k] = v
        mtmp = mpath + ".tmp"
        with open(mtmp, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": servers}, f, indent=2)
        os.chmod(mtmp, 0o600)
        os.replace(mtmp, mpath)

        cfg = self.cfg_fn() or {}
        agents_path = os.path.join(home, "agents.json")
        has_agents = code_subagents.install_claude(agents_path, cfg, cfg.get("upstream"))
        plugin_dirs = [d for d in (conn.get("plugin_dirs") or []) if isinstance(d, str) and os.path.isdir(d)] if isinstance(conn, dict) else []
        skills = [sk for sk in (conn.get("skills") or []) if isinstance(sk, dict) and os.path.isdir(str(sk.get("dir") or ""))] if isinstance(conn, dict) else []
        shiel_plugin = self._sync_plugin(home, skills)
        if shiel_plugin:
            skill_dirs = {os.path.realpath(str(sk["dir"])) for sk in skills}
            plugin_dirs = [d for d in plugin_dirs if os.path.realpath(d) not in skill_dirs] + [shiel_plugin]
        return spath, mpath, (agents_path if has_agents else None), plugin_dirs

    @staticmethod
    def _sync_plugin(home, skills):
        """Packages enabled Connectors skills and commands as one Claude Code plugin folder under `home`."""
        pdir = os.path.join(home, "shiel-plugin")
        if not skills:
            shutil.rmtree(pdir, ignore_errors=True)
            return None
        tmp = os.path.join(home, "shiel-plugin.tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(os.path.join(tmp, ".claude-plugin"), mode=0o700, exist_ok=True)
        with open(os.path.join(tmp, ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as f:
            json.dump({"name": "shiel-connectors", "version": "1.0.0", "description": "Shiel Connectors skills and commands"}, f)
        for sk in skills:
            src = str(sk["dir"])
            name = re.sub(r"[^a-z0-9_-]+", "-", str(sk.get("name") or sk.get("id") or "skill").lower()).strip("-") or "skill"
            if sk.get("kind") == "command":
                cmd_file = os.path.join(src, "COMMAND.md")
                if os.path.isfile(cmd_file):
                    cdir = os.path.join(tmp, "commands")
                    os.makedirs(cdir, mode=0o700, exist_ok=True)
                    shutil.copy2(cmd_file, os.path.join(cdir, f"{name}.md"))
            else:
                sdir = os.path.join(tmp, "skills", name)
                os.makedirs(sdir, mode=0o700, exist_ok=True)
                for root_d, dirs, fnames in os.walk(src):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    rel_d = os.path.relpath(root_d, src)
                    dst_d = sdir if rel_d == "." else os.path.join(sdir, rel_d)
                    os.makedirs(dst_d, mode=0o700, exist_ok=True)
                    for fn in fnames:
                        if not fn.startswith("."):
                            shutil.copy2(os.path.join(root_d, fn), os.path.join(dst_d, fn))
        shutil.rmtree(pdir, ignore_errors=True)
        os.replace(tmp, pdir)
        return pdir

    @staticmethod
    def _read_mcp_file(path):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _launch(self, s, owner, project):
        cmd = resolve_command(self.command)
        if not cmd:
            raise AgentDown("Claude Code isn't installed on this computer.")
        creds = self.credentials(owner) if self.credentials else {}
        if not (creds.get("api_key") or creds.get("auth_token") or creds.get("oauth_token") or creds.get("use_oauth")):
            raise RuntimeError("Shiel couldn't get a model key for your account. Ask an admin to check Settings, Coding agents.")
        s.local = _is_local(creds)
        self.sandbox.check()
        key = (self.name, s.sid)
        self.pool.reserve(key, owner)
        try:
            home = self.home(owner)
            own = os.path.join(home, "home")
            os.makedirs(own, mode=0o700, exist_ok=True)
            with open(os.path.join(own, ".gitconfig"), "w", encoding="utf-8") as f:
                f.write(code_sandbox.git_identity(owner))
            spath, mpath, agents_path, plugin_dirs = self._write_settings(owner)
            s.tmp = code_sandbox.tmp_dir(os.path.join(self.state_dir, "tmp"), s.sid)
            path = _path_for(cmd)
            env = {k: os.environ[k] for k in _PASS_ENV if k in os.environ}
            env.update(
                PATH=path, PWD=project, HOME=own, TMPDIR=s.tmp, GIT_TERMINAL_PROMPT="0",
                CLAUDE_CODE_TMPDIR=s.tmp,   # it ignores TMPDIR, and the sandbox refuses its /tmp/claude-<uid>
                CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING="1",
                DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1",
            )
            if creds.get("anthropic_url"):
                env["ANTHROPIC_BASE_URL"] = self.sandbox.model_url_inside(str(creds["anthropic_url"]))
            if creds.get("api_key"):
                env["ANTHROPIC_API_KEY"] = str(creds["api_key"])
            if creds.get("auth_token"):
                env["ANTHROPIC_AUTH_TOKEN"] = str(creds["auth_token"])
            if creds.get("oauth_token"):
                env["CLAUDE_CODE_OAUTH_TOKEN"] = str(creds["oauth_token"])
            model = s.model or creds.get("model")
            if model:
                env["ANTHROPIC_MODEL"] = str(model)
                env["ANTHROPIC_SMALL_FAST_MODEL"] = str(model)
            env.update(code_sandbox.push_access(owner, project)["env"])

            pmode = "plan" if s.mode == "plan" else "manual"
            argv = [
                cmd, "-p", "--verbose",
                "--input-format", "stream-json", "--output-format", "stream-json",
                "--include-partial-messages", "--replay-user-messages",
                "--permission-mode", pmode, "--permission-prompt-tool", "stdio",
                "--tools", "default",
                "--setting-sources", "project,local",
                "--strict-mcp-config", "--mcp-config", mpath,
                "--settings", spath,
                "--forward-subagent-text", "--prompt-suggestions", "--include-hook-events",
            ]
            if s.fork_from:
                src_sid, at_uuid = s.fork_from
                argv += ["--resume", src_sid, "--fork-session"]
                if at_uuid:
                    argv += ["--resume-session-at", at_uuid]
            elif s.resume_session and s.agent_sid:
                argv += ["--resume", s.agent_sid]
                if s.resume_at:
                    argv += ["--resume-session-at", s.resume_at]
            elif s.agent_sid:
                argv += ["--session-id", s.agent_sid]

            if model:
                argv += ["--model", str(model)]
            if creds.get("fallback_model"):
                argv += ["--fallback-model", str(creds["fallback_model"])]
            if s.effort in self.capabilities["options"]["effort"]:
                argv += ["--effort", s.effort]
            budget = creds.get("max_budget_usd")
            if isinstance(budget, (int, float)) and budget > 0:
                argv += ["--max-budget-usd", str(budget)]
            if agents_path:
                argv += ["--agents", agents_path]
            if s.restricted:
                argv += ["--restricted"]
            for pd in plugin_dirs:
                argv += ["--plugin-dir", pd]
            for ad in (creds.get("add_dirs") or []):
                if isinstance(ad, str) and os.path.isdir(ad):
                    argv += ["--add-dir", ad]

            box = self.sandbox
            if plugin_dirs and hasattr(box, "settings"):
                box = copy.copy(box)
                box.settings = dict(box.settings, read=list(box.settings.get("read") or []) + plugin_dirs)
            argv, s.plan, s.relay = box.launch(
                argv, project, s.tmp, home, os.path.join(self.state_dir, "users"),
                exe=cmd, path_dirs=path.split(os.pathsep),
                relay_dir=os.path.join(self.state_dir, "relay"),
            )
            s.tasks = {}
            proc = _StreamProc(
                argv, env, project,
                on_message=lambda msg: self._on_message(s, proc, msg),
                on_exit=lambda code: self._exited(s, proc, key, code),
            )
            s.proc = proc
            proc.start()
            proc.control({"subtype": "initialize"}, timeout=60)
            s.last = time.time()
            return proc
        except BaseException:
            if s.proc:
                s.proc.stop("failed")
            s.proc = None
            self._cleanup(s)
            self.pool.release(key)
            raise

    def _cleanup(self, s):
        if s.relay:
            s.relay.close()
        s.relay = None
        if s.tmp:
            shutil.rmtree(s.tmp, ignore_errors=True)
        s.tmp = None

    def tasks(self, sid):
        """Background commands and subagents still running. They live in the session's process."""
        s = self._sess(sid)
        proc = s and s.proc
        if not (proc and proc.alive):
            return []
        now = time.time()
        return [code_agents.task_entry(tid, t["kind"], t["label"], t["command"], now - t["started"])
                for tid, t in s.tasks.items()]

    def protection(self, sid=None):
        s = self._sess(sid) if sid else None
        d = self.sandbox.describe()
        if s and s.proc and s.proc.alive and s.plan is None:
            d = dict(d, on=False, label="Not protected", detail="This session's agent started without the sandbox.")
        return d

    # -- sessions
    def open(self, project, prefs=None, owner=None, cwd=None):
        owner = owner or "local"
        sid = secrets.token_hex(16)
        agent_sid = str(uuid.uuid4())
        now = time.time()
        prefs = prefs or {}
        meta = {
            "id": sid, "agent": self.name, "agent_sid": agent_sid,
            "project": project, "owner": owner, "title": "",
            "created": now, "updated": now,
            "mode": prefs.get("mode") or "manual",
            "effort": prefs.get("effort") or "xhigh",
            "restricted": bool(prefs.get("restricted")),
            "user_uuids": [],
            "resume_session": False,
        }
        if cwd:
            meta["cwd"] = cwd
        s = _Sess(sid, meta)
        with self.lock:
            self.sessions[sid] = s
        try:
            self._launch(s, owner, cwd or project)
            self.journal.create(sid, s.meta)
        except BaseException:
            with self.lock:
                self.sessions.pop(sid, None)
            if s.proc:
                s.proc.stop("failed")
            raise
        return sid, project

    def load(self, sid, project):
        s = self._live(sid)
        with s.cond:
            s.gen += 1
            s.q.clear()
        live = s.proc is not None and s.proc.alive
        history = []
        for f in self.journal.frames(sid):
            if f.get("type") == "permission":
                f["intent"] = code_policy.Intent(**{
                    k: v for k, v in (f.get("intent") or {}).items()
                    if k in code_policy.Intent.__dataclass_fields__
                })
                if not (live and f.get("rid") in s.perms):
                    f["settled"] = True
            history.append(f)
        return history, s.meta.get("project") or project

    def list(self, project):
        out = []
        for m in self.journal.sessions(project):
            with self.lock:
                s = self.sessions.get(m.get("id"))
            out.append({
                "id": m["id"],
                "title": m.get("title") or "New session",
                "updatedAt": _iso(m.get("updated")),
                "busy": bool(s and s.prompting),
                "live": bool(s and s.proc and s.proc.alive),
            })
        return out

    def delete(self, sid, project):
        with self.lock:
            s = self.sessions.pop(sid, None)
        if s and s.proc:
            s.proc.stop("delete")
        try:
            self.journal.delete(sid)
        except ValueError:
            return False
        return True

    def _ensure_proc(self, s):
        if s.proc and s.proc.alive:
            return s.proc
        owner = s.meta.get("owner") or "local"
        project = s.meta.get("cwd") or s.meta.get("project")
        return self._launch(s, owner, project)

    def prompt(self, sid, blocks):
        s = self._live(sid)
        if s.ended:
            raise RuntimeError("This session has ended. Start a new session to keep going.")
        with s.start_lock:
            if s.prompting:
                raise RuntimeError("Shiel is still working on the last message. Wait for it, or press Stop.")
            proc = self._ensure_proc(s)
            content = []
            disp_texts = []
            for b in blocks:
                ref = s.files.pop(b.get("attachmentId"), None) if isinstance(b, dict) and b.get("attachmentId") else None
                if ref:
                    content.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": ref["media_type"], "data": ref["data"]},
                    })
                    self._emit(s, {"type": "user_chunk", "text": "", "file": {"name": ref["name"], "image": True}})
                elif isinstance(b, dict) and b.get("type") == "text":
                    txt = str(b.get("text") or "")
                    disp = str(b.get("display_text") if b.get("display_text") is not None else txt)
                    content.append({"type": "text", "text": txt})
                    disp_texts.append(disp)
                    self._emit(s, {"type": "user_chunk", "text": disp})
            text = next((t for t in disp_texts if t.strip()), "")
            if text and not s.meta.get("title"):
                s.meta["title"] = text.strip().splitlines()[0][:80]
            s.meta["updated"] = time.time()
            s.meta["resume_session"] = True
            s.resume_session = True
            self.journal.update(sid, title=s.meta.get("title", ""), updated=s.meta["updated"], resume_session=True)
            s.prompting, s.last = True, time.time()
            s.stream_blocks.clear()
            s.streamed_text.clear()
            s.call_usage = False
        try:
            proc.send({"type": "user", "message": {"role": "user", "content": content}})
        except (OSError, ValueError) as e:
            s.prompting = False
            raise AgentDown(str(e)) from e
        return {}

    def compact(self, sid, focus="", display_text=None):
        """Triggers Claude Code's native /compact command on this session."""
        s = self._live(sid)
        if s.ended:
            raise RuntimeError("This session has ended. Start a new session to keep going.")
        if not s.user_uuids and not s.resume_session:
            if display_text:
                self._emit(s, {"type": "user_chunk", "text": display_text})
            self._emit(s, {"type": "notice", "text": "Nothing to compact yet."})
            self._emit(s, {"type": "turn_end", "reason": "complete"})
            return {"empty": True}
        cmd = "/compact" + (f" {focus}" if focus else "")
        blk = {"type": "text", "text": cmd}
        if display_text:
            blk["display_text"] = display_text
        return self.prompt(sid, [blk])

    def attach(self, sid, data, ctype, name):
        s = self._live(sid)
        if not str(ctype).startswith("image/"):
            raise RuntimeError("Claude Code accepts image attachments only.")
        aid = secrets.token_hex(8)
        if len(s.files) >= 8:
            s.files.pop(next(iter(s.files)))
        s.files[aid] = {"media_type": ctype, "data": base64.b64encode(data).decode(), "name": name}
        return {"type": "image", "attachmentId": aid, "mimeType": ctype, "size": len(data)}

    def cancel(self, sid):
        s = self._sess(sid)
        proc = s and s.proc
        if not proc or not proc.alive:
            return True
        for rid in list(s.perms):
            entry = s.perms.pop(rid, None)
            if entry:
                proc.respond_control(entry[0], {"behavior": "deny", "message": "Cancelled by user.", "interrupt": True})
                self._emit(s, {"type": "resolved", "rid": rid, "allowed": False})
        try:
            proc.control({"subtype": "interrupt"}, callback=lambda r, e: None)
        except Exception:  # noqa: BLE001
            pass
        return True

    def set_model(self, sid, model):
        s = self._sess(sid)
        if not s:
            return
        s.model = model
        s.meta["model"] = model
        self.journal.update(sid, model=model)
        if s.proc and s.proc.alive:
            s.proc.control({"subtype": "set_model", "model": model}, timeout=15)

    def set_option(self, sid, key, value):
        s = self._sess(sid)
        if not s:
            return
        if key == "effort" and value in self.capabilities["options"]["effort"]:
            if s.effort == value:
                return
            s.effort = value
            s.meta["effort"] = value
            self.journal.update(sid, effort=value)
            # Effort is a CLI flag; restart an idle process cleanly so the next turn picks it up.
            if s.proc and s.proc.alive and not s.prompting and not s.perms:
                s.proc.stop("reconfigure")
        elif key == "mode":
            if s.mode == value:
                return
            s.mode = value
            s.meta["mode"] = value
            self.journal.update(sid, mode=value)
            if s.proc and s.proc.alive:
                pmode = "plan" if value == "plan" else "default"
                s.proc.control({"subtype": "set_permission_mode", "mode": pmode}, callback=lambda r, e: None)
        elif key == "restricted":
            val = bool(value)
            if s.restricted == val:
                return
            s.restricted = val
            s.meta["restricted"] = val
            self.journal.update(sid, restricted=val)
            if s.proc and s.proc.alive and not s.prompting and not s.perms:
                s.proc.stop("reconfigure")

    def answer(self, sid, rid, allow):
        s = self._sess(sid)
        if not s or not s.proc:
            return False
        entry = s.perms.pop(rid, None)
        if not entry:
            return False
        req_id, tool_input, _tool_name = entry
        payload = ({"behavior": "allow", "updatedInput": tool_input} if allow
                   else {"behavior": "deny", "message": "Rejected by user in Shiel."})
        if not s.proc.respond_control(req_id, payload):
            return False
        s.last = time.time()
        self._emit(s, {"type": "resolved", "rid": rid, "allowed": bool(allow)})
        return True

    def events(self, sid, stopped):
        s = self._sess(sid)
        if not s:
            yield {"type": "session_end", "resumable": False}
            return
        gen = s.gen
        while not stopped():
            with s.cond:
                if s.gen != gen:
                    return
                if not s.q:
                    s.cond.wait(0.5)
                    continue
                f = s.q.popleft()
            yield f
            if f.get("type") == "session_end":
                return

    # -- rewind & fork
    def rewind_points(self, sid):
        s = self._live(sid)
        proc = self._ensure_proc(s)
        out = []
        for entry in list(s.user_uuids):
            uid = entry.get("uuid") if isinstance(entry, dict) else entry
            if not uid:
                continue
            try:
                r = proc.control({"subtype": "rewind_files", "user_message_id": uid, "dry_run": True}, timeout=15)
            except (AgentDown, RuntimeError):
                r = {}
            out.append({
                "pid": uid,
                "files": len(r.get("filesChanged") or []) if isinstance(r.get("filesChanged"), list) else 0,
                "insertions": int(r.get("insertions") or 0),
                "deletions": int(r.get("deletions") or 0),
            })
        return out

    def rewind(self, sid, pid, files=True):
        s = self._live(sid)
        proc = self._ensure_proc(s)
        uuids = [e.get("uuid") if isinstance(e, dict) else e for e in s.user_uuids]
        if pid not in uuids:
            raise RuntimeError("That message can't be rewound to any more. Reload the session and try again.")
        idx = uuids.index(pid)
        changed, failed = [], []
        if files:
            r = proc.control({"subtype": "rewind_files", "user_message_id": pid, "dry_run": False}, timeout=60)
            if r.get("error"):
                failed.append(str(r["error"]))
            changed = [str(p) for p in (r.get("filesChanged") or [])]

        # Truncate Shiel's journal prior to `pid` and record resume_at before `pid`.
        prev_turn_uuid = None
        kept_frames = []
        for f in self.journal.frames(sid):
            if f.get("type") == "user_chunk" and f.get("pid") == pid:
                break
            if f.get("type") == "turn_end" and f.get("branch"):
                prev_turn_uuid = f["branch"]
            kept_frames.append(f)

        s.user_uuids = s.user_uuids[:idx]
        s.resume_at = prev_turn_uuid
        s.meta["user_uuids"] = s.user_uuids
        s.meta["resume_at"] = prev_turn_uuid
        self.journal.update(sid, user_uuids=s.user_uuids, resume_at=prev_turn_uuid)

        # Rewrite journal with kept frames
        p = self.journal._p(sid, ".jsonl")
        with self.journal.lock:
            self.journal.open_chunk.pop(sid, None)
            with open(p + ".tmp", "w", encoding="utf-8") as fp:
                for fr in kept_frames:
                    fp.write(json.dumps(fr, default=code_acp._jsonable) + "\n")
            os.chmod(p + ".tmp", 0o600)
            os.replace(p + ".tmp", p)
            self.journal.counts[sid] = len(kept_frames)

        # Restart process on next prompt so `--resume-session-at` takes effect if needed
        if s.proc and s.proc.alive:
            s.proc.stop("reconfigure")
        self._emit(s, {"type": "rewound"}, journal=False)
        for fr in kept_frames:
            if fr.get("type") == "permission":
                fr = dict(fr, settled=True)
            self._emit(s, fr, journal=False)
        return {"files": changed, "failed": failed}

    def fork(self, sid, project, at):
        src = self._live(sid)
        if not src.agent_sid:
            raise RuntimeError("This session hasn't started yet.")
        new_sid = secrets.token_hex(16)
        new_agent_sid = str(uuid.uuid4())
        now = time.time()
        kept_frames = []
        kept_uuids = []
        for f in self.journal.frames(sid):
            if f.get("type") == "permission":
                f = dict(f, settled=True)
            kept_frames.append(f)
            if f.get("type") == "user_chunk" and f.get("pid"):
                kept_uuids.append(f["pid"])
            if f.get("type") == "turn_end" and f.get("branch") == at:
                break
        meta = {
            "id": new_sid, "agent": self.name, "agent_sid": new_agent_sid,
            "project": src.meta.get("project") or project,
            "owner": src.meta.get("owner") or "local",
            "title": ((src.meta.get("title") or "Session") + " (fork)")[:80],
            "created": now, "updated": now,
            "mode": src.mode, "effort": src.effort, "restricted": src.restricted,
            "model": src.model,
            "user_uuids": kept_uuids,
            "resume_session": True,
            "fork_from": [src.agent_sid, at],
        }
        if src.meta.get("cwd"):
            meta["cwd"] = src.meta["cwd"]
        self.journal.create(new_sid, meta)
        for f in kept_frames:
            self.journal.append(new_sid, f)
        self.journal.flush(new_sid)
        return new_sid

    # -- plugins / MCP management
    def plugins(self, owner="local"):
        m = self._read_mcp_file(self._mcp_path(owner)).get("mcpServers") or {}
        out = []
        for name, c in m.items():
            if isinstance(c, dict):
                out.append({"name": name, "command": c.get("command") or c.get("url") or "",
                            "args": c.get("args") or [], "trust": False})
        return out

    def remove_plugin(self, name, owner="local"):
        mpath = self._mcp_path(owner)
        doc = self._read_mcp_file(mpath)
        servers = doc.get("mcpServers") or {}
        if name not in servers:
            return False
        del servers[name]
        doc["mcpServers"] = servers
        tmp = mpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, mpath)
        return True

    def reload_plugins(self, project=None):
        with self.lock:
            sessions = list(self.sessions.values())
        for s in sessions:
            if s.proc and s.proc.alive and not s.prompting and not s.perms:
                s.proc.stop("reconfigure")

    def changes_plugins(self, command):
        return bool(command) and bool(self._PLUGIN_CMD.search(command))

    # -- incoming stream-json messages
    def _on_message(self, s, proc, msg):
        if s.proc is not proc:
            return
        s.last = time.time()
        t = msg.get("type")
        if t == "control_request":
            self._on_control_request(s, proc, msg)
        elif t == "stream_event":
            self._on_stream_event(s, msg)
        elif t == "assistant":
            self._on_assistant(s, msg)
        elif t == "user":
            self._on_user(s, msg)
        elif t == "system":
            self._on_system(s, msg)
        elif t == "prompt_suggestion":
            txt = str(msg.get("suggestion") or "").strip()
            if txt:
                self._emit(s, {"type": "suggestion", "text": txt}, journal=False)
        elif t == "result":
            self._on_result(s, msg)

    def _on_control_request(self, s, proc, msg):
        req_id = msg.get("request_id")
        req = msg.get("request") if isinstance(msg.get("request"), dict) else {}
        if req.get("subtype") != "can_use_tool":
            proc.respond_control(req_id, error=f"Unsupported control request: {req.get('subtype')}")
            return
        tool_name = str(req.get("tool_name") or "")
        tool_input = req.get("input") if isinstance(req.get("input"), dict) else {}
        tid = str(req.get("tool_use_id") or req_id)
        parent = req.get("parent_tool_use_id") if isinstance(req.get("parent_tool_use_id"), str) else None
        tc = {"name": tool_name, "input": tool_input, "status": "in_progress", "parent": parent}
        if req.get("description"):
            tc["title"] = str(req["description"])[:200]
        frame = code_agents.claude_tool(tc, tid)
        intent = code_agents.normalize_claude({"tool_name": tool_name, "input": tool_input})
        rid = f"p{req_id}"
        s.perms[rid] = (req_id, tool_input, tool_name)
        self._emit(s, {"type": "permission", "rid": rid, "tool": frame, "intent": intent})

    def _on_stream_event(self, s, msg):
        ev = msg.get("event") if isinstance(msg.get("event"), dict) else {}
        et = ev.get("type")
        parent = msg.get("parent_tool_use_id") if isinstance(msg.get("parent_tool_use_id"), str) else None
        mid = msg.get("api_message_id") or ""
        idx = ev.get("index")
        if et == "message_start":
            m = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            uf = code_agents.anthropic_usage_frame(m.get("usage"))
            if uf:
                if not parent:
                    s.ctx_model, s.ctx_prompt = m.get("model"), uf["prompt"]
                    s.ctx_used = uf["prompt"] + uf["completion"]
                s.call_usage = True
                self._emit(s, uf, journal=False)
        elif et == "content_block_start":
            cb = ev.get("content_block") if isinstance(ev.get("content_block"), dict) else {}
            if cb.get("type") == "tool_use":
                tid = str(cb.get("id") or "")
                name = str(cb.get("name") or "")
                s.stream_blocks[(mid, idx)] = {"id": tid, "name": name, "parent": parent}
                if tid:
                    f = code_agents.claude_tool({"name": name, "input": {}, "status": "in_progress", "parent": parent}, tid)
                    s.tools[tid] = f
                    self._emit(s, f)
        elif et == "content_block_delta":
            d = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
            dt = d.get("type")
            if dt == "text_delta" and d.get("text"):
                s.streamed_text.add((mid, idx))
                if parent:
                    self._emit(s, {"type": "sub_chunk", "parent": parent, "text": str(d["text"])})
                else:
                    self._emit(s, {"type": "message_chunk", "text": str(d["text"])})
            elif dt == "thinking_delta" and d.get("thinking"):
                s.streamed_text.add((mid, idx))
                if not parent:
                    self._emit(s, {"type": "thought_chunk", "text": str(d["thinking"])})
        elif et == "message_delta":
            u = ev.get("usage")
            uf = code_agents.anthropic_usage_frame(u, calls=0)
            if uf:
                if not parent:
                    s.ctx_prompt = uf["prompt"] or s.ctx_prompt
                    s.ctx_used = s.ctx_prompt + uf["completion"]
                self._emit(s, uf, journal=False)

    def _on_assistant(self, s, msg):
        m = msg.get("message") if isinstance(msg.get("message"), dict) else {}
        mid = m.get("id") or ""
        parent = msg.get("parent_tool_use_id") if isinstance(msg.get("parent_tool_use_id"), str) else None
        if isinstance(msg.get("uuid"), str):
            s.last_turn_uuid = msg["uuid"]
        for idx, b in enumerate(m.get("content") or []):
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text" and b.get("text") and (mid, idx) not in s.streamed_text:
                if parent:
                    self._emit(s, {"type": "sub_chunk", "parent": parent, "text": str(b["text"])})
                else:
                    self._emit(s, {"type": "message_chunk", "text": str(b["text"])})
            elif bt == "thinking" and b.get("thinking") and (mid, idx) not in s.streamed_text and not parent:
                self._emit(s, {"type": "thought_chunk", "text": str(b["thinking"])})
            elif bt == "tool_use":
                tid = str(b.get("id") or "")
                if not tid:
                    continue
                f = code_agents.claude_tool(
                    {"name": b.get("name"), "input": b.get("input") or {}, "status": "in_progress", "parent": parent},
                    tid,
                )
                s.tools[tid] = f
                self._emit(s, f)

    def _on_user(self, s, msg):
        if msg.get("isReplay") and isinstance(msg.get("uuid"), str) and not msg.get("parent_tool_use_id"):
            uid = msg["uuid"]
            s.last_user_uuid = uid
            if uid not in s.user_uuids:
                s.user_uuids.append(uid)
                s.meta["user_uuids"] = s.user_uuids
                self.journal.update(s.sid, user_uuids=s.user_uuids)
            # Attach pid retroactively to the most recent user_chunk in journal
            self._emit(s, {"type": "user_chunk", "text": "", "pid": uid})
            return
        m = msg.get("message") if isinstance(msg.get("message"), dict) else {}
        parent = msg.get("parent_tool_use_id") if isinstance(msg.get("parent_tool_use_id"), str) else None
        for b in m.get("content") or []:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            tid = str(b.get("tool_use_id") or "")
            if not tid:
                continue
            is_err = bool(b.get("is_error"))
            raw_c = b.get("content")
            if isinstance(raw_c, list):
                text = "\n".join(str(x.get("text") or "") for x in raw_c if isinstance(x, dict) and x.get("type") == "text")
            else:
                text = str(raw_c or "")
            prev = dict(s.tools.get(tid) or {"type": "tool", "id": tid})
            f = {"type": "tool", "id": tid, "status": "failed" if is_err else "completed"}
            if parent:
                f["parent"] = parent
            if text:
                f["content"] = [{"type": "text", "text": text}]
            if s.plan is not None and text:
                why = code_sandbox.classify(text, prev.get("command"), s.plan.network, plan=s.plan)
                if why:
                    f["blocked"] = why
            self._emit(s, f)

    def _on_system(self, s, msg):
        sub = msg.get("subtype")
        if sub == "init":
            if isinstance(msg.get("session_id"), str) and msg["session_id"]:
                s.agent_sid = msg["session_id"]
                s.meta["agent_sid"] = s.agent_sid
                s.fork_from = None
                s.meta.pop("fork_from", None)
                self.journal.update(s.sid, agent_sid=s.agent_sid)
        elif sub in ("hook_started", "hook_response"):
            hid = str(msg.get("hook_id") or msg.get("hook_name") or "hook")
            hname = str(msg.get("hook_name") or msg.get("hook_event") or "Hook")
            status = "in_progress" if sub == "hook_started" else ("failed" if msg.get("outcome") == "error" else "completed")
            f = {"type": "tool", "id": f"hook-{hid}", "kind": "other", "name": "hook",
                 "title": f"Hook: {hname}", "status": status}
            out = str(msg.get("output") or msg.get("stderr") or "").strip()
            if out:
                f["content"] = [{"type": "text", "text": out[:2000]}]
            self._emit(s, f)
        elif sub == "background_tasks_changed":
            # the whole live set every time, so a missed start or finish can't leave a ghost behind
            tasks = {}
            for t in msg.get("tasks") or []:
                if isinstance(t, dict) and t.get("task_id") and not t.get("ambient"):
                    tid = str(t["task_id"])
                    tasks[tid] = s.tasks.get(tid) or {"kind": t.get("task_type"), "label": t.get("description"),
                                                      "command": None, "started": time.time()}
            s.tasks = tasks
        elif sub == "task_started":
            tid = str(msg.get("task_id") or "")
            command = (s.tools.get(str(msg.get("tool_use_id") or "")) or {}).get("command")
            if command and tid in s.tasks:
                s.tasks = {**s.tasks, tid: {**s.tasks[tid], "command": command}}
        elif sub == "compact_boundary":
            # no request is streamed for a compact, so this is the only word on what's left (the summarized
            # history; the next request adds the system prompt and tools back)
            meta = msg.get("compact_metadata") if isinstance(msg.get("compact_metadata"), dict) else {}
            post = meta.get("post_tokens")
            s.ctx_prompt = s.ctx_used = post if isinstance(post, int) and post > 0 else 0
            self._emit(s, {"type": "notice", "text": "Claude Code compacted earlier conversation context."})

    def _on_result(self, s, msg):
        s.prompting, s.last = False, time.time()
        s.tools.clear()
        s.fork_from = None
        s.resume_at = None
        # Usage & context window
        cost = None if s.local else msg.get("total_cost_usd")
        if not s.call_usage:
            uf = code_agents.anthropic_usage_frame(msg.get("usage"), cost_usd=cost,
                                                   calls=msg.get("num_turns") or 1)
            if uf:
                self._emit(s, uf, journal=False)
        elif isinstance(cost, (int, float)):
            self._emit(s, {"type": "usage", "prompt": 0, "cached": 0, "completion": 0, "calls": 0,
                           "cost_usd": float(cost)}, journal=False)
        # modelUsage is a running total over the session: only its window size belongs on the context meter
        mu = msg.get("modelUsage")
        if s.ctx_used and isinstance(mu, dict) and mu:
            entry = mu.get(s.ctx_model) or next((v for v in mu.values() if isinstance(v, dict)), None)
            if entry:
                cf = code_agents.context_frame(s.ctx_used, entry.get("contextWindow"))
                if cf:
                    self._emit(s, cf, journal=False)

        stop = msg.get("stop_reason")
        if msg.get("is_error"):
            err = msg.get("result") or msg.get("subtype") or "Claude Code returned an error."
            f = {"type": "turn_end", "reason": "error", "error": str(err)}
        else:
            reason = "cancelled" if stop in ("cancelled", "interrupted") else "complete"
            f = {"type": "turn_end", "reason": reason}
        if isinstance(stop, str):
            f["stop_reason"] = stop
        if s.last_user_uuid:
            f["pid"] = s.last_user_uuid
        if isinstance(msg.get("uuid"), str) or s.last_turn_uuid:
            f["branch"] = s.last_turn_uuid or msg.get("uuid")
        self._emit(s, f)
        self.journal.flush(s.sid)

    def _exited(self, s, proc, key, code):
        self.pool.release(key)
        self.journal.flush(s.sid)
        if s.proc is not proc:
            return
        s.proc = None
        self._cleanup(s)
        why = proc.why
        lost = list(s.perms)
        s.perms.clear()
        if why in ("delete", "shutdown", "failed"):
            return
        for rid in lost:
            self._emit(s, {"type": "resolved", "rid": rid, "allowed": False})
        if why in ("idle", "reconfigure"):
            return
        if s.prompting:
            s.prompting = False
            tail = proc.stderr_tail()
            msg = f"Claude Code stopped unexpectedly" + (f" (exit code {code})" if code else "") + (f": {tail}" if tail else ".")
            self._emit(s, {"type": "turn_end", "reason": "error", "error": msg})
        tail = proc.stderr_tail()
        msg = f"Claude Code stopped unexpectedly" + (f" (exit code {code})" if code else "") + (f": {tail}" if tail else ".")
        self._emit(s, {"type": "notice", "text": msg}, queue=False)
        self._emit(s, {"type": "session_end", "error": msg}, journal=False)

    # -- lifecycle
    def reap(self, idle_s):
        now = time.time()
        with self.lock:
            sessions = list(self.sessions.values())
        for s in sessions:
            proc = s.proc
            if proc and not s.prompting and not s.perms and now - s.last > idle_s:
                proc.stop("idle")

    def shutdown(self):
        with self.lock:
            sessions = list(self.sessions.values())
        threads = [threading.Thread(target=s.proc.stop, args=("shutdown",), daemon=True) for s in sessions if s.proc]
        for t in threads:
            t.start()
        for t in threads:
            t.join(8)


@atexit.register
def _stop_all():
    for a in list(_LIVE):
        try:
            a.shutdown()
        except Exception:  # noqa: BLE001
            pass
