# Platform-agnostic install and setup

## What
Anyone who forks the repo can go from `git clone` to a working app on macOS, Linux or Windows, with
NVIDIA, AMD, Apple Silicon or no GPU, without editing Python or writing service files by hand. A
first-run **setup wizard** (a web page) looks at the machine, recommends what fits, and installs or
connects each piece:

- **Chat model**: the backend (managed llama.cpp, an existing llama-server, Ollama, LM Studio, vLLM, MLX-LM,
  any OpenAI-compatible URL), the model and its quantization, and the context length. Each option shows
  whether it fits in memory.
- **Images**: none, an existing ComfyUI install, a new ComfyUI that the wizard installs, or, on Apple Silicon,
  Draw Things (`draw-things-cli`, installed by the wizard or found on the machine; the default since
  2026-12-06, replacing the MLX engine). Then a pick of image models from a catalog, each with the variant that suits the
  hardware.
- **Code mode, web search, access**: install Qwen Code or skip it, choose a search provider, and decide
  who can reach the app (this machine only, LAN with a password, Cloudflare Access, Tailscale).

The same pages stay available afterwards as **Admin → Setup**, so changing the model or adding ComfyUI
later goes through the same steps.

## Scope: Linux x86-64 first
Decided 2026-12-05: the first refactor targets **Linux x86-64** only, next to the existing macOS host,
which must keep working unchanged. Linux is the cheapest target: the server is already POSIX Python, and
`/tmp`, `chmod`, `getuid`, git and Node all behave the same there. Windows, the probe, the wizard and
other LLM backends wait until Linux works end to end. The tier table and phases below still describe
the long-term plan; Phase 0 is now the Linux-only version:

- **`hostos.py`**: the one place that knows the OS. Config dir (`$QWEN4_CONFIG_DIR`, else
  `$XDG_CONFIG_HOME/qwen4` on Linux, else `~/.config/qwen4`, which is also the macOS path today), the cache
  dir, the default Code mode service name (`local.qwen4.code` on macOS, `qwen4-code` on Linux), and
  `restart_service()` (`launchctl kickstart` / `systemctl --user restart` / nothing).
- **Modules read the config dir from `hostos`** instead of each building `~/.config/qwen4`.
- **Code mode**: restarts through `hostos`; clones GitHub repos into `~/Library/Caches/Qwen Code/containers`
  on macOS and `$XDG_CACHE_HOME/qwen-code/containers` on Linux; tool lookup keeps the service's own `PATH`
  (snap, `~/.local/bin`) after the Homebrew dirs.
- **Model id and name from `webui.json`** (`model_id`, default `qwen4-35b-a3b`; `model_name`, default
  `Qwen4 35B`). The page, the admin dashboard and Code mode's model names follow them, and the empty-state
  text says "your Mac" or "this server" by OS.
- **systemd user units** in `deploy/systemd/`, with paths relative to `%h`.
- **CI**: GitHub Actions runs the unit tests on `ubuntu-latest` (Python 3.11 and 3.12).
- **Image generation** on Linux stays ComfyUI-only, as in `docs/linux.md`. MLX models hide themselves
  when their folders are missing.

## Where the code is tied to one Mac today
Found by reading the repo on 2026-12-05. Phase 0 removes these.

| Assumption | Where |
|---|---|
| Model id `qwen4-35b-a3b` and the name "Qwen4 35B" | `server.py` (567, 583, 601, 703, 998, 1522), `code_bridge.py:229`, `api_proxy.py`, `static/admin.js:452`, `static/index.html:61,73` ("running on your Mac") |
| Backend is llama-server | `/slots`, `/props` `n_ctx`, `/lora-adapters`, `timings.cache_n`, per-request `lora` field (`server.py`, `admin.py`, `telemetry.py`, `api_proxy.py`) |
| "Unfiltered" means LoRA adapter id 0 | `profiles.py`, `api_proxy.py`, `server.py:_config` |
| launchd | `codemode.py:_restart_service` (`launchctl kickstart`), README service section |
| macOS paths | `codemode.py` `~/Library/Caches/Qwen Code/containers`; `mlx_engine.py` `~/ComfyUI-Installs/...` |
| POSIX-only calls | `os.chmod(..., 0o600)` (codemode, imagegen), `os.getuid()`, `/tmp` in `code_policy.py` |
| Config and data spread across places | `~/.config/qwen4/*.json` (four files), `data/` and `jobs/` inside the repo, gallery in `~/ComfyUI-Shared/output` |
| Image engines | ComfyUI URL is configurable, but FLUX.2 and Krea 2 are wired to MLX; Krea 2 has no ComfyUI path |
| Admin health | "Image engine" pings only ComfyUI; the MLX engine and other backends aren't shown |
| Auth | Without Cloudflare Access, anyone who can reach the port is admin. Fine on 127.0.0.1; unsafe on a LAN |
| Memory budget | `MAX_RUNNING`, `idle_free_minutes` and MLX bit depth were tuned for a 64 GB unified-memory Mac |

