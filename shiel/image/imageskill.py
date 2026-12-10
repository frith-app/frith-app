"""The chat model's image skill in chat: more than one picture at a time, the image settings, and prompts.

Tools (beside imagegen's generate_image / list_loras / civitai_search / add_lora):
- danbooru_prompt: a plain description -> a Danbooru-tag prompt for the Illustrious model. A short, focused model
  call writes the tags; with internet on, each tag is checked against Danbooru (aliases followed, near misses
  matched, unknown tags flagged) and ordered the way Illustrious prompts usually are.
- queue_images: adds one or more render tasks, including per-character prompts and positions, to the Image-mode queue
  and returns at once.
- image_queue: this account's queue (status), or cancel some or all of it.
- image_settings: reads or changes the account's image model, and that model's default size, steps, CFG, sampler,
  negative prompt and LoRAs (with weights). These are the same settings Image mode shows, and generate_image uses
  them too. Models that take plain-language prompts (FLUX.2, Krea 2) skip the Danbooru step: descriptions are the prompt.
- remove_lora: takes a LoRA off the account's list (only when the user asks).
"""
import difflib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from shiel.image import imagegen
from shiel.image.imagegen import ImageError

TOOL_NAMES = {"danbooru_prompt", "queue_images", "image_queue", "image_settings", "remove_lora"}
MAX_TASKS = 8
MAX_IMAGES = 16          # per queue_images call
SETTABLE = ("width", "height", "steps", "cfg", "sampler", "scheduler", "negative", "quality_tags", "loras")


CIVITAI_HINT = (" A LoRA from a Civitai link can go straight into generate_image or queue_images: put the link "
                "in a loras item's civitai field. It is downloaded first and its trigger word added for you, so "
                "don't open or search the page.")
SYSTEM_PROMPT = (
    " Image skill: generate_image draws one picture and waits for it. For several pictures, variations or a batch, "
    "use queue_images: it adds tasks to the image queue and returns at once; the pictures appear in this chat and in "
    "Image mode's gallery as they finish, and image_queue checks or cancels them. The image model understands "
    "Danbooru tags, not sentences: to turn a description into tags call danbooru_prompt (or give queue_images a "
    "description), then show or use the tags it returns. image_settings reads and changes the user's default size, "
    "steps, sampler, negative prompt and LoRAs with their weights; change settings, cancel jobs or remove LoRAs "
    "only when the user asks." + CIVITAI_HINT)
SYSTEM_PROMPT_NATURAL = (
    " Image skill: generate_image draws one picture and waits for it. For several pictures, variations or a batch, "
    "use queue_images: it adds tasks to the image queue and returns at once; the pictures appear in this chat and in "
    "Image mode's gallery as they finish, and image_queue checks or cancels them. The user's image model ({name}) "
    "understands plain-English descriptions, so write prompts as sentences (no Danbooru tags; danbooru_prompt is "
    "only for tag-based models). image_settings reads and changes the user's image model, default size, steps and "
    "LoRAs with their weights; change settings, switch models, cancel jobs or remove LoRAs only when the user asks."
    + CIVITAI_HINT)


def _model(settings):
    return imagegen.get_model(imagegen.settings_model((settings or {}).get("image"))) or {}


def system_prompt(settings=None):
    m = _model(settings)
    if m.get("prompt") == "natural":
        return SYSTEM_PROMPT_NATURAL.format(name=imagegen.model_label(m))
    return SYSTEM_PROMPT

LORA_ITEM = {"type": "object", "properties": {
    "name": {"type": "string", "description": "Installed LoRA name (from list_loras)."},
    "civitai": {"type": "string", "description": "Instead of name: the civitai.com link of a LoRA that isn't "
                                                 "installed (from civitai_search or a link the user gave); it is "
                                                 "downloaded before the images are queued."},
    "weight": {"type": "number", "minimum": -2, "maximum": 2, "description": "Strength; 0.6-1.0 is typical. Default: the LoRA's suggested weight."}},
    }
ORIENTATION = {"type": "string", "enum": ["square", "portrait", "landscape"],
               "description": "Default: the user's chosen size."}

