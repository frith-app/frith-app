"""Chat answer modes: Fast, Balanced and Quality.

The page sends `mode` ("fast" | "balanced" | "quality") with a chat turn when the account uses simple
controls. `resolve()` turns it into a model id, a `reasoning_effort`, an optional
`reasoning_budget_tokens` and sampling fields. Standard library only; no I/O. The caller
(`server.py` `_start`) gathers what the resolver needs: the registry's ids, the broker's loaded set,
whether the turn has images, the profile's LoRA strength, and what each model's template supports.

Which model each mode uses:

| Mode | Model |
|---|---|
| fast | `shiel:fast` target if it is a different model and already loaded, else the default model |
| balanced (default) | the default model |
| quality | `shiel:quality` target if an admin set it, else the default model |

Then two guards: a turn with images moves to `vision_model` (or the default model) when the chosen
model can't read them, and an Unfiltered profile (`uses_lora`) always keeps the default model, because
the adapter belongs to it.

How much the chosen model thinks, from what its chat template supports (`effort_levels` is
llama-server's `/props` -> `chat_template_caps.reasoning_effort_levels`, or None when unknown):

| The model's template | fast | balanced | quality |
|---|---|---|---|
| Renders `low` and `high` differently | `off` | `low` | `high` |
| Thinks but ignores effort (no levels, or unknown) | `off` | `high` + budget 1024 | `high` |
| Doesn't think (`thinks` is False) | `off`, model sampling | same | same |

`off` on a thinking model also sets the non-thinking sampling (`OFF_SAMPLING`). The budget is safe on
an unknown template: llama-server applies `reasoning_budget_tokens` only when the template has
thinking tags.

When the levels were wrong anyway (read from another model while the broker had that one loaded),
llama-server answers 400 naming the levels it does render; `unsupported_level` reads them from that
message and `closest_level` picks the one to retry with.
"""
import re

MODES = ("fast", "balanced", "quality")
DEFAULT_MODE = "balanced"
BALANCED_BUDGET_TOKENS = 1024
OFF_SAMPLING = {"temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5}
_LEVEL_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max")
_UNSUPPORTED = re.compile(r'reasoning_effort "([^"]+)" is not supported by the chat template, '
                          r'supported levels: ([\w\-]+(?:, *[\w\-]+)*)')


def normalize(mode):
    """`mode` when it is a known mode, else DEFAULT_MODE."""
    m = str(mode or "").strip().lower()
    return m if m in MODES else DEFAULT_MODE


def _ask(value, model):
    """A per-model input: a callable is called with the model id; anything else is used as is."""
    return value(model) if callable(value) else value


def _levels(raw):
    if raw is None:
        return None
    try:
        return {str(x).strip().lower() for x in raw if str(x).strip()}
    except TypeError:
        return None


def closest_level(wanted, levels):
    """`wanted` when `levels` has it, else the highest listed level below it, else the lowest listed
    above it; None when none of the levels is one this module knows (minimal … max)."""
    have = _levels(levels)
    if not have:
        return None
    wanted = str(wanted or "").strip().lower()
    if wanted in have:
        return wanted
    known = [lv for lv in _LEVEL_ORDER if lv in have]
    if wanted in _LEVEL_ORDER:
        cut = _LEVEL_ORDER.index(wanted)
        below = [lv for lv in known if _LEVEL_ORDER.index(lv) < cut]
        above = [lv for lv in known if _LEVEL_ORDER.index(lv) > cut]
        if below or above:
            return below[-1] if below else above[0]
    return known[0] if known else None


def unsupported_level(error_text):
    """(the rejected level, [the levels the template renders]) from llama-server's 400 for an effort
    its chat template doesn't support, or None for any other error."""
    m = _UNSUPPORTED.search(str(error_text or ""))
    if not m:
        return None
    levels = [lv.strip().lower() for lv in m.group(2).split(",") if lv.strip()]
    return (m.group(1).strip().lower(), levels) if levels else None


def pick_model(mode, *, default_model, fast_model=None, quality_model=None, vision_model=None,
               loaded=frozenset(), vision_models=frozenset(), needs_vision=False, uses_lora=False):
    """The model id `mode` runs on (see the module docstring)."""
    mode = normalize(mode)
    model = default_model
    if mode == "fast" and fast_model and fast_model != default_model and fast_model in (loaded or ()):
        model = fast_model
    elif mode == "quality" and quality_model:
        model = quality_model
    if needs_vision and model not in (vision_models or ()):
        model = vision_model or default_model
    if uses_lora:
        model = default_model
    return model


def resolve(mode, *, default_model, fast_model=None, quality_model=None, vision_model=None,
            loaded=frozenset(), vision_models=frozenset(), needs_vision=False, uses_lora=False,
            effort_levels=None, thinks=True):
    """Return {"mode", "model", "reasoning_effort", "reasoning_budget_tokens"?, "sampling": {...}}.

    `effort_levels` and `thinks` may be callables taking the chosen model id, because only the
    resolver knows which model that is.
    """
    mode = normalize(mode)
    model = pick_model(mode, default_model=default_model, fast_model=fast_model, quality_model=quality_model,
                       vision_model=vision_model, loaded=loaded, vision_models=vision_models,
                       needs_vision=needs_vision, uses_lora=uses_lora)
    out = {"mode": mode, "model": model, "sampling": {}}
    if _ask(thinks, model) is False:
        out["reasoning_effort"] = "off"
        return out
    if mode == "fast":
        out["reasoning_effort"] = "off"
        out["sampling"] = dict(OFF_SAMPLING)
        return out
    levels = _levels(_ask(effort_levels, model))
    if mode == "balanced":
        if levels and "low" in levels and "high" in levels:
            out["reasoning_effort"] = "low"
        else:
            out["reasoning_effort"] = "high"
            out["reasoning_budget_tokens"] = BALANCED_BUDGET_TOKENS
        return out
    # quality: "high", unless the template lists levels and "high" isn't one (it would answer 400)
    out["reasoning_effort"] = closest_level("high", levels) or "high"
    return out
