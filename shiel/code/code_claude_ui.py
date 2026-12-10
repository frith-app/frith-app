"""What Claude Code's tools and stream messages look like on Shiel's page.

Claude Code's terminal draws its own components (plan approval, the task checklist, review findings,
forms an MCP server asks for, scheduled prompts). Headless it only says what happened, so this module
turns that into the fields and frames the page draws. Pure functions: code_claude.py keeps the state.
Shiel's built-in web tools (code_web: mcp__shiel__web_search, mcp__shiel__fetch_url) are labelled, titled
and detailed exactly like WebSearch / WebFetch (web_alias).
"""
import json
import os
import re

from shiel.code import code_web

MAX_DETAIL = 4000
MAX_PLAN = 60000

# Tools whose effect is drawn elsewhere (the checklist) or is plumbing: no step row unless they fail.
QUIET_TOOLS = {"TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TodoWrite", "ToolSearch"}
TODO_TOOLS = {"TaskCreate", "TaskUpdate", "TaskList", "TodoWrite"}
_TODO_STATES = ("pending", "in_progress", "completed")

# Commands that only make sense in a terminal, are internal, or that Shiel has its own control for.
_HIDDEN_COMMANDS = {
    "agents", "auto-mode-setup", "clear-all", "color", "config", "debug", "design", "design-consent", "design-revoke",
    "design-sync", "doctor", "effort", "fast", "focus", "heapdump", "mcp", "model", "output-style",
    "reload-plugins", "compact", "__remote-workflow", "workflow-launch-exec",
}
DEFAULT_COMMANDS = [
    {"name": "init", "desc": "Write a CLAUDE.md that describes this project", "hint": ""},
    {"name": "code-review", "desc": "Review the current changes for bugs", "hint": "[effort] [target]"},
    {"name": "security-review", "desc": "Security review of the pending changes", "hint": ""},
    {"name": "context", "desc": "What is filling the context window", "hint": ""},
    {"name": "usage", "desc": "Tokens and cost so far", "hint": ""},
    {"name": "clear", "desc": "Start the conversation over in this session", "hint": ""},
]


def _text(v, limit=200):
    return str(v if v is not None else "").strip()[:limit]


def mcp_parts(name):
    """("server", "tool") of an mcp__server__tool name, else None."""
    m = re.fullmatch(r"mcp__(.+?)__(.+)", name or "")
    return (m.group(1), m.group(2)) if m else None


_WEB_AS = {"web_search": "WebSearch", "fetch_url": "WebFetch"}


def web_alias(name):
    """WebSearch / WebFetch for Shiel's built-in web tools (code_web: mcp__shiel__web_search, ...), so the
    page labels them exactly like the built-in ones; any other name comes back unchanged."""
    return _WEB_AS.get(code_web.tool_name(name), name)


def title(name, raw):
    """A step's line for the tools whose raw name says nothing to a person; None to keep the default."""
    name = web_alias(name)
    mcp = mcp_parts(name)
    if mcp:
        return f"{mcp[0]}: {mcp[1].replace('_', ' ')}"[:200]
    if name == "Skill":
        return f"Used the {_text(raw.get('skill'), 80)} skill"
    if name == "CronCreate":
        return f"Scheduled a prompt: {_text(raw.get('cron'), 40)}"
    if name == "CronDelete":
        return f"Cancelled scheduled job {_text(raw.get('id'), 40)}"
    if name == "CronList":
        return "Listed scheduled prompts"
    if name == "ScheduleWakeup":
        return "Ended the loop" if raw.get("stop") else f"Scheduled a wake-up in {_seconds(raw.get('delaySeconds'))}"
    if name == "TaskStop":
        return "Stopped a background task"
    if name == "SendMessage":
        return f"Messaged {_text(raw.get('to'), 60)}"
    if name == "ListAgents":
        return "Listed agents"
    if name == "EnterWorktree":
        return f"Moved into a worktree {_text(raw.get('name') or raw.get('path'), 80)}".rstrip()
    if name == "ExitWorktree":
        return "Left the worktree"
    if name == "EnterPlanMode":
        return "Entered plan mode"
    if name == "ExitPlanMode":
        return "Presented a plan"
    if name == "Workflow":
        return f"Ran a workflow {_text(raw.get('name') or raw.get('description'), 80)}".rstrip()
    if name == "WebSearch":
        return f"Searched the web: {_text(raw.get('query'), 150)}"
    if name == "WebFetch":
        return f"Fetched {_text(raw.get('url'), 180)}"
    return None