TOOLS = [
    {"type": "function", "function": {
        "name": "danbooru_prompt",
        "description": "Turn a description of a picture (any language) into a prompt of Danbooru tags for the "
                       "anime image model. Returns the tags, checked against Danbooru when internet is on, with "
                       "any tags it corrected or couldn't find. Use it before generating when the user describes "
                       "a picture in words, or when they ask for tags or a prompt.",
        "parameters": {"type": "object", "properties": {
            "description": {"type": "string", "description": "What the picture should show, in the user's words plus "
                                                             "any details from the conversation."},
            "keep_tags": {"type": "array", "items": {"type": "string"},
                          "description": "Only LoRA trigger words and tags the user typed themselves, which must stay in."},
        }, "required": ["description"]}}},
    {"type": "function", "function": {
        "name": "queue_images",
        "description": "Add image tasks to the render queue without waiting. Each task makes count images (seeds "
                       "count up from seed). Give each task either prompt (Danbooru tags) or description (plain "
                       "words; turned into tags for you), and orientation when the user wants portrait or landscape. "
                       "Use it for several images, variations or batches; at most "
                       f"{MAX_TASKS} tasks and {MAX_IMAGES} images per call. Each image takes about a minute.",
        "parameters": {"type": "object", "properties": {
            "tasks": {"type": "array", "minItems": 1, "maxItems": MAX_TASKS, "items": {"type": "object", "properties": {
                "prompt": {"type": "string", "description": "The prompt as the user's image model takes it: Danbooru "
                                                            "tags for tag models, plain sentences for FLUX.2 and Krea 2."},
                "description": {"type": "string", "description": "Plain-words description, used when prompt is empty "
                                                                 "(turned into tags for tag models)."},
                "negative_prompt": {"type": "string", "description": "Optional extra things to avoid."},
                "characters": imagegen.TOOL_CHARACTERS,
                "orientation": ORIENTATION,
                "count": {"type": "integer", "minimum": 1, "maximum": 8, "description": "Images in this task. Default 1."},
                "loras": {"type": "array", "items": LORA_ITEM,
                          "description": "Leave out to use the user's default LoRAs. Otherwise the LoRAs for this "
                                         "task ([] for none); put their trigger words in the prompt."},
                "seed": {"type": "integer", "description": "Only to repeat an earlier image's seed; leave out for "
                                                           "new pictures."},
                "steps": {"type": "integer", "minimum": 1, "maximum": 60, "description": "Default: the user's setting."},
            }}},
        }, "required": ["tasks"]}}},
    {"type": "function", "function": {
        "name": "image_queue",
        "description": "See this user's image queue (waiting, rendering and recently finished images), or cancel "
                       "images when the user asks.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["status", "cancel"], "description": "Default status."},
            "jobs": {"type": "array", "items": {"type": "string"},
                     "description": "For cancel: job ids, or [\"all\"] for everything waiting or rendering."},
        }}}},
    {"type": "function", "function": {
        "name": "image_settings",
        "description": "Read the user's image settings (model, size, steps, CFG, sampler, scheduler, negative prompt, "
                       "default LoRAs and weights), the installed models and LoRAs; with set, change them. They apply "
                       "to Image mode and to images made in chat. Each model keeps its own size, steps and LoRAs; "
                       "set model first to change another model's. Change settings only when the user asks.",
        "parameters": {"type": "object", "properties": {
            "set": {"type": "object", "description": "Only the fields to change.", "properties": {
                "model": {"type": "string", "description": "Switch to this installed model (id from models)."},
                "orientation": ORIENTATION,
                "width": {"type": "integer", "description": "Multiple of 64, 512-2048."},
                "height": {"type": "integer", "description": "Multiple of 64, 512-2048."},
                "steps": {"type": "integer", "minimum": 1, "maximum": 60, "description": "FLUX.2 klein: 4. Krea 2 Turbo: 8."},
                "cfg": {"type": "number", "minimum": 1, "maximum": 15, "description": "FLUX.2 klein and Krea 2 Turbo: 1."},
                "sampler": {"type": "string"},
                "scheduler": {"type": "string"},
                "negative": {"type": "string", "description": "The whole default negative prompt."},
                "quality_tags": {"type": "boolean", "description": "Add masterpiece, best quality, amazing quality."},
                "loras": {"type": "array", "items": LORA_ITEM, "maxItems": 6,
                          "description": "The complete list of default LoRAs with weights ([] for none)."},
            }},
        }}}},
    {"type": "function", "function": {
        "name": "remove_lora",
        "description": "Remove an installed LoRA from the user's list. Only when the user asks to remove or delete it.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
]


# ---------------------------------------------------------------- Danbooru
DANBOORU = "https://danbooru.donmai.us"
UA = "shiel-tags/1.0"
CATEGORY = {0: "general", 1: "artist", 3: "copyright", 4: "character", 5: "meta"}
QUALITY = {"masterpiece", "best_quality", "amazing_quality", "high_quality", "highest_quality", "very_aesthetic",
           "good_quality", "normal_quality", "low_quality", "worst_quality", "bad_quality"}
COUNT_TAG = re.compile(r"^(?:\d\+?|6\+)(?:girls?|boys?|others?)$|^(?:solo|no_humans|multiple_(?:girls|boys|others))$")
_cache = {}              # tag -> (category, post_count) or None when Danbooru has no such tag
_alias = {}              # tag -> the tag Danbooru uses instead
_lock = threading.Lock()
CACHE_MAX = 20000


def _get(path, params, timeout=8):
    url = f"{DANBOORU}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(4_000_000))


def _remember(d, k, v):
    with _lock:
        if len(d) > CACHE_MAX:
            d.clear()
        d[k] = v


def _lookup(names):
    """Fills the cache for names: which exist (with category and post count) and which are aliases."""
    todo = [n for n in names if n not in _cache]
    for i in range(0, len(todo), 60):
        chunk = todo[i:i + 60]
        found = _get("tags.json", {"search[name_comma]": ",".join(chunk), "only": "name,post_count,category",
                                   "limit": 200})
        got = {t["name"]: (t.get("category", 0), t.get("post_count", 0)) for t in found if isinstance(t, dict)}
        for n in chunk:
            _remember(_cache, n, got.get(n) if got.get(n, (0, 0))[1] > 0 else None)
    missing = [n for n in names if _cache.get(n) is None and n not in _alias]
    for i in range(0, len(missing), 60):
        chunk = missing[i:i + 60]
        rows = _get("tag_aliases.json", {"search[antecedent_name_comma]": ",".join(chunk), "search[status]": "active",
                                         "only": "antecedent_name,consequent_name", "limit": 200})
        for r in rows:
            if isinstance(r, dict) and r.get("antecedent_name") in chunk:
                _remember(_alias, r["antecedent_name"], r["consequent_name"])
    targets = [_alias[n] for n in missing if n in _alias and _alias[n] not in _cache]
    if targets:
        _lookup(targets)


def _suggest(name):
    """Danbooru's closest tag for a name it doesn't know, if it is clearly the same thing."""
    rows = _get("autocomplete.json", {"search[query]": name.replace("_", " "), "search[type]": "tag_query",
                                      "limit": 6, "only": "value,post_count,category"}, timeout=6)
    best, score = None, 0.0
    for r in rows if isinstance(rows, list) else []:
        v = r.get("value") if isinstance(r, dict) else None
        if not v or (r.get("post_count") or 0) < 20:
            continue
        # the same name with Danbooru's series qualifier (excalibur -> excalibur_(fate/stay_night)) counts as a match
        s = 0.9 + min(r.get("post_count") or 0, 10**6) / 10**8 if v.startswith(name + "_(") \
            else difflib.SequenceMatcher(None, name, v).ratio()
        if s > score:
            best, score = r, s
    if best and score >= 0.82:
        _remember(_cache, best["value"], (best.get("category", 0), best.get("post_count", 0)))
        return best["value"]
    return None


def split_tags(text):
    """'Long Hair, (blue eyes:1.2), hatsune miku \\(cosplay\\)' -> ['long_hair', 'blue_eyes', 'hatsune_miku_(cosplay)']"""
    out, seen = [], set()
    for t in re.split(r"[,\n]", str(text or "")):
        t = t.strip().replace("\\(", "(").replace("\\)", ")")
        m = re.fullmatch(r"\((.+?)(?::[\d.]+)?\)", t)  # (tag:1.2) or (tag) emphasis
        if m:
            t = m.group(1)
        t = re.sub(r"^(?:[-*•]+|\d+[.)])\s*", "", t).lower()   # list bullets, not 1girl
        t = re.sub(r"\s+", "_", t.strip(" .;:\"'`")).strip("_")
        t = re.sub(r"_+", "_", t)
        if t and len(t) <= 80 and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def tag_text(name):
    """How a tag goes into the prompt: spaces for underscores (not in emoticons like ^_^), brackets escaped."""
    t = name if re.fullmatch(r"[\W_]+", name) else name.replace("_", " ")
    return t.replace("(", "\\(").replace(")", "\\)")


def _known(name):
    try:
        _lookup([name])
    except Exception:
        return False
    return _cache.get(name) is not None


def check_tags(tags, keep=()):
    """Danbooru's view of each tag. Returns (ordered tags, changes, unknown, checked).
    Tags in keep (LoRA trigger words, tags the user typed) only take Danbooru's own aliases and qualifier fixes,
    never a fuzzy guess, and are not reported when Danbooru doesn't know them."""
    keep = set(keep)
    try:
        _lookup(tags)
    except Exception:
        return tags, [], [], False
    rows, changes, unknown, seen = [], [], [], set()
    deadline = time.time() + 12
    for i, t in enumerate(tags):
        name = t
        base = t.split("_(")[0] if "_(" in t else None
        if _cache.get(t) is None and t in _alias:
            name = _alias[t]
        elif _cache.get(t) is None and base and _known(base):
            name = base           # a qualifier Danbooru doesn't use: frieren_(frieren) -> frieren
        elif _cache.get(t) is None and t not in keep and time.time() < deadline:
            try:
                name = _suggest(t) or t
            except Exception:
                pass
        info = _cache.get(name)
        if info is None:
            if t not in keep:
                unknown.append(t)
        elif name != t:
            changes.append({"from": t, "to": name})
        if name in seen:
            continue
        seen.add(name)
        rows.append((i, name, info[0] if info else None))

    def rank(r):
        i, name, cat = r
        if COUNT_TAG.match(name):
            return (0, i)
        return ({4: 1, 3: 2, 1: 3, 5: 5}.get(cat, 4), i)
    return [name for _, name, _ in sorted(rows, key=rank)], changes, unknown, True


# ---------------------------------------------------------------- description -> tags
TAGGER = (
    "You write prompts for an anime image model (Illustrious, SDXL) that was trained on Danbooru tags. Reply with "
    "ONLY a comma-separated list of Danbooru tags: no sentences, no notes, no numbering.\n"
    "- Use real Danbooru tag names in lowercase with underscores. Prefer common tags over rare ones.\n"
    "- Order: subject count (1girl, 2girls, 1boy, solo, no_humans); named characters exactly as Danbooru names them, "
    "with the series qualifier when Danbooru uses one (artoria_pendragon_(fate)), then the series (fate/grand_order); "
    "an artist only if asked; then appearance (hair length, hair colour, hairstyle, eye colour, body), clothing item "
    "by item with colours, expression, pose and action, props, setting and background, framing (portrait, "
    "upper_body, cowboy_shot, full_body, close-up, from_above, from_side, looking_at_viewer), lighting and colours, "
    "and a style or medium only if asked.\n"
    "- Split ideas into separate tags: 'a girl with long silver hair in a red kimono' -> 1girl, solo, long_hair, "
    "silver_hair, red_kimono, japanese_clothes.\n"
    "- Only things that can be seen. No abstract words, no quality tags (masterpiece and the like are added later), "
    "no weights or brackets.\n"
    "- 15 to 40 tags. Keep every specific thing the user asked for; fill in sensible details they left open.")
TAGGER_SFW = "\n- Keep the picture safe for work: no nudity or sexual content."
EXAMPLE_IN = "a cheerful girl with short pink hair reading a book in a cafe on a rainy evening, viewed from the side"
EXAMPLE_OUT = ("1girl, solo, short_hair, pink_hair, smile, open_mouth, sweater, reading, holding_book, open_book, "
               "sitting, chair, table, cup, coffee, cafe, indoors, window, rain, evening, warm_lighting, from_side, "
               "upper_body")


def tagify(description, llm, keep=(), sfw=True, check=True):
    """Returns {prompt, tags, changes, unknown, checked}. llm(messages, max_tokens) -> text."""
    description = str(description or "").strip()[:3000]
    if not description:
        raise ImageError("The description is empty.")
    sys_p = TAGGER + (TAGGER_SFW if sfw else "")
    keep = [k for k in split_tags(",".join(str(k) for k in keep or []))][:20]
    user = description + (f"\n\nInclude these tags as given: {', '.join(keep)}" if keep else "")
    text = llm([{"role": "system", "content": sys_p},
                {"role": "user", "content": EXAMPLE_IN}, {"role": "assistant", "content": EXAMPLE_OUT},
                {"role": "user", "content": user}], 500)
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"^\s*(?:tags|prompt)\s*:\s*", "", text.strip(), flags=re.I)
    tags = [t for t in split_tags(text) if t not in QUALITY][:60]
    for k in keep:
        if k not in tags:
            tags.append(k)
    if not tags:
        raise ImageError("Couldn't turn that description into tags. Try describing the picture in more detail.")
    changes, unknown, checked = [], [], False
    if check:
        tags, changes, unknown, checked = check_tags(tags, keep)
    return {"prompt": ", ".join(tag_text(t) for t in tags), "tags": tags, "changes": changes,
            "unknown": unknown, "checked": checked}


