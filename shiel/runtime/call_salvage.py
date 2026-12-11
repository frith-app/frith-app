"""Tool calls a model wrote as plain text, turned back into OpenAI tool_calls (api_proxy, Model Broker path).

Phi-4-mini, started with Shiel's template (shiel/runtime/chat_templates.py), writes a call as
<|tool_call|>[{"name": ..., "arguments": {...}}]<|/tool_call|>, which llama.cpp parses into tool_calls. After some
text of its own, and almost always right after a tool result, it leaves out the <|tool_call|> token and writes the
bare array, which llama.cpp then returns as text: the agent loop stops and the user sees JSON.

BareCallFilter turns that text back into a call. It has the guard filters' interface (feed(bytes) -> bytes,
flush() -> bytes, stopped), works on an OpenAI chat-completion reply (an SSE stream or one JSON body), and changes a
reply only when all of these hold:
  - the reply has no tool_calls of its own;
  - its text ends with a JSON array (only whitespace after it) whose elements are all objects with exactly the keys
    "name", one of the request's tools, and "arguments", an object;
Then the array is removed from the text and becomes tool_calls (ids "call_" + 24 hex digits), and finish_reason
becomes "tool_calls". Anything else passes through unchanged.

Streaming: text is passed on as it arrives, except from a "[" that may start such an array ('[{"name":' with any
whitespace): that is held back until it can't be one (released at once) or the reply ends (converted, or released
in one piece just before the finish chunk).

The same filter removes Shiel's own "[Sent Thu 10 Dec 2026, 18:31]" note when a model copies it into its reply
(Gemma 3 does after most tool results, and the user sees it): exactly that pattern, anywhere in the text, for the
families in STAMP_FAMILIES.

for_request(spec, path, doc) gives a filter for a chat completion from a model whose chat template is one of these
families (call salvage only when the request offers tools), else None. chain(a, b) runs filter a, then b.

Standard library only.
"""
from __future__ import annotations

import json
import re
import secrets

from shiel.runtime import chat_templates

SALVAGE_FAMILIES = ("phi4-mini",)
STAMP_FAMILIES = ("gemma3", "phi4-mini")
_STAMP = re.compile(r"\[Sent [A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2} \d{4}, \d{1,2}:\d{2}\]")   # profiles.sent_stamp
_STAMP_MAX = 40
CHAT_PATHS = ("/v1/chat/completions", "/chat/completions")
_START = re.compile(r'\[\s*\{\s*"name"\s*:')
_HEAD = '[{"name":'


def _maybe_start(s):
    """'yes' when s begins a call array, 'maybe' when it may once more arrives, else 'no' (s starts with "[")."""
    if _START.match(s):
        return "yes"
    t = re.sub(r"\s+", "", s)
    return "maybe" if _HEAD.startswith(t) else "no"


def _maybe_stamp(s):
    """'yes' when s begins with a whole sent-note, 'maybe' when it may once more arrives, else 'no'."""
    if len(s) <= 6:
        return "maybe" if "[Sent ".startswith(s) else "no"
    if not s.startswith("[Sent "):
        return "no"
    if _STAMP.match(s):
        return "yes"
    return "maybe" if "]" not in s and "\n" not in s and len(s) < _STAMP_MAX else "no"


def parse_calls(text, names):
    """(text before the array, [(name, arguments dict)]) when text ends with a call array, else None."""
    starts = [x.start() for x in _START.finditer(text)]
    for i in starts:   # earliest start whose array runs to the end of the text
        try:
            arr, end = json.JSONDecoder().raw_decode(text, i)
        except ValueError:
            continue
        if text[end:].strip():
            continue
        if not isinstance(arr, list) or not arr:
            return None
        calls = []
        for el in arr:
            if not (isinstance(el, dict) and set(el) == {"name", "arguments"} and el["name"] in names
                    and isinstance(el["arguments"], dict)):
                return None
            calls.append((el["name"], el["arguments"]))
        return text[:i].rstrip(), calls
    return None


