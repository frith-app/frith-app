"""Stage "repeat": a reply that has fallen into a loop is cut short, and the loop isn't fed back next turn.

Small local models sometimes degenerate into the same text forever, most often inside thinking. A coding agent
then waits minutes for the end of a reply that will never get better and fills its context with the loop.

detect(text)            -> (start, period) or None. Degenerate repetition at the END of a text. start is
                        where the repeating text begins (the first copy), period the length of one copy, so
                        text[:start + period] keeps one copy. Deliberately conservative; it fires only when
                        ALL of these hold:
                          * the text has at least MIN_CHARS (1500) characters;
                          * exact mode: the end is periodic with a period of 20..400 characters, the
                            repeating stretch has at least MIN_REPEATS (5) whole copies, and
                            it covers at least half of the last WINDOW (3000) characters; the unit has at
                            least 6 distinct non-space characters (a `-----` rule or a blank run is not a
                            loop). Or
                          * window mode (loops whose copies differ a little): the last 60 characters, which
                            must read as prose (6+ spaces, few of {}[]()<>|":;=\\/ so JSON, code, CSS and
                            tables don't count), recur at least 5 times, each time 20..400 characters after
                            the previous one, the gaps within a factor 1.5 of each other, and the stretch from
                            the first recurrence to the end covers at least half of the last 3000 characters.
                        Similar-but-different lines (asserts that differ by a number, table rows, JSON items,
                        numbered lists, base64) don't match either mode.
StreamGuard(fmt)        for a streamed (SSE) reply, "anthropic" (Messages API events) or "openai"
                        (chat.completions chunks). feed(bytes) -> (bytes, stopped); flush() -> bytes.
                        Call feed() on each chunk AFTER tokens.OutputFilter. It forwards complete SSE events
                        as they arrive, byte for byte (only an incomplete trailing event is held), and keeps
                        the text and thinking of the current block (Anthropic: content_block index, text_delta
                        / thinking_delta; OpenAI: delta.content, delta.reasoning_content / delta.reasoning).
                        Every CHECK_EVERY (200) new characters it runs detect() on that text. Tool-call
                        arguments (input_json_delta, delta.tool_calls) are passed through and never checked
                        (OpenAI: once a tool call has appeared the stream is never cut).
                        When detect() fires, the event holding the new text and everything after it is
                        dropped and the bytes that end the reply cleanly are returned instead, with
                        stopped=True:
                          anthropic  content_block_stop for the open block(s); a new text block (next index)
                                     holding NOTICE; its content_block_stop; message_delta
                                     {"delta":{"stop_reason":"end_turn","stop_sequence":null},
                                     "usage":{"output_tokens": estimate}}; message_stop
                          openai     one chunk (the stream's id/model/created) with delta.content = NOTICE and
                                     finish_reason "stop"; then "data: [DONE]"
                        After that feed() returns (b"", True) and flush() b"". stopped=True means the proxy
                        should close the upstream connection (and forward the returned bytes first).
                        Kept in memory per block: the last 16000 characters.
clean(conv, ctx)        request side: an assistant turn whose text or thinking Part ends in degenerate
                        repetition gets the tail cut to one copy plus a line "[Shiel: repeated text
                        removed.]". Pure per Part, deterministic and idempotent (the cut text no longer
                        repeats). Counted as conv.notes["repeats"].

Standard library only.
"""
import json
import re

from shiel.guard.core import ANTHROPIC, OPENAI

MIN_CHARS = 1500
WINDOW = 3000
MIN_PERIOD = 20
MAX_PERIOD = 400
MIN_REPEATS = 5
COVER = 0.5
PROBE = 60                  # window mode: length of the recurring window
MIN_DISTINCT = 6
CHECK_EVERY = 200
KEEP = 16000

NOTICE = "\n\n[Shiel: stopped this reply because it was repeating itself.]"
REMOVED = "[Shiel: repeated text removed.]"

_SYMBOLS = set('{}[]()<>|":;=\\/')


def _distinct(unit):
    return len({c for c in unit if not c.isspace()}) >= MIN_DISTINCT