Chat, tools, store, notifications and the admin dashboard already run anywhere that Python 3.11 runs.

## Calls made

### Architecture
- **One host file, `stack.json`.** The wizard writes one file describing the machine's stack: platform,
  accelerator, which components exist, whether each is *managed* (installed and run by us) or *external*
  (a URL we connect to), and their settings. A new `settings.py` loads it and fills in the values the
  current modules read (`webui.json`, `imagegen.json`, `api-proxy.json`). Those files still work and win
  over `stack.json`, so the existing Mac keeps running unchanged. The file has a `version` field, and
  migrations live in code.
- **Platform dirs in one module, `paths.py`.** Config, data, cache and logs go in
  `~/.config/qwen4` + `~/.local/share/qwen4` on Linux (XDG), `~/Library/Application Support/qwen4` +
  `~/Library/Logs/qwen4` on macOS, and `%APPDATA%\qwen4` + `%LOCALAPPDATA%\qwen4` on Windows. Existing
  installs keep `data/` in the repo: if `data/app.db` exists there, it stays the data dir. No silent
  moves; Admin → Setup offers a "move data out of the repo" button.
- **A built-in supervisor instead of one OS service per process.** A new `qwen4ctl.py` runs the managed
  children (llama-server, ComfyUI, MLX engine, `qwen serve`, API proxy, web UI), restarts them with
  backoff, writes their logs, and answers `start | stop | restart <name> | status | logs <name> | doctor`.
  The OS only has to start `qwen4ctl` itself: the wizard writes one launchd agent, one systemd user unit,
  or one Windows Task Scheduler entry (at logon, no admin rights). This replaces six hand-written plists
  per fork with one generated file. Code mode's `launchctl kickstart` becomes `supervisor.restart("code")`
  over a local socket. External components are only health-checked, never started.
  Existing launchd setups keep working: the supervisor only manages what `stack.json` marks managed.
- **Backend adapters with capability flags.** `llm_backend.py` defines what the app asks of a chat
  backend (`chat`, `models`, `health`, `context_size`, `busy`) and what it can do: `lora_per_request`,
  `slots`, `timings`, `vision`, `reasoning_toggle`. Adapters: `llamacpp`, `ollama`, `openai` (LM Studio,
  vLLM, MLX-LM, anything OpenAI-compatible). Features follow the flags. Without `slots`, the admin page
  shows "busy: unknown". Without `timings`, telemetry uses the `usage` block. Without per-request LoRA,
  the API proxy only renames models.
- **Profiles pick a model, not an adapter id.** A profile gets `variant: {model?, lora?}`. With
  llama.cpp, Unfiltered stays "adapter 0 at scale 1". With Ollama it can be a second model tag. The
  toggle shows when the active backend can provide the variant. Model id and display name come from
  `stack.json` (`llm.model_id`, `llm.display_name`); the UI reads the name from `/api/config`, not
  from HTML.
