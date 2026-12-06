"""Pure setup planner and memory-fit calculator for Frith.

Turns `(probe, choices, catalog)` into:
  - memory pool layout and quant fit ratings (`fit_layout`, `recommend_quant`)
  - validated Express one-click defaults (`express_choices`)
  - an ordered, idempotent action plan (`build_plan`) that `setup_apply.py` runs

Standard library only; no network calls or filesystem writes.
"""
import copy
import urllib.parse


def check_allowed_url(url, catalog):
    """Ensure a download URL uses HTTPS and points to an allowlisted host."""
    parts = urllib.parse.urlsplit(str(url or ""))
    if parts.scheme != "https" or not parts.hostname:
        return False
    host = parts.hostname.lower().rstrip(".")
    allowed = [h.lower().rstrip(".") for h in (catalog or {}).get("allowed_hosts") or []]
    return any(host == a or host.endswith("." + a) for a in allowed)


def _find_model(model_id, choices, catalog):
    if model_id == "custom":
        custom = choices.get("customModel") or {}
        return {
            "id": custom.get("id") or "custom-model",
            "name": custom.get("name") or custom.get("repo") or "Custom model",
            "display_name": custom.get("display_name") or custom.get("name") or "Custom model",
            "repo": custom.get("repo") or "",
            "fallback_repos": [],
            "params": float(custom.get("params") or 8.0),
            "moe": bool(custom.get("moe")),
            "vision": bool(custom.get("vision")),
            "lora": False,
            "kvKB": float(custom.get("kvKB") or 64),
            "files": custom.get("files") or {},
        }
    models = catalog.get("chat_models") or []
    return next((m for m in models if m["id"] == model_id), models[0])


def _image_variant(im, accel):
    return (im.get("variants") or {}).get(accel)


def selected_images(probe, choices, catalog):
    if not choices.get("wantImages"):
        return []
    wanted = set(choices.get("images") or [])
    accel = probe.get("accel", "cpu")
    out = []
    for im in catalog.get("image_models") or []:
        if im["id"] in wanted and _image_variant(im, accel):
            out.append(im)
    return out


def llm_parts(model, quant, ctx, parallel, vision, lora, catalog):
    quants = catalog.get("quants") or []
    q_info = next((x for x in quants if x["q"] == quant), quants[3] if len(quants) > 3 else {"bpw": 4.85})
    custom_files = model.get("files") or {}
    if quant in custom_files and custom_files[quant].get("gb"):
        file_gb = float(custom_files[quant]["gb"])
    else:
        file_gb = float(model["params"]) * float(q_info["bpw"]) / 8.0
    w = file_gb
    if vision and model.get("vision"):
        w += 0.9
    if lora and model.get("lora"):
        w += 0.35
    ctx_gb = float(ctx) * float(parallel) * float(model.get("kvKB", 64)) / 1024.0 + 1.2
    return {"w": round(w, 2), "file": round(file_gb, 2), "ctx": round(ctx_gb, 2)}