_ASK = {
    "CronCreate": "Schedule a prompt",
    "CronDelete": "Cancel a scheduled prompt",
    "ScheduleWakeup": "Schedule a wake-up",
    "Workflow": "Run a workflow",
    "WebFetch": "Fetch a web page",
    "WebSearch": "Search the web",
    "EnterWorktree": "Work in a separate worktree",
    "ExitWorktree": "Leave the worktree",
    "SendMessage": "Send a message to an agent",
    "TaskStop": "Stop a background task",
}


def ask_title(name, raw):
    """The heading of an approval card ("Use <title>" when this gives None)."""
    name = web_alias(name)
    if name == "Skill":
        return f"Use the {_text(raw.get('skill'), 80)} skill"
    mcp = mcp_parts(name)
    if mcp:
        return f"Let {mcp[0]} run {mcp[1].replace('_', ' ')}"
    return _ASK.get(name)


def _seconds(v):
    try:
        s = int(v)
    except (TypeError, ValueError):
        return "a while"
    return f"{s}s" if s < 120 else f"{round(s / 60)} min" if s < 7200 else f"{round(s / 3600)} h"


def detail(name, raw):
    """What a tool is about to do, for the approval card of tools that are neither commands nor files."""
    if not isinstance(raw, dict) or not raw:
        return None
    name = web_alias(name)
    if name == "CronCreate":
        lines = [f"When: {_text(raw.get('cron'), 60)}", "Repeats" if raw.get("recurring", True) else "Runs once",
                 "", _text(raw.get("prompt"), MAX_DETAIL)]
    elif name == "ScheduleWakeup":
        lines = [f"In: {_seconds(raw.get('delaySeconds'))}", _text(raw.get("reason"), 300), "",
                 _text(raw.get("prompt"), MAX_DETAIL)]
    elif name == "Workflow":
        lines = [_text(raw.get("name") or raw.get("description"), 200), "",
                 _text(raw.get("script") or raw.get("scriptPath"), MAX_DETAIL)]
    elif name == "SendMessage":
        lines = [f"To: {_text(raw.get('to'), 80)}", "", _text(raw.get("message"), MAX_DETAIL)]
    elif name == "Skill":
        lines = [_text(raw.get("args"), MAX_DETAIL)]
    elif name in ("WebFetch", "WebSearch"):
        lines = [_text(raw.get("url") or raw.get("query"), 2000), _text(raw.get("prompt"), 2000)]
    else:
        try:
            lines = [json.dumps(raw, indent=2, ensure_ascii=False)]
        except (TypeError, ValueError):
            return None
    out = "\n".join(lines).strip()
    return out[:MAX_DETAIL] or None


def findings(raw):
    """ReportFindings' list, as the findings card draws it."""
    out = []
    for f in (raw.get("findings") if isinstance(raw, dict) and isinstance(raw.get("findings"), list) else [])[:50]:
        if not isinstance(f, dict) or not f.get("summary"):
            continue
        line = f.get("line")
        out.append({
            "file": _text(f.get("file"), 300),
            "line": line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None,
            "summary": _text(f.get("summary"), 600),
            "detail": _text(f.get("failure_scenario"), 2000),
            "severity": _text(f.get("severity"), 20),
            "category": _text(f.get("category"), 40),
            "verdict": _text(f.get("verdict"), 20),
        })
    return out


def decorate(frame, name, raw):
    """Adds the page's extra fields to a tool frame (in place)."""
    name = web_alias(name)
    line = title(name, raw)
    if line:
        frame["title"] = line
    ask = ask_title(name, raw)
    if ask:
        frame["ask"] = ask
    if name in QUIET_TOOLS:
        frame["quiet"] = True
    if name == "ReportFindings" and raw:
        frame["findings"] = findings(raw)
    if name == "ExitPlanMode" and isinstance(raw.get("plan"), str) and raw["plan"].strip():
        frame["plan"] = raw["plan"][:MAX_PLAN]
    if frame.get("kind") in ("other", "fetch") and name not in QUIET_TOOLS | {"ReportFindings", "ExitPlanMode",
                                                                            "AskUserQuestion", "Agent", "Task"}:
        d = detail(name, raw)
        if d:
            frame["detail"] = d
    return frame