# ---------------------------------------------------------------- settings helpers
def _installed(acct):
    return {l["name"]: l for l in imagegen.list_loras(acct)}


def _match_lora(name, installed):
    """An installed LoRA's file name from what the model wrote (with or without .safetensors, any case, or its title)."""
    n = str(name or "").strip()
    if not n:
        return None
    cands = [n, n + ".safetensors"]
    for c in cands:
        if c in installed:
            return c
    low = n.lower().removesuffix(".safetensors")
    for k, l in installed.items():
        if k.lower().removesuffix(".safetensors") == low or (l.get("title") or "").lower() == low:
            return k
    return None


def _loras(items, installed):
    if not isinstance(items, list):
        raise ImageError("loras must be a list of {name, weight}.")
    out = []
    for it in items[:6]:
        if isinstance(it, str):
            it = {"name": it}
        if not isinstance(it, dict):
            continue
        k = _match_lora(it.get("name"), installed)
        if not k:
            have = ", ".join(n[:-12] for n in installed) or "none"
            raise ImageError(f"The LoRA {it.get('name')!r} isn't installed. Installed: {have}.")
        if any(x["name"] == k for x in out):
            continue
        dw = imagegen._num(installed[k].get("weight", 1.0), -2.0, 2.0, 1.0)   # the LoRA's own suggested weight
        out.append({"name": k, "weight": round(imagegen._num(it.get("weight", dw), -2.0, 2.0, dw), 2)})
    return out


