"""Chat templates Shiel ships for models whose own template can't carry tool calls.

Shiel's Chat and Code harnesses send OpenAI requests with a top-level `tools` list to llama-server (`--jinja`),
which renders them through the model's chat template and parses the reply into `tool_calls` with a parser it
derives from that same template. Some models' embedded templates never render `tools`, assistant tool calls or
tool results, so the model never sees the tools and llama.cpp has nothing to parse:

  gemma3     Gemma 3 (1B-27B it): the template never mentions tools. The model writes its own ```tool_code
             blocks, which reach the user as text.
  phi4-mini  Phi-4-mini-instruct: tools are rendered only from a `tools` field on the system *message*
             (Microsoft's convention), never from the request's `tools`; no rendering for tool calls or results.

For these, the broker starts llama-server with `--chat-template-file` pointing at a template in
shiel/runtime/chat_templates/ that keeps the model's own turn format and adds tool definitions, assistant tool
calls and tool results in a syntax llama.cpp's template-derived parser recognises, so replies come back as
structured `tool_calls` (streamed as `delta.tool_calls`). Models whose templates already handle tools
(gpt-oss, Qwen, Mistral, ...) are left alone.

The templates are deterministic (no dates, no random ids) and render history append-only: an earlier turn
renders the same way on every later request, so llama-server's prompt cache and the context guard keep
matching the prefix.

models.json, per model ("chat_template"):
  "auto" (default)  read the GGUF's embedded tokenizer.chat_template and use a shipped template when it is one
                    of the families above; otherwise the model's own.
  "none"            always the model's own template.
  a family name     that shipped template ("gemma3", "phi4-mini").
  a file path       that template file (~ expanded).
A `--chat-template` / `--chat-template-file` already in the model's extra_args wins over all of these.

Standard library only.
"""
from __future__ import annotations

import os
import threading
from typing import Any

try:
    import gguf_header
except ImportError:  # pragma: no cover - imported outside the repo root
    gguf_header = None

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat_templates")
FAMILIES = {
    "gemma3": "gemma3-tools.jinja",
    "phi4-mini": "phi4-mini-tools.jinja",
}
TEMPLATE_FLAGS = ("--chat-template", "--chat-template-file")
OFF_VALUES = ("none", "off", "model", "native", "false")
READ_LIMIT = 64 * 1024 * 1024    # the template follows the vocab arrays: a few MB in, more for big vocabs
_STEPS = (4 * 1024 * 1024, 16 * 1024 * 1024, READ_LIMIT)

_lock = threading.Lock()
_cache: dict[tuple, str] = {}


def _get(spec: Any, key: str, default: Any = None) -> Any:
    if isinstance(spec, dict):
        return spec.get(key, default)
    return getattr(spec, key, default)


def embedded_template(path: str) -> str:
    """The GGUF's tokenizer.chat_template, or "" (no file, not a GGUF, no template). Cached per file version."""
    if not path or gguf_header is None:
        return ""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    key = (path, st.st_size, int(st.st_mtime))
    with _lock:
        if key in _cache:
            return _cache[key]
    text = ""
    want = lambda k: k == "tokenizer.chat_template"  # noqa: E731
    stop = lambda kv, k: "tokenizer.chat_template" in kv  # noqa: E731
    try:
        with open(path, "rb") as f:
            buf = b""
            for step in _STEPS:
                chunk = f.read(step - len(buf))
                buf += chunk
                try:
                    res = gguf_header.parse_metadata(buf, want=want, stop=stop)
                except gguf_header.NeedMore:
                    if not chunk or len(buf) < step:
                        break
                    continue
                v = res["kv"].get("tokenizer.chat_template")
                text = v if isinstance(v, str) else ""
                break
    except (OSError, ValueError, gguf_header.NotGGUF):
        text = ""
    except Exception:  # noqa: BLE001  (a malformed header must never stop a model from loading)
        text = ""
    with _lock:
        _cache[key] = text
    return text


def family_of(template: str) -> str:
    """The shipped-template family an embedded chat template belongs to, or "" when it handles tools itself
    (or isn't one we know)."""
    t = template or ""
    low = t.lower()
    if "<start_of_turn>" in t and "<end_of_turn>" in t and "tool" not in low:
        return "gemma3"
    if "<|assistant|>" in t and "<|tool|>" in t and "tool_call" not in low and "tool_calls" not in low:
        return "phi4-mini"
    return ""


def template_path(family: str) -> str:
    name = FAMILIES.get(family)
    return os.path.join(TEMPLATE_DIR, name) if name else ""


def resolve(spec: Any) -> str:
    """The template file llama-server should use for this model, or "" for the model's own."""
    if str(_get(spec, "engine", "llama") or "llama").lower() != "llama":
        return ""
    extra = [str(a) for a in (_get(spec, "extra_args") or [])]
    if any(a in TEMPLATE_FLAGS or a.startswith(tuple(f + "=" for f in TEMPLATE_FLAGS)) for a in extra):
        return ""
    choice = str(_get(spec, "chat_template", "auto") or "auto").strip()
    if choice.lower() in OFF_VALUES:
        return ""
    if choice.lower() == "auto":
        fam = family_of(embedded_template(str(_get(spec, "path", "") or "")))
        path = template_path(fam)
    elif choice in FAMILIES:
        path = template_path(choice)
    else:
        path = os.path.expanduser(choice)
    return path if path and os.path.isfile(path) else ""


def family_for(spec: Any) -> str:
    """The shipped family this model runs with ("gemma3", "phi4-mini"), or "" (its own or another template)."""
    path = resolve(spec)
    return next((fam for fam in FAMILIES if path and path == template_path(fam)), "")


def launch_args(spec: Any) -> list[str]:
    """Extra llama-server arguments for this model's chat template ([] for the model's own)."""
    path = resolve(spec)
    return ["--chat-template-file", path] if path else []