# ---------------------------------------------------------------- the task checklist
def todos_after(todos, name, raw, result):
    """The checklist after one successful task tool call: a new list, or None when nothing changed.
    todos: [{"id", "subject", "active", "status"}]; raw is the call's input, result its tool_use_result."""
    raw, result = raw if isinstance(raw, dict) else {}, result if isinstance(result, dict) else {}
    todos = [dict(t) for t in todos]
    if name == "TodoWrite":          # older Claude Code: the whole list every time
        if not isinstance(raw.get("todos"), list):
            return None
        return [{"id": str(i + 1), "subject": _text(t.get("content")), "active": _text(t.get("activeForm")),
                 "status": t.get("status") if t.get("status") in _TODO_STATES else "pending"}
                for i, t in enumerate(raw["todos"]) if isinstance(t, dict)]
    if name == "TaskCreate":
        task = result.get("task") if isinstance(result.get("task"), dict) else {}
        if task.get("id") is None:
            return None
        tid = str(task["id"])
        # a finished list followed by a new task is a new list
        if todos and all(t["status"] == "completed" for t in todos):
            todos = []
        return [t for t in todos if t["id"] != tid] + [{
            "id": tid, "subject": _text(task.get("subject") or raw.get("subject")),
            "active": _text(raw.get("activeForm")), "status": "pending"}]
    if name == "TaskUpdate":
        tid = str(raw.get("taskId") or result.get("taskId") or "")
        hit = next((t for t in todos if t["id"] == tid), None)
        if result.get("success") is False or not hit:
            return None
        if raw.get("status") == "deleted":
            return [t for t in todos if t["id"] != tid]
        if raw.get("status") in _TODO_STATES:
            hit["status"] = raw["status"]
        if raw.get("subject"):
            hit["subject"] = _text(raw["subject"])
        if raw.get("activeForm"):
            hit["active"] = _text(raw["activeForm"])
        return todos
    if name == "TaskList" and isinstance(result.get("tasks"), list):
        old = {t["id"]: t for t in todos}
        return [{"id": str(t.get("id")), "subject": _text(t.get("subject")),
                 "active": old.get(str(t.get("id")), {}).get("active", ""),
                 "status": t.get("status") if t.get("status") in _TODO_STATES else "pending"}
                for t in result["tasks"] if isinstance(t, dict) and t.get("id") is not None]
    return None


# ---------------------------------------------------------------- plan mode
def is_plan_file(name, raw, plans_dir):
    """Claude Code keeps the plan it is writing in its own home; that write is part of planning."""
    path = raw.get("file_path") if isinstance(raw, dict) else None
    if name not in ("Write", "Edit", "MultiEdit") or not isinstance(path, str) or not path.endswith(".md"):
        return False
    root = os.path.realpath(plans_dir)
    return os.path.dirname(os.path.realpath(path)) == root