def _current(settings, installed, model_id=None):
    """The account's settings for its current model (or model_id), LoRAs limited to ones that fit it."""
    cur = imagegen.model_settings(settings.get("image"), model_id)
    fam = (imagegen.get_model(cur["model"]) or {}).get("loras")
    cur["loras"] = [l for l in cur.get("loras") or [] if isinstance(l, dict) and l.get("name") in installed
                    and installed[l["name"]].get("family") == fam]
    return cur


def _sized(w, h, orientation, model_id=None):
    m = imagegen.get_model(model_id) or imagegen.get_model(imagegen.LEGACY_MODEL) or {"sizes": imagegen.SDXL_SIZES}
    return imagegen.sized(m, w, h, orientation)


def _queue_seconds(acct):
    """Rough seconds of work queued ahead (all accounts), from the service's running step estimates."""
    svc = imagegen.SERVICE
    with svc.cond:
        return sum(svc.job_seconds(j.params, j.step if j.status == "running" else 0)
                   for j in svc.jobs if j.status in ("queued", "running"))


def _mins(s):
    return "under a minute" if s < 60 else f"about {round(s / 60)} min"


# ---------------------------------------------------------------- tools
def run_tool(name, args, owner, settings, put_settings=None, llm=None, unfiltered=False, web=True,
             should_stop=None, emit=None, links=None):
    """Returns (text_for_model, ui_info). put_settings(patch) saves the account's settings;
    llm(messages, max_tokens) -> text runs a short model call."""
    acct = (owner or "local").strip().lower()
    settings = settings or {}
    try:
        if name == "danbooru_prompt":
            if llm is None:
                raise ImageError("Prompt writing isn't available here.")
            if emit:
                emit({"phase": "writing"})
            r = tagify(args.get("description"), llm, keep=args.get("keep_tags") or (), sfw=not unfiltered, check=web)
            return _prompt_text(r), {"ok": True, "prompt": r["prompt"], "changes": r["changes"],
                                     "unknown": r["unknown"], "checked": r["checked"],
                                     "summary": f"{len(r['tags'])} tags" + (" · checked" if r["checked"] else "")}
        if name == "queue_images":
            return _queue(acct, args, settings, llm, unfiltered, web, emit, should_stop, links)
        if name == "image_queue":
            return _image_queue(acct, args)
        if name == "image_settings":
            return _image_settings(acct, args, settings, put_settings)
        if name == "remove_lora":
            installed = _installed(acct)
            k = _match_lora(args.get("name"), installed)
            if not k:
                raise ImageError(f"No installed LoRA called {args.get('name')!r}.")
            imagegen.delete_lora(acct, k)
            img = dict(settings.get("image") or {})
            ui = {"ok": True, "summary": f"removed {k[:-12]}"}
            if any(isinstance(l, dict) and l.get("name") == k for l in img.get("loras") or []):
                img["loras"] = [l for l in img["loras"] if not (isinstance(l, dict) and l.get("name") == k)]
                if put_settings:
                    put_settings({"image": img})
                ui["image_settings"] = img
            return f"Removed the LoRA {k[:-12]}.", ui
        raise ImageError(f"unknown tool {name}")
    except ImageError as e:
        return f"Error: {e}", {"ok": False, "error": str(e)}
    except Exception as e:
        return f"Error: {type(e).__name__}: {e}", {"ok": False, "error": type(e).__name__}


