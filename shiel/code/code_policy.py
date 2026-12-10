"""Code mode approval rules: which of a coding agent's permission requests Shiel answers itself.

The user's rule: edits inside the project folder go ahead; commands, installs and anything
outside the folder wait for a tap. Agents' own "auto-edit" modes also approve edits outside the
project, so agents run in "ask for everything" mode and the bridge votes using decide().

Rules here never read an agent's own tool names or argument keys: each agent adapter
(code_agents.py) turns its tool call into an Intent first (adapter.normalize).
"""
import dataclasses
import os
import re
import shlex

from shiel.code import code_subagents
import hostos

# Inside a project, writes here can run code later (git hooks), grant a coding agent new
# permissions (workspace settings, MCP servers) or add skills with their own allowed tools and
# hooks, so they always ask - at any depth and in any letter case (APFS ignores case). Every
# agent's config is guarded, so no agent can rewrite another's (or its own) settings.
GUARDED_DIRS = {".git", ".qwen", ".agents", ".claude", ".codex", ".opencode", ".gemini"}
# Config files that do the same outside a folder: OpenCode's permissions, Claude Code's MCP servers.
GUARDED_FILES = {"opencode.json", "opencode.jsonc", ".mcp.json"}
# Instruction files (QWEN.md, AGENTS.md, CLAUDE.md, GEMINI.md) at the project's top level are
# not guarded, as QWEN.md never was: they steer an agent but grant it nothing. Copies inside a
# guarded folder (.qwen/QWEN.md, .claude/CLAUDE.md, .gemini/GEMINI.md) are guarded with it.
_GUARDED = GUARDED_DIRS | GUARDED_FILES


def guard(names):
    """Adds an agent definition's config folders or files (single names, like ".qwen") to the guarded set."""
    global _GUARDED
    extra = {n.casefold() for n in names or () if isinstance(n, str) and n.strip(".") and "/" not in n}
    _GUARDED = _GUARDED | extra

# What an agent wants to do. read/edit/delete/move touch files, execute runs a shell command,
# fetch reads the web, search/think look around; anything else (plugin tools, mode switches) is other.
KINDS = ("read", "edit", "delete", "move", "execute", "fetch", "search", "think", "other")
FILE_KINDS = {"edit", "read", "delete", "move"}


@dataclasses.dataclass
class Intent:
    """An agent's tool call, normalized by its adapter; the only thing these rules look at.

    kind     one of KINDS ("other" when unknown)
    paths    every path the call names; for file kinds, all of them (any entry that isn't an
             absolute path makes the request ask); for fetch/search/think, its path arguments
    command  the shell command (execute only)        url      the address (fetch)
    install  the package or plugin the command installs (install_target), or None
    trust    the command adds an MCP server whose tools would run without asking (grants_trust)
    builtin  the agent's own file editor: manual mode's in-project edit allowance covers only
             these, never a plugin tool that calls itself an edit
    guarded  set by the bridge, not the adapter: it writes into a guarded folder or file
    title    a human line for display          tool     the agent's raw tool name, for display
    subagent the subagent type a launch asks for (code_subagents: "scout" ...; "general-purpose" when it names none)
    questions what the agent asks the user to choose ({"question", "multiSelect", "options"}): only the
             user can answer these, so no mode approves them
    ask      another thing only the user can settle ("plan": approve a plan; "form", "url": a server
             asks for input): no mode approves it either
    """
    kind: str = "other"
    paths: list = dataclasses.field(default_factory=list)
    command: str = None
    url: str = None
    install: str = None
    trust: bool = False
    builtin: bool = False
    guarded: bool = False
    title: str = ""
    tool: str = None
    subagent: str = None
    questions: list = dataclasses.field(default_factory=list)
    ask: str = None

    def as_dict(self):
        return dataclasses.asdict(self)


