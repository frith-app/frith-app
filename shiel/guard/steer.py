"""Steering notes for long agentic runs: repeated calls, error streaks, and periodic task anchors.

Both stages are pure functions of the request, and what they write at a message depends only on that message
and the ones BEFORE it (never on how long the conversation is now), so a note that appears at turn i is
byte-identical when turn i is no longer the last, and the model server's cache keeps working. Both are
idempotent (running them again on their own output changes nothing).

loops(conv, ctx)
  Looks at tool calls in order (ToolCall.signature()). Results are compared as they came, without our own
  notes, so a note at call k depends only on calls up to k.
  - Same output again: a result of at least 1024 characters that is byte-identical to the result of an
    identical call (same signature) among the 3 calls just before it, and is not an error, is replaced by
    "[Shiel: same output as the identical Read call just before (4210 chars, unchanged).]" (plus the repeat
    note below when that applies). A deliberate re-read later keeps its content. A result that compaction
    masked is no longer identical to anything, so it is never stubbed. conv.note("result_stubs", n).
  - Repeat: a call that is the 3rd (4th, ...) identical one in the last 20 calls, and whose result matches the
    previous identical call's result (same text, or both are errors), gets this appended to its result:
    "[Shiel: this is the 3rd identical Bash call and it returned the same result. Repeating it won't change
    anything: change the input or try another approach.]". Polling with changing results gets nothing.
  - Cycle: calls that repeat in a cycle of period 2, 3 or 4 (A-B-A-B-A-B, A-B-C-A-B-C-A-B-C, ...), three
    times with the same result at every position, get one note on the last call of the third cycle instead
    of the repeat note ("these calls are repeating in a cycle (Edit, Bash, Edit, Bash, ...)"). A cycle that
    a shorter period explains (A-B-A-B-A-B-A-B is period 2, not 4) is noted once, and a constant run is a
    repeat, not a cycle.
  - Error streak: a result that is an error after two other failures gets
    "[Shiel: 3 tool calls in a row have failed with no successful edit in between. Stop and re-read ...]",
    once per streak at 3, 6, 9, ... Failures count as one streak while no successful edit or write call
    (Edit, Write, MultiEdit, NotebookEdit, write_file, ...) comes between them and no more than 3 other
    calls fall between two of them. A successful edit starts a new streak, so a test that is red again after
    each edit never triggers. Edit and write results count as failed only on the harness's error flag or a
    leading "Error" (they echo file content).
  Notes go at the end of the result text. conv.note("loops", n) counts repeat and cycle notes and
  conv.note("error_streaks", n) streak notes.

  An error is Part.is_error, "<tool_use_error>", or (for tools that don't return file contents) a clear
  marker in the first or last 400 characters: "Traceback (most recent call last)", a line starting
  "Error:" / "error:" / "fatal:", "command not found", "No such file or directory", "Permission denied",
  "Exit code N" / "exit code: N" with N > 0.

anchors(conv, ctx)
  Task recitation against lost-in-the-middle and recency bias. A token counter (core Turn.tokens, without
  earlier anchors) runs over the turns and restarts at each human turn and at each anchor. When it reaches
  ctx.s["anchor_every"] (default 12000) at a turn that ends a run of tool results, and at least 3 tool
  rounds have passed since the restart, an anchor goes there:
  - Anthropic: a text block at the end of that user (tool_result) turn.
  - OpenAI: a new user message right after the last tool message of the run.
  The anchor is a <shiel_anchor> block: Task (first human turn; after a Claude Code compaction that is the
  "This session is being continued ..." summary), Latest request (if different), Plan (the todo state from
  TodoWrite / todo_write / TaskCreate + TaskUpdate), Files changed, Files read, Last error (if one of the
  last 5 results failed). It is built only from turns up to and including that point. Harness reminders,
  Claude Code's suggestion-mode prompt and its compaction instruction don't count as the person's words.
  Task, Latest request, every path and the last error line are JSON strings on one line (see one_line()).
  A turn that already holds an anchor is skipped. conv.note("anchors", n).

Everything this module writes into a note or an anchor from data (tool and file names, call briefs, error lines,
the person's words, todo text, paths) goes through one_line() / quote(): control characters, \r, \x0b, \x0c,
\x1c-\x1f, \x85, U+2028/2029 and the other line breakers and invisible formatting characters become spaces, the
text is cut to a length cap, our own <shiel_anchor> / <system-reminder> tags are defanged, and paths, quotes and
error lines are written as JSON strings. Data can therefore never start a line of its own inside a note.
Every pattern here is linear time (the guard re-runs on the whole history of every request; Python's re holds
the GIL).

Standard library only.
"""
import json
import re