def _prompt_text(r):
    text = f"Prompt: {r['prompt']}"
    if r["changes"]:
        text += "\nCorrected to Danbooru's names: " + "; ".join(f"{c['from']} -> {c['to']}" for c in r["changes"])
    if r["unknown"]:
        text += ("\nNot Danbooru tags (kept; the model may not know them): " + ", ".join(r["unknown"]))
    if not r["checked"]:
        text += "\n(Not checked against Danbooru: internet is off or Danbooru didn't answer.)"
    else:
        text += ("\nThe user sees this prompt in a card with Copy and Use in Image mode buttons, so don't write it "
                 "out again. Tag names above are Danbooru's own: if you change the prompt, keep them as they are.")
    return text


def _queue(acct, args, settings, llm, unfiltered, web, emit, should_stop=None, links=None):
    tasks = args.get("tasks")
    if isinstance(tasks, dict):
        tasks = [tasks]
    if not isinstance(tasks, list) or not tasks:
        raise ImageError("Give at least one task.")
    if len(tasks) > MAX_TASKS:
        raise ImageError(f"At most {MAX_TASKS} tasks at a time.")
    installed = _installed(acct)
    base = _current(settings, installed)
    natural = (imagegen.get_model(base["model"]) or {}).get("prompt") == "natural"
    plans, total = [], 0
    for n, t in enumerate(tasks, 1):
        if not isinstance(t, dict):
            raise ImageError(f"Task {n} isn't an object.")
        count = int(imagegen._num(t.get("count", 1), 1, 8, 1, int))
        total += count
        if total > MAX_IMAGES:
            raise ImageError(f"At most {MAX_IMAGES} images per call; queue the rest after these.")
        named = isinstance(t.get("loras"), list)       # LoRAs picked for this task, not the user's defaults
        if named:   # Civitai ones are downloaded first, the chat step showing which and how far along
            items = imagegen.fetch_tool_loras(acct, t["loras"], (imagegen.get_model(base["model"]) or {}).get("loras"),
                                              links, web, emit, should_stop)
            if items is None:
                return "Stopped before anything was queued.", {"ok": False, "error": "cancelled"}
            installed = _installed(acct)      # a download may have just added one
        loras = _loras(items, installed) if named else base["loras"]
        prompt, note = str(t.get("prompt") or "").strip(), None
        if prompt and named:
            prompt = imagegen.with_trigger_words(prompt, items, acct)
        if not prompt:
            if not str(t.get("description") or "").strip():
                raise ImageError(f"Task {n} needs a prompt or a description.")
        if not prompt and natural:     # this model reads plain language: the description is the prompt
            prompt = str(t["description"]).strip()
        elif not prompt:
            if llm is None:
                raise ImageError("Give each task a prompt of tags.")
            if emit:
                emit({"phase": "writing", "task": n})
            trig = [installed[l["name"]]["trigger_words"][0] for l in loras
                    if named and l["weight"] > 0 and installed[l["name"]].get("trigger_words")]
            r = tagify(t["description"], llm, keep=trig, sfw=not unfiltered, check=web)
            prompt, note = r["prompt"], r
        w, h = _sized(base["width"], base["height"], t.get("orientation"), base["model"])
        p = {"prompt": prompt, "characters": t.get("characters"), "width": w, "height": h, "loras": loras, "seed": t.get("seed", -1),
             "negative": ",".join(x for x in (base["negative"], str(t.get("negative_prompt") or "")) if x.strip()),
             "sfw": False if unfiltered else base["sfw"]}
        if t.get("steps") is not None:
            p["steps"] = t["steps"]
        plans.append((imagegen.normalize(p, base, acct), count, note))
    ahead = _queue_seconds(acct)
    jobs, lines = [], []
    for n, (params, count, note) in enumerate(plans, 1):
        js = imagegen.SERVICE.submit(acct, params, source="chat", count=count)
        jobs += [{"id": j.id, "task": n, "w": params["width"], "h": params["height"], "seed": j.params["seed"]}
                 for j in js]
        lines.append(f"Task {n}: {count} image{'s' if count > 1 else ''}, {params['width']}×{params['height']}, "
                     f"seed {params['seed']}{'+' if count > 1 else ''}, prompt: {imagegen.final_prompts(params)[0]}"
                     + (" [regional conditioning]" if params["regional"] else " [character prompts combined without regional conditioning]"
                        if imagegen.regional_wanted(params) else "")
                     + (f" (LoRAs: {', '.join(l['name'][:-12] + ' ' + str(l['weight']) for l in params['loras'])})"
                        if params["loras"] else "")
                     + (f" [tags written from the description; not on Danbooru: {', '.join(note['unknown'])}]"
                        if note and note["unknown"] else ""))
    svc = imagegen.SERVICE
    own = sum(svc.job_seconds(p) * c for p, c, _ in plans)
    text = (f"Queued {len(jobs)} image{'s' if len(jobs) > 1 else ''} (job ids {', '.join(j['id'] for j in jobs)}). "
            f"They render one at a time and show up in this chat and in Image mode's gallery as they finish: "
            f"{_mins(ahead + own)} in all" + (f", after {_mins(ahead)} of work already queued" if ahead > 30 else "")
            + ".\n" + "\n".join(lines))
    labels = []
    for params, _, _ in plans:
        labels += [l for l in imagegen.lora_labels(params["loras"], acct) if l not in labels]
    return text, {"ok": True, "jobs": jobs, "loras": labels,
                  "summary": f"{len(jobs)} image{'s' if len(jobs) > 1 else ''} queued"}


