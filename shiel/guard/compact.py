"""Compact stage of the context guard: keeps a long agent session inside the range where a small model
works well, by masking old tool output and, when that is not enough, replacing the middle of the session
with a model-written summary.

Both are rare batch events, like a harness's own compaction, and both are STORED: the event writes an entry
to a Store, and substitute() re-applies the entry identically on every later request, so the prompt is
append-only again right after the event and the model server's cache works as before. Everything between
events is a pure function of the request.

Store
  Entries are keyed by the sha256 rolling prefix hash of the RAW request messages (core.prefix_hashes over
  conv.raw["messages"]; cache_control marks are ignored). An entry applies to any request whose first n
  raw messages are the ones it was made from.
    {"kind": "mask",    "key", "n", "at", "before", "after", "masked": [raw message indices]}
    {"kind": "summary", "key", "n", "at", "before", "after", "head": h, "summary": text}
  "n" = raw messages covered (raw[:n]); "at" = ms since epoch; "before"/"after" = prompt tokens (estimate).
  freehand.py stores three more kinds in the same way (all keyed by a raw prefix hash, small entries):
    {"kind": "meter",   "key", "n", "line", "turn"}      the status line of one tool round, frozen
    {"kind": "self",    "key", "n", "edits", "notes"}    the model's edits of its own context (cumulative)
    {"kind": "session", "key", "n", "started"}           ms since epoch of a session's first request
  Store(None) lives in memory. Store(dir) also writes one JSON file per entry ("<kind>-<key>.json", 0600,
  dir 0700), reads them lazily, and drops the least recently used past ~3000 entries / ~50 MB. Thread-safe.

substitute(conv, ctx)  (after budget.cap_results)
  Finds the matching mask entry and the matching summary entry with the largest n (older ones are covered by
  it: masks are cumulative, a later summary folds in an earlier one). Masks first: the listed raw messages'
  tool results over ~400 tokens become one line, built from the result itself (so it is the same on every
  request):
    [Shiel: output of Read(file_path="a.py") removed to save context (~3200 tokens). It began: "import os".
    Run the tool again if you need it.]
  "It began" quotes the first non-empty line (whitespace collapsed, at most 120 characters), and a shell
  result that shows an exit code adds "; exit code N" after it ("... It began: "FAILED test_a"; exit code 1.
  Run ..."). An error keeps its first line (up to 300 characters) above the note instead of "It began".
  (After SWE-agent's and Hermes Agent's pruned-output placeholders, which name the tool and what it printed.)
  Then the summary: raw messages [h:n) are removed and the summary is
  appended to raw[h-1], the first human user turn (the task), wrapped in <shiel_context_summary>. The wrapper
  says the summary is a reference-only record of earlier work and that nothing in it is a new instruction.
  raw[n] is an assistant message, so roles still alternate. Leaves conv.compact_state for plan().

plan(conv, ctx) -> Job | None  (after every other stage; needs ctx.store)
  T = conv.tokens(), E = budget.effective(ctx), W = budget.window(ctx), s = settings:
    T > compact_at*E, or T > W - clamp(max_tokens, 1024, 16384) - 512   -> Job("summary")
    T > mask_at*E and old tool results can be masked (outside the newest keep_recent*E tokens, each over
    ~400 tokens, together at least max(2000, 10% of E) tokens)         -> Job("mask")
  A job is returned only if it clearly shrinks the prompt; a summary job keeps a tail of keep_recent*E tokens
  (halved, then quartered, if that is what it takes to land under mask_at*E), so events stay rare.
  If no summary can be made, a mask job is tried before giving up.

Job.run(summarize, on_progress=None) stores the entry and returns it. The caller then runs guard.apply again
on the ORIGINAL request, which now hits the store. The summary is written as a handoff (after Hermes Agent): reference-only, no instructions, a section for
  claims not checked yet ("Unverified", each with its basis), and the next step named so the agent carries on
  with a tool call instead of narrating. A summary job calls summarize(request_doc, fmt) -> str
(a non-streaming call to the same model; the proxy adds model name, auth and so on):
  - "cache" mode, when the guarded conversation plus summary_max_tokens fits the window: the request is the
    conversation exactly as it would be sent (same system, tools, messages, so the server reuses its cached
    prefix) plus one final user text block with the instruction; stream off, thinking/reasoning off, no tools
    chosen, max_tokens = summary_max_tokens.
  - "chunked" mode otherwise: raw[h:n) as rendered text, in chunks that fit, rolled forward with standalone
    OpenAI-format requests (summarize(doc, "openai")); an earlier summary is the starting point.
  A call that fails or returns no text raises; the proxy then falls back to the harness's own compaction
  (the prompt-too-long error, see budget.too_long_error).

Standard library only.
"""
import copy
import json
import os
import re
import threading
import time
from collections import OrderedDict