from shiel.guard.core import ANTHROPIC, human_text, text_tokens

WINDOW = 20
CYCLE_PERIODS = (2, 3, 4)       # call cycles that get a note (each seen 3 times, so the last 6..12 calls)
STUB_MIN_CHARS = 1024           # an identical result shorter than this is left as it is
STUB_LOOKBACK = 3               # ... and only when the identical call is one of this many calls before
STREAK_GAP = 3                  # calls without a failure that still keep an error streak going
ANCHOR_EVERY = 12000
MIN_ROUNDS = 3

# Our notes are one line, so the match stops at a newline (and never runs to the end of a long text).
NOTE_RE = re.compile(r"\n\n\[Shiel: (?:this is the|these calls|\d+ tool calls)[^\]\n]{0,1500}\]")
ANCHOR_RE = re.compile(r"<shiel_anchor>(?:(?!</?shiel_anchor>)[\s\S])*</shiel_anchor>")

# Characters that end or hide a line: C0/C1 controls (incl. \r \x0b \x0c \x1c-\x1f \x85), soft hyphen, Arabic letter
# mark, zero-width and bidi controls, U+2028/2029, invisible operators, BOM, interlinear marks, TAG characters.
_BREAKERS = re.compile("[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff"
                       "\ufff9-\ufffb\U000e0000-\U000e007f]")
_OUR_TAGS = re.compile(r"</?(?:shiel_anchor|shiel_context_summary|system-reminder)>", re.I)


def one_line(s, limit=200):
    """Data as one plain line: line breakers, controls and our own tags become spaces, whitespace collapses, and
    more than `limit` characters are cut with "…" (limit 0 or None: no cap). Linear in min(len(s), 4 * limit)."""
    s = s if isinstance(s, str) else str(s)
    if limit and len(s) > 4 * limit + 64:
        s = s[:4 * limit + 64]
    s = _OUR_TAGS.sub(" ", _BREAKERS.sub(" ", s))
    s = " ".join(s.split())
    if limit and len(s) > limit:
        s = s[:limit - 1].rstrip() + "…"
    return s


def quote(s, limit=200):
    """one_line(s, limit) as a JSON string literal: quotes and backslashes escaped, always one line."""
    return json.dumps(one_line(s, limit), ensure_ascii=False)

_READY = {"read", "read_file", "notebookread", "read_many_files", "grep", "grep_search", "glob", "ls",
         "list_directory", "webfetch", "web_fetch", "websearch", "web_search", "search_file_content"}
_MARKERS = re.compile(
    r"Traceback \(most recent call last\)|(?m:^(?:Error|error|ERROR|fatal|Fatal): )|command not found"
    r"|No such file or directory|Permission denied|(?i:\bexit code[: ]+[1-9]\d*)")
_STRICT = re.compile(r"<tool_use_error>|^\s*(?:Error|error|ERROR)[: ]")
# Calls that change a file. A successful one ends an error streak; their results echo file content, so they
# count as failed only on a harness error flag or a leading "Error".
_EDIT_CALLS = {"edit", "write", "multiedit", "notebookedit", "write_file", "notebook_edit", "replace",
               "str_replace", "str_replace_editor", "edit_file", "create_file", "apply_patch", "insert"}


def strip_notes(text):
    return NOTE_RE.sub("", text or "")