def _image_queue(acct, args):
    action = args.get("action") or "status"
    svc = imagegen.SERVICE
    if action == "cancel":
        ids = args.get("jobs") or []
        if not isinstance(ids, list) or not ids:
            raise ImageError("Name the job ids to cancel, or [\"all\"].")
        with svc.cond:
            mine = [j for j in svc.jobs if j.owner == acct and j.status in ("queued", "running")]
        pick = mine if "all" in ids else [j for j in mine if j.id in ids]
        for j in pick:
            svc._cancel(j)
        missing = [i for i in ids if i != "all" and i not in {j.id for j in pick}]
        text = f"Cancelled {len(pick)} image{'s' if len(pick) != 1 else ''}."
        if missing:
            text += f" Not waiting or rendering (finished, already cancelled or unknown): {', '.join(missing)}."
        return text, {"ok": True, "summary": f"cancelled {len(pick)}"}
    snap = svc.snapshot(acct)
    rows = []
    for j in snap["jobs"]:
        r = {"id": j["id"], "status": j["status"], "from": j["source"], "prompt": j["prompt"][:120]}
        if j["status"] == "queued":
            r["position"] = j["position"]
        if j["status"] == "running":
            r["step"] = f"{j['step']}/{j['steps']}"
        if j.get("image"):
            r["image_id"] = j["image"]["id"]
        if j.get("error"):
            r["error"] = j["error"]
        rows.append(r)
    waiting = sum(1 for j in snap["jobs"] if j["status"] in ("queued", "running"))
    text = json.dumps({"jobs": rows, "other_accounts_ahead": snap["others"],
                       "work_left": _mins(_queue_seconds(acct)) if waiting else "none"}, ensure_ascii=False)
    return text, {"ok": True, "summary": f"{waiting} waiting or rendering" if waiting else "queue empty"}