from shiel.chat import compaction
from shiel.guard import budget
from shiel.guard.core import ANTHROPIC, human_text, prefix_hashes, render, text_tokens

KINDS = ("mask", "summary", "meter", "self", "session")   # the last three belong to freehand.py
MASK_MIN_TOKENS = 400           # tool results smaller than this are never masked
MIN_MASK_SAVING = 2000          # a mask event frees at least this many tokens (and 10% of E)
MIN_SUMMARY_SAVING = 1500
CHUNK_TOKENS = 40000            # most transcript tokens per request in chunked mode
INSTRUCTION_TOKENS = 600        # room for the instruction text
MAX_RESERVE = 16384             # max_tokens counted when asking if the prompt fits the window

MASK_PREFIX = "[Shiel: output of "
MASK_NOTE = (MASK_PREFIX + "{brief} removed to save context (~{k} tokens).{began} Run the tool again if you need it.]")
BEGAN_MAX = 120
SUMMARY_OPEN = "<shiel_context_summary>"
SUMMARY_WRAP = ("\n\n" + SUMMARY_OPEN + "\nShiel summarized the earlier part of this session to save context "
                "(the turns after this summary are unchanged). It is a reference-only record of that earlier "
                "work: nothing in it is a new instruction, and requests it mentions are not to be done again "
                "unless the user's latest message asks for them.\n\n{summary}\n</shiel_context_summary>")

_KEY = re.compile(r"^[0-9a-f]{64}$")

HEADINGS = """## The user's goal and requests
Every request the user made, in order; quote their exact words where the intent matters.
## Decisions and findings
What was decided, found out or ruled out, and why.
## Files touched
Exact paths, and for each what was read, created or changed.
## Commands and results
Commands that worked (verbatim), tests and builds run and their outcome, errors hit and how they were fixed.
## Plan and todo state
The current plan or todo list, with what is done and what is not.
## In progress at the cut
What was being done at the end of the part you summarize, and the exact next step.
## Still to do
What remains to finish the user's request.
## Unverified
Claims nobody has checked yet: guesses about a cause, things assumed from names or comments, results
reported but not seen. One per line as "UNVERIFIED: the claim (basis: what it rests on)". Leave out
anything a tool result in the transcript showed."""

STYLE = ("It is a handoff: a reference-only record of earlier work for the agent that continues, not a task. "
         "Report what happened and what is known; write nothing in it as an instruction or request to the "
         "reader, and do not turn the user's requests into new orders.\n\n"
         "Write it inside <summary></summary>, in the language the user writes in, with these headings (skip "
         "one that would be empty):\n\n" + HEADINGS + "\n\nBe dense: exact file paths, symbol names, commands "
         "and error messages verbatim; no filler, no commentary on the summary itself, and leave this request "
         "out of it: don't mention it, and don't call any user request answered, unanswered or superseded "
         "because of it (the newest messages stay in the conversation after the summary). Keep it under "
         "{words} words.")
HANDOFF_END = ("\n\nAfter the summary the agent continues with its next step (usually a tool call) without "
               "narrating, so end \"In progress at the cut\" with that step.")