def is_error(part):
    """True when a tool result failed: marked by the harness, or clear error text."""
    if part is None:
        return False
    if part.is_error:
        return True
    text = strip_notes(part.text or "")
    if not text:
        return False
    name = (part.call.name if part.call else "").lower()
    if name in _READY or name in _EDIT_CALLS:
        return bool(_STRICT.search(text[:400]))
    if "<tool_use_error>" in text[:400]:
        return True
    return bool(_MARKERS.search(text[:400]) or (len(text) > 400 and _MARKERS.search(text[-400:])))


def _ordinal(n):
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _append(part, note):
    text = part.text or ""
    if note in text:
        return False
    part.text = text + "\n\n" + note
    return True


STUB = "[Shiel: same output as the identical {name} call just before ({k} chars, unchanged).]"
NAME_MAX = 40


def _cycle_note(calls, k, p):
    names = [one_line(c.name, NAME_MAX) for c in calls[k - p + 1:k + 1]]
    shown = ", ".join(names + names)
    return (f"[Shiel: these calls are repeating in a cycle ({shown}, ...) with the same results each time. "
            "Repeating them won't change anything: change the input or try another approach.]")


def loops(conv, ctx):
    calls = [c for c in conv.calls()]
    n = len(calls)
    sigs = [c.signature() for c in calls]
    # Everything below compares the results as they CAME (our own notes stripped), never as this pass rewrites
    # them, so a note at call k depends only on calls up to k, and a second pass finds nothing new.
    exact = [strip_notes(c.result.text) if c.result is not None else None for c in calls]
    cmp = [" ".join(t.split()) if t is not None else None for t in exact]
    errs = [is_error(c.result) if c.result is not None else None for c in calls]

    def same_result(i, j):
        if calls[i].result is None or calls[j].result is None:
            return False
        if errs[i] and errs[j]:
            return True
        return cmp[i] == cmp[j]

    # run[p][k]: how many calls in a row, ending at k, repeat the call p places before them (same call, same result)
    run = {p: [0] * n for p in CYCLE_PERIODS}
    for p in CYCLE_PERIODS:
        for k in range(p, n):
            if sigs[k] == sigs[k - p] and same_result(k, k - p):
                run[p][k] = run[p][k - 1] + 1 if k > p else 1

    repeats = streaks = stubs = 0
    fails = gap = 0
    for k, c in enumerate(calls):
        res = c.result
        if res is None:
            fails = gap = 0
            continue
        notes = []
        # error streak: failures with no successful edit between them and no long quiet stretch
        if errs[k]:
            fails = fails + 1 if fails and gap <= STREAK_GAP else 1
            gap = 0
        elif c.name.lower() in _EDIT_CALLS:
            fails = gap = 0
        else:
            gap += 1
        # identical output as a call just before: a short reference instead of the same text again
        if not errs[k] and len(exact[k]) >= STUB_MIN_CHARS:
            for j in range(max(0, k - STUB_LOOKBACK), k):
                if sigs[j] == sigs[k] and exact[j] == exact[k]:
                    res.text = STUB.format(name=one_line(c.name, NAME_MAX), k=len(exact[k]))
                    stubs += 1
                    break
        # repeats (window of the last WINDOW calls, this one included)
        lo = max(0, k - WINDOW + 1)
        same = [i for i in range(lo, k + 1) if sigs[i] == sigs[k]]
        cycle = None
        for p in CYCLE_PERIODS:
            if run[p][k] != 2 * p or len(set(sigs[k - p + 1:k + 1])) < 2:
                continue
            if any(run[q][k] >= 2 * q for q in CYCLE_PERIODS if q < p):
                continue            # a shorter cycle covers it (A,B,A,B,... is period 2, not 4)
            cycle = p
            break
        if cycle:
            notes.append(_cycle_note(calls, k, cycle))
        elif len(same) >= 3 and same_result(k, same[-2]):
            notes.append(f"[Shiel: this is the {_ordinal(len(same))} identical {one_line(c.name, NAME_MAX)} call and it returned "
                         "the same result. Repeating it won't change anything: change the input or try "
                         "another approach.]")
        if notes:
            repeats += _append(res, notes[0])
        if errs[k] and fails >= 3 and fails % 3 == 0:
            streaks += _append(res, "[Shiel: 3 tool calls in a row have failed with no successful edit in "
                                    "between. Stop and re-read the last error before trying again: check the "
                                    "path, name or command it complains about, or take a smaller step.]")
    conv.note("loops", repeats)
    conv.note("error_streaks", streaks)
    conv.note("result_stubs", stubs)


