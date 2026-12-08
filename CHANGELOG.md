# Changelog

Shiel follows [Semantic Versioning](https://semver.org). The version lives in [`VERSION`](VERSION);
`python3 scripts/set_version.py <version>` copies it into the desktop app, and pushing a tag
`v<version>` builds Shiel Desktop for macOS, Windows and Linux and publishes it as a GitHub Release
(`.github/workflows/release.yml`). Versions with `-alpha.N`, `-beta.N` or `-rc.N` are published as
pre-releases.

## [Unreleased]

### Mobile image gallery
- Show images in chronological order across each row of the two-column gallery.
- Keep image details collapsed on phones, swipe between images, and pinch to zoom in the viewer. Trackpad pinch also zooms the image.

### Step previews are back in Image mode
- Images rendered by Draw Things show the picture taking shape again instead of only a progress bar. The previews need the tiny decoders that come with the Draw Things app; without them images render as before, with no preview.

### Queue the next message while Shiel is working
- In Code mode the send button now turns into **queue** while a reply is running, with Stop beside it, so your next message is no longer blocked. It is held in a strip above the message box and goes on its own when the turn ends; each queued message can be edited or removed.

### Memory graph
- **Memory graph** in the sidebar shows what your profiles remember as a slowly turning cloud of connected dots,
  colored by profile, with titles on the closest ones. Drag to turn it and scroll or pinch to zoom; point at or
  tap a dot to read the whole memory.

### Mobile session details
- Keep the info button in the chat or Code title bar when a warning appears.

### Code session loading
- Show a loading placeholder immediately when opening a session, then display its history once it is ready.
- Close the sidebar and switch sessions immediately when a session is selected.

### Mobile navigation
- Swipe across the main view to open the sidebar, with a gentle settling motion.
- Push the page aside and dim it as the mobile sidebar opens, including during edge swipes.
- Keep edge swipes in the installed app from navigating back, and keep the sidebar above the Settings header.

### Claude Code permissions
- Turn the sandbox and restricted tool scope on or off with switches in the permissions menu.

### Add a local Code folder from the browser
- **Add local folder…** in the Code mode where-menu no longer needs Shiel Desktop: on a browser on the Shiel computer it opens the same OS folder chooser as the Browse… buttons.

### Animation and interaction feedback
- Eased selection, status, progress, drawer and lightbox changes across Chat, Code, Image, Settings, Admin and desktop UI. Reduced-motion preferences remain respected.

### Interactive questions for Qwen Code and OpenCode
- Qwen Code's `ask_user_question` tool now opens the same question card as Claude Code, and its answers are returned to the tool by question index.
- ACP sessions advertise form elicitation and route forms and sign-in links through the existing Code cards. OpenCode can now ask its built-in questions in Code mode.

### Rename a Code project
- A project's row in the sidebar has a **⋯** menu (also on right-click) with *Rename* and *Share*. The new name is only how Shiel shows it; the folder and the GitHub repo keep theirs, and a blank name restores the original. Owners and admins can rename.
- **Fix:** with Code mode offline, the sidebar lists your projects instead of saying there are none.

### Claude Code's own screens in Code mode
- **Plan approval:** the plan is shown in a card with *Approve*, *Approve with Auto* and *Keep planning* (with what to change). The permission mode now follows Claude Code in and out of plan mode.
- **Task checklist** pinned above the message box, and **review findings** as their own block.
- **Apps can ask for input:** MCP forms and sign-in links are shown instead of being refused.
- **Approval cards say what will happen:** schedules, app tools and other tools show their details; `Monitor` and `PowerShell` show the command and are judged as commands.
- **Background work:** scheduled prompts and background tasks are listed in the side panel (with *Stop*), are no longer cut off by the idle cleanup, and the turns they start show as working.
- **Claude Code's `/` commands** are in the slash menu; `/model`, `/effort`, `/permissions`, `/plan`, `/rename`, `/rewind`, `/tasks`, `/resume` and `/mcp` open Shiel's own controls, and command output is shown as output.
- Retries, compaction, `/clear`, model fallbacks and limits are said in the thread.
- **Fixes:** pressing Stop no longer reports an error, and an instant command no longer leaves the session looking busy.

### Agent actions on one line
- **A run of agent actions is one collapsed line** in Chat and Code ("Ran 3 commands, edited 2 files"). In Code, the "Thought" rows between steps no longer split a run, and several subagents fold into the same line instead of stacking cards. In Chat, the thinking row joins the steps it led to. A pending Code approval no longer opens the whole run: the line says "needs approval" and the card above the message box asks.

### Claude Code questions
- **Fix: Claude Code's questions are shown instead of skipped.** `AskUserQuestion` was handled as an ordinary tool approval: Full access approved it unseen, and Allow in other modes sent no answers, so Claude was told nobody answered. Every permission mode now shows the questions in a card above the message box (pick one or several, or type your own), with Send and Skip.

### Memory Changes card
- **One card for many memory decisions:** two or more suggestions (under a reply, or in Settings → Memory) now share a card with Keep / Forget per note and a single Save. Chat models can open it with the new `review_memories` tool (up to 48 notes), for example when asked to clean up what they remember.

### Dynamic multi-model switching & memory coordination
- **Model Broker (`shiel/runtime/`):** Added a central multi-model registry (`models.json` with automatic single-model fallback and local GGUF/Ollama discovery), heterogeneous engine adapters (`llama-server` Router Mode with `--no-models-autoload`, plus standalone `llama`, `Strata`, `Basalt`, `Radiance`, and external endpoints), and a turn-level lease scheduler with anti-thrashing batching, pinned small-model co-residency, and task aliases (`shiel:default`, `shiel:fast`, `shiel:code`, `shiel:vision`).
- **Cross-platform memory & swap hot-swapping (`shiel/runtime/memctl.py`):** Enforces `--load-mode mmap` (disallowing `mlock` on switchable models) so weights stay warm in OS file caches; adds macOS Metal wired-memory pressure guards, Linux cgroup v2 `memory.reclaim` / anonymous-only `process_madvise(MADV_PAGEOUT)` / `zram` detection / NVIDIA R570+ `cuda-checkpoint` suspend-resume, and strict dedicated-VRAM admission on Windows to avoid WDDM spillover. Automatically gates off disk KV slot restore on hybrid SSM/recurrent models while enabling LRU slot caching on full-attention models.
- **LLM ↔ Image Generation GPU yielding (`shiel/image/imagegen.py`):** Image jobs acquire batched GPU leases from the Model Broker, running co-resident when memory fits or cleanly pausing/yielding the LLM when contended, immediately freeing ComfyUI/MLX when an LLM turn is queued, and supporting on-demand idle reclamation via `/api/internal/image/reclaim`.
- **Multi-model Chat, Code & Admin UI:** Added per-chat model selection (`#modelPill` composer menu when multiple models exist, live swap status in `#chatTitleBusy`), model-aware context windows and fast-model helper routing, authenticated `probe_slots()` and optional per-role `role_models` for Code subagents, live `AcpAdapter.set_model()` without restarting sandboxes, and a *Loaded models & hot-swap* panel in Admin → System.
- **Fix: an outside model server no longer fails every request.** A model served by a server Shiel didn't start (launchd/systemd `llama-server`, Ollama) was charged an estimated size, so memory admission could answer each turn with `503 … cannot fit in memory`. It now counts as zero unless `models.json` sets an estimate.
- **Fix: loaded models are no longer counted twice.** Admission added loaded models' estimates on top of measured memory that already included them, so models and image jobs that fit side by side were refused or swapped out.

## [0.1.0-beta.2] - 2026-12-07

The Unfiltered adapter downloads, Linux setup bundles its own runtimes and picks the fastest engine, and
the macOS desktop app's top bar can be dragged.

### Downloads

| Platform | File |
|---|---|
| macOS (Apple Silicon) | `Shiel_0.1.0-beta.2_aarch64.dmg` |
| Windows (64-bit) | `Shiel_0.1.0-beta.2_x64-setup.exe` (or the `.msi`) |
| Linux (Debian, Ubuntu) | `Shiel_0.1.0-beta.2_amd64.deb` |
| Command line (macOS, Linux) | `curl -fsSL https://github.com/shiel-app/shiel-app/releases/download/v0.1.0-beta.2/install.sh \| bash` |
| Command line (Windows) | `irm https://github.com/shiel-app/shiel-app/releases/download/v0.1.0-beta.2/install.ps1 \| iex` |

The install notes for beta.1 below still apply: the macOS build is not notarized (open it once, then
**System Settings → Privacy & Security → Open Anyway**), and Windows SmartScreen needs **More info → Run
anyway**. `SHA256SUMS.txt` lists the checksum of every file.

### Setup wizard

- **The Unfiltered adapter now downloads.** Qwen4 35B uses OpenUncensored's
  [Qwen4-35B-A3B-Uncensored-LoRA](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA)
  (138 MB, Apache 2.0). It is published as a PEFT adapter, which llama.cpp can't load, so setup converts it
  to GGUF after downloading (`lora_gguf.py`, no extra packages).

### Linux

- **Setup needs no system Node, CUDA Toolkit or `/opt/rocm`:** it bundles Node.js 22 LTS (checksum
  verified), the CUDA 12/13 runtimes and ROCm user-space libraries, without `sudo`.
- **Setup benchmarks the engines that fit your GPU** and keeps the fastest: llama.cpp (CUDA, ROCm or
  Vulkan), Strata, Basalt on NVIDIA Blackwell and Radiance on AMD, each with its own model format.
  `shiel bench` runs it again.
- Fixed finding llama.cpp's Linux CUDA, ROCm and Vulkan downloads.

### Desktop

- macOS: drag the window by its top bar.

### Changed

- The server's library modules now live in a `shiel/` package, grouped into `accounts`, `chat`, `code`,
  `image`, `importers`, `mcp` and `ops`. The entry points and the files the desktop wizard bundles
  (`server.py`, `api_proxy.py`, `setup_*.py`, `shielctl.py`, `hostos.py`, ...) stay at the repo root, so
  installs, service units and the desktop app are unchanged. `auth.py` and `api_keys.py` command lines are
  now `python -m shiel.accounts.auth` and `python -m shiel.accounts.api_keys`.
- `LINUX_FIXES.md` moved to `docs/linux-fixes.md`.

## [0.1.0-beta.1] - 2026-12-07

The first public beta of Shiel (previously developed under the name Frith): a private, self-hosted AI
workspace for a local model, with Chat, Image and Code in one app.

### Downloads

| Platform | File |
|---|---|
| macOS (Apple Silicon) | `Shiel_0.1.0-beta.1_aarch64.dmg` |
| Windows (64-bit) | `Shiel_0.1.0-beta.1_x64-setup.exe` (or the `.msi`) |
| Linux (Debian, Ubuntu) | `Shiel_0.1.0-beta.1_amd64.deb` |
| Command line (macOS, Linux) | `curl -fsSL https://github.com/shiel-app/shiel-app/releases/download/v0.1.0-beta.1/install.sh \| bash` |
| Command line (Windows) | `irm https://github.com/shiel-app/shiel-app/releases/download/v0.1.0-beta.1/install.ps1 \| iex` |

The desktop app and the installers attached here install this release's server code (`v0.1.0-beta.1`),
not the latest `main`.

`SHA256SUMS.txt` lists the checksum of every file.

### Before you install

- **macOS:** this beta is not notarized by Apple, so macOS says it can't verify Shiel. Drag Shiel to
  Applications and open it once, then go to **System Settings → Privacy & Security** and click
  **Open Anyway**. Or run `xattr -dr com.apple.quarantine /Applications/Shiel.app` once.
- **Windows:** the installer is not code-signed, so SmartScreen may warn. Choose **More info → Run anyway**.
- **Linux:** `sudo apt install ./Shiel_0.1.0-beta.1_amd64.deb`.
- **Intel Macs** are not supported by the desktop build; use the command line install.

### What's in it

- **Chat** with a local model through llama.cpp's `llama-server`: replies run as server-side jobs that
  survive closed tabs, web search and page reading, uploads, profiles with their own instructions and
  memories, long-chat compaction (older turns folded into a summary), an Archive, and push notifications.
- **Image** generation through Draw Things, ComfyUI or MLX, with a gallery and Civitai LoRAs.
- **Code**: a coding agent (Qwen Code and other agent-protocol agents) on your own project folders, with
  per-tool approval, subagents, rewind, a branch picker and a sandbox on Linux.
- **Connectors**: remote MCP servers, skills and Claude plugins per account, with OAuth sign-in.
- **Accounts** with built-in sign-in (or Cloudflare Access), per-account API keys and an admin dashboard.
- **Shiel Desktop** (Tauri): a small native app with a first-run setup wizard that checks your computer,
  picks a model that fits your memory and installs everything, plus offline reading and search of your
  chats and Code history.
- The app reports its version: Settings → Data, `/api/config`, `shiel --version` and the server's
  start-up line.

### Setup wizard

- **Express picks a model by quality.** It walks the models from best to smallest and takes the first that
  fits at Q4_K_M or better, shrinking context before stepping down: 16–24 GB get Qwen3 8B, 32–36 GB get
  Qwen3 30B, 48 GB+ get Qwen4 35B. A computer too small for any local model (8 GB Macs) gets a clear
  message pointing to Ollama or another server instead of a plan that fails.
- **ComfyUI installs download the image models** (WAI-Illustrious, FLUX.2 klein and their VAE / text
  encoders) into `~/ComfyUI-Shared/models`, with checksums where published. Gated FLUX weights need a
  Hugging Face token and the licence accepted on the `FLUX.2-klein-9b-fp8` page; the step says so.
- **Code mode configures Qwen Code**: `~/.config/qwen-code/settings.json` gets a provider for your model
  (merged into an existing file), and the subagent roles.
- **A custom SearXNG address is saved** (`searxng_url` in `webui.json`) and used by web search.
- A custom ComfyUI address is saved where Image mode reads it; choosing Tailscale turns on built-in
  sign-in with your tailnet address; Linux services keep running after you log out.
- Qwen4 35B downloads from a mirror of the same model when the official repository isn't available.
- The "Unfiltered adapter" step only appears for models with a downloadable adapter (none yet), and new
  accounts get the Unfiltered profile only while llama-server has an adapter loaded.

### Updating and uninstalling

- Re-running `install.sh` / `install.ps1` updates an existing install, git or archive, to
  `SHIEL_REPO_BRANCH` (a branch or tag), keeping `venv/`, `models/`, `data/` and other runtime folders.
- `shiel update [--check] [--beta] [--version vX]` installs a newer release; `shiel uninstall
  [--dry-run] [--keep-config] [--yes]` removes services, the `shiel` command and the app (Qwen Code and
  ComfyUI only when Shiel installed them).
- Settings → Data has a **Check for updates** link (asks GitHub only when you click it).

### Hardened for the beta

- With no sign-in configured, the server answers only this computer: requests with a foreign `Host`
  (DNS rebinding) or proxy/tunnel forwarding headers are refused. Turn on built-in sign-in to reach it
  from elsewhere, or list extra names in `"allowed_hosts"`.
- The model is not offered image tools on a computer with no image model, and Image mode explains how to
  add one instead of showing an error.
- Shiel does not write Qwen Code's subagent files on a computer without Qwen Code.
- The setup wizard shows a clear message when its service can't be reached, instead of a preview with
  sample data.
- **Windows:** the server starts (an import that only exists on macOS and Linux was loaded at start-up).
- `shiel status` and `shiel open` see a running app when sign-in is on, and use the port from
  `webui.json`; `shiel open` does not start a second copy. `shiel start` (without system services, as on
  Windows) also restarts the model API proxy.

### Known limitations

- Beta software: back up `~/.config/shiel` and the app's `data/` folder before upgrading.
- The desktop builds are not notarized or code-signed (see above).