# ---------------------------------------------------------------- MCP elicitation
def form_fields(schema, order=None):
    """The fields of an elicitation's requested_schema (a flat object of primitives, per MCP)."""
    schema = schema if isinstance(schema, dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = set(schema.get("required") or []) if isinstance(schema.get("required"), list) else set()
    names = [n for n in order or [] if n in props] + [n for n in props if n not in (order or [])]
    out = []
    for name in names[:30]:
        p = props[name] if isinstance(props[name], dict) else {}
        kind = p.get("type") if p.get("type") in ("string", "number", "integer", "boolean", "array") else "string"
        f = {"name": name, "type": kind, "title": _text(p.get("title") or name, 120),
             "description": _text(p.get("description"), 500), "required": name in required}
        options = _options(p.get("items") if kind == "array" else p)
        if options:
            f["options"] = options
        elif kind == "array":
            f["type"] = "string"
        if "default" in p:
            f["default"] = p["default"]
        if p.get("format") in ("email", "uri", "date", "date-time"):
            f["format"] = p["format"]
        out.append(f)
    return out


def _options(p):
    p = p if isinstance(p, dict) else {}
    if isinstance(p.get("enum"), list):
        names = p.get("enumNames") if isinstance(p.get("enumNames"), list) else []
        return [{"value": str(v), "label": str(names[i] if i < len(names) else v)} for i, v in enumerate(p["enum"])]
    alts = p.get("oneOf") or p.get("anyOf")
    if isinstance(alts, list):
        return [{"value": str(a["const"]), "label": str(a.get("title") or a["const"])}
                for a in alts if isinstance(a, dict) and "const" in a]
    return []


def form_content(fields, raw):
    """The page's answers as the server expects them, or ValueError naming the field at fault."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for f in fields:
        v = raw.get(f["name"])
        if isinstance(v, str):
            v = v.strip()
        if v is None or v == "" or v == []:
            if f.get("required"):
                raise ValueError(f"{f['title']} is needed.")
            continue
        allowed = {o["value"] for o in f.get("options") or []}
        if f["type"] == "boolean":
            if not isinstance(v, bool):
                raise ValueError(f"{f['title']} must be yes or no.")
        elif f["type"] in ("number", "integer"):
            try:
                v = int(str(v)) if f["type"] == "integer" else float(str(v))
            except ValueError:
                raise ValueError(f"{f['title']} must be a {'whole ' if f['type'] == 'integer' else ''}number.") from None
            if v != v or v in (float("inf"), float("-inf")):
                raise ValueError(f"{f['title']} must be a number.")
        elif f["type"] == "array":
            if not isinstance(v, list) or any(str(x) not in allowed for x in v):
                raise ValueError(f"Pick {f['title']} from the choices.")
            v = [str(x) for x in v]
        else:
            v = str(v)[:8000]
            if allowed and v not in allowed:
                raise ValueError(f"Pick {f['title']} from the choices.")
        out[f["name"]] = v
    return out


def safe_url(url):
    """An elicitation's link, only if it is a plain web address."""
    url = _text(url, 4000)
    return url if re.match(r"(?i)^https?://[^\s\"'<>]+$", url) else None


# ---------------------------------------------------------------- slash commands
def commands(raw, terminal=()):
    """Claude Code's own commands as the "/" menu lists them."""
    out, seen = [], set()
    skip = _HIDDEN_COMMANDS | set(terminal or ())
    for c in raw if isinstance(raw, list) else []:
        name = c.get("name") if isinstance(c, dict) else None
        if not isinstance(name, str) or name in skip or name in seen or name.startswith("_") \
                or name.startswith("shiel-connectors:"):    # Shiel's own skills are in the menu already
            continue
        seen.add(name)
        out.append({"name": name, "desc": _text(c.get("description"), 160).split("\n")[0],
                    "hint": _text(c.get("argumentHint"), 60)})
    return out[:80]


# ---------------------------------------------------------------- scheduled prompts
def schedules_after(jobs, name, raw, result, now):
    """The session's scheduled prompts after a Cron or wake-up call: {id: entry}, or None when unchanged.
    They live in Claude Code's process, so the adapter keeps that process while any are left."""
    raw, result = raw if isinstance(raw, dict) else {}, result if isinstance(result, dict) else {}
    jobs = dict(jobs)
    if name == "CronCreate" and result.get("id"):
        jobs[str(result["id"])] = {"id": str(result["id"]), "when": _text(result.get("humanSchedule") or raw.get("cron"), 80),
                                   "prompt": _text(raw.get("prompt"), 300), "once": result.get("recurring") is False}
    elif name == "CronDelete" and jobs.pop(str(raw.get("id") or ""), None) is not None:
        pass
    elif name == "CronList" and isinstance(result.get("jobs"), list):
        wake = jobs.get("wakeup")
        jobs = {str(j["id"]): {"id": str(j["id"]), "when": _text(j.get("humanSchedule") or j.get("cron"), 80),
                               "prompt": _text(j.get("prompt"), 300), "once": j.get("recurring") is False}
                for j in result["jobs"] if isinstance(j, dict) and j.get("id")}
        if wake:
            jobs["wakeup"] = wake
    elif name == "ScheduleWakeup":
        if raw.get("stop"):
            jobs.pop("wakeup", None)
        else:
            delay = raw.get("delaySeconds")
            delay = delay if isinstance(delay, (int, float)) and not isinstance(delay, bool) else 60
            jobs["wakeup"] = {"id": "wakeup", "when": f"In {_seconds(delay)}", "prompt": _text(raw.get("reason") or raw.get("prompt"), 300),
                              "once": True, "at": now + min(max(delay, 60), 3600)}
    else:
        return None
    return jobs