def _image_settings(acct, args, settings, put_settings):
    installed = _installed(acct)
    img = dict(settings.get("image") or {})
    cur = _current(settings, installed)
    changes = args.get("set")
    changed = []
    if changes:
        if not isinstance(changes, dict):
            raise ImageError("set must be an object of fields to change.")
        if put_settings is None:
            raise ImageError("Settings can't be changed here.")
        if changes.get("model"):
            mid = _match_model(changes["model"])
            if mid != cur["model"]:
                img = imagegen.switch_model(img, mid)
                changed.append("model")
                cur = _current({"image": img}, installed)
        m = imagegen.get_model(cur["model"])
        new = dict(cur)
        samplers, schedulers = imagegen.sampler_options()
        samplers = m.get("samplers") or samplers
        if changes.get("orientation"):
            new["width"], new["height"] = _sized(new["width"], new["height"], changes["orientation"], m["id"])
        for k in ("width", "height"):
            if changes.get(k) is not None:
                v = int(imagegen._num(changes[k], 512, 2048, new[k], int))
                new[k] = v // 64 * 64
        max_px = m.get("max_pixels", imagegen.MAX_PIXELS)
        if new["width"] * new["height"] > max_px:
            raise ImageError(f"{new['width']}×{new['height']} is too large; keep it at or under about "
                             f"{max_px / 1e6:.1f} megapixels.")
        if changes.get("steps") is not None:
            new["steps"] = int(imagegen._num(changes["steps"], 1, m.get("max_steps", 60), new["steps"], int))
        if changes.get("cfg") is not None:
            new["cfg"] = round(imagegen._num(changes["cfg"], 1.0, m.get("max_cfg", 15.0), new["cfg"]), 2)
        if changes.get("sampler") is not None:
            if changes["sampler"] not in samplers:
                raise ImageError(f"Unknown sampler. Choose from: {', '.join(samplers)}.")
            new["sampler"] = changes["sampler"]
        if changes.get("scheduler") is not None and m["kind"] not in imagegen.DISTILLED_KINDS:
            if changes["scheduler"] not in schedulers:
                raise ImageError(f"Unknown scheduler. Choose from: {', '.join(schedulers)}.")
            new["scheduler"] = changes["scheduler"]
        if changes.get("negative") is not None:
            new["negative"] = str(changes["negative"]).strip()[:2000]
        if changes.get("quality_tags") is not None:
            new["quality_tags"] = bool(changes["quality_tags"])
        if changes.get("loras") is not None:
            new["loras"] = _loras(changes["loras"], installed)
            wrong = [l["name"][:-12] for l in new["loras"] if installed[l["name"]].get("family") != m.get("loras")]
            if wrong:
                raise ImageError(f"Not for {imagegen.model_label(m)}: {', '.join(wrong)}. Its LoRAs must be "
                                 f"{(imagegen.LORA_FAMILIES.get(m.get('loras')) or {}).get('label', '')} LoRAs.")
        img.update({k: new[k] for k in SETTABLE})   # keeps Image mode's own keys (prompt, count, seed choice)
        img["model"] = m["id"]
        put_settings({"image": img})
        changed += [k for k in SETTABLE if new[k] != cur[k]]
        cur = new
    m = imagegen.get_model(cur["model"])
    out = {"model": cur["model"], "model_name": imagegen.model_label(m),
           "prompt_style": "plain sentences" if m.get("prompt") == "natural" else "Danbooru tags"}
    out.update({k: cur[k] for k in SETTABLE})
    out["loras"] = [{"name": l["name"][:-12], "weight": l["weight"],
                     "trigger_words": installed[l["name"]].get("trigger_words", [])[:6]} for l in cur["loras"]]
    out["installed_loras"] = [{"name": k[:-12], "title": l.get("title"), "base_model": l.get("base_model"),
                               "suggested_weight": l.get("weight", 1.0),
                               "trigger_words": (l.get("trigger_words") or [])[:6]}
                              for k, l in installed.items() if l.get("family") == m.get("loras")]
    out["size_presets"] = [f"{n} {w}×{h}" for n, w, h in m["sizes"]]
    out["models"] = [{"id": k, "name": imagegen.model_label(x), "about": x.get("about", "")}
                     for k, x in imagegen.models().items()]
    if not changes:
        samplers, schedulers = imagegen.sampler_options()
        out["samplers"] = m.get("samplers") or samplers
        if m["kind"] not in imagegen.DISTILLED_KINDS:
            out["schedulers"] = schedulers
        return json.dumps(out, ensure_ascii=False), {"ok": True, "summary": _settings_line(cur)}
    text = (f"Saved: {', '.join(changed)} changed. " if changed
            else "Already set that way (an earlier change in this chat may have done it); nothing to change. ") \
        + "Current settings: " + json.dumps(out, ensure_ascii=False)
    ui = {"ok": True, "summary": ("Changed " + ", ".join(changed)) if changed else "no change",
          "image_settings": img}
    return text, ui