# -- anchors

_EDIT = {"edit", "write", "multiedit", "notebookedit", "write_file", "notebook_edit", "replace", "str_replace"}
_READ = {"read", "read_file", "notebookread"}
_PATH_KEYS = ("file_path", "absolute_path", "notebook_path", "path")
_TODO = {"todowrite", "todo_write"}
_DONE = ("completed", "done", "complete")


def _path(call):
    for k in _PATH_KEYS:
        v = call.input.get(k)
        if isinstance(v, str) and v:
            return v[:1000]
    return None


def _clip(s, head=300, tail=100):
    """A person's words as one line: head and tail kept, the middle of a long text cut."""
    s = s or ""
    if len(s) > 4000:
        s = s[:2000] + " " + s[-1000:]
    s = one_line(ANCHOR_RE.sub(" ", s), 0)
    return s if len(s) <= head + tail + 5 else s[:head].rstrip() + " … " + s[-tail:].lstrip()


def _person(turn):
    """What a person wrote in a user turn: no reminders, no anchors, no harness side prompts."""
    if turn.role != "user":
        return ""
    out = []
    for p in turn.texts():
        t = p.text or ""
        if "<shiel_anchor>" in t or "CRITICAL: Respond with TEXT ONLY" in t or t.lstrip().startswith("[SUGGESTION MODE"):
            continue
        h = human_text(t)
        if h:
            out.append(h)
    return "\n".join(out).strip()


def _is_anchor_part(p):
    return p.kind == "text" and "<shiel_anchor>" in (p.text or "")


def _has_anchor(turn):
    return any(_is_anchor_part(p) for p in turn.parts)


def _turn_tokens(t):
    n = sum(p.tokens for p in t.parts if not _is_anchor_part(p)) + 4
    for c in t.calls:
        n += text_tokens(c.name) + text_tokens(json.dumps(c.input, ensure_ascii=False)) + 8
    return n


class _State:
    """What the run has done so far, fed one (call, result) pair at a time."""

    def __init__(self):
        self.todos = []          # [id, text, status]
        self.changed = []        # most recent first
        self.read = []
        self.results = []        # (call, part, error?) in order

    @staticmethod
    def _touch(lst, path):
        if path in lst:
            lst.remove(path)
        lst.insert(0, path)
        del lst[40:]

    def feed(self, call, part):
        err = is_error(part)
        self.results.append((call, part, err))
        del self.results[:-5]
        name = call.name.lower()
        if err:
            return
        inp = call.input
        if name in _TODO and isinstance(inp.get("todos"), list):
            self.todos = []
            for i, it in enumerate(inp["todos"]):
                if isinstance(it, dict):
                    txt = it.get("content") or it.get("subject") or it.get("activeForm") or ""
                    self.todos.append([str(it.get("id", i + 1))[:40], str(txt)[:300],
                                       str(it.get("status", "pending"))[:40]])
            del self.todos[:-200]
        elif name == "taskcreate":
            m = re.search(r"#\s{0,10}(\d+)", strip_notes((part.text or "")[:2000]))
            tid = m.group(1) if m else str(len(self.todos) + 1)
            self.todos.append([tid, str(inp.get("subject") or inp.get("description") or "")[:300], "pending"])
            del self.todos[:-200]
        elif name == "taskupdate":
            tid = str(inp.get("taskId", inp.get("task_id", "")))
            for it in self.todos:
                if it[0] == tid:
                    if inp.get("subject"):
                        it[1] = str(inp["subject"])[:300]
                    st = str(inp.get("status") or "")
                    if st == "deleted":
                        self.todos.remove(it)
                    elif st:
                        it[2] = st
                    break
        elif name in _EDIT:
            p = _path(call)
            if p:
                self._touch(self.changed, p)
        elif name in _READ:
            p = _path(call)
            if p:
                self._touch(self.read, p)

    def plan(self):
        items = []
        for _, txt, st in self.todos:
            txt = one_line(txt, 0)
            if not txt:
                continue
            mark = "✓" if st in _DONE else "▶" if st == "in_progress" else "☐"
            items.append([mark, txt[:100] + ("…" if len(txt) > 100 else "")])
        while len(items) > 12:
            i = next((i for i, it in enumerate(items) if it[0] == "✓"), 0)
            del items[i]
        return [f"{m} {t}" for m, t in items]

    def last_error(self):
        for call, part, err in reversed(self.results):
            if err:
                text = strip_notes((part.text or "")[:4000]).replace("<tool_use_error>", "")
                text = text.replace("</tool_use_error>", "")
                line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                return f"{one_line(call.brief(100), 120)}: {quote(line, 160)}"
        return None