def _call_entries(calls):
    return [{"index": k, "id": "call_" + secrets.token_hex(12), "type": "function",
             "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
            for k, (name, args) in enumerate(calls)]


class BareCallFilter:
    def __init__(self, names, stream, calls=True, stamps=False):
        self.names = set(names)
        self.stream = bool(stream)
        self.calls = bool(calls and self.names)
        self.stamps = bool(stamps)
        self.stopped = False
        self.converted = 0          # replies turned into tool calls (for tests and logs)
        self._buf = b""             # SSE: bytes of an event not yet complete / JSON: the whole body
        self._held = ""             # text held back from the client
        self._capturing = False     # _held starts a call array
        self._native = False        # the reply has tool_calls of its own
        self._last = None           # the last content chunk seen, as a model for chunks we write

    # ------------------------------------------------------------------ interface
    def feed(self, data):
        self._buf += data or b""
        if not self.stream:
            return b""
        out = []
        while True:
            i = self._buf.find(b"\n\n")
            if i < 0:
                break
            event, self._buf = self._buf[:i + 2], self._buf[i + 2:]
            out.append(self._event(event))
        return b"".join(out)

    def flush(self):
        if not self.stream:
            body, self._buf = self._buf, b""
            return self._body(body)
        rest, self._buf = self._buf, b""
        out = self._event(rest) if rest.strip() else rest
        if self._held:   # the stream ended without a finish chunk: give the text back
            out = self._chunk({"content": self._held}) + out
            self._held, self._capturing = "", False
        return out

    # ------------------------------------------------------------------ streams
    def _chunk(self, delta, finish=None):
        base = dict(self._last or {"object": "chat.completion.chunk"})
        base.pop("usage", None)
        base.pop("timings", None)
        base["choices"] = [{"index": 0, "delta": delta, "finish_reason": finish}]
        return b"data: " + json.dumps(base, ensure_ascii=False).encode("utf-8") + b"\n\n"

    def _event(self, event):
        text = event.decode("utf-8", "replace")
        lines = text.strip("\n").split("\n")
        if len(lines) != 1 or not lines[0].startswith("data:"):
            return event
        payload = lines[0][5:].strip()
        if payload == "[DONE]":
            return event
        try:
            doc = json.loads(payload)
        except ValueError:
            return event
        choices = doc.get("choices") if isinstance(doc, dict) else None
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            return event
        ch = choices[0]
        delta = ch.get("delta") if isinstance(ch.get("delta"), dict) else {}
        finish = ch.get("finish_reason")
        if delta.get("tool_calls"):
            self._native = True
        out = b""
        if self._native and self._capturing:   # a real call came after all: the held text was just text
            out += self._chunk({"content": self._held})
            self._held, self._capturing = "", False
        piece = delta.get("content")
        if isinstance(piece, str) and piece and not (self._native and not self.stamps):
            self._last = {k: v for k, v in doc.items() if k != "choices"}
            shown = self._take(piece)
            if shown != piece:
                rest = {k: v for k, v in delta.items() if k != "content"}
                if shown:
                    rest["content"] = shown
                if rest or finish is not None:
                    doc = dict(doc, choices=[dict(ch, delta=rest)])
                    event = b"data: " + json.dumps(doc, ensure_ascii=False).encode("utf-8") + b"\n\n"
                else:
                    event = b""
        if finish is not None and self._held:
            self._last = self._last or {k: v for k, v in doc.items() if k != "choices"}
            got = parse_calls(self._held, self.names) if self._capturing and not self._native else None
            if got is not None:
                before, calls = got
                self.converted += 1
                self._held, self._capturing = "", False
                if before:   # text between an earlier "[{"name":" and the array that ends the reply
                    out += self._chunk({"content": before})
                out += self._chunk({"tool_calls": _call_entries(calls)})
                doc = dict(doc, choices=[dict(ch, delta={k: v for k, v in (ch.get("delta") or {}).items()
                                                         if k != "content"}, finish_reason="tool_calls")])
                event = b"data: " + json.dumps(doc, ensure_ascii=False).encode("utf-8") + b"\n\n"
            else:
                out += self._chunk({"content": self._held})
                self._held, self._capturing = "", False
        return out + event

    def _take(self, piece):
        """The part of this content piece to pass on now; the rest is held back."""
        if self._capturing:
            self._held += piece
            return ""
        s = self._held + piece
        self._held = ""
        shown = []
        while s:
            i = s.find("[")
            if i < 0:
                shown.append(s)
                break
            shown.append(s[:i])
            s = s[i:]
            call = _maybe_start(s) if self.calls else "no"
            stamp = _maybe_stamp(s) if self.stamps else "no"
            if call == "yes":
                self._held, self._capturing = s, True
                break
            if stamp == "yes":
                s = s[_STAMP.match(s).end():]
                continue
            if "maybe" in (call, stamp):
                self._held = s
                break
            shown.append("[")
            s = s[1:]
        return "".join(shown)

    # ------------------------------------------------------------------ JSON bodies
    def _body(self, body):
        try:
            doc = json.loads(body)
            msg = doc["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            return body
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), str):
            return body
        content = msg["content"]
        if self.stamps and _STAMP.search(content):
            content = _STAMP.sub("", content)
            content = content.rstrip() if msg["content"].rstrip().endswith("]") else content
        got = parse_calls(content, self.names) if self.calls and not msg.get("tool_calls") else None
        if got is None:
            if content == msg["content"]:
                return body
            doc["choices"][0] = dict(doc["choices"][0], message=dict(msg, content=content))
            return json.dumps(doc, ensure_ascii=False).encode("utf-8")
        before, calls = got
        self.converted += 1
        entries = _call_entries(calls)
        for e in entries:
            e.pop("index")
        msg = dict(msg, content=before or None, tool_calls=entries)
        doc["choices"][0] = dict(doc["choices"][0], message=msg, finish_reason="tool_calls")
        return json.dumps(doc, ensure_ascii=False).encode("utf-8")


class _Chain:
    def __init__(self, a, b):
        self.a, self.b = a, b

    @property
    def stopped(self):
        return bool(getattr(self.a, "stopped", False) or getattr(self.b, "stopped", False))

    def feed(self, data):
        return self.b.feed(self.a.feed(data))

    def flush(self):
        return self.b.feed(self.a.flush()) + self.b.flush()


def chain(a, b):
    """Filter a's output through b (either may be None)."""
    if a is None:
        return b
    if b is None:
        return a
    return _Chain(a, b)


def for_request(spec, path, doc):
    """A BareCallFilter for this request, or None (not a chat completion with tools, or a model that doesn't
    need one)."""
    if path not in CHAT_PATHS or not isinstance(doc, dict):
        return None
    try:
        family = chat_templates.family_for(spec)
    except Exception:  # noqa: BLE001  (never stop a request over this)
        return None
    names = []
    tools = doc.get("tools")
    if family in SALVAGE_FAMILIES and isinstance(tools, list) and doc.get("tool_choice") != "none":
        names = [((t.get("function") or {}).get("name") if isinstance(t, dict) else None) for t in tools]
        names = [n for n in names if isinstance(n, str) and n]
    stamps = family in STAMP_FAMILIES
    if not names and not stamps:
        return None
    return BareCallFilter(names, doc.get("stream") is True, calls=bool(names), stamps=stamps)
