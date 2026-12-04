"""Code mode approval rules: which Qwen Code permission requests the web UI answers itself.

The user's rule: edits inside the project folder go ahead; commands, installs and anything
outside the folder wait for a tap. Qwen Code's own "auto-edit" mode also approves edits
outside the project, so the daemon runs in "ask for everything" mode and the bridge votes
on in-project edits using auto_allow().
"""
import os
import re
import shlex

EDIT_TOOLS = {"write_file", "edit", "notebook_edit"}
# Inside a project, writes here can run code later (git hooks), grant Qwen Code new
# permissions (workspace settings) or add skills with their own allowed tools and hooks,
# so they always ask - at any depth and in any letter case (APFS ignores case).
GUARDED_DIRS = {".git", ".qwen", ".agents", ".claude"}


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


def _paths(tool_call):
    """Every path a permission request names, or None if any entry is unusable."""
    out = []
    for loc in tool_call.get("locations") or []:
        out.append(loc.get("path") if isinstance(loc, dict) else None)
    raw = tool_call.get("rawInput")
    if isinstance(raw, dict):
        for k in ("file_path", "path", "notebook_path"):
            if k in raw:
                out.append(raw[k])
    for c in tool_call.get("content") or []:
        if isinstance(c, dict) and "path" in c:
            out.append(c["path"])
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
    raw_rel = []
    for prefix in {project.rstrip("/") + "/", root.rstrip("/") + "/"}:
        if path.startswith(prefix):
            raw_rel = path[len(prefix):].split("/")
    return not any(p.casefold() in GUARDED_DIRS for p in rel.split(os.sep) + raw_rel)


def auto_allow(tool_call, project):
    """True when a permission request is a file edit that touches only the project folder."""
    if not isinstance(tool_call, dict) or tool_call.get("kind") != "edit":
        return False
    if (tool_call.get("_meta") or {}).get("toolName") not in EDIT_TOOLS:
        return False
    paths = _paths(tool_call)
    return bool(paths) and all(inside(p, project) for p in paths)


def pick_option(options, allow):
    """The optionId for a one-time Allow or Reject. "Always allow" options are never used."""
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


def grants_trust(command):
    """True if a command adds an MCP server with --trust (its tools would then run without asking)."""
    if not isinstance(command, str):
        return False
    for seg in _SPLIT.split(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            return "--trust" in seg
        if words[:3] == ["qwen", "mcp", "add"] or (words[:1] == ["sudo"] and words[1:4] == ["qwen", "mcp", "add"]):
            args = words[3:]
            if "--trust" in (args[:args.index("--")] if "--" in args else args):
                return True
    return False


def _segment_target(words):
    if not words:
        return None
    cmd, rest = os.path.basename(words[0]), words[1:]
    if cmd == "sudo":
        return _segment_target(rest)
    if cmd == "qwen" and rest[:2] == ["mcp", "add"]:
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
    if first.casefold() == "library" or first.startswith("."):
        return "Folders in Library or hidden folders can't be projects."
    if not os.path.isdir(real):
        return "That folder doesn't exist."
    return None