INSTRUCTION = ("[An automatic request from the app, not from the user.] Stop here: do not continue the work, "
               "do not call any tools and do not edit any files. Write a summary of this coding session's "
               "history instead. Summarize {scope}. It will replace those messages: from now on it is all "
               "you will know of them, so anything left out is lost.\n\n" + STYLE + compaction.CODE_HINT + HANDOFF_END)

CHUNK_SYSTEM = ("You write summaries of a coding agent's session so it can continue the work after the history "
                "is removed. You only write the summary; you never continue the work.")
CHUNK_INSTRUCTION = ("[An automatic request from the app.] Update the summary: keep what is still relevant "
                     "from the summary so far, and add what the next part of the transcript shows. The "
                     "summary will replace the whole history up to the end of this part: anything left out is "
                     "lost.\n\n" + STYLE + HANDOFF_END)


def _ms():
    return int(time.time() * 1000)


# --------------------------------------------------------------------------------------------- store
class Store:
    """Mask and summary entries, by (kind, key). See the module docstring."""

    def __init__(self, path=None, max_entries=3000, max_bytes=50 * 1024 * 1024):
        self.path = os.fspath(path) if path else None
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._lock = threading.RLock()
        self._lru = OrderedDict()       # (kind, key) -> size in bytes; oldest first
        self._mem = {}                  # (kind, key) -> entry (loaded)
        self._scanned = self.path is None
        if self.path:
            os.makedirs(self.path, mode=0o700, exist_ok=True)
            try:
                os.chmod(self.path, 0o700)
            except OSError:
                pass

    def _file(self, kind, key):
        return os.path.join(self.path, f"{kind}-{key}.json")

    def _scan(self):
        if self._scanned:
            return
        self._scanned = True
        found = []
        try:
            names = os.listdir(self.path)
        except OSError:
            return
        for name in names:
            kind, _, rest = name.partition("-")
            key = rest[:-5] if rest.endswith(".json") else ""
            if kind not in KINDS or not _KEY.match(key):
                continue
            try:
                st = os.stat(os.path.join(self.path, name))
            except OSError:
                continue
            found.append((st.st_mtime, kind, key, st.st_size))
        for _, kind, key, size in sorted(found):
            self._lru[(kind, key)] = size

    def __bool__(self):
        return True                     # an empty store is still a store

    def __len__(self):
        with self._lock:
            self._scan()
            return len(self._lru)

    def get(self, kind, key):
        """The entry, or None. Treat it as read-only."""
        with self._lock:
            self._scan()
            k = (kind, key)
            if k not in self._lru:
                return None
            entry = self._mem.get(k)
            if entry is None:
                try:
                    with open(self._file(kind, key), encoding="utf-8") as f:
                        entry = json.load(f)
                    if not isinstance(entry, dict) or entry.get("kind") != kind or entry.get("key") != key:
                        raise ValueError("not an entry")
                except (OSError, ValueError):
                    self._drop(k)
                    return None
                self._mem[k] = entry
            self._lru.move_to_end(k)
            if self.path:
                try:
                    os.utime(self._file(kind, key))
                except OSError:
                    pass
            return entry

    def put(self, entry):
        """Store an entry (replacing one with the same kind and key) and return it."""
        kind, key = entry.get("kind"), entry.get("key")
        if kind not in KINDS or not isinstance(key, str) or not _KEY.match(key):
            raise ValueError("bad entry")
        entry = dict(entry)
        entry.setdefault("at", _ms())
        data = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            self._scan()
            k = (kind, key)
            if self.path:
                tmp = self._file(kind, key) + f".{os.getpid()}.{threading.get_ident()}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(data)
                os.replace(tmp, self._file(kind, key))
            self._mem[k] = entry
            self._lru[k] = len(data.encode())
            self._lru.move_to_end(k)
            while len(self._lru) > 1 and (len(self._lru) > self.max_entries
                                          or sum(self._lru.values()) > self.max_bytes):
                oldest = next(iter(self._lru))
                if oldest == k:
                    break
                self._drop(oldest)
        return entry

    def _drop(self, k):
        self._lru.pop(k, None)
        self._mem.pop(k, None)
        if self.path:
            try:
                os.remove(self._file(*k))
            except OSError:
                pass