def _exact(text, n, need):
    for p in range(MIN_PERIOD, MAX_PERIOD + 1):
        if n < 2 * p or text[n - p:] != text[n - 2 * p:n - p]:
            continue
        if not _distinct(text[n - p:]):
            continue
        j = n - p                       # text[i] == text[i + p] for every i in [j, n - p)
        while j - p >= 0 and text[j - p:j] == text[j:j + p]:
            j -= p
        while j > 0 and text[j - 1] == text[j - 1 + p]:
            j -= 1
        if (n - j) // p >= MIN_REPEATS and n - j >= need:
            return j, p
    return None


def _prose(w):
    if w.count(" ") < 6 or len(set(w)) < 10:
        return False
    return sum(1 for c in w if c in _SYMBOLS) <= 0.08 * len(w)


def _window(text, n, need):
    w = text[n - PROBE:]
    if not _prose(w):
        return None
    pos = n - PROBE
    starts, gaps = [pos], []
    while True:
        prev = text.rfind(w, max(0, pos - MAX_PERIOD), pos - MIN_PERIOD + PROBE)
        if prev < 0:
            break
        gaps.append(pos - prev)
        starts.append(prev)
        pos = prev
    if len(starts) < MIN_REPEATS or max(gaps) > 1.5 * min(gaps) or n - starts[-1] < need:
        return None
    return starts[-1], sorted(gaps)[len(gaps) // 2]


def detect(text):
    """(start, period) of degenerate repetition at the end of text, or None. See the module docstring."""
    if not isinstance(text, str):
        return None
    n = len(text)
    if n < MIN_CHARS:
        return None
    need = COVER * min(n, WINDOW)
    return _exact(text, n, need) or _window(text, n, need)


# -- streams

_SEP = re.compile(rb"\r?\n\r?\n")


def _sse(event, obj):
    return b"event: " + event.encode() + b"\ndata: " + json.dumps(obj, separators=(",", ":")).encode() + b"\n\n"


class _Run:
    """The running text of one block (or one OpenAI field)."""
    __slots__ = ("kind", "text", "since", "open")

    def __init__(self, kind):
        self.kind = kind
        self.text = ""
        self.since = 0
        self.open = True

    def add(self, s):
        self.text += s
        if len(self.text) > 2 * KEEP:
            self.text = self.text[-KEEP:]
        self.since += len(s)
        if self.since >= CHECK_EVERY:
            self.since = 0
            return detect(self.text[-KEEP:]) is not None
        return False


class StreamGuard:
    def __init__(self, fmt):
        if fmt not in (ANTHROPIC, OPENAI):
            raise ValueError(f"unknown format {fmt!r}")
        self.fmt = fmt
        self.stopped = False
        self._buf = b""
        self._chars = 0             # characters of output seen (text, thinking, tool arguments)
        self._runs = {}             # anthropic: block index -> _Run; openai: "content" / "reasoning" -> _Run
        self._max = -1              # anthropic: highest block index seen
        self._tool = False          # openai: a tool call has appeared
        self._meta = {}             # openai: id, model, created of the stream's chunks

    def feed(self, data):
        """(bytes to forward, stopped)."""
        if self.stopped:
            return b"", True
        self._buf += data or b""
        out, pos = [], 0
        while True:
            m = _SEP.search(self._buf, pos)
            if not m:
                break
            ev = self._buf[pos:m.end()]
            pos = m.end()
            if self._event(ev):
                self.stopped = True
                self._buf = b""
                out.append(self._closing())
                return b"".join(out), True
            out.append(ev)
        self._buf = self._buf[pos:]
        return b"".join(out), False

    def flush(self):
        """An incomplete trailing event still held back (the stream ended without its blank line)."""
        out, self._buf = self._buf, b""
        return out

    # -- one event; True when it holds the text that completes a loop
    def _event(self, ev):
        data = []
        for line in ev.decode("utf-8", "replace").splitlines():
            if line.startswith("data:"):
                data.append(line[5:][1:] if line[5:6] == " " else line[5:])
        try:
            obj = json.loads("\n".join(data))
        except ValueError:
            return False
        if not isinstance(obj, dict):
            return False
        return self._anthropic(obj) if self.fmt == ANTHROPIC else self._openai(obj)

    def _anthropic(self, obj):
        typ = obj.get("type")
        idx = obj.get("index")
        if typ == "content_block_start" and isinstance(idx, int):
            cb = obj.get("content_block") or {}
            run = self._runs[idx] = _Run(cb.get("type") if isinstance(cb, dict) else None)
            self._max = max(self._max, idx)
            if run.kind in ("text", "thinking") and isinstance(cb.get("text" if run.kind == "text" else "thinking"), str):
                return run.add(cb["text" if run.kind == "text" else "thinking"])
        elif typ == "content_block_delta" and isinstance(idx, int):
            d = obj.get("delta") or {}
            dt = d.get("type")
            kind = {"text_delta": "text", "thinking_delta": "thinking"}.get(dt)
            run = self._runs.get(idx)
            if run is None:
                run = self._runs[idx] = _Run(kind or "tool")
                self._max = max(self._max, idx)
            if kind and run.kind in ("text", "thinking"):
                s = d.get("text") if kind == "text" else d.get("thinking")
                if isinstance(s, str):
                    self._chars += len(s)
                    return run.add(s)
            else:
                s = d.get("partial_json")
                self._chars += len(s) if isinstance(s, str) else 0
        elif typ == "content_block_stop" and idx in self._runs:
            self._runs[idx].open = False
        return False

    def _openai(self, obj):
        for k in ("id", "model", "created"):
            if obj.get(k) is not None:
                self._meta[k] = obj[k]
        ch = (obj.get("choices") or [None])[0]
        if not isinstance(ch, dict) or not isinstance(ch.get("delta"), dict):
            return False
        d = ch["delta"]
        if d.get("tool_calls"):
            self._tool = True
            for tc in d["tool_calls"] if isinstance(d["tool_calls"], list) else []:
                a = (tc.get("function") or {}).get("arguments") if isinstance(tc, dict) else None
                self._chars += len(a) if isinstance(a, str) else 0
        fired = False
        for key, fields in (("reasoning", ("reasoning_content", "reasoning")), ("content", ("content",))):
            for f in fields:
                s = d.get(f)
                if isinstance(s, str) and s:
                    self._chars += len(s)
                    run = self._runs.setdefault(key, _Run("thinking" if key == "reasoning" else "text"))
                    fired = run.add(s) or fired
        return fired and not self._tool

    # -- the bytes that end the reply
    def _tokens(self):
        return max(1, int(self._chars / 3.6))

    def _closing(self):
        if self.fmt == OPENAI:
            m = self._meta
            chunk = {"id": m.get("id", "chatcmpl-shiel"), "object": "chat.completion.chunk",
                     "created": m.get("created", 0), "model": m.get("model", ""),
                     "choices": [{"index": 0, "delta": {"content": NOTICE}, "finish_reason": "stop"}]}
            return b"data: " + json.dumps(chunk, separators=(",", ":")).encode() + b"\n\ndata: [DONE]\n\n"
        out = [_sse("content_block_stop", {"type": "content_block_stop", "index": i})
               for i in sorted(self._runs) if self._runs[i].open]
        n = self._max + 1
        out += [
            _sse("content_block_start", {"type": "content_block_start", "index": n,
                                         "content_block": {"type": "text", "text": ""}}),
            _sse("content_block_delta", {"type": "content_block_delta", "index": n,
                                         "delta": {"type": "text_delta", "text": NOTICE}}),
            _sse("content_block_stop", {"type": "content_block_stop", "index": n}),
            _sse("message_delta", {"type": "message_delta",
                                   "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                   "usage": {"output_tokens": self._tokens()}}),
            _sse("message_stop", {"type": "message_stop"}),
        ]
        return b"".join(out)


# -- requests

def clean(conv, ctx=None):
    """Collapse a loop at the end of an assistant turn's text or thinking to one copy (see the docstring)."""
    n = 0
    for t in conv.turns:
        if t.role != "assistant":
            continue
        for p in t.parts:
            if p.kind not in ("text", "thinking") or not p.text:
                continue
            r = detect(p.text)
            if r:
                start, period = r
                p.text = p.text[:start + period].rstrip() + "\n" + REMOVED
                n += 1
    conv.note("repeats", n)
    return n
