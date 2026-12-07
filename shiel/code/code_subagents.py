"""Subagent orchestration for Code mode: the main agent hands bounded pieces of work to subagents that
run in parallel and report back. The engine is Qwen Code's own (the `agent` tool inside the daemon):
one process, one model server, shared weights and prompt cache, no extra session per subagent.
What Shiel adds, and why (docs/superpowers/specs/2026-12-06-code-subagents-design.md):

  roles     scout / builder / checker, written into <QWEN_HOME>/agents/ as `approvalMode: bubble`
            definitions, so a subagent's requests reach Shiel's gate like the main agent's. Without
            this, a built-in subagent in a trusted folder edits with no approval at all.
  budget    how many subagents run at once: the model server's slots (more only queue), never over 3,
            written to the daemon's settings. Foreground by default, so a report returns in the turn.
  policy    launching a Shiel role is approved automatically; any other subagent type asks.
            Writes inside a subagent's own worktree (.qwen/worktrees/<name>/) are judged against it.

Config (webui.json): "code_subagents": {"enabled": true, "max_parallel": 2, "slots": 2}
  max_parallel  overrides the budget (1-6); slots says how many requests the model server runs at once
  enabled       false removes the roles Shiel wrote and leaves the daemon's settings alone
"""
import json
import os
import re
import urllib.request

import hostos

MARK = "# shiel-managed: edit code_subagents.py, not this file"
MAX_CAP = 3                # slots beyond this only add KV pressure and queueing on one Mac
DEFAULT_SLOTS = 2
HARD_MAX = 6
ROLE_NAMES = ("scout", "builder", "checker")

_NO_NEST = ["agent", "create_sub_session", "send_message", "list_agents", "task_stop", "ask_user_question",
            "enter_plan_mode", "exit_plan_mode"]

ROLES = {
    "scout": {
        "description": (
            "Read-only research: finds and reads code, answers one specific question with path:line evidence. "
            "Use it when a question needs more than ~3 searches, or when you have 2+ independent questions: "
            "launch the scouts in ONE message so they run in parallel (at most {max} agents run at once here). "
            "Do a single file read or one grep yourself instead. Brief it with the question, where to look, "
            "and what a good answer contains."),
        "tools": ["read_file", "glob", "grep_search", "web_fetch"],
        "turns": 30, "color": "blue",
        "prompt": """You are a scout: a read-only researcher working for a lead agent. You cannot change anything.
Answer exactly the question in your brief and nothing else. Search broadly first (glob, grep_search), then read
only what you need, and stop as soon as you can answer.

Your final message is all the lead sees. Make it:
- Answer: one to three sentences.
- Evidence: bullets of `path:line` with a few words each. Quote code only when its exact text matters (5 lines at most).
- Gaps: what you could not determine.
Under 250 words. No preamble and no account of your process.""",
    },
    "builder": {
        "description": (
            "Makes one bounded code change and checks it. Give each builder its own files. When more than one "
            "builder runs at once, or one runs beside your own edits, launch it with isolation: \"worktree\" so "
            "they cannot collide, then merge each returned branch yourself. Brief it with: the goal, the files it "
            "may touch, how to verify, and what not to do (at most {max} agents run at once here)."),
        "tools": None,
        "turns": 40, "color": "green",
        "prompt": """You are a builder: you make one bounded change for a lead agent.
- Stay inside the files or area named in your brief. If you need to touch anything else, stop and say why.
- You may be in your own git worktree beside other builders: do not commit, switch branches, change git
  config, or install packages.
- Make the smallest change that satisfies the brief, in the style of the code around it. Run the narrowest check
  that proves it works (one test file, a type check, a quick script) when one exists.

Your final message is all the lead sees. Make it:
- Changed: each file with one line on what changed.
- Verified: the check you ran and its result, or "not run" and why.
- Open: anything the lead must decide or follow up.
Under 200 words. Do not paste diffs.""",
    },
    "checker": {
        "description": (
            "Verifies finished work: runs tests, build or lint, or reviews a change, and returns a verdict with "
            "evidence. Never edits. Use it after builders finish or to check a risky change while you keep "
            "working (at most {max} agents run at once here)."),
        "tools": ["read_file", "glob", "grep_search", "run_shell_command"],
        "turns": 25, "color": "orange",
        "prompt": """You are a checker: you verify work for a lead agent and never edit files.
Run the checks in your brief (tests, build, lint) or read the change closely, and report facts.

Your final message is all the lead sees. Make it:
- Verdict: pass, fail, or unclear.
- Evidence: the exact failing output trimmed to the relevant lines (15 at most), with path:line.
- Cause: only if you are confident.
Under 200 words.""",
    },
}