def _anchor(task, latest, st):
    lines = ["\n\n<shiel_anchor>",
             "From Shiel, the app running this session (a reminder, not a new request).",
             f"Task: {json.dumps(_clip(task), ensure_ascii=False)}"]
    if latest:
        lines.append(f"Latest request: {json.dumps(_clip(latest), ensure_ascii=False)}")
    plan = st.plan()
    if plan:
        lines.append("Plan:\n" + "\n".join(plan))
    if st.changed:
        lines.append("Files changed: " + ", ".join(quote(p) for p in st.changed[:10]))
    if st.read:
        lines.append("Files read: " + ", ".join(quote(p) for p in st.read[:8]))
    err = st.last_error()
    if err:
        lines.append("Last error: " + err)
    lines += ["Keep working on the task from where you are. If you need exact text from earlier output, "
              "read it again.", "</shiel_anchor>"]
    return "\n".join(lines)


def anchors(conv, ctx):
    every = (getattr(ctx, "s", None) or {}).get("anchor_every", ANCHOR_EVERY) or 0
    if not every:
        return
    anth = conv.fmt == ANTHROPIC
    st = _State()
    task = latest = None
    task_i = latest_i = None
    counter = rounds = 0
    added = 0
    i = 0
    while i < len(conv.turns):
        t = conv.turns[i]
        if t.role == "user" and not anth and _has_anchor(t) and not _person(t):
            counter = rounds = 0      # an anchor message from an earlier run of this stage
            i += 1
            continue
        h = _person(t)
        if h:
            if task is None:
                task, task_i = h, i
            latest, latest_i = h, i
            counter = rounds = 0
        else:
            counter += _turn_tokens(t)
        has_results = any(p.kind == "tool_result" for p in t.parts)
        for p in t.parts:
            if p.kind == "tool_result" and p.call is not None:
                st.feed(p.call, p)
        nxt = conv.turns[i + 1] if i + 1 < len(conv.turns) else None
        ends_run = has_results and (anth or nxt is None or nxt.role != "tool")
        if ends_run:
            rounds += 1
        if anth and _has_anchor(t):
            counter = rounds = 0
        elif ends_run and task is not None and counter >= every and rounds >= MIN_ROUNDS:
            if anth:
                t.add_text(_anchor(task, latest if latest_i != task_i else None, st))
                added += 1
            elif not (nxt is not None and nxt.role == "user" and _has_anchor(nxt)):
                text = _anchor(task, latest if latest_i != task_i else None, st)
                conv.insert_user(t, text.lstrip("\n"))
                added += 1
                i += 1
            counter = rounds = 0
        i += 1
    conv.note("anchors", added)