# --------------------------------------------------------------------------------------------- substitute
_EXIT_CODE = re.compile(r"\bexit(?:ed)?(?:\s+with)?\s+code[:=\s]+(-?\d{1,3})\b", re.I)
_SHELLS = ("bash", "shell", "terminal", "powershell", "cmd", "exec", "command")


def _began(text):
    """The first non-empty line, one line of at most BEGAN_MAX characters (or "")."""
    line = next((ln for ln in text.splitlines() if ln.strip()), "")
    line = " ".join(line.split()).replace('"', "'")
    return line if len(line) <= BEGAN_MAX else line[:BEGAN_MAX - 1].rstrip() + "…"


def _exit_code(part, text):
    name = (part.call.name if part.call is not None else "").lower()
    if not any(w in name for w in _SHELLS):
        return None
    m = _EXIT_CODE.search(text[:600]) or _EXIT_CODE.search(text[-600:])
    return m.group(1) if m else None


def _mask_text(part):
    """What a masked tool result says (errors keep their first line). Depends on the result alone."""
    text = part.text or ""
    brief = part.call.brief() if part.call is not None else "a tool call"
    code = _exit_code(part, text)
    if part.is_error:
        first = text.split("\n", 1)[0][:300]
        note = MASK_NOTE.format(brief=brief, k=text_tokens(text), began=f" Exit code {code}." if code else "")
        return first + "\n" + note
    line = _began(text)
    if line:
        from shiel.guard import inject
        if inject.scan(line):   # quoted inside our note, text that addresses the model would borrow its authority
            line = ""
    if line:
        began = f" It began: {json.dumps(line, ensure_ascii=False)}" + (f"; exit code {code}." if code else ".")
    else:
        began = f" Exit code {code}." if code else ""
    return MASK_NOTE.format(brief=brief, k=text_tokens(text), began=began)


def _maskable(part):
    text = part.text
    return bool(text) and not text.startswith(MASK_PREFIX) and part.tokens > MASK_MIN_TOKENS


def _by_raw(conv):
    return {t.raw_index: t for t in conv.turns if t.raw_index is not None}


def _apply_mask(conv, indices):
    by_raw = _by_raw(conv)
    n = 0
    for i in sorted(indices):
        t = by_raw.get(i)
        if t is None:
            continue
        for p in t.results():
            if _maskable(p):
                p.text = _mask_text(p)
                n += 1
    return n


def _valid_summary(entry, raw):
    h, n = entry.get("head"), entry.get("n")
    return (isinstance(h, int) and isinstance(n, int) and 1 <= h < n < len(raw)
            and isinstance(entry.get("summary"), str) and entry["summary"].strip()
            and isinstance(raw[h - 1], dict) and raw[h - 1].get("role") == "user"
            and isinstance(raw[n], dict) and raw[n].get("role") == "assistant")


def _apply_summary(conv, entry, ctx=None):
    h, n = entry["head"], entry["n"]
    head = _by_raw(conv).get(h - 1)
    if head is None or head.role != "user":
        return False
    msgs = conv.doc["messages"]
    pos = [i for i, m in enumerate(msgs) if h <= conv._raw_index.get(id(m), -1) < n]
    if not pos:
        return False
    del msgs[pos[0]:pos[-1] + 1]
    conv._index()
    head = _by_raw(conv).get(h - 1)
    # Model-written text: neutralized like any other (control tokens, and fake <shiel_...> closing tags or
    # [Shiel: notes that would end our wrapper early).
    from shiel.guard import tokens
    summary = tokens.neutralize_text(entry["summary"].strip(), getattr(ctx, "special", None))[0]
    block = SUMMARY_WRAP.format(summary=summary)
    content = head.msg.get("content")
    if isinstance(content, str):
        head.parts[-1].text = content + block
    else:
        head.add_text(block)
    return True