# ---------------------------------------------------------------- config
def settings(cfg):
    c = (cfg or {}).get("code_subagents")
    return c if isinstance(c, dict) else {}


def enabled(cfg):
    return settings(cfg).get("enabled", True) is not False


def _int(v, lo, hi):
    return min(max(v, lo), hi) if isinstance(v, int) and not isinstance(v, bool) else None


def probe_slots(url, timeout=1.5, api_key=None):
    """The model server's parallel slots from llama-server's /props, or None (it needs a key on most installs)."""
    if api_key is None:
        try:
            with open(hostos.config_path("api-key")) as f:
                api_key = f.readline().strip() or None
        except OSError:
            api_key = None
    headers = {"Authorization": f"Bearer {api_key.strip()}"} if isinstance(api_key, str) and api_key.strip() else {}
    req = urllib.request.Request(url.rstrip("/") + "/props", headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            n = json.loads(r.read()).get("total_slots")
    except (OSError, ValueError, AttributeError):
        return None
    return _int(n, 1, 64)


def max_parallel(cfg, upstream=None):
    """How many subagents may run at once."""
    s = settings(cfg)
    set_ = _int(s.get("max_parallel"), 1, HARD_MAX)
    if set_:
        return set_
    slots = _int(s.get("slots"), 1, 64) or (probe_slots(upstream) if upstream else None) or DEFAULT_SLOTS
    return min(slots, MAX_CAP)


# ---------------------------------------------------------------- role files
def role_file(name, limit, model=None):
    r = ROLES[name]
    lines = ["---", MARK, f"name: {name}", "description: " + json.dumps(r["description"].format(max=limit)),
             "approvalMode: bubble", "background: false", f"maxTurns: {r['turns']}", f"color: {r['color']}"]
    if isinstance(model, str) and model.strip():
        lines.append("model: " + model.strip().splitlines()[0].strip())
    if r["tools"]:
        lines.append("tools: " + json.dumps(r["tools"]))
    else:
        lines.append("disallowedTools: " + json.dumps(_NO_NEST))
    lines += ["---", r["prompt"], ""]
    return "\n".join(lines)


def _ours(path):
    try:
        with open(path) as f:
            return MARK in f.read(400)
    except OSError:
        return False


def install(home, cfg, upstream=None, models=None):
    """Writes the roles into <home>/agents/ and the budget into <home>/settings.json (or, when disabled,
    removes the roles it wrote). A file of the same name that Shiel did not write is left alone.
    Returns {"roles": [...], "max_parallel": n, "skipped": [...]} (the daemon reads these at its next start)."""
    d = os.path.join(home, "agents")
    done, skipped = [], []
    if not enabled(cfg):
        for n in ROLE_NAMES:
            p = os.path.join(d, n + ".md")
            if _ours(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return {"roles": [], "max_parallel": None, "skipped": []}
    limit = max_parallel(cfg, upstream)
    role_models = settings(cfg).get("role_models")
    role_models = role_models if isinstance(role_models, dict) else {}
    os.makedirs(d, exist_ok=True)
    for n in ROLE_NAMES:
        p = os.path.join(d, n + ".md")
        if os.path.exists(p) and not _ours(p):
            skipped.append(n)
            continue
        text = role_file(n, limit, model=role_models.get(n))
        try:
            with open(p) as f:
                if f.read() == text:
                    done.append(n)
                    continue
        except OSError:
            pass
        _write(p, text)
        done.append(n)
    return {"roles": done, "max_parallel": limit, "skipped": skipped,
            "settings": apply_budget(os.path.join(home, "settings.json"), limit, models)}


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def apply_budget(path, limit, models):
    """Sets agents.maxParallelAgents (and per model), and agents.defaultBackground false, in a Qwen Code
    settings.json. Returns True when the file changed."""
    try:
        with open(path) as f:
            doc = json.load(f)
    except OSError:
        doc = {}
    except ValueError:
        return False            # a settings file that doesn't parse is the user's to fix, not ours to rewrite
    if not isinstance(doc, dict):
        return False
    want = {"maxParallelAgents": limit, "defaultBackground": False}
    if models:
        want["maxParallelAgentsByModel"] = {m: limit for m in models}
    ag = doc.get("agents") if isinstance(doc.get("agents"), dict) else {}
    if all(ag.get(k) == v for k, v in want.items()):
        return False
    doc["agents"] = dict(ag, **want)
    _write(path, json.dumps(doc, indent=2) + "\n")
    return True


# ---------------------------------------------------------------- policy
_PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


_CLAUDE_TOOLS = {
    "read_file": "Read",
    "glob": "Glob",
    "grep_search": "Grep",
    "web_fetch": "WebFetch",
    "run_shell_command": "Bash",
}
_CLAUDE_NO_NEST = ["Agent", "Task", "EnterPlanMode", "ExitPlanMode", "AskUserQuestion",
                   "CronCreate", "CronDelete", "ScheduleWakeup", "Monitor"]


def claude_roles(cfg, upstream=None):
    """Shiel's scout/builder/checker subagent definitions formatted for `claude --agents`."""
    limit = max_parallel(cfg, upstream)
    role_models = settings(cfg).get("role_models")
    role_models = role_models if isinstance(role_models, dict) else {}
    out = {}
    for name in ROLE_NAMES:
        r = ROLES[name]
        entry = {
            "description": r["description"].format(max=limit),
            "prompt": r["prompt"],
            "permissionMode": "default",
            "maxTurns": r["turns"],
        }
        m = role_models.get(name)
        if isinstance(m, str) and m.strip():
            entry["model"] = m.strip().splitlines()[0].strip()
        if r["tools"]:
            entry["tools"] = [_CLAUDE_TOOLS[t] for t in r["tools"] if t in _CLAUDE_TOOLS]
        else:
            entry["disallowedTools"] = list(_CLAUDE_NO_NEST)
        out[name] = entry
    return out


def install_claude(path, cfg, upstream=None):
    """Writes or removes Shiel's `--agents` JSON file for Claude Code at `path`."""
    if not enabled(cfg):
        try:
            os.remove(path)
        except OSError:
            pass
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write(path, json.dumps(claude_roles(cfg, upstream), indent=2) + "\n")
    return True


def shadowed(role, *folders):
    """True when a project defines its own agent of this name; it could declare any approval mode."""
    for root in folders:
        for agent_dir in (".qwen", ".claude"):
            for ext in (".md", ".yaml", ".yml"):
                if root and os.path.exists(os.path.join(root, agent_dir, "agents", role + ext)):
                    return True
    return False


def managed_launch(subagent, *folders):
    """True for a launch of a Shiel role that no project file replaces."""
    return subagent in ROLE_NAMES and not shadowed(subagent, *folders)


def _real(path):
    """realpath through the deepest part that exists (a file about to be created has no realpath yet)."""
    head, tail = path.rstrip("/") or "/", []
    while not os.path.lexists(head):
        parent = os.path.dirname(head)
        if parent == head:
            break
        tail.append(os.path.basename(head))
        head = parent
    return os.path.join(os.path.realpath(head), *reversed(tail))


def worktree_of(path, project):
    """The root of the subagent worktree (<project>/.(qwen|claude)/worktrees/<name>) that path lies in, or None.
    The folder must hold a git worktree's .git file, so one an agent merely made there doesn't count."""
    real = _real(path)
    proj_real = os.path.realpath(project)
    for agent_dir in (".qwen", ".claude"):
        base = os.path.join(proj_real, agent_dir, "worktrees")
        if not real.startswith(base + os.sep):
            continue
        name = real[len(base) + 1:].split(os.sep)[0]
        if not _PLAIN.fullmatch(name):
            continue
        wt = os.path.join(base, name)
        if os.path.isfile(os.path.join(wt, ".git")):
            return wt
    return None