def _match_model(name):
    """An installed model's id from an id, a name or 'name version' as the model wrote it."""
    ms = imagegen.models()
    n = str(name or "").strip().lower()
    if n in ms:
        return n
    for k, m in ms.items():
        label = imagegen.model_label(m).lower()
        if n in (label, m["name"].lower(), label.replace(" ", "-")) or (len(n) > 3 and n in label):
            return k
    raise ImageError(f"No image model called {name!r}. Installed: "
                     + "; ".join(f"{k} ({imagegen.model_label(m)})" for k, m in ms.items()) + ".")


def _settings_line(s):
    m = imagegen.get_model(s.get("model")) or {"name": "", "version": ""}
    line = f"{imagegen.model_label(m)} · {s['width']}×{s['height']} · {s['steps']} steps · CFG {s['cfg']}"
    if s["loras"]:
        line += " · " + ", ".join(f"{l['name'][:-12]} {l['weight']}" for l in s["loras"])
    return line


# ---------------------------------------------------------------- HTTP: which picture a queued job became
JOB_ID = re.compile(r"^r[A-Za-z0-9_-]{8,40}$")
SCAN_NEWEST = 600


def images_for_jobs(owner, ids):
    """{job id: {id, w, h} or None} from the newest gallery entries (chat tiles outlive the queue's memory)."""
    want = {i for i in ids if JOB_ID.match(i)}
    out = {i: None for i in want}
    if not want:
        return out
    d = imagegen._owner_dir(owner)
    names = sorted((n for n in os.listdir(d) if n.endswith(".json")), reverse=True)[:SCAN_NEWEST]
    for n in names:
        try:
            with open(os.path.join(d, n)) as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        if m.get("job") in want and out[m["job"]] is None:
            out[m["job"]] = {"id": m["id"], "w": m.get("width"), "h": m.get("height")}
            if all(out.values()):
                break
    return out


def handle(h, method, path, query, owner):
    """GET /api/image/job-images?ids=r..,r.. -> {"images": {job id: {id, w, h} | null}}"""
    if method != "GET" or path != "/api/image/job-images":
        return False
    ids = ",".join(query.get("ids") or []).split(",")[:40]
    h._json(200, {"images": images_for_jobs(owner, ids)})
    return True