- **Image engines are adapters too.** `comfy` and `mlx` exist already; they become entries with health,
  free-memory and model-list calls, so admin health covers both. A catalog model lists variants by
  engine and accelerator, and the wizard picks one:

  | Model | Apple Silicon | NVIDIA / AMD ≥ 16 GB free | smaller GPUs |
  |---|---|---|---|
  | SDXL / SD 1.5 checkpoints | Draw Things for the built-in WAI (since 2026-12-05), ComfyUI (MPS) for drop-ins and LoRAs | ComfyUI | ComfyUI (fp16 SDXL ~7–9 GB) |
  | FLUX.2 klein 9B | Draw Things 6-bit (since 2026-12-06; MLX 4-bit for LoRAs) | ComfyUI fp8 (`_flux2_workflow` exists) | ComfyUI-GGUF Q4, or hidden |
  | Krea 2 Turbo | Draw Things 4-bit (since 2026-12-06; MLX 4-bit for LoRAs) | hidden until a ComfyUI workflow exists | hidden |

  Krea 2 on ComfyUI is follow-up work. The catalog marks it "Apple Silicon only" instead of failing.

### Hardware probe and fit
- **`hwprobe.py`, stdlib only.** OS, arch, CPU cores, RAM, free disk, and accelerators:
  Apple (`sysctl hw.memsize`, chip name; unified memory), NVIDIA (`nvidia-smi --query-gpu`), AMD (`amd-smi`
  then `rocm-smi`), Vulkan devices (`vulkaninfo --summary`), Windows (`nvidia-smi`, else WMI via
  PowerShell). It also finds what's already there: `llama-server` on PATH, Ollama on :11434, LM Studio on
  :1234, ComfyUI on :8188 (or a folder holding `main.py` + `comfy/`), Node ≥ 20, Docker, `qwen` on PATH.
  Output is JSON, so `qwen4ctl doctor` and the wizard share it, and tests can feed in fake probe results.
- **Memory pools, not one number.** Unified memory (Mac): one pool, the OS keeps ~8 GB, and the LLM and
  image model share the rest (the 10–14 GB image budget on this Mac comes from that). Discrete GPU: a
  VRAM pool and a RAM pool. llama.cpp can spill experts to RAM (`--n-cpu-moe`), and ComfyUI can offload
  text encoders. The fit calculator places each component in a pool and shows bars, rather than one
  yes/no.
- **Quant fit from real numbers.** For a Hugging Face GGUF repo, list files and sizes through the HF API
  (split GGUFs summed), then read the GGUF header with an HTTP range request (layers, KV heads, head dim,
  trained context, MoE expert count). Weight size + KV cache at the chosen context and parallel slots +
  ~1.5 GB compute buffer = need. Each quant is labelled *fits*, *tight (< 10% headroom)*, *needs expert
  offload* (MoE on discrete GPU: shows the decode slowdown) or *won't fit*. The recommendation is the
  biggest quant that fits, leaving the image budget when images are turned on. The context slider updates
  the numbers live.
- **A curated catalog plus free entry.** `catalog.json` in the repo lists tested chat models (repo,
  recommended quants, mmproj, chat-template notes, LoRA if any) and image models (variants, files,
  licenses, sizes). Users can also paste any HF GGUF repo, an Ollama tag, or a local file path.

### Setup wizard
- **Bootstrap scripts, then a web page.** `install.sh` (macOS/Linux) and `install.ps1` (Windows) do the
  least possible: get **uv** (one static binary) and use it to fetch Python 3.12 if the system has none,
  make `venv/`, install `requirements.txt`, then run `python -I setup_server.py`, which opens the browser.
  No sudo. The wizard server uses only the standard library plus what's in `requirements.txt`.
- **Locked to this machine by default.** It listens on 127.0.0.1 on a free port and prints the URL with a
  one-time token (`/setup?t=…`), which becomes an HttpOnly cookie. On a headless box,
  `--listen 0.0.0.0` prints the token in the terminal and the page asks for it; the docs also show the
  `ssh -L` route. After setup, Admin → Setup is behind normal admin auth.
