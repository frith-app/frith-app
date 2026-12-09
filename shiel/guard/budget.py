"""Budget stage of the context guard: one huge tool output can't flood the prompt, and max_tokens (and the
window itself) are respected.

  window(ctx)            tokens the model may use: settings "window" if > 0, else the server's per-slot
                         context (ctx.n_ctx), else the native 262144; never above 262144 unless "window" says so
  effective(ctx)         min(window, settings "effective_window"): the range where a small model still works
                         well; masking and compaction (compact.py) aim inside it
  cap_results(conv, ctx) a tool result over "tool_result_max_tokens" keeps about 65% head and 35% tail, cut at
                         line boundaries, with a marker line between. Pure per message, so it never breaks the
                         cache: the same result is cut the same way on every request.
  fit_max_tokens(...)    last stage: lowers max_tokens when prompt + max_tokens would pass the window
  over_window(...)       (tokens, limit) when even max_tokens=1024 doesn't fit, else None
  too_long_error(...)    (status, body) the harness understands as "prompt too long": Claude Code compacts
                         and retries on exactly the Anthropic message; Qwen Code reads the OpenAI code

Standard library only.
"""
from shiel.guard.core import ANTHROPIC, text_tokens

NATIVE_WINDOW = 262144
SAFETY = 512                   # tokens kept free beyond prompt + max_tokens (estimates are rough)
MIN_MAX_TOKENS = 1024
HEAD_SHARE = 0.65

MARKER = ("[Shiel: {n} lines (~{k} tokens) cut from the middle of this output to save context. To see them, "
          "run the tool again on a narrower range (offset/limit, head/tail, grep).]")


def _int(v, default=0):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def window(ctx):
    """Tokens the model may use (W)."""
    s = ctx.s or {}
    w = _int(s.get("window"))
    if w > 0:
        return int(w)
    n = _int(getattr(ctx, "n_ctx", 0))
    if n > 0:
        return int(min(n, NATIVE_WINDOW))
    return NATIVE_WINDOW


def effective(ctx):
    """min(W, effective_window): where masking and compaction aim."""
    w = window(ctx)
    e = _int((ctx.s or {}).get("effective_window"))
    return int(min(w, e)) if e > 0 else w


def _cut(text, limit_tokens):
    """text shortened to about limit_tokens: head + marker + tail, or None when it is small enough."""
    total = text_tokens(text)
    if total <= limit_tokens or limit_tokens <= 0:
        return None
    keep = limit_tokens / total
    head_chars = int(len(text) * keep * HEAD_SHARE)
    tail_chars = int(len(text) * keep * (1 - HEAD_SHARE))
    lines = text.splitlines(keepends=True)
    head, used = [], 0
    for ln in lines:
        if used + len(ln) > head_chars:
            break
        head.append(ln)
        used += len(ln)
    head_s = "".join(head) if head else text[:head_chars]
    tail, used = [], 0
    for ln in reversed(lines[len(head):]):
        if used + len(ln) > tail_chars:
            break
        tail.append(ln)
        used += len(ln)
    tail.reverse()
    tail_s = "".join(tail) if tail else (text[len(text) - tail_chars:] if tail_chars > 0 else "")
    if len(head_s) + len(tail_s) >= len(text):
        return None
    cut_lines = max(1, len(lines) - len(head) - len(tail))
    cut_tokens = max(1, total - text_tokens(head_s) - text_tokens(tail_s))
    if head_s and not head_s.endswith("\n"):
        head_s += "\n"
    marker = MARKER.format(n=cut_lines, k=cut_tokens)
    return head_s + marker + "\n" + tail_s


def cap_results(conv, ctx):
    """Cut every tool result over settings["tool_result_max_tokens"] (0 = off)."""
    limit = _int((ctx.s or {}).get("tool_result_max_tokens"))
    if limit <= 0:
        return
    n = 0
    for t in conv.turns:
        for p in t.parts:
            if p.kind != "tool_result":
                continue
            text = p.text
            if not text:
                continue
            new = _cut(text, limit)
            if new is not None:
                p.text = new
                n += 1
    conv.note("capped", n)


def fit_max_tokens(conv, ctx):
    """Lower max_tokens when prompt + max_tokens + a small margin would pass the window."""
    mt = conv.max_tokens()
    if mt is None:
        return
    w = window(ctx)
    prompt = conv.tokens()
    if prompt + mt > w - SAFETY:
        new = max(MIN_MAX_TOKENS, w - prompt - SAFETY)
        if new < mt:
            conv.set_max_tokens(new)
            conv.note("max_tokens")


def over_window(conv, ctx):
    """(prompt tokens, limit) when even max_tokens=1024 doesn't fit in the window, else None. `limit` is the
    most prompt tokens that would fit."""
    w = window(ctx)
    prompt = conv.tokens()
    limit = w - SAFETY - MIN_MAX_TOKENS
    return (prompt, max(limit, 0)) if prompt > limit else None


def too_long_error(fmt, tokens, limit):
    """(status, body) of the "prompt is too long" answer in the harness's own format."""
    tokens, limit = int(tokens), int(limit)
    if fmt == ANTHROPIC:
        return 400, {"type": "error", "error": {
            "type": "invalid_request_error",
            "message": f"prompt is too long: {tokens} tokens > {limit} maximum"}}
    return 400, {"error": {
        "message": (f"This model's maximum context length is {limit} tokens. However, your messages resulted "
                    f"in {tokens} tokens. Please reduce the length of the messages."),
        "type": "invalid_request_error", "param": "messages", "code": "context_length_exceeded"}}
