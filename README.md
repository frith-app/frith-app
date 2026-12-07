<p align="center">
  <img src="docs/assets/frith-banner.svg" alt="Frith: a private, self-hosted AI workspace. Chat, images and code, on hardware you own." width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-1D4AF2?style=flat-square&labelColor=0A0A0B"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-1D4AF2?style=flat-square&labelColor=0A0A0B">
  <a href="https://github.com/frith-app/frith-app/releases"><img alt="Release" src="https://img.shields.io/github/v/release/frith-app/frith-app?include_prereleases&style=flat-square&labelColor=0A0A0B&color=1D4AF2"></a>
  <img alt="Platforms: macOS (Apple Silicon), Windows and Linux" src="https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-1D4AF2?style=flat-square&labelColor=0A0A0B">
  <img alt="No build step" src="https://img.shields.io/badge/build%20step-none-1D4AF2?style=flat-square&labelColor=0A0A0B">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="DESIGN.md">Design system</a> ·
  <a href="#contributing">Contributing</a>
</p>

> **frith** /frɪθ/ *noun · Old English*: peace, protection, sanctuary.

**Frith** is a self-hosted AI workspace for a local model served by
[llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`. It gives you chat, image generation and a
coding agent in one installable web app, on hardware you own, shared with the few people you choose. Your
conversations stay on your machine; only the web searches, pages and connectors you use reach the internet.

It was built to run Qwen4 35B-A3B on a single Mac (M1 Max, 64 GB) and runs on Linux too. There is no build
step and no JavaScript framework: the server is Python with a handful of pip packages, and the app is plain
HTML, CSS and JavaScript in `static/`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshot-chat-dark.png">
  <img alt="Frith's chat screen: the sidebar on the left, the doorway mark and the line &quot;Make yourself at home.&quot; in the middle, and the message box below." src="docs/assets/screenshot-chat-light.png">
</picture>

## Highlights

- **Private by default.** The model, your chats and your files stay on your machine. All services listen on
  `127.0.0.1`, and the way in from outside is a Cloudflare Tunnel behind Cloudflare Access.
- **Resumable replies.** Generation runs as a server-side job, so a reply keeps going when the tab closes
  or the phone sleeps, and every device picks the stream up where it left off.
- **Chat, Image, and Code in one app.** All three modes share accounts, notifications, and one consistent interface.
- **Bring your own tools.** Add remote MCP servers, skills and Claude plugins per account, with OAuth sign-in
  and per-tool approval.
- **Built for a small group.** Each Access email is its own account with its own chats, profiles, memories,
  connectors, gallery and API key.

## Features

### Chat
- Replies run as background jobs on the server, so they keep going if the tab closes or the phone sleeps.
  Pages reconnect and replay the stream from where they left off.
- Tools: web search (SearXNG, Brave or keyless `ddgs`), and a page/PDF reader that only connects to public
  addresses.
- Upload images, PDFs, Word files and text. Remote images are loaded through the server, so the page's CSP
  stays `img-src 'self'`.
- Markdown, code highlighting, KaTeX and Mermaid render in the page.
- Profiles (such as *Normal* and *Unfiltered*) each have their own instructions, knowledge and memories.
  A profile can also switch on a LoRA adapter in llama-server.
- Chats, settings and files are stored per account on the server, so they show up on every device. Edits
  carry a revision number, so one device can't silently overwrite another's changes.
- Installs as a PWA.
- Sidebar rows and the Chat / Image / Code tabs show what's working, what needs approval, and what finished
  since you last looked, on every device.
- Push notifications (per device, turned on in Settings) when a Code session needs approval or a reply,
  Code task, or batch of images finishes, unless you're using the app at that moment. On iPhone and
  iPad they need the app added to the Home Screen (iOS 16.4+); Android and desktop browsers work in a tab.

### Connectors: apps, skills, and plugins
- A Connectors page (the Connectors button in the sidebar footer, `/connectors`, or Settings) to add and remove
  remote MCP servers, skills, and Claude plugins. Each account picks its own; nobody else sees them.
- Directories: a list of popular remote MCP servers, search of the official
  [MCP Registry](https://registry.modelcontextprotocol.io), skills from [skills.sh](https://skills.sh) and
  `anthropics/skills`, and the Claude plugin marketplaces (`anthropics/claude-plugins-official`). Any GitHub
  skill folder, a pasted `SKILL.md`, or an MCP server address works too.
- Sign-in by OAuth (dynamic client registration and PKCE, as the MCP spec describes) or with a key or token.
  Tokens stay on the server.
- Type `/` in the message box for a menu of your skills, plugin commands, apps and their prompts.
- Read-only tools run on their own. Others ask first in the reply (Allow once, Always allow, Deny), and you
  can set each tool to Ask, Always allow or Never. Past 30 tools, the model looks tools up instead of getting all of them.
- Servers that run on the host (stdio, such as `npx` packages) and private-network addresses are limited to
  admins and the accounts listed in `connectors_stdio_users` (host servers) or `connectors_local_users` (private addresses).

### Image *(optional)*
- A render queue fed by the Image tab and by the chat model's `generate_image` / `queue_images` tools,
  with a live preview after every step and a gallery per account.
- On macOS, [Draw Things](https://drawthings.ai) is the default engine: WAI-Illustrious (SDXL), FLUX.2 [klein]
  9B and Krea 2 Turbo render through `draw-things-cli`, one process per image, so nothing stays in memory
  between images. On an M1 Max beside the LLM that's faster than the other engines with the same or less memory
  (table below).
- Civitai LoRAs are converted to Draw Things' format as they're added (and once at start for any already there),
  so LoRA jobs render on Draw Things too. That needs Draw Things' LoRA converter, built from source (below).
- Each model's own engine stays available for what Draw Things can't do here (a LoRA it couldn't convert, a
  sampler with no Draw Things match):
  [ComfyUI](https://github.com/comfyanonymous/ComfyUI) for SDXL / SD 1.5 (and any checkpoint dropped into the
  models folder), and a small MLX engine (`mlx_engine.py`, based on [mflux](https://github.com/filipstrand/mflux))
  for FLUX.2 klein and Krea 2. Both are optional on macOS; on Linux, ComfyUI is the engine.
- Search and install Civitai LoRAs from the UI or from chat. Downloads are hash-checked and limited to
  safetensors files.
- When idle, the image models are unloaded to return memory to the LLM.

### Code *(optional)*
- A web front end for [Qwen Code](https://github.com/QwenLM/qwen-code)'s daemon (`qwen serve`).
- File edits inside the project folder are approved automatically. Commands, installs and anything
  outside the folder wait for you to tap Allow, even with no browser open.
- Agents that run one process per session are sandboxed: a Seatbelt profile (`sandbox-exec`) on macOS and
  bubblewrap on Linux, when installed (`code_sandbox.py`).

### Model API for coding agents *(optional)*
- `api_proxy.py` exposes the model under names such as `qwen4-35b-a3b` and `qwen4-35b-a3b-unfiltered`.
  The second name switches the LoRA on, which agents normally can't do because they can't send
  llama-server's per-request `lora` field.
- Each account gets its own API key from Settings. The proxy swaps it for llama-server's key and limits it
  to the model endpoints.

### Admin dashboard (`/admin`)
- Sign-in sessions, activity, token usage by account, source and model, and request timing, with CSV
  export.

## Architecture

```
browser ──► Cloudflare Access + Tunnel ──► server.py :8090 ──► llama-server :8080   (the model)
                                              │
                                              ├──► draw-things-cli        (all three, macOS) default
                                              ├──► ComfyUI :8188          (SDXL / SD 1.5)   LoRAs, Linux
                                              ├──► mlx_engine.py :8190    (FLUX.2, Krea 2)  LoRAs, optional
                                              ├──► qwen serve :4170       (Code mode)       optional
                                              └──► SearXNG :8888          (web search)      optional

coding agents ──► Cloudflare Tunnel ──► api_proxy.py :8081 ──► llama-server :8080           optional
```

All services listen on `127.0.0.1`. The only way in from outside is the tunnel.

## Requirements

- **macOS on Apple Silicon** or **Linux x86-64**. On macOS, services run under launchd and
  `draw-things-cli` renders the image models. **On Linux**, see [docs/linux.md](docs/linux.md): systemd user units ship in
  `deploy/systemd/`, image models run through ComfyUI, and there are AMD/ROCm notes. `hostos.py` holds
  the few places where the two differ.
- Python 3.11+
- A `llama-server` build and a GGUF model. Add an `--mmproj` file if you want image input.
- Enough memory for your model. Image models need roughly 10–14 GB on top of that.

## Quick start

> **Frith is in public beta** (current version: see [`VERSION`](VERSION) and the [changelog](CHANGELOG.md)).
> Expect rough edges, back up your data before upgrading, and please [report issues](https://github.com/frith-app/frith-app/issues).

### Option A: Frith Desktop app (easiest — zero terminal)

Download **Frith Desktop** from the [Releases page](https://github.com/frith-app/frith-app/releases): the `.dmg`
for macOS (Apple Silicon), the `-setup.exe` for Windows, or the `.deb` for Debian/Ubuntu. The beta builds are
not notarized or code-signed yet: on macOS, open Frith once, then allow it under **System Settings → Privacy &
Security → Open Anyway** (or run `xattr -dr com.apple.quarantine /Applications/Frith.app`); on Windows, choose
**More info → Run anyway** in SmartScreen.

Open **Frith Desktop** (built with Tauri v2 in [`desktop/`](desktop/README.md)), then click
**Set up this computer (1 click)**. Frith inspects your computer, picks a model that fits your memory,
downloads everything automatically, and opens right into Chat.

### Option B: One-command install (macOS, Linux, Windows)

No `sudo`, no Homebrew, and no manual Python setup required. This installs a private Python environment and
opens Frith's interactive **Setup Wizard** in your browser (with a **One-click Express Setup** button).
The commands below install the latest code on `main`; to install a specific release, use the `install.sh` /
`install.ps1` attached to it on the [Releases page](https://github.com/frith-app/frith-app/releases) (or set
`FRITH_REPO_BRANCH=v<version>`).

**macOS & Linux:**
```bash
curl -fsSL https://raw.githubusercontent.com/frith-app/frith-app/main/install.sh | bash
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/frith-app/frith-app/main/install.ps1 | iex
```

**Prefer double-clicking?** Download the repository ZIP, unzip it, and double-click **`Install Frith.command`**
(macOS) or **`Install Frith.bat`** (Windows).

Once installed, manage Frith anytime with the simple `frith` command:

```bash
frith          # open Frith in your browser (starts it if stopped)
frith setup    # re-open the Setup Wizard to change models or add Images / Code mode
frith status   # check whether Frith and the model server are running
frith doctor   # print detected hardware, tools, and config paths
frith stop     # stop background services
```

<details>
<summary>Manual setup (advanced)</summary>

This gets chat running by hand on one machine. Image, Code and the model API are add-ons you can turn on later.

1. **Start llama-server** with an API key file and the model alias the UI expects:

   ```bash
   mkdir -p ~/.config/frith && openssl rand -hex 32 > ~/.config/frith/api-key && chmod 600 ~/.config/frith/api-key
   ```

   ```bash
   llama-server -m /path/to/model.gguf --alias qwen4-35b-a3b --jinja -fa on -ngl 999 \
     --host 127.0.0.1 --port 8080 --api-key-file ~/.config/frith/api-key
   ```

   Optional extras:
   - `--mmproj` for image input.
   - `--lora-scaled /path/adapter.gguf:0` loads an adapter switched off. The *Unfiltered* profile then turns
     on adapter id 0 per request.

2. **Install the web UI:**

   ```bash
   git clone https://github.com/frith-app/frith-app.git ~/.local/share/frith-app
   ```

   ```bash
   cd ~/.local/share/frith-app && python3 -m venv venv && venv/bin/pip install -r requirements.txt
   ```

3. **Run it:**

   ```bash
   venv/bin/python server.py
   ```

   Open <http://127.0.0.1:8090>. With no config file, everything belongs to a single `local` account,
   which is also the admin.

</details>

> With no sign-in (`auth_mode` "local"), Frith only answers this computer: requests must be addressed to
> `localhost`/`127.0.0.1` and carry no proxy headers, and it refuses to listen on another address. To reach it
> from other devices, turn on built-in sign-in (`"auth_mode": "builtin"`) or Cloudflare Access.

## Configuration

All config and secrets live outside the repo, in `~/.config/frith/` (on Linux `$XDG_CONFIG_HOME/frith`;
`FRITH_CONFIG_DIR` overrides both). Every file is optional except `api-key`.

Installs from before the rename to Frith keep working as they are: with no `~/.config/frith/`, the app
reads `~/.config/qwen4/`; the old `QWEN4_*` variables still apply; the `local.qwen4.*` launchd agents
and `qwen4-*` systemd units are restarted under those names while the new ones aren't installed; the
image gallery stays in `~/ComfyUI-Shared/output/qwen-webui/` while there's no `output/frith/`; and the
browser's saved `qwen.*` keys move to `frith.*` on first load. To move over, rename the folder (and the
gallery folder) and reinstall the services under the new names.

| File | Used by | What it holds |
|---|---|---|
| `api-key` | server.py, api_proxy.py | llama-server's API key (first line). |
| `webui.json` | server.py | Main config, below. `FRITH_WEBUI_CONFIG` overrides the path. |
| `api-proxy.json` | api_proxy.py | Listen address, upstream, model names → LoRA settings. `FRITH_API_PROXY_CONFIG` overrides the path. |
| `api-keys.json` | server.py, api_proxy.py | Per-account API keys, written by the server. `FRITH_API_KEYS` overrides the path. |
| `imagegen.json` | imagegen.py | Engine URLs, models folder, extra models, disk and idle limits. See `DEFAULT_CFG` in `imagegen.py`. |
| `brave-api-key` | tools.py | Brave Search API key. Used if SearXNG isn't running. |
| `civitai-api-key` | imagegen.py | Civitai key. Set it from Settings; some downloads need it. |

### `webui.json`

```json
{
  "listen": "127.0.0.1",
  "port": 8090,
  "upstream": "http://127.0.0.1:8080",

  "auth_mode": "builtin",
  "public_url": "https://chat.example.com",

  "admins": ["you@example.com"],
  "code_users": ["you@example.com"],

  "api_public_url": "https://api.example.com",
  "api_key_viewers": ["you@example.com"],
  "api_users": "*",
  "api_models_from": "http://127.0.0.1:8081"
}
```

| Key | Meaning |
|---|---|
| `auth_mode` | `"builtin"` (built-in email/password + GitHub/Discord SSO), `"cloudflare"` (Cloudflare Access JWT backup), or `"local"` (no auth, `127.0.0.1` only). If omitted, existing `require_access` / `cf_*` configs keep using Cloudflare Access. |
| `trusted_proxies` | List of proxy peer IPs (default `["127.0.0.1", "::1"]`) whose `Cf-Connecting-Ip` / `X-Forwarded-For` headers are trusted for rate limiting and telemetry. |
| `require_access`, `cf_team_domain`, `cf_aud` | Cloudflare Access mode: verify the `Cf-Access-Jwt-Assertion` header on every request. Each Access email becomes an account with its own data. |
| `admins` | Emails that can open `/admin`. Without Access, the `local` account is admin. |
| `code_users` | Emails that get Code mode. |
| `api_public_url` | Public address of the model API, shown in Settings. |
| `api_key_viewers` | Emails shown llama-server's own key. |
| `api_users` | `"*"` or a list of emails. Matching accounts get a key of their own from Settings. **At startup, keys of accounts no longer listed are deleted.** |
| `api_models_from` | Where Settings lists model names. Point it at `api_proxy.py` to include its extra names. |
| `model_id`, `model_name` | The model's name on llama-server (`--alias`) and the name the page shows. |
| `code_daemon`, `code_home`, `code_service`, `code_models`, `code_containers` | Code mode overrides. See `codemode.py`. |
| `connectors_stdio_users`, `connectors_local_users` | `"*"` or a list of emails, besides admins, that may add MCP servers that run on this machine, or that live at private-network addresses. |
| `public_url` | This app's public address, used as the OAuth redirect for SSO and connector sign-ins. Without it, the address comes from the request (`Host` and proxy scheme headers). |

### Built-in authentication & SSO

Set `"auth_mode": "builtin"` in `webui.json` to use Frith's built-in sign-in instead of a Cloudflare Access redirect (a Cloudflare Tunnel can still route HTTPS traffic to `127.0.0.1:8090` with no Access policy in front).

1. **Initial admin setup:** Start `server.py` and open `/auth/setup` to create the first admin account and pick **Whitelist** (invite / pre-approved emails only) or **Open access**. Direct localhost requests can run setup immediately; remote requests require the one-time token printed to stdout and saved in `~/.config/frith/setup-token`. Reusing your existing email keeps all existing chats, memories, gallery items, and API keys.
2. **GitHub & Discord SSO:** Open `/admin#users` → **Access & SSO** to enable GitHub and/or Discord sign-in (neither requires app review):
   - **GitHub:** Create an OAuth App at <https://github.com/settings/developers> using the callback URL shown in `/admin#users` (`<public_url>/auth/sso/github/callback`), then paste the Client ID and Client Secret.
   - **Discord:** Create an application at <https://discord.com/developers/applications>, add `<public_url>/auth/sso/discord/callback` under **OAuth2 → Redirects**, then paste the Client ID and Client Secret.
   Users can sign in with a password, with SSO, or link both in **Settings → Account**.
3. **Managing users:** Use `/admin#users` (or `venv/bin/python auth.py create-admin|invite|reset-password|list-users`) to manage roles, whitelisted emails, one-time invite and password reset links, and active sessions.
4. **Cloudflare Access backup:** Keep `"auth_mode": "cloudflare"` (or `"require_access": true` with `cf_team_domain` and `cf_aud`) if you prefer delegating authentication to Cloudflare Zero Trust.

## Optional components

### Web search
`tools.py` tries these in order:
1. A [SearXNG](https://docs.searxng.org/) instance on `127.0.0.1:8888` with the JSON format enabled.
2. The Brave Search API, if `brave-api-key` exists.
3. Keyless `ddgs`.

SafeSearch is set by the server, never by the model. It turns off only while the Unfiltered adapter is on.

### Image generation
Models live in one shared folder, `~/ComfyUI-Shared` by default (the `shared` key in `imagegen.json`):

```
~/ComfyUI-Shared/models/
  checkpoints/   SDXL / SD 1.5 .safetensors (any file here shows up as a model)
  vae/           sdxl-vae-fp16-fix.safetensors
  loras/         Civitai downloads land here
  mlx/           flux2-klein-9b-8bit/, krea2-turbo-q4/   (mflux saves, only for MLX LoRA jobs)
```

Draw Things keeps its own models in the app's folder
(`~/Library/Containers/com.liuliu.draw-things/Data/Documents/Models`), which the CLI uses too. A model shows
up when either its Draw Things copy or its own engine's files are there; with only the Draw Things copy, it's
listed without LoRAs.

- **ComfyUI** on `127.0.0.1:8188`. Point its `extra_model_paths.yaml` at the shared folder. The built-in
  SDXL entry expects `WAI-Nsfw-Illustrious-17.safetensors`. You can change or add models through
  `"models"` in `imagegen.json`, using the same shape as `BUILTIN_MODELS`.
- **Draw Things** (macOS, the default): the setup wizard installs `draw-things-cli` for you. By hand, download it
  from the [draw-things-community releases](https://github.com/drawthingsai/draw-things-community/releases)
  (v26.1128 or later: older builds, including the Homebrew formula's at the time of writing, don't know Krea 2)
  into `~/.local/bin` and set `drawthings_cli` to it. The Draw Things app isn't needed to render. Then fetch the
  models:
  ```bash
  draw-things-cli models ensure --model flux_2_klein_9b_q6p.ckpt   # FLUX.2 klein 9B, 15.8 GB with text encoder and VAE
  draw-things-cli models ensure --model krea_2_turbo_i4x.ckpt      # Krea 2 Turbo, 12.4 GB with text encoder and VAE
  ```
  WAI-Illustrious is a Civitai checkpoint, so import it once in the Draw Things app and check that the
  prediction objective is epsilon, not v (a v import gives grey, washed-out images). The built-in entry expects
  `waiillustrioussdxl_v170_f16.ckpt`.
  `imagegen.json` keys: `drawthings` (on/off), `drawthings_cli` (path), `drawthings_models` (folder),
  `drawthings_loras` (convert LoRAs, on by default), `drawthings_lora_converter` (path; empty finds the build
  below). Samplers without a faithful Draw Things match (SDXL only), LoRAs without a Draw Things copy and CLI
  start failures go to the model's own engine.

  **LoRAs.** `draw-things-cli` can't read a Civitai `.safetensors` LoRA, and the release ships without Draw
  Things' LoRA converter. Build it from the source at the CLI's version (needs Xcode; about 10 minutes, ~0.6 GB),
  adding an executable target for `Apps/LoRAConverter` to `Package.swift` first, since upstream builds it with
  Bazel only:
  ```bash
  git clone --depth 1 --branch v26.1128.0 https://github.com/drawthingsai/draw-things-community.git ~/ComfyUI-Installs/draw-things-community
  ```
  ```swift
  // in Package.swift: products
  .executable(name: "LoRAConverter", targets: ["LoRAConverter"]),
  // targets
  .executableTarget(name: "LoRAConverter",
    dependencies: ["Diffusion", "ModelOp", "ModelZoo", .product(name: "NNC", package: "s4nnc"),
                   .product(name: "ArgumentParser", package: "swift-argument-parser")],
    path: "Apps/LoRAConverter"),
  ```
  ```bash
  cd ~/ComfyUI-Installs/draw-things-community && swift build -c release --product LoRAConverter
  ```
  After a restart, the web UI converts every LoRA without a copy, one at a time, into
  `<name>_lora_f16.ckpt` in Draw Things' models folder, and lists it in `custom_lora.json` (so the app sees it
  too). The LoRA's `.civitai.json` keeps the copy's file name under `drawthings`, and removing the LoRA removes
  the copy. `/api` LoRA lists carry each one's state in `drawthings`: `ready`, `queued`, `converting`, `failed`
  or `unsupported`.

  Measured on an M1 Max 64 GB beside an idle Qwen4 35B, 1024², 2026-12-05/06:

  | Model | Draw Things | Other engine |
  |---|---|---|
  | WAI-Illustrious, 18 steps | 37 s, 2.2 GB peak | ComfyUI 46 s, 11 GB |
  | FLUX.2 klein 9B (6-bit), 4 steps | 42 s, 9.9 GB peak, nothing held between images | MLX 4-bit 56 s, 10 GB first image, ~5 GB kept loaded |
  | Krea 2 Turbo (4-bit), 8 steps | 130 s, 1.6 GB footprint | MLX 4-bit 147 s, 10 GB |

  Draw Things maps weights from disk, so most of its memory is file-backed and the system can reclaim it.
- **MLX engine** (optional; for FLUX.2 klein and Krea 2 LoRAs when Draw Things LoRAs are off): give it its own venv (`pip install mlx mflux numpy`) and run
  `python mlx_engine.py` (port 8190).
  - Environment variables `MLX_ENGINE_*` override paths, bits, port and cache size. See the top of the file.
  - Krea 2 needs an 8-bit text encoder, made once with `python mlx_engine.py --krea-te8 <krea2 folder>`.
- Check the model licenses before you deploy. FLUX.2 [klein] is non-commercial. The Krea 2 Community
  License makes the deployer responsible for filtering content. This repo ships no prompt filter for
  Krea 2.

### Code mode
- Install Qwen Code and run `qwen serve --port 4170 --no-web --require-auth --workspace <project> ...`.
  Point Qwen Code's own settings at the model API.
- The web UI reads the daemon token from `~/.config/qwen-code/server-token` and the project list from
  `projects.json` in the same folder.
- It restarts the daemon with `launchctl kickstart` on macOS (`local.frith.code`) or `systemctl --user restart`
  on Linux (`frith-code`) using the service named in `code_service`. Set `code_service` to `null` to turn that off.
- Your messages have the same tools as in Chat (copy, edit), plus **Rewind** (go back to before a message,
  optionally putting back the files changed since) and **Fork** (under each reply: a new session with the
  conversation up to there). They need an agent that can do it: Qwen Code's daemon can; ACP agents don't, and
  the page hides what an agent lacks (`capabilities.rewind` / `.fork`).

### Model API proxy
Copy the example config from the docstring at the top of `api_proxy.py` into
`~/.config/frith/api-proxy.json`, then run:

```bash
venv/bin/python api_proxy.py
```

Adapter ids are the ones llama-server lists on `GET /lora-adapters`. Manage account keys from a terminal
with:

```bash
venv/bin/python api_keys.py list
```

### Cloudflare Tunnel and Access
- Route one hostname to `http://127.0.0.1:8090` (the UI). If you want the public API, route a second one
  to `:8081`.
- Put an Access application in front of the UI hostname, then copy its AUD tag and your team domain into
  `webui.json`.
- The server sends a keep-alive every 15 s so streams survive Cloudflare's 100-second idle limit.

## Running as services (macOS)

Each process runs as a launchd agent in `~/Library/LaunchAgents/`. The names used here are
`local.frith.server` (llama-server), `local.frith.app`, `local.frith.apiproxy`, `local.frith.code`,
`local.comfyui.engine`, `local.mlx.engine` and the `cloudflared` tunnel. A minimal agent for the web UI:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.frith.app</string>
  <key>ProgramArguments</key><array>
    <string>/Users/YOU/.local/share/frith-app/venv/bin/python</string>
    <string>-I</string>
    <string>/Users/YOU/.local/share/frith-app/server.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/Users/YOU/Library/Logs/frith/webui.log</string>
  <key>StandardErrorPath</key><string>/Users/YOU/Library/Logs/frith/webui.log</string>
</dict></plist>
```

Load the agent:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.frith.app.plist
```

Restart it after changes:

```bash
launchctl kickstart -k gui/$(id -u)/local.frith.app
```

## Customization

Frith was tuned for one setup. These are the places to change for yours:

- **Model name.** Set `model_id` (the name sent to llama-server, i.e. its `--alias`) and `model_name` (what
  the page shows) in `webui.json`. They default to `qwen4-35b-a3b` and "Qwen4 35B". Code mode uses
  `model_id` and `model_id-unfiltered`; rename the entries in `api-proxy.json` to match.
- **Branding.** The mark and logo are `static/frith-*.svg` (source and alternates in `design/frith-logo/`),
  the app icons are `static/icon*` and `static/favicon*`, and the name appears in `static/index.html`,
  `static/admin.html` and `static/manifest.webmanifest`. The welcome card is in `static/welcome.js`.
- **The Unfiltered profile** expects a LoRA at adapter id 0 (`profiles.py`, `api_proxy.py`). With no
  adapter loaded, the switch stays hidden.
- **Ports and service names** are defaults in each module, and most can be set in config.
- **Memory tuning.** `MAX_RUNNING` in `server.py`, the idle timeout in `imagegen.json`, and the bit depth
  and tile size in `mlx_engine.py` were tuned for a 64 GB Mac running a ~50 GB model.
- `docs/superpowers/` has the design notes behind each feature. Read them if you want to know why
  something works the way it does.

## Data

Runtime data stays in the repo folder but is git-ignored:

- `data/app.db` holds chats, settings and memories.
- `data/telemetry.db` holds the admin dashboard's data.
- `data/files/` holds uploads.
- `data/activity.json` and `data/push-subs.json` hold activity marks and each device's push subscription.
  The push (VAPID) key pair is made on first use in `~/.config/frith/vapid.json`.
- `jobs/` holds finished replies for 7 days.

Image gallery files and the LoRA ownership list are stored outside the repo, in
`~/ComfyUI-Shared/output/frith/`. Back up `data/` and that folder if they matter to you. Secrets are
never stored in the repo.

## Development

```bash
venv/bin/python -m unittest discover tests
```

Most tests use temporary folders and mocked network calls. Static files are read from disk on each request,
so front-end changes show up on reload without restarting the server.

### Versions and releases

The version lives in [`VERSION`](VERSION) (semver; betas are `X.Y.Z-beta.N`). To cut a release:

```bash
python3 scripts/set_version.py 0.1.0-beta.2   # writes VERSION and the desktop app's copies
# add a "## [0.1.0-beta.2]" section to CHANGELOG.md, commit, then:
git tag v0.1.0-beta.2 && git push origin v0.1.0-beta.2
```

The tag runs [`release.yml`](.github/workflows/release.yml): it checks the tag against `VERSION`, builds Frith
Desktop for macOS, Windows and Linux, and publishes a GitHub Release (a pre-release for `-alpha`/`-beta`/`-rc`)
with the changelog section as its notes. The app shows its version in Settings → Data, and `frith --version`
prints it.

### Design system

Frith's look is a small, strict system, written down in [DESIGN.md](DESIGN.md) and implemented in
`static/frith.css`, which every page loads first:

- **Tiles on a black ground.** Working surfaces are rounded tiles separated by a narrow gutter; navigation
  sits on the ground itself.
- **Two voices.** Uncut Sans for titles and large text,
  [Inter](https://rsms.me/inter/) for everything you read or operate.
- **Functional color only.** One cobalt accent, signal orange for "needs your attention", green and red for
  status.
- **The lit doorway.** The mark's dawn gradient appears only on the mark and on "Frith is working right now"
  states, never on buttons or decoration.

Read DESIGN.md before changing anything in `static/`.

### Repo layout

```
server.py        HTTP server, auth, chat jobs, tool loop, routes
store.py         per-account sqlite storage (chats, settings, files, memories)
profiles.py      profiles and memories
tools.py         web_search, fetch_url (SSRF-safe)
media.py         uploads and the image proxy
imagegen.py      Image mode: models, queue, gallery, ComfyUI/MLX clients, Civitai
imageskill.py    the chat model's image tools (Danbooru prompts, queue, settings)
mlx_engine.py    standalone MLX image engine (own venv)
codemode.py      Code mode routes;  code_bridge.py  daemon bridge;  code_policy.py  approval rules
hostos.py        what differs between macOS and Linux (config dir, caches, service restarts)
api_proxy.py     model-name/LoRA proxy and per-account key swap;  api_keys.py  key store and CLI
telemetry.py     usage and activity recording;  admin.py  dashboard routes
notify.py        activity marks (running / needs approval / finished) and Web Push
deploy/          systemd user units and the Qwen Code launcher for Linux
static/          the web app (vendored highlight.js, KaTeX, Mermaid in static/vendor)
tests/           unittest suite
design/          logo explorations and the build script for the mark
docs/            design specs and plans; docs/assets/ holds README images
DESIGN.md        the Frith design system
```

## Contributing

Issues and pull requests are welcome. A few things keep changes easy to review:

- Keep it dependency-light. No build step, no front-end framework; new pip packages need a good reason.
- Follow [DESIGN.md](DESIGN.md) for anything visual, and use the tokens in `static/frith.css` rather than new
  colors or sizes.
- Add or update tests in `tests/` for server changes, and run the suite before opening a pull request.
- Never commit secrets or runtime data. Config lives in `~/.config/frith/`; `data/` and `jobs/` are
  git-ignored.

## Security

Frith has three sign-in modes: built-in accounts (`"auth_mode": "builtin"`, with optional GitHub/Discord
sign-in), Cloudflare Access, or none. With none, the server only answers direct requests to `localhost` from
this computer, and whoever uses it there is the admin. If you find a vulnerability, please report it privately through
[GitHub's security advisories](https://github.com/frith-app/frith-app/security/advisories/new)
rather than in a public issue.

## License

[MIT](LICENSE). Vendored libraries keep their own licenses: KaTeX (MIT, included), highlight.js
(BSD-3-Clause), Mermaid (MIT), and the Inter and Uncut Sans fonts (SIL Open Font License, included). Image models have their own licenses too (see
[Image generation](#image-generation)).

## Acknowledgements

Frith is built with [llama.cpp](https://github.com/ggml-org/llama.cpp), [Qwen](https://github.com/QwenLM),
[Qwen Code](https://github.com/QwenLM/qwen-code), [ComfyUI](https://github.com/comfyanonymous/ComfyUI),
[Draw Things](https://drawthings.ai), [MLX](https://github.com/ml-explore/mlx) and
[mflux](https://github.com/filipstrand/mflux), and is set in Inter (Rasmus Andersson, OFL) and Uncut Sans
(Kasper Nordkvist, OFL).