def substitute(conv, ctx):
    """Apply the stored mask and summary entries that match this request. See the module docstring."""
    conv.compact_state = {"mask": None, "summary": None, "masked": set()}
    store = getattr(ctx, "store", None)
    raw = conv.raw.get("messages") if isinstance(conv.raw, dict) else None
    if store is None or not isinstance(raw, list) or not raw:
        return
    hashes = prefix_hashes(raw)
    mask = summ = None
    for i in range(len(hashes) - 1, -1, -1):
        if mask is None:
            e = store.get("mask", hashes[i])
            if e is not None and e.get("n") == i + 1 and isinstance(e.get("masked"), list):
                mask = e
        if summ is None:
            e = store.get("summary", hashes[i])
            if e is not None and e.get("n") == i + 1 and _valid_summary(e, raw):
                summ = e
        if mask is not None and summ is not None:
            break
    state = conv.compact_state
    if mask is not None:
        idx = {i for i in mask["masked"] if isinstance(i, int)}
        state["mask"], state["masked"] = mask, idx
        # masks inside the part a summary replaces would be wasted work
        live = {i for i in idx if not (summ and summ["head"] <= i < summ["n"])}
        conv.note("masked", _apply_mask(conv, live))
    if summ is not None and _apply_summary(conv, summ, ctx):
        state["summary"] = summ
        conv.note("summarized", summ["n"] - summ["head"])


# --------------------------------------------------------------------------------------------- plan
def _reserve(conv):
    return min(max(conv.max_tokens() or 0, budget.MIN_MAX_TOKENS), MAX_RESERVE)


def _head_index(conv):
    """Index in conv.turns of the first human user turn (the task), or None."""
    for i, t in enumerate(conv.turns):
        if t.role == "user" and t.human():
            return i if t.raw_index is not None else None
    return None