def _resolve(path):
    """Real absolute path, following symlinks through the deepest part that exists.
    The path must not contain "." or ".." parts (checked by the caller): the OS follows a
    symlink before applying "..", so a textual normpath would check the wrong folder."""
    head, tail = path.rstrip("/") or "/", []
    while not os.path.lexists(head):
        parent = os.path.dirname(head)
        if parent == head:
            break
        tail.append(os.path.basename(head))
        head = parent
    return os.path.join(os.path.realpath(head), *reversed(tail))


def _file_paths(intent):
    """Every path a file request names, or None if there is none or any entry is unusable."""
    out = list(intent.paths or [])
    if not out or not all(isinstance(p, str) and os.path.isabs(p) for p in out):
        return None
    return out


def inside(path, project):
    """True if path is inside project (after resolving symlinks) and not under a guarded folder."""
    parts = path.split("/")
    if any(p in (".", "..") for p in parts) or "//" in path.rstrip("/")[1:]:
        return False
    root = os.path.realpath(project)
    real = _resolve(path)
    try:
        if os.path.commonpath([root, real]) != root:
            return False
    except ValueError:
        return False
    rel = os.path.relpath(real, root)
    if rel == ".":
        return False
    wt = code_subagents.worktree_of(path, project)
    if wt:
        # a subagent's own worktree (.qwen/worktrees/<name>): its files are guarded from its root, not the project's
        rel_wt = os.path.relpath(real, wt)
        if rel_wt == ".":
            return False
        raw = path.split("/")
        at = max((i for i in range(len(raw) - 2)
                  if raw[i].casefold() in (".qwen", ".claude") and raw[i + 1] == "worktrees"), default=None)
        tail = raw[at + 3:] if at is not None else []
        return not any(p.casefold() in _GUARDED for p in rel_wt.split(os.sep) + tail)
    raw_rel = []
    for prefix in {project.rstrip("/") + "/", root.rstrip("/") + "/"}:
        if path.startswith(prefix):
            raw_rel = path[len(prefix):].split("/")
    return not any(p.casefold() in _GUARDED for p in rel.split(os.sep) + raw_rel)


def auto_allow(intent, project):
    """True when a request is an edit by the agent's own editor that touches only the project folder."""
    if not isinstance(intent, Intent) or intent.kind != "edit" or not intent.builtin:
        return False
    paths = _file_paths(intent)
    return bool(paths) and all(inside(p, project) for p in paths)


def guarded_write(intent, project):
    """True when a file change lands in the project but under a guarded folder or file."""
    if not isinstance(intent, Intent) or intent.kind not in ("edit", "delete", "move"):
        return False
    return any(isinstance(p, str) and _in_scope(p, project) and not inside(p, project) for p in intent.paths or [])


def pick_option(options, allow):
    """The optionId for a one-time Allow or Reject among ACP-style permission options
    ({"kind": allow_once|allow_always|reject_once|reject_always, "optionId"}). "Always" options are never used."""
    want = "allow_once" if allow else "reject_once"
    for o in options or []:
        if isinstance(o, dict) and o.get("kind") == want and o.get("optionId"):
            return o["optionId"]
    return None


# ---------------------------------------------------------------- installs
_SPLIT = re.compile(r"&&|\|\||;|\|")


def _first_arg(args):
    for a in args:
        if a == "--":
            continue
        if not a.startswith("-"):
            return a
    return None


_MCP_VALUE_FLAGS = {"--scope", "-s", "--transport", "-t", "-e", "--env", "-H", "--header", "--timeout",
                    "--description", "--include-tools", "--exclude-tools", "--oauth-client-id",
                    "--oauth-client-secret", "--oauth-redirect-uri", "--oauth-authorization-url",
                    "--oauth-token-url", "--oauth-scopes"}


# coding agents' CLIs: "<cli> mcp add NAME ..." installs a plugin (MCP server) for that agent
AGENT_CLIS = {"qwen", "claude", "gemini", "codex", "opencode"}


def _mcp_add(words):
    """The arguments after "<agent cli> mcp add" (sudo allowed), or None for another command."""
    if words[:1] == ["sudo"]:
        words = words[1:]
    if words and os.path.basename(words[0]) in AGENT_CLIS and words[1:3] == ["mcp", "add"]:
        return words[3:]
    return None