- **Steps** (each saved to `stack.json` as a draft, so a reload resumes where it left off):
  1. **This machine**: probe results, plus warnings with the exact fix (e.g. "ROCm not found: install it
     from AMD's guide, then Re-check"). Driver installs stay with the user; the wizard never runs sudo.
  2. **Access**: this machine only / LAN with a password / Cloudflare Access (team domain + AUD, with a
     Test button) / Tailscale (listen on the tailnet IP; identity from Tailscale headers through
     `tailscale serve`).
  3. **Chat model**: backend cards (detected ones marked "found"), then model + quant with fit bars,
     context, slots, mmproj, optional LoRA. A managed llama.cpp gets a prebuilt release build from
     `ggml-org/llama.cpp` GitHub releases matching the platform (macOS arm64 Metal, Linux/Windows
     CUDA or Vulkan, CPU), checksum-checked, with "build from source" as the fallback for ROCm/HIP.
  4. **Images**: none / connect ComfyUI (URL → Test → read `/system_stats` and `/object_info`; find its
     models folder via `extra_model_paths.yaml` or ask; offer "share this folder" so LoRAs land where
     ComfyUI sees them) / install ComfyUI (clone a pinned commit, venv via uv, the PyTorch wheel index
     for CUDA / ROCm / MPS / XPU / CPU) / Draw Things (Apple only: use the `draw-things-cli` found, install the
     release build into `~/.local/bin`, or point at a path; models come from `draw-things-cli models ensure`,
     so no HF token). Then model checkboxes with size, fit, and license. Gated HF models on the other engines
     ask for an HF token and link to the license page, since the user must accept it there.
  5. **Code mode**: needs Node ≥ 20. Installs `@qwen-code/qwen-code` into a private prefix with npm
     (no global install), writes Qwen Code's settings to point at our API, and picks a projects folder.
  6. **Search**: ddgs (default, no setup) / Brave key / SearXNG (connect a URL, or a docker-compose snippet
     when Docker is present).
  7. **Review and install**: the plan as a list of actions with download sizes and disk check, then
     **Install** runs them with a live log over SSE. Each action is idempotent and resumable (downloads
     resume with HTTP Range, and their hashes are checked before use), so a failed step can be retried
     on its own.
  8. **Done**: writes the OS autostart entry for `qwen4ctl`, starts it, waits for health checks to pass,
     and links to the app.
- **Plan and apply are separate code paths.** `setup_plan.py` turns `(probe, choices) → [actions]` as
  pure data, so it's unit-tested across hardware without running anything. `setup_apply.py` runs actions
  (download, extract, venv, pip, write config, write service, start, health-check). The page shows the
  plan before anything changes.
- **Downloads only from known hosts**: github.com releases, huggingface.co, civitai.com (existing code),
  pypi / download.pytorch.org (via uv), registry.npmjs.org. URLs come from the catalog or the user's own
  input, never from a model card. SHA-256 from HF LFS metadata or release checksums where those exist.
- **Secrets are created locally**: llama-server API key, VAPID keys, password hashes (scrypt). The page
  never sends them anywhere.

### Auth for non-Cloudflare setups
- **Local password accounts** are a new auth mode next to Cloudflare Access: scrypt hashes in `stack.json`,
  a sign-in page, an HttpOnly SameSite=Strict session cookie, and accounts keyed by username where Access
  used email. Without it a LAN install would mean an open admin page, so the wizard won't offer "LAN"
  without it.

## Platform tiers
| Tier | Platform | Chat | Images | Code mode |
|---|---|---|---|---|
| 1 | macOS, Apple Silicon | llama.cpp Metal, Ollama, MLX-LM | ComfyUI MPS, MLX engine | yes |
| 1 | Linux, NVIDIA | llama.cpp CUDA, Ollama, vLLM | ComfyUI CUDA | yes |
| 2 | Linux, AMD | llama.cpp Vulkan / ROCm | ComfyUI ROCm | yes |
| 2 | Windows, NVIDIA | llama.cpp CUDA, Ollama, LM Studio | ComfyUI (CUDA) | best effort |
| 3 | CPU only, Intel Arc, macOS Intel | small models | SD 1.5 at most, or off | yes |

Tier 1 is tested in CI and on real hardware before release; tier 2 in CI only (unit tests on
`windows-latest` and `ubuntu-latest`); tier 3 is "the wizard offers it and says so".

## Phases
Each phase ships on its own and leaves the current Mac working.

0. **Portability refactor, no visible change.** `paths.py`; model id and display name from config;
   `llm_backend.py` with only the llama.cpp adapter; supervisor-free `service.restart(name)` that
   picks launchd / systemd / none; Windows-safe file writes (`chmod` only on POSIX, `os.getuid`
   guarded); `code_policy` temp paths per OS; GitHub Actions running the unit tests on macOS, Ubuntu and
   Windows. Done when the tests pass on all three and the live Mac is unchanged.
1. **Probe, catalog, fit.** `hwprobe.py`, `catalog.json`, the fit calculator with GGUF header reading,
   and `qwen4ctl doctor` printing a report. Tested with recorded probe outputs for M1 Max 64 GB,
   RTX 4090 + 64 GB, R9700 + 32 GB, and CPU-only 16 GB.
2. **Wizard for "connect what you have".** Bootstrap scripts, `setup_server.py`, `stack.json`,
   `settings.py`, plan/apply, local password auth, and the steps for connecting existing llama-server /
   Ollama / OpenAI-compatible / ComfyUI. Managed llama.cpp downloads + GGUF downloads.
3. **Supervisor and managed installs.** `qwen4ctl` supervisor and autostart entries for all three OSes,
   managed ComfyUI install, image catalog variants, MLX engine install, Code mode install.
4. **Admin → Setup and the rest.** The wizard inside the app for later changes, move-data-out-of-repo,
   Docker Compose for Linux NVIDIA, Windows Code mode, a Krea 2 ComfyUI workflow if wanted.

## Not doing
- Installing GPU drivers, CUDA or ROCm. The wizard detects and explains; the user installs.
- Running anything as root or changing system settings.
- Remote/multi-host setups (LLM on one box, images on another) beyond pointing a URL at it, which the
  "external" components already allow.
- A packaged desktop app (.dmg/.msi). The bootstrap scripts are the install path for now.

## Risks
- **Prebuilt llama.cpp builds change names and flags often.** Pin a release in the catalog, test the
  matcher against the release asset list in CI, and keep "point at my own llama-server" as the escape
  hatch.
- **PyTorch / ComfyUI on ROCm and Windows break often.** Pin known-good versions per accelerator in the
  catalog. On failure, show the last 50 log lines and offer "connect an existing ComfyUI" instead.
- **Fit estimates can be wrong** (compute buffers, mmproj, image VAE peaks; see the Qwen-Image VAE spike
  in `mlx_engine.py`). Add a margin, label numbers as estimates, and after install run one short real
  load to check the measured peak and correct the stored budget.
- **Two sources of truth while legacy JSON files exist.** `settings.py` logs which file each value came
  from, and `qwen4ctl doctor` shows it.

## Name: Hearth
Decided 2026-12-05. The app runs any model (Qwen, Gemma, whatever llama.cpp or an OpenAI-style server
offers), so "Qwen" in the product name misleads. **Hearth**: the fire at home that a household gathers
round, which is what this is: a machine in your house that a few people share. Short, one word, works as a
command (`hearthctl`), and fits the paper-and-ink look. "Qwen Code" stays, as it's the name of the agent
Code mode runs.

The setup prototype already uses it. Renaming the running app is its own change:
- Page titles, PWA name and icon, welcome card, the empty-state blurb, admin header.
- Config dir `~/.config/hearth`, read with `~/.config/qwen4` as a fallback (`hostos.config_dir()`), and the
  same for `QWEN4_*` environment variables (`HEARTH_*` first). No silent move of existing files.
- Service names (`local.hearth.*`, `hearth-*.service`) only for new installs; existing launchd agents keep
  theirs through `code_service` and friends.
- The repo and the model id `qwen4-35b-a3b` are unaffected.

## Wizard review, 2026-12-05
Changes to the prototype (`static/setup.*`) from the first review:
- **Images is opt-in.** The step opens with "Set up image generation?" (Yes / Not now); models,
  ComfyUI and Hugging Face only appear after Yes. Off by default on machines without a GPU.
- **"Use my ComfyUI folder"** alongside "the one that's running", "install for me" and "another
  computer": the user points at the install folder, setup checks it for `main.py`, its Python
  environment and `models/`, then starts it and shares that models folder.
- **License acceptance** is a checkbox before the terms, in its own box under the model. It swings open
  on a left hinge (0.7 s, once, when the model is ticked; none under reduced motion).
- **SearXNG is recommended (and preselected, until the user picks) when the Unfiltered adapter is on.**
  With Docker present setup runs it; without, the user gets Docker install help or enters an address.
- **Every user action has help in place**: a "How to …" panel with steps for this OS, copyable commands,
  links to the official docs, and Check again where setup can re-detect (ROCm, Node.js, Docker,
  Tailscale, Cloudflare, Hugging Face token, Brave key, SearXNG, ComfyUI by hand). Links were checked
  to resolve on 2026-12-05.
- **The sidebar is two cards**, Memory plan and Download. Until the user reaches the Chat model step,
  both show a range: from the smallest setup (Qwen3 8B Q4_K_M, 16K context, no images) to this
  machine's recommended defaults. Exact numbers from that step on.
- Tailscale is selectable even when missing (with install help and Check again); the LAN option warns
  that plain http loses the installed app and push notifications.

## Proposed additions (for review)
Added 2026-12-05 from a separate review session. None of these is decided; each says where it would fit.

- **HTTPS warning on the Access step.** Browsers turn off service workers and Web Push on plain
  `http://` anywhere but localhost, so "LAN with a password" over http loses the PWA install and push
  notifications, which carry Code mode approvals. The step should say so and point to Tailscale
  (`tailscale serve` gives a `*.ts.net` HTTPS certificate) or Cloudflare. A self-signed certificate is
  not a fix: iOS won't install a PWA from one without the user trusting a profile.
- **Access methods can be combined, one listener each.** For example Tailscale for the household and
  Cloudflare Tunnel for everyone else. Both arrive from 127.0.0.1, so the server can't tell them apart
  by address: give each method its own port with a fixed auth mode (`8090`: Cloudflare JWT only;
  `8091`: Tailscale identity headers only). Never read `Tailscale-User-*` on the Cloudflare port, or
  `Cf-Access-Jwt-Assertion` / `Cf-Connecting-Ip` on the Tailscale port, since anyone can send those
  headers. An identity map joins a Tailscale login and a Cloudflare email into one account. The two
  hostnames are separate origins (own cookies, service worker and push subscription), so a device
  should install the PWA from one of them; `notify.py` should collapse duplicate pushes per account.
- **Reuse models already on disk** before offering downloads: Ollama's GGUF blobs
  (`~/.ollama/models/blobs`, resolved through its manifests), LM Studio (`~/.lmstudio/models`) and the
  Hugging Face cache. llama-server loads these files as they are, with no copy. Fits step 3.
- **Import from Open WebUI.** Read its chat export JSON, or its `webui.db`, into the store for the
  matching account. An optional step after Access, or a later Admin → Setup action.
- **"Set up your phone" step.** A QR code for the app's address, then Add to Home Screen, turn on push,
  and a test notification with an Allow button, so the approval flow is seen working before setup ends.
  Fits between steps 7 and 8, after the access method is live.
- **End-to-end check, not just health.** After install: one chat that forces a tool call, one web
  search, one 4-step image, one Code mode round trip, each pass/fail, plus measured prompt and decode
  tokens/s stored as a baseline (it also checks the quant recommendation). Extends step 8.
- **Invite links and roles in the page.** One-time invite links for password accounts, with
  per-person Code mode / API key / admin switches, replacing hand-edited `code_users`, `api_users` and
  `admins` lists.
- **Export the plan as a shell script.** `setup_plan.py` output is already data, so "Show commands"
  can print the equivalent script for people who'd rather run it themselves.
- **Uninstall from the same record.** `setup_apply.py` writes what it installed (paths, units,
  downloads) to a manifest; Admin → Setup gets a Remove action per component and a full removal that
  leaves `data/` unless asked.
- **OpenAI-compatible adapter details.** Capability flags come from a probe on the Test button, not the
  backend's name: `GET /v1/models`, a 1-token completion, one tool call, one tiny image. Reasoning text
  arrives as `reasoning_content`, `reasoning` or inline `<think>` tags depending on the server; accept
  all three, and send it back in history only where the server accepts it. Strip `lora` and
  `chat_template_kwargs` unless supported, since strict APIs reject unknown fields. Send
  `stream_options: {"include_usage": true}` for token counts. Context size from `max_model_len` (vLLM)
  or `max_context_length` (LM Studio), else a number entered in the wizard. A hosted URL (OpenRouter,
  a remote vLLM) means chats leave the machine: say so on the card, and offer per-account token limits
  from the telemetry the admin page already keeps.