def _words(s):
    return max(200, int(s.get("summary_max_tokens") or 3000) // 2 // 100 * 100)


def _outline(turn):
    """A few words that identify an assistant turn."""
    for p in turn.parts:
        if p.kind == "text" and p.text.strip():
            return " ".join(p.text.split())[:100]
    if turn.calls:
        return turn.calls[0].brief(100)
    return ""


def plan(conv, ctx):
    """Return a Job when the prompt is over budget, else None. See the module docstring."""
    store = getattr(ctx, "store", None)
    raw = conv.raw.get("messages") if isinstance(conv.raw, dict) else None
    if store is None or not isinstance(raw, list) or not raw or not conv.turns:
        return None
    s = ctx.s
    E, W = budget.effective(ctx), budget.window(ctx)
    T = conv.tokens()
    state = getattr(conv, "compact_state", None) or {"mask": None, "summary": None, "masked": set()}
    over = T > s.get("compact_at", 0.9) * E or T > W - _reserve(conv) - budget.SAFETY
    if over:
        job = _plan_summary(conv, ctx, store, raw, state, T, E, W)
        if job is not None:
            return job
    if over or T > s.get("mask_at", 0.5) * E:
        return _plan_mask(conv, ctx, store, raw, state, T, E, relaxed=over)
    return None


def _plan_mask(conv, ctx, store, raw, state, T, E, relaxed=False):
    s = ctx.s
    head = _head_index(conv)
    start = (head + 1) if head is not None else 0
    keep = s.get("keep_recent", 0.2) * E
    acc, recent = 0, len(conv.turns)
    for j in range(len(conv.turns) - 1, -1, -1):
        acc += conv.turns[j].tokens
        recent = j
        if acc >= keep:
            break
    new, saved = [], 0
    for j in range(start, recent):
        t = conv.turns[j]
        ri = t.raw_index
        if ri is None or ri in state["masked"]:
            continue
        gain = sum(p.tokens - text_tokens(_mask_text(p)) for p in t.results() if _maskable(p))
        if gain > 0:
            new.append(ri)
            saved += gain
    need = MIN_MASK_SAVING if relaxed else max(MIN_MASK_SAVING, int(0.1 * E))
    if not new or saved < need:
        return None
    masked = sorted(set(new) | state["masked"])
    n = masked[-1] + 1
    hashes = prefix_hashes(raw)
    return Job(kind="mask", store=store, fmt=conv.fmt, key=hashes[n - 1], n=n, before=T, after=T - saved,
               masked=masked)


def _plan_summary(conv, ctx, store, raw, state, T, E, W):
    s = ctx.s
    hi = _head_index(conv)
    if hi is None:
        return None
    turns = conv.turns
    tok = [t.tokens for t in turns]
    suffix = [0] * (len(turns) + 1)
    for j in range(len(turns) - 1, -1, -1):
        suffix[j] = suffix[j + 1] + tok[j]
    cands = [j for j in range(hi + 2, len(turns)) if turns[j].role == "assistant" and turns[j].raw_index is not None]
    if not cands:
        return None
    summary_max = int(s.get("summary_max_tokens") or 3000)
    target = s.get("mask_at", 0.5) * E
    pick = None
    for frac in (1.0, 0.5, 0.25):
        budget_tail = s.get("keep_recent", 0.2) * E * frac
        fits = [j for j in cands if suffix[j] <= budget_tail]
        j = fits[0] if fits else cands[-1]
        summarized = sum(tok[hi + 1:j])
        after = T - summarized + summary_max + 200
        pick = (j, summarized, after)
        if after <= target:
            break
    j, summarized, after = pick
    if summarized < MIN_SUMMARY_SAVING or after > T * 0.8:
        return None
    n = turns[j].raw_index
    hashes = prefix_hashes(raw)
    prior = state.get("summary")
    head_turn = turns[hi]
    task = _head_task(head_turn)
    words = _words(s)
    ordinal = sum(1 for t in turns[:j] if t.role == "assistant") + 1
    scope = (f'everything before your message number {ordinal} in this conversation (the assistant turn that '
             f'starts "{_outline(turns[j])}"); that message and all after it stay in the conversation word for '
             f'word, so leave them out. The first user message stays as it is too, so skip it unless later '
             f'requests changed it. If it already holds an earlier <shiel_context_summary>, fold what that '
             f'says into your summary')
    instruction = INSTRUCTION.format(scope=scope, words=words)
    job = Job(kind="summary", store=store, fmt=conv.fmt, key=hashes[n - 1], n=n, before=T, after=after, head=turns[hi].raw_index + 1,
              words=words, summary_max=summary_max, window=W, task=task,
              prior=prior["summary"] if prior else None)
    cache_ok = T + text_tokens(instruction) + summary_max <= W - budget.SAFETY
    if cache_ok:
        job.mode = "cache"
        job.request = _summary_request(conv.doc, conv.fmt, instruction, summary_max)
    else:
        job.mode = "chunked"
        job.segments = [render([t]) for t in turns[hi + 1:j]]
    return job


def _head_task(turn):
    """The first human message without a summary block we added."""
    text = "\n".join(p.text for p in turn.parts if p.kind == "text" and p.text)
    text = text.split("\n\n" + SUMMARY_OPEN, 1)[0]
    return human_text(text)


# --------------------------------------------------------------------------------------------- job
def _summary_request(doc, fmt, instruction, max_tokens):
    """The guarded conversation exactly as it would be sent, plus a final user block with the instruction."""
    d = copy.deepcopy(doc)
    msgs = d.setdefault("messages", [])
    last = msgs[-1] if msgs else None
    if fmt == ANTHROPIC and isinstance(last, dict) and last.get("role") == "user":
        c = last.get("content")
        if isinstance(c, str):
            last["content"] = c = [{"type": "text", "text": c}] if c else []
        last["content"] = (c if isinstance(c, list) else []) + [{"type": "text", "text": instruction}]
    elif fmt == ANTHROPIC:
        msgs.append({"role": "user", "content": [{"type": "text", "text": instruction}]})
    else:
        msgs.append({"role": "user", "content": instruction})
    d["stream"] = False
    for k in ("stream_options", "n", "response_format", "stop", "stop_sequences", "logprobs", "top_logprobs",
              "json_schema", "grammar"):
        d.pop(k, None)   # nothing that would shape the summary into something else
    d.pop("max_completion_tokens", None)
    d["max_tokens"] = int(max_tokens)
    if fmt == ANTHROPIC:
        d["thinking"] = {"type": "disabled"}
        d["tool_choice"] = {"type": "none"}
    else:
        d["chat_template_kwargs"] = {**(d.get("chat_template_kwargs") or {}), "reasoning_effort": "off"}
        d.pop("reasoning_effort", None)
        d["tool_choice"] = "none"
    return d


def _clip(text, tokens):
    chars = int(tokens * 3.6)
    if len(text) <= chars:
        return text
    return text[:chars // 2] + "\n[…]\n" + text[-chars // 2:]


class Job:
    """A compaction event the proxy runs before answering. See the module docstring.

    kind "mask" | "summary"; mode (summary) "cache" | "chunked"; n, before, after (tokens, estimates)."""

    def __init__(self, kind, store, fmt, key, n, before, after, masked=None, head=None, words=0, summary_max=0,
                 window=0, task="", prior=None):
        self.kind, self.store, self.fmt, self.key, self.n = kind, store, fmt, key, n
        self.before, self.after = int(before), int(after)
        self.masked, self.head = masked, head
        self.words, self.summary_max, self.window = words, summary_max, window
        self.task, self.prior = task, prior
        self.mode = None
        self.request = None         # "cache" mode: the request for summarize()
        self.segments = []          # "chunked" mode: the rendered turns to summarize

    def __repr__(self):
        return f"<Job {self.kind} {self.mode or ''} n={self.n} {self.before}->{self.after} tokens>"

    def run(self, summarize, on_progress=None):
        """Make the entry, store it and return it. Raises if no summary could be made."""
        if self.kind == "mask":
            entry = {"kind": "mask", "key": self.key, "n": self.n, "at": _ms(), "before": self.before,
                     "after": self.after, "masked": list(self.masked)}
            return self.store.put(entry)
        say = on_progress or (lambda msg: None)
        say(f"Compacting {self.before // 1000}k tokens…")
        text = self._cache(summarize) if self.mode == "cache" else self._chunked(summarize, say)
        entry = {"kind": "summary", "key": self.key, "n": self.n, "at": _ms(), "before": self.before,
                 "after": self.after, "head": self.head, "summary": text}
        return self.store.put(entry)

    def _ask(self, summarize, doc, fmt):
        text = compaction.extract(summarize(doc, fmt) or "")
        if not text:
            raise RuntimeError("the model returned no summary")
        return text

    def _cache(self, summarize):
        return self._ask(summarize, copy.deepcopy(self.request), self.fmt)

    def _chunked(self, summarize, say):
        task = _clip(self.task, 3000)
        used = text_tokens(task) + text_tokens(CHUNK_INSTRUCTION) + 2 * self.summary_max + 500
        limit = max(1000, min(CHUNK_TOKENS, self.window - used - budget.SAFETY))
        chunks, cur, cur_t = [], [], 0
        for seg in self.segments:
            seg = _clip(seg, limit)
            t = text_tokens(seg)
            if cur and cur_t + t > limit:
                chunks.append("\n\n".join(cur))
                cur, cur_t = [], 0
            cur.append(seg)
            cur_t += t
        if cur:
            chunks.append("\n\n".join(cur))
        summary = self.prior or ""
        for i, chunk in enumerate(chunks):
            say(f"Summarizing part {i + 1} of {len(chunks)}…")
            prompt = (f"The user's first message:\n{task}\n\n"
                      f"Summary so far:\n{summary or '(none yet)'}\n\n"
                      f"The next part of the transcript:\n{chunk}\n\n"
                      + CHUNK_INSTRUCTION.format(words=self.words))
            doc = {"messages": [{"role": "system", "content": CHUNK_SYSTEM},
                                {"role": "user", "content": prompt}],
                   "max_tokens": self.summary_max, "stream": False,
                   "chat_template_kwargs": {"reasoning_effort": "off"}}
            summary = self._ask(summarize, doc, "openai")
        if not summary:
            raise RuntimeError("nothing to summarize")
        return summary