def grants_trust(command):
    """True if a command adds an MCP server with --trust (its tools would then run without asking)."""
    if not isinstance(command, str):
        return False
    for seg in _SPLIT.split(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            return "--trust" in seg
        args = _mcp_add(words)
        if args is not None:
            if "--trust" in (args[:args.index("--")] if "--" in args else args):
                return True
    return False


def _segment_target(words):
    if not words:
        return None
    cmd, rest = os.path.basename(words[0]), words[1:]
    if cmd == "sudo":
        return _segment_target(rest)
    if cmd in AGENT_CLIS and rest[:2] == ["mcp", "add"]:
        args = rest[2:]
        if "--" in args:
            args = args[:args.index("--")]
        skip_next = False
        for a in args:  # flags with a value: --scope user, -s user, -e KEY=V, -t stdio
            if skip_next:
                skip_next = False
                continue
            if a in _MCP_VALUE_FLAGS:
                skip_next = True
                continue
            if not a.startswith("-"):
                return a
        return None
    if cmd in ("npm", "pnpm", "yarn", "bun") and rest and rest[0] in ("install", "i", "add"):
        return _first_arg(rest[1:])
    if cmd == "npx" and any(a in ("-y", "--yes") for a in rest):
        return _first_arg(rest)
    if cmd in ("pip", "pip3") and rest[:1] == ["install"]:
        return _first_arg(rest[1:])
    if cmd in ("python", "python3") and rest[:3] == ["-m", "pip", "install"]:
        return _first_arg(rest[3:])
    if cmd == "uv" and (rest[:2] == ["tool", "install"] or rest[:2] == ["pip", "install"]):
        return _first_arg(rest[2:])
    if cmd == "uv" and rest[:1] == ["add"]:
        return _first_arg(rest[1:])
    if cmd == "brew" and rest[:1] == ["install"]:
        return _first_arg(rest[1:])
    return None


def install_target(command):
    """The package or plugin a shell command installs, or None if it installs nothing."""
    if not isinstance(command, str):
        return None
    for seg in _SPLIT.split(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            continue
        t = _segment_target(words)
        if t:
            return t
    return None


# ---------------------------------------------------------------- projects
def check_project(path, home):
    """Why a folder can't be a Code project, or None if it can."""
    if not isinstance(path, str) or not os.path.isabs(os.path.expanduser(path)):
        return "Use a full path, like ~/Projects/my-app."
    real = os.path.realpath(os.path.expanduser(path))
    home = os.path.realpath(home)
    if real == home:
        return "Pick a folder inside your home folder, not the home folder itself."
    try:
        if os.path.commonpath([home, real]) != home:
            return "Projects must be inside your home folder."
    except ValueError:
        return "Projects must be inside your home folder."
    first = os.path.relpath(real, home).split(os.sep)[0]
    if first.startswith(".") or (hostos.IS_MAC and first.casefold() == "library"):
        return ("Folders in Library or hidden folders can't be projects."
                if hostos.IS_MAC else "Hidden folders can't be projects.")
    if not os.path.isdir(real):
        return "That folder doesn't exist."
    return None


# ---------------------------------------------------------------- permission modes
# plan:   read-only inspection inside the project (no edits, deletes, moves, shell commands, or web fetches).
# manual: the rule above (edits inside the project go ahead, everything else asks).
# auto:   also commands that stay inside the project, reads inside it and web reading;
#         installs, pushes, sudo, system tools and anything outside the project still ask.
# full:   everything in the work scope goes ahead: every command, install, plugin tool and
#         edit inside the project (its guarded folders too). Only files outside it ask.
MODES = ("manual", "auto", "full")     # in order: each allows more than the one before
SESSION_MODES = ("plan",) + MODES


def clamp_mode(mode, ceiling):
    """mode, lowered to ceiling when it allows more (an unknown mode counts as manual).
    "plan" is stricter than every mode in MODES, so it is always permitted."""
    if mode == "plan":
        return "plan"
    m = MODES.index(mode) if mode in MODES else 0
    c = MODES.index(ceiling) if ceiling in MODES else len(MODES) - 1
    return MODES[min(m, c)]


def max_mode(email, cfg, admin):
    """The highest permission mode an account may use. webui.json: code_max_mode caps non-admins
    (default "full", today's behaviour); code_user_max_mode {"email": mode} overrides it per account,
    admins included. A setting that isn't a known mode counts as "manual" (the safe side)."""
    key = (email or "").strip().lower()
    per = {str(k).strip().lower(): v for k, v in (cfg.get("code_user_max_mode") or {}).items()}
    if key and key in per:
        m = per[key]
    elif admin:
        return "full"
    else:
        m = cfg.get("code_max_mode", "full")
    return m if m in MODES else "manual"

# commands auto mode never runs by itself: they reach other machines, change the host's
# settings, run code that can't be seen here, or need root
_RISKY_CMDS = {"sudo", "su", "doas", "pkexec", "osascript", "launchctl", "defaults", "security", "ssh", "scp", "sftp",
               "rsync", "crontab", "at", "shutdown", "reboot", "halt", "diskutil", "dd", "mkfs", "chown", "killall",
               "pkill", "kill", "open", "xdg-open", "gio", "gsettings", "dconf", "eval", "source", ".", "exec",
               "nohup", "setsid", "xattr", "spctl", "csrutil", "networksetup", "systemsetup", "pmset", "tccutil",
               "systemctl", "systemd-run", "loginctl", "busctl", "nmcli", "sqlite3", "nc", "ncat", "telnet", "ftp"}
_SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh"}
_SAFE_ABS = ("/dev/null", "/dev/stdout", "/dev/stderr", "/tmp", "/private/tmp")


def _safe_abs(part, project):
    """True for a path under _SAFE_ABS that stays there: no "." or ".." parts (/tmp/../etc), and not reaching
    the project, which can itself be under /tmp; its paths get inside()'s guarded-folder check instead."""
    if not any(part == s or part.startswith(s + "/") for s in _SAFE_ABS):
        return False
    if any(p in (".", "..") for p in part.split("/")):
        return False
    return not _in_scope(part, project) and _resolve(part) != os.path.realpath(project)


def _word_inside(word, project):
    """False if a command word names a place outside the project."""
    if "$(" in word or "`" in word or "$HOME" in word or "${HOME" in word or word.startswith("~"):
        return False
    for part in re.split(r"[<>=&]+", word):   # a>/x, --prefix=/x, 2>&1
        if part.startswith("/"):
            if _safe_abs(part, project):
                continue
            if not inside(part.rstrip("/") or "/", project) and os.path.realpath(part) != os.path.realpath(project):
                return False
        elif ".." in part.split("/"):
            if os.path.commonpath([os.path.realpath(project), os.path.normpath(os.path.join(os.path.realpath(project), part))]) \
                    != os.path.realpath(project):
                return False
    return True


def safe_command(command, project):
    """True when auto mode may run a shell command without asking."""
    if not isinstance(command, str) or not command.strip() or "\n" in command.strip():
        return False
    if install_target(command) or "`" in command or "$(" in command:
        return False
    for seg in _SPLIT.split(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            return False
        if not words:
            continue
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):   # FOO=bar cmd
            if not _word_inside(words[0], project):
                return False
            words = words[1:]
        if not words:
            continue
        cmd = os.path.basename(words[0])
        rest = words[1:]
        if cmd in _RISKY_CMDS:
            return False
        if cmd in _SHELLS and (not rest or "-c" in rest or any(a.startswith("-") and "c" in a[1:] for a in rest)):
            return False
        if cmd == "git" and any(a in ("push", "remote", "config", "credential", "submodule") for a in rest[:3]):
            return False
        if cmd in ("npm", "pnpm", "yarn", "bun", "cargo", "twine", "gem") and "publish" in rest[:2]:
            return False
        if cmd == "gh" and not any(a in ("view", "list", "status", "diff", "checks") for a in rest[:3]):
            return False
        if cmd == "cd" and not rest:
            return False
        # inline code can do anything; a script file in the project is the user's own code
        if re.match(r"(python[0-9.]*|node|deno|bun|perl|ruby|php|osascript|swift|Rscript|lua)$", cmd) \
                and any(a in ("-c", "-e", "-p", "--eval", "--print", "-E", "-r") or re.fullmatch(r"-[A-Za-z]*[ce]", a) for a in rest):
            return False
        if not all(_word_inside(w, project) for w in words):
            return False
    return True


_INLINE_CODE_CMD = r"(python[0-9.]*|node|deno|bun|perl|ruby|php|osascript|swift|Rscript|lua)$"


def command_block_reason(command, project):
    """Why safe_command says no, for a message to the agent: None when it is safe, "lines" for a
    multi-line command or heredoc, "inline_code" for -c / -e style code, else "other"."""
    if safe_command(command, project):
        return None
    if not isinstance(command, str) or not command.strip():
        return "other"
    if "\n" in command.strip():
        return "lines"
    for seg in _SPLIT.split(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            continue
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words = words[1:]
        if words and re.match(_INLINE_CODE_CMD, os.path.basename(words[0])) \
                and any(a in ("-c", "-e", "-p", "--eval", "--print", "-E", "-r") or re.fullmatch(r"-[A-Za-z]*[ce]", a)
                        for a in words[1:]):
            return "inline_code"
    return "other"


def decide(intent, project, mode):
    """True when the bridge approves a request (an Intent) by itself in this permission mode."""
    if not isinstance(intent, Intent) or intent.questions or intent.ask:
        return False
    if mode == "plan":
        if intent.subagent:
            return intent.subagent == "scout" and code_subagents.managed_launch("scout", project)
        if intent.kind == "read":
            paths = _file_paths(intent)
            return bool(paths) and all(_in_scope(p, project) for p in paths)
        if intent.kind in ("search", "think"):
            return not any(isinstance(p, str) and p.startswith("/") and not _in_scope(p, project)
                           for p in intent.paths or [])
        return False
    if intent.subagent:
        # starting a subagent is safe when it is one of Shiel's roles: its own requests come back here
        return mode == "full" or code_subagents.managed_launch(intent.subagent, project)
    if mode not in ("auto", "full"):
        return auto_allow(intent, project)
    kind = intent.kind
    if kind in FILE_KINDS:
        paths = _file_paths(intent)
        if not paths:
            return False
        if mode == "full":
            return all(_in_scope(p, project) for p in paths)
        if kind == "edit":
            return auto_allow(intent, project)
        return kind == "read" and all(_in_scope(p, project) for p in paths)
    if kind == "execute":
        return mode == "full" or safe_command(intent.command, project)
    if kind in ("fetch", "think", "search"):
        return mode == "full" or not any(isinstance(p, str) and p.startswith("/") and not _in_scope(p, project)
                                         for p in intent.paths or [])
    return mode == "full"


def _in_scope(path, project):
    """Inside the project folder, guarded folders included (full access works on .git too)."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return False
    if any(p in (".", "..") for p in path.split("/")):
        return False
    root = os.path.realpath(project)
    real = _resolve(path)
    try:
        return os.path.commonpath([root, real]) == root and real != root
    except ValueError:
        return False


# ---------------------------------------------------------------- GitHub repos
_REPO = re.compile(r"^(?:(?:https?://)?(?:www\.)?github\.com/|git@github\.com:)?"
                   r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")


def parse_repo(text):
    """"owner/name" from owner/name or a GitHub URL, or None."""
    if not isinstance(text, str):
        return None
    m = _REPO.match(text.strip())
    if not m or m.group(2) in (".", "..") or m.group(2).startswith("."):
        return None
    return f"{m.group(1)}/{m.group(2)}"