def fit_layout(probe, choices, catalog, quant=None, with_images=True):
    """Place chat model, KV cache, and optional image model peak into the machine's memory pools."""
    pools = []
    for p in probe.get("pools") or [{"id": "ram", "label": "System RAM", "gb": 16.0, "sys": 4.0}]:
        sys_gb = float(p.get("sys", 4.0))
        pools.append({"id": p["id"], "label": p["label"], "gb": float(p["gb"]), "sys": sys_gb,
                      "segs": [{"k": "sys", "gb": sys_gb}], "used": sys_gb})

    def add(pool, kind, gb):
        if pool is not None and gb > 0:
            pool["segs"].append({"k": kind, "gb": round(gb, 2)})
            pool["used"] = round(pool["used"] + gb, 2)

    gpu = next((p for p in pools if p["id"] == "vram"), None)
    ram = next((p for p in pools if p["id"] == "ram"), None)
    main = next((p for p in pools if p["id"] == "main"), None) or (ram if not gpu else None)

    backend = choices.get("backend", "managed")
    mode = "ok"
    img_where = None
    q = quant or choices.get("quant") or "Q4_K_M"

    if backend == "managed":
        model = _find_model(choices.get("model", "qwen4-35b-a3b"), choices, catalog)
        parts = llm_parts(
            model, q,
            int(choices.get("ctx", 64)),
            int(choices.get("parallel", 2)),
            bool(choices.get("vision", True)),
            bool(choices.get("lora", False)),
            catalog,
        )
        w, ctx_gb = parts["w"], parts["ctx"]
        if main:
            add(main, "weights", w)
            add(main, "kv", ctx_gb)
        elif w + ctx_gb <= gpu["gb"] - gpu["sys"]:
            add(gpu, "weights", w)
            add(gpu, "kv", ctx_gb)
        else:
            on_gpu = w * 0.12 if model.get("moe") else max(0.0, gpu["gb"] - gpu["sys"] - ctx_gb - 1.0)
            add(gpu, "weights", on_gpu)
            add(gpu, "kv", ctx_gb)
            add(ram, "weights", max(0.0, w - on_gpu))
            mode = "offload" if model.get("moe") else "slow"
    elif backend == "ollama":
        tag = choices.get("ollamaTag", "")
        tags = probe.get("ollamaTags") or []
        t = next((x for x in tags if x["tag"] == tag), tags[0] if tags else {"gb": 8.0})
        target = main or gpu or ram
        add(target, "weights", float(t.get("gb") or 8.0))
        add(target, "kv", 2.5)

    imgs = selected_images(probe, choices, catalog) if with_images else []
    accel = probe.get("accel", "cpu")
    peak = max((float(_image_variant(im, accel)["peak"]) for im in imgs), default=0.0)
    if peak > 0:
        if main:
            add(main, "img", peak)
        elif gpu and gpu["gb"] - gpu["used"] >= peak:
            add(gpu, "img", peak)
            img_where = "gpu"
        elif ram:
            add(ram, "img", peak)
            img_where = "ram"

    for p in pools:
        p["free"] = round(p["gb"] - p["used"], 2)
        if p["free"] < 0:
            p["state"] = "no"
        elif p["free"] < max(1.5, p["gb"] * 0.1):
            p["state"] = "tight"
        else:
            p["state"] = "ok"

    return {"pools": pools, "mode": mode, "imgWhere": img_where}


def fit_of_quant(probe, choices, catalog, quant):
    shared = not any(p["id"] == "vram" for p in probe.get("pools") or [])
    lay = fit_layout(probe, choices, catalog, quant=quant, with_images=shared)
    if any(p["state"] == "no" for p in lay["pools"]):
        return "no"
    if lay["mode"] != "ok":
        return lay["mode"]
    return "tight" if any(p["state"] == "tight" for p in lay["pools"]) else "ok"


def recommend_quant(probe, choices, catalog):
    quants = [x["q"] for x in (catalog.get("quants") or [])]
    if not quants:
        return "Q4_K_M"
    st = {q: fit_of_quant(probe, choices, catalog, q) for q in quants}
    good = quants[:4]
    low = quants[4:]
    for q in good:
        if st[q] == "ok":
            return q
    for q in good:
        if st[q] == "tight":
            return q
    for q in ("Q5_K_M", "Q4_K_M"):
        if st.get(q) == "offload":
            return q
    for q in low:
        if st[q] in ("ok", "tight"):
            return q
    for q in reversed(good):
        if st[q] != "no":
            return q
    return quants[-1]


def express_choices(probe, catalog, use_ollama=False):
    """Build a zero-blocker one-click Express Setup configuration for beginners.

    Always picks local access, built-in web search, autostart enabled, and either:
      - Ollama (if requested and Ollama already has a model pulled -> instant 0 GB install), or
      - managed llama.cpp + the best chat model & quant that fits comfortably on this computer.
    Images are left off in Express so beginners never hit license-gate or 20+ GB surprise waits;
    they can always enable Images or Code mode in Customize or later via `frith setup`.
    """
    defaults = probe.get("defaults") or {}
    ollama_tags = probe.get("ollamaTags") or []
    model_id = defaults.get("model", "qwen3-8b")
    ctx = int(defaults.get("ctx", 32))
    parallel = int(defaults.get("parallel", 1))
    model = _find_model(model_id, {}, catalog)

    choices = {
        "access": "local",
        "backend": "ollama" if (use_ollama and ollama_tags) else "managed",
        "model": model_id,
        "quant": None,
        "ctx": ctx,
        "parallel": parallel,
        "vision": bool(model.get("vision")),
        "lora": False,
        "ollamaTag": ollama_tags[0]["tag"] if ollama_tags else "",
        "serverUrl": "",
        "serverKey": "",
        "wantImages": False,
        "images": [],
        "dt": "existing" if probe.get("has", {}).get("drawthings") else "install",
        "dtPath": probe.get("details", {}).get("drawthings_bin", ""),
        "dtLoras": False,
        "comfy": defaults.get("comfy", "install"),
        "comfyDir": probe.get("details", {}).get("comfy_dir", ""),
        "comfyUrl": "",
        "hfToken": "",
        "licenses": [],
        "code": False,
        "search": "builtin",
        "braveKey": "",
        "searxUrl": "",
        "api": False,
        "autostart": True,
        "cfDomain": "",
        "cfAud": "",
        "cfAdmin": "",
    }
    if choices["backend"] == "managed":
        choices["quant"] = recommend_quant(probe, choices, catalog)
        # If even the smallest quant doesn't fit on a tiny machine, step down to Qwen3 4B automatically.
        if fit_of_quant(probe, choices, catalog, choices["quant"]) == "no":
            choices["model"] = "qwen3-4b"
            choices["ctx"] = 16
            choices["parallel"] = 1
            choices["vision"] = False
            choices["quant"] = recommend_quant(probe, choices, catalog)
    return choices


def validate_choices(probe, choices, catalog):
    """Return a user-friendly error message if choices are incomplete or invalid, else empty string."""
    access = choices.get("access", "local")
    if access == "cloudflare":
        if not (choices.get("cfDomain") or "").strip() or "." not in choices.get("cfDomain", ""):
            return "Enter your Cloudflare Access team domain."
        if len((choices.get("cfAud") or "").strip()) < 8:
            return "Enter your Cloudflare Access application AUD tag."
    elif access == "tailscale":
        if not probe.get("has", {}).get("tailscale"):
            return "Install and sign in to Tailscale, then click Check again."

    backend = choices.get("backend", "managed")
    if backend == "server":
        url = (choices.get("serverUrl") or "").strip()
        if not url.startswith(("http://", "https://")):
            return "Enter your model server's address (starting with http:// or https://)."
    elif backend == "ollama":
        if not (choices.get("ollamaTag") or "").strip():
            return "Pick an Ollama model."
    else:
        q = choices.get("quant") or recommend_quant(probe, choices, catalog)
        if fit_of_quant(probe, choices, catalog, q) == "no":
            return "That quantization doesn't fit in memory. Pick a smaller one or reduce context."
        if choices.get("model") == "custom":
            repo = ((choices.get("customModel") or {}).get("repo") or "").strip()
            if "/" not in repo:
                return "Enter a Hugging Face repository like owner/model-gguf."

    imgs = selected_images(probe, choices, catalog)
    if choices.get("wantImages"):
        if not imgs:
            return "Pick at least one image model, or choose Not now."
        accepted = set(choices.get("licenses") or [])
        missing_lic = [im["name"] for im in imgs if im.get("license") and im["id"] not in accepted]
        if missing_lic:
            return f"Accept the license for {' and '.join(missing_lic)}, or untick it."
        accel = probe.get("accel", "cpu")
        needs_hf = [im for im in imgs if im.get("gated") and _image_variant(im, accel)["engine"] != "drawthings"]
        if needs_hf and len((choices.get("hfToken") or "").strip()) < 8:
            return "Paste a Hugging Face token for the gated image models."
        uses_comfy = any(_image_variant(im, accel)["engine"] == "comfy" for im in imgs)
        if uses_comfy:
            cmode = choices.get("comfy", "")
            if not cmode:
                return "Choose where ComfyUI runs."
            if cmode == "folder" and not (choices.get("comfyDir") or "").strip():
                return "Enter your ComfyUI folder."
            if cmode == "url" and not (choices.get("comfyUrl") or "").startswith(("http://", "https://")):
                return "Enter ComfyUI's address."
        uses_dt = any(_image_variant(im, accel)["engine"] == "drawthings" for im in imgs)
        if uses_dt and choices.get("dt") == "path" and not (choices.get("dtPath") or "").strip():
            return "Enter the path to draw-things-cli."

    search = choices.get("search", "builtin")
    if search == "brave" and len((choices.get("braveKey") or "").strip()) < 8:
        return "Paste your Brave Search API key, or choose Built-in search."
    if search == "searxng" and not probe.get("has", {}).get("docker"):
        if not (choices.get("searxUrl") or "").startswith(("http://", "https://")):
            return "Install Docker or enter your SearXNG address."

    return ""


def build_plan(probe, choices, catalog):
    """Turn `(probe, choices, catalog)` into an ordered list of install actions + summary."""
    c = copy.deepcopy(choices)
    accel = probe.get("accel", "cpu")
    os_kind = probe.get("osKind", "linux")
    has = probe.get("has") or {}
    actions = []

    backend = c.get("backend", "managed")
    if backend == "managed":
        model = _find_model(c.get("model", "qwen4-35b-a3b"), c, catalog)
        quant = c.get("quant") or recommend_quant(probe, c, catalog)
        c["quant"] = quant
        ctx = int(c.get("ctx", 64))
        parallel = int(c.get("parallel", 2))
        vision = bool(c.get("vision", True)) and bool(model.get("vision"))
        lora = bool(c.get("lora", False)) and bool(model.get("lora"))
        parts = llm_parts(model, quant, ctx, parallel, vision, lora, catalog)
        llama_info = probe.get("llama") or {"build": probe.get("llamaTarget", "cpu"), "mb": 35}
        lay = fit_layout(probe, c, catalog, quant=quant, with_images=False)
        n_cpu_moe = 12 if lay["mode"] == "offload" else 0
        ngl = 0 if accel == "cpu" else (30 if lay["mode"] == "slow" else 999)

        actions.append({
            "id": "llama",
            "kind": "llama_download",
            "what": "Download llama.cpp",
            "detail": f"{llama_info['build']} build from ggml-org/llama.cpp",
            "gb": round(float(llama_info["mb"]) / 1024.0, 3),
            "params": {"target": probe.get("llamaTarget", "linux-cpu")},
        })
        actions.append({
            "id": "model",
            "kind": "model_download",
            "what": f"Download {model['name']}, {quant}",
            "detail": f"From {model['repo']} on Hugging Face",
            "gb": parts["file"],
            "params": {
                "model_id": model["id"],
                "repo": model["repo"],
                "fallback_repos": model.get("fallback_repos") or [],
                "quant": quant,
                "hf_token": c.get("hfToken", ""),
            },
        })
        if vision:
            actions.append({
                "id": "mmproj",
                "kind": "mmproj_download",
                "what": "Download the image reader",
                "detail": "mmproj GGUF, lets the model see pictures you upload",
                "gb": 0.9,
                "params": {
                    "model_id": model["id"],
                    "repo": model["repo"],
                    "fallback_repos": model.get("fallback_repos") or [],
                    "hf_token": c.get("hfToken", ""),
                },
            })
        if lora:
            actions.append({
                "id": "lora",
                "kind": "lora_download",
                "what": "Download the Unfiltered adapter",
                "detail": "Loaded switched off; profiles turn it on per chat",
                "gb": 0.35,
                "params": {"model_id": model["id"], "repo": model["repo"]},
            })
        actions.append({
            "id": "key",
            "kind": "api_key",
            "what": "Create a local model key",
            "detail": "Generated on this computer and kept in ~/.config/frith/api-key",
            "gb": 0.0,
            "params": {"mode": "generate"},
        })
        model_id = model["id"]
        model_name = model.get("display_name") or model["name"]
        upstream = "http://127.0.0.1:8080"
        llama_run = {"ctx": ctx * 1024, "parallel": parallel, "ngl": ngl, "n_cpu_moe": n_cpu_moe, "vision": vision, "lora": lora}
    elif backend == "ollama":
        tag = c.get("ollamaTag") or ((probe.get("ollamaTags") or [{}])[0].get("tag") or "qwen3:8b")
        actions.append({
            "id": "ollama",
            "kind": "verify_upstream",
            "what": "Connect to Ollama",
            "detail": f"Model {tag} on http://127.0.0.1:11434",
            "gb": 0.0,
            "params": {"url": "http://127.0.0.1:11434", "api_key": ""},
        })
        actions.append({
            "id": "key",
            "kind": "api_key",
            "what": "Save local key file",
            "detail": "Placeholder key for Ollama (stays on this computer)",
            "gb": 0.0,
            "params": {"mode": "value", "value": "ollama"},
        })
        model_id = tag
        model_name = tag
        upstream = "http://127.0.0.1:11434"
        llama_run = None
    else:
        url = (c.get("serverUrl") or "http://127.0.0.1:8080").rstrip("/")
        model_id = c.get("serverModel") or "default"
        model_name = c.get("serverModel") or "Local model"
        actions.append({
            "id": "server",
            "kind": "verify_upstream",
            "what": "Connect to your model server",
            "detail": url,
            "gb": 0.0,
            "params": {"url": url, "api_key": c.get("serverKey", "")},
        })
        actions.append({
            "id": "key",
            "kind": "api_key",
            "what": "Save model server key",
            "detail": "Stored in ~/.config/frith/api-key",
            "gb": 0.0,
            "params": {"mode": "value", "value": c.get("serverKey", "") or "none"},
        })
        upstream = url
        llama_run = None

    # Images
    imgs = selected_images(probe, c, catalog)
    dt_imgs = [im for im in imgs if _image_variant(im, accel)["engine"] == "drawthings"]
    comfy_imgs = [im for im in imgs if _image_variant(im, accel)["engine"] == "comfy"]

    if dt_imgs:
        dt_mode = c.get("dt", "existing" if has.get("drawthings") else "install")
        if dt_mode == "install":
            dt_cat = catalog.get("draw_things") or {}
            actions.append({
                "id": "dt",
                "kind": "drawthings_install",
                "what": "Install draw-things-cli",
                "detail": f"{dt_cat.get('version', 'v26.1128.0')} from GitHub releases into ~/.local/bin",
                "gb": round(float(dt_cat.get("mb", 280)) / 1024.0, 2),
                "params": {"version": dt_cat.get("version", "v26.1128.0")},
            })
        else:
            dt_path = c.get("dtPath") if dt_mode == "path" else (probe.get("details", {}).get("drawthings_bin") or "~/.local/bin/draw-things-cli")
            actions.append({
                "id": "dt",
                "kind": "noop",
                "what": "Use your draw-things-cli",
                "detail": dt_path,
                "gb": 0.0,
                "params": {"path": dt_path},
            })
        for im in dt_imgs:
            v = _image_variant(im, accel)
            if v.get("dt_manual"):
                actions.append({
                    "id": f"img-{im['id']}",
                    "kind": "noop",
                    "what": f"Note {im['name']} for Draw Things",
                    "detail": "Import the Civitai checkpoint once in the Draw Things app (epsilon prediction) or use ComfyUI",
                    "gb": 0.0,
                    "params": {"model": v.get("dt_model", "")},
                })
            else:
                actions.append({
                    "id": f"img-{im['id']}",
                    "kind": "drawthings_model",
                    "what": f"Download {im['name']}",
                    "detail": f"{v['label']}, via draw-things-cli models ensure",
                    "gb": float(v["dl"]),
                    "params": {"dt_model": v["dt_model"]},
                })

    if comfy_imgs:
        cmode = c.get("comfy", "existing" if has.get("comfy") else "install")
        if cmode == "install":
            actions.append({
                "id": "comfy",
                "kind": "comfy_install",
                "what": "Install ComfyUI",
                "detail": f"In ~/ComfyUI with its own Python environment and {probe.get('torch', 'PyTorch')}",
                "gb": round(float((catalog.get("comfyui") or {}).get("mb", 4600)) / 1024.0, 1),
                "params": {"accel": accel},
            })
        elif cmode == "existing":
            actions.append({
                "id": "comfy",
                "kind": "noop",
                "what": "Connect to your ComfyUI",
                "detail": "Port 8188, sharing ~/ComfyUI-Shared/models",
                "gb": 0.0,
                "params": {"url": "http://127.0.0.1:8188"},
            })
        elif cmode == "folder":
            actions.append({
                "id": "comfy",
                "kind": "comfy_link",
                "what": "Use your ComfyUI folder",
                "detail": f"{c.get('comfyDir', '~/ComfyUI')}: Frith shares its models folder",
                "gb": 0.0,
                "params": {"dir": c.get("comfyDir", "~/ComfyUI")},
            })
        else:
            actions.append({
                "id": "comfy",
                "kind": "noop",
                "what": "Connect to ComfyUI",
                "detail": c.get("comfyUrl", ""),
                "gb": 0.0,
                "params": {"url": c.get("comfyUrl", "")},
            })
        for im in comfy_imgs:
            v = _image_variant(im, accel)
            actions.append({
                "id": f"img-{im['id']}",
                "kind": "comfy_model_note",
                "what": f"Configure {im['name']} in ComfyUI",
                "detail": f"{v['label']} — ready in ~/ComfyUI-Shared/models",
                "gb": 0.0,
                "params": {"id": im["id"], "variant": v},
            })

    # Extras
    if c.get("code"):
        actions.append({
            "id": "code",
            "kind": "code_install",
            "what": "Install Qwen Code",
            "detail": "Into ~/.local/share/qwen-code (no global npm install), pointed at your model",
            "gb": round(float((catalog.get("qwen_code") or {}).get("mb", 250)) / 1024.0, 2),
            "params": {"model_id": model_id, "upstream": upstream},
        })

    if c.get("search") == "searxng" and has.get("docker") and not (c.get("searxUrl") or "").strip():
        actions.append({
            "id": "searx",
            "kind": "searxng_docker",
            "what": "Run SearXNG in Docker",
            "detail": "Port 8888 on 127.0.0.1, JSON results enabled",
            "gb": 0.2,
            "params": {"port": 8888},
        })

    if c.get("api"):
        actions.append({
            "id": "api",
            "kind": "noop",
            "what": "Turn on the model API proxy",
            "detail": "Port 8081, with per-account keys from Settings",
            "gb": 0.0,
            "params": {"port": 8081},
        })

    access = c.get("access", "local")
    if access == "tailscale":
        ts_dns = probe.get("tailscaleDns") or f"{probe.get('host', 'frith')}.tailnet.ts.net"
        actions.append({
            "id": "ts",
            "kind": "tailscale_serve",
            "what": "Turn on tailscale serve",
            "detail": f"HTTPS at https://{ts_dns}",
            "gb": 0.0,
            "params": {"port": 8090},
        })
        access_url = f"https://{ts_dns}"
    elif access == "cloudflare":
        actions.append({
            "id": "cf",
            "kind": "noop",
            "what": "Enable Cloudflare Access verification",
            "detail": c.get("cfDomain", ""),
            "gb": 0.0,
            "params": {"domain": c.get("cfDomain", ""), "aud": c.get("cfAud", "")},
        })
        access_url = "http://127.0.0.1:8090"
    else:
        access_url = "http://127.0.0.1:8090"

    actions.append({
        "id": "save",
        "kind": "write_config",
        "what": "Save your Frith configuration",
        "detail": "~/.config/frith/webui.json and stack.json",
        "gb": 0.0,
        "params": {
            "choices": c,
            "model_id": model_id,
            "model_name": model_name,
            "upstream": upstream,
            "llama_run": llama_run,
            "access_url": access_url,
            "has_images": bool(imgs),
            "uses_dt": bool(dt_imgs),
            "uses_comfy": bool(comfy_imgs),
        },
    })

    if c.get("autostart", True):
        actions.append({
            "id": "svc",
            "kind": "install_services",
            "what": f"Set up {probe.get('svc', 'background service')}",
            "detail": f"{probe.get('svcPath', '')}, so Frith starts with your computer",
            "gb": 0.0,
            "params": {"autostart": True, "os_kind": os_kind, "backend": backend, "code": bool(c.get("code")), "api": bool(c.get("api"))},
        })
    else:
        actions.append({
            "id": "svc",
            "kind": "install_services",
            "what": "Start Frith in the background",
            "detail": "Run `frith start` or `frith stop` anytime from a terminal",
            "gb": 0.0,
            "params": {"autostart": False, "os_kind": os_kind, "backend": backend, "code": bool(c.get("code")), "api": bool(c.get("api"))},
        })

    actions.append({
        "id": "start",
        "kind": "health_check",
        "what": "Start everything and verify it answers",
        "detail": "Checks Frith on http://127.0.0.1:8090",
        "gb": 0.0,
        "params": {"webui_url": "http://127.0.0.1:8090", "upstream": upstream, "managed_llama": backend == "managed"},
    })

    total_gb = round(sum(float(a.get("gb") or 0.0) for a in actions), 2)
    disk_gb = float(probe.get("disk") or 0.0)
    return {
        "actions": actions,
        "total_gb": total_gb,
        "disk_gb": disk_gb,
        "disk_ok": total_gb <= max(0.0, disk_gb - 5.0) if disk_gb > 0 else True,
        "model_id": model_id,
        "model_name": model_name,
        "upstream": upstream,
        "access_url": access_url,
    }
