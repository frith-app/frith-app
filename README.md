<p align="center">
  <img src="docs/assets/shiel-banner.svg" alt="Shiel: a private, self-hosted AI workspace. Chat, images and code, on hardware you own." width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-1D4AF2?style=flat-square&labelColor=0A0A0B"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-1D4AF2?style=flat-square&labelColor=0A0A0B">
  <a href="https://github.com/shiel-app/shiel-app/releases"><img alt="Release" src="https://img.shields.io/github/v/release/shiel-app/shiel-app?include_prereleases&style=flat-square&labelColor=0A0A0B&color=1D4AF2"></a>
  <img alt="Platforms: macOS (Apple Silicon), Windows and Linux" src="https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-1D4AF2?style=flat-square&labelColor=0A0A0B">
  <img alt="No build step" src="https://img.shields.io/badge/build%20step-none-1D4AF2?style=flat-square&labelColor=0A0A0B">
</p>

<p align="center">
  <a href="https://shiel.app">Website</a> ·
  <a href="https://docs.shiel.app">Docs</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-you-get">Features</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#documentation">Reference</a> ·
  <a href="#contributing">Contributing</a>
</p>

> **shiel** /ʃiːl/ *noun · Scots*: shelter, refuge, protection.

**Shiel** is a self-hosted AI workspace for a local model served by
[llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`. It gives you chat, image generation and a
coding agent in one installable web app, on hardware you own, shared with the few people you choose. Your
conversations stay on your machine; only the web searches, pages and connectors you use reach the internet.

It was built to run Qwen4 35B-A3B on a single Mac (M1 Max, 64 GB) and runs on Linux too. There is no build
step and no JavaScript framework: the server is Python with a handful of pip packages, and the app is plain
HTML, CSS and JavaScript in `static/`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshot-chat-dark.png">
  <img alt="Shiel's chat screen: the sidebar on the left, the doorway mark and the heading &quot;What are you working on?&quot; in the middle, and the message box below." src="docs/assets/screenshot-chat-light.png">
</picture>

## Highlights

- **Private by default.** The model, your chats and your files stay on your machine. All services listen on
  `127.0.0.1`; the way in from outside is a tunnel you set up, such as Cloudflare Tunnel.
- **One-click setup.** A desktop app or a one-line installer inspects your hardware, picks a model that fits
  your memory, downloads everything and opens straight into chat.
- **Resumable replies.** Generation runs as a server-side job, so a reply keeps going when the tab closes
  or the phone sleeps, and every device picks the stream up where it left off.
- **Chat, Image and Code in one app.** All three modes share accounts, notifications and one consistent
  interface.
- **Bring your own tools.** Remote MCP servers, skills and Claude plugins per account, with OAuth sign-in and
  per-tool approval.
- **Built for a small group.** Everyone gets their own account with their own chats, profiles, memories,
  connectors, gallery and API key. Sign in with email and password, GitHub or Discord, or put Cloudflare Access
  in front.
- **Bring your history.** Import from Hermes Agent or Open WebUI.

## Quick start

> **Shiel is in public beta** (current version: see [`VERSION`](VERSION) and the [changelog](CHANGELOG.md)).
> Expect rough edges, back up your data before upgrading, and please [report issues](https://github.com/shiel-app/shiel-app/issues).

### Option A: Shiel Desktop (easiest, no terminal)

Download **Shiel Desktop** from the [Releases page](https://github.com/shiel-app/shiel-app/releases): the `.dmg`
for macOS (Apple Silicon), the `-setup.exe` for Windows, or the `.deb` for Debian/Ubuntu. The beta builds are
not notarized or code-signed yet: on macOS, open Shiel once, then allow it under **System Settings → Privacy &
Security → Open Anyway** (or run `xattr -dr com.apple.quarantine /Applications/Shiel.app`); on Windows, choose
**More info → Run anyway** in SmartScreen.

Open **Shiel Desktop** (a native Tauri v2 app, built from [`desktop/`](desktop/README.md)), then
click **Set up this computer (1 click)**. Shiel inspects your computer, picks a model that fits your memory,
downloads everything and opens right into Chat. The desktop app also keeps your chat history, Code sessions
and gallery readable offline.

### Option B: One-command install (macOS, Linux, Windows)

No `sudo`, no Homebrew and no manual Python setup. The installer creates a private Python environment and opens
Shiel's **Setup Wizard** in your browser, with a **One-click Express Setup** button. The commands below install
the latest code on `main`; to install a specific release, use the `install.sh` / `install.ps1` attached to it on
the [Releases page](https://github.com/shiel-app/shiel-app/releases) (or set `SHIEL_REPO_BRANCH=v<version>`).

**macOS and Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/shiel-app/shiel-app/main/install.sh | bash
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/shiel-app/shiel-app/main/install.ps1 | iex
```

**Prefer double-clicking?** Download the repository ZIP, unzip it, and double-click **`Install Shiel.command`**
(macOS) or **`Install Shiel.bat`** (Windows).

Once installed, the `shiel` command manages everything:

```bash
shiel          # open Shiel in your browser (starts it if stopped)
shiel setup    # re-open the Setup Wizard to change models or add Image / Code mode
shiel status   # check whether Shiel and the model server are running
shiel doctor   # print detected hardware, tools and config paths
shiel logs     # show recent server logs
shiel restart  # restart background services
shiel stop     # stop background services
shiel update   # update to the newest release (see below)
shiel uninstall  # remove Shiel from this computer (see below)
```

#### Updating

```bash
shiel update --check         # only say whether a newer release exists
shiel update                 # install it: stops Shiel, updates, starts it again, prints old -> new
shiel update --beta          # include pre-releases (automatic when you're already on a beta)
shiel update --version v0.1.0-beta.3   # install a specific release (also to go back)
```

`shiel update` asks GitHub for Shiel's releases only when you run it, then runs that release's own installer
in bootstrap-only mode, so the Setup Wizard doesn't reopen. Your settings, accounts, chats, models and the
Python environment stay. Settings → Data also has a **Check for updates** link; it asks only when pressed.

Re-running the one-line installer updates an existing install too: it installs `SHIEL_REPO_BRANCH` (a
branch or a tag, default `main`; a release's attached installer defaults to its own tag). A git checkout is
moved to that ref unless it has local changes; an archive install gets the new code copied over it, keeping
`venv/`, `models/`, `bin/`, `data/` and `jobs/`. The ref used is written to `.shiel-ref` in the app folder.

#### Uninstalling

```bash
shiel uninstall --dry-run       # list what would be removed, and how big it is
shiel uninstall                 # list it, ask, then remove it
shiel uninstall --keep-config   # keep ~/.config/shiel (settings, accounts, API keys, chats)
```

This stops Shiel and removes its services (launchd agents `local.shiel.*`, systemd user units `shiel-*`, or the
Windows scheduled task "Shiel"), the `shiel` command, the app folder (including downloaded models), logs, the
`shiel-searxng` Docker container and, unless `--keep-config`, the config folder. Qwen Code and ComfyUI are
removed only if the Setup Wizard installed them; `~/ComfyUI-Shared` and `uv` are left in place. Nothing outside
your home folder is touched, and symlinks are removed without following them.

<details>
<summary><b>Manual setup</b> (advanced: run every piece by hand)</summary>

&nbsp;

This gets chat running by hand on one machine. Image, Code and the model API are add-ons you can turn on later.

1. **Start llama-server** with an API key file and the model alias the UI expects:

   ```bash
   mkdir -p ~/.config/shiel && openssl rand -hex 32 > ~/.config/shiel/api-key && chmod 600 ~/.config/shiel/api-key
   ```

   ```bash
   llama-server -m /path/to/model.gguf --alias qwen4-35b-a3b --jinja -fa on -ngl 999 \
     --host 127.0.0.1 --port 8080 --api-key-file ~/.config/shiel/api-key
   ```

   Optional extras:
   - `--mmproj` for image input.
   - `--lora-scaled /path/adapter.gguf:0` loads an adapter switched off. The *Unfiltered* profile then turns
     on adapter id 0 per request. The Setup Wizard downloads
     [OpenUncensored's Qwen4 35B-A3B LoRA](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA)
     and converts it to GGUF for you (`lora_gguf.py`); llama.cpp needs a build that supports it.

2. **Install the web UI:**

   ```bash
   git clone https://github.com/shiel-app/shiel-app.git ~/.local/share/shiel-app
   ```

   ```bash
   cd ~/.local/share/shiel-app && python3 -m venv venv && venv/bin/pip install -r requirements.txt
   ```

3. **Run it:**

   ```bash
   venv/bin/python server.py
   ```

   Open <http://127.0.0.1:8090>. With no config file, everything belongs to a single `local` account,
   which is also the admin.

</details>

> [!WARNING]
> With `auth_mode` set to `local` (or no config at all), Shiel only answers this computer: requests must be
> addressed to `localhost`/`127.0.0.1` and carry no proxy headers, and it refuses to listen on another address.
> To reach it from other devices, turn on built-in sign-in or Cloudflare Access first. See
> [Accounts and sign-in](#accounts-and-sign-in).

### Requirements

- **macOS on Apple Silicon** or **Linux x86-64**. On macOS, services run under launchd and `draw-things-cli`
  renders the image models. On Linux, see [docs/linux.md](docs/linux.md): systemd user units ship in
  `deploy/systemd/`, image models run through ComfyUI, and there are AMD/ROCm notes. `hostos.py` holds the few
  places where the two differ. Windows has an installer script but is not a tested target yet.
- Python 3.11+ (the installer sets one up for you).
- A `llama-server` build and a GGUF model (the Setup Wizard downloads both). Add an `--mmproj` file for image
  input.
- Enough memory for your model. Image models need roughly 10–14 GB on top of that.

## What you get

Open any section to see what it covers.

<details>
<summary><b>💬 Chat</b>: background replies, tools, profiles, notifications</summary>

&nbsp;

- Replies run as background jobs on the server, so they keep going if the tab closes or the phone sleeps.
  Pages reconnect and replay the stream from where they left off.
- Tools: web search (SearXNG, Brave or keyless `ddgs`), and a page/PDF reader that only connects to public
  addresses.
- Upload images, PDFs, Word files and text. Remote images are loaded through the server, so the page's CSP
  stays `img-src 'self'`.
- Markdown, code highlighting, KaTeX and Mermaid render in the page.
- **Profiles** (such as *Normal* and *Unfiltered*) each have their own instructions, knowledge and memories.
  A profile can also switch on a LoRA adapter in llama-server.
- **Memory you approve.** With *Ask me before remembering* on, notes Shiel wants to keep (or forget) show up as
  cards under the reply (Remember / Edit / Not now) and in the profile's Memory settings. Notes picked up while
  reading web pages or apps always wait for your OK.
- Chats, settings and files are stored per account on the server, so they show up on every device. Edits
  carry a revision number, so one device can't silently overwrite another's changes.
- Installs as a PWA.
- Sidebar rows and the Chat / Image / Code tabs show what's working, what needs approval, and what finished
  since you last looked, on every device.
- Push notifications (per device, turned on in Settings) when a Code session needs approval or a reply,
  Code task, or batch of images finishes, unless you're using the app at that moment. On iPhone and iPad they
  need the app added to the Home Screen (iOS 16.4+); Android and desktop browsers work in a tab.

</details>

<details>
<summary><b>🔌 Connectors</b>: MCP servers, skills and Claude plugins</summary>

&nbsp;

- A Connectors page (the Connectors button in the sidebar footer, `/connectors`, or Settings) to add and
  remove remote MCP servers, skills and Claude plugins. Each account picks its own; nobody else sees them.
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

</details>

<details>
<summary><b>🎨 Image</b> <i>(optional)</i>: render queue, gallery, LoRAs</summary>

&nbsp;

- A render queue fed by the Image tab and by the chat model's `generate_image` / `queue_images` tools, with a
  live preview while it samples and a gallery per account.
- On macOS, [Draw Things](https://drawthings.ai) is the default engine: WAI-Illustrious (SDXL), FLUX.2 [klein]
  9B and Krea 2 Turbo render through `draw-things-cli`, one process per image, so nothing stays in memory
  between images. On an M1 Max beside the LLM that's faster than the other engines with the same or less memory
  ([measurements](#image-generation)).
- Civitai LoRAs are converted to Draw Things' format as they're added (and once at start for any already there),
  so LoRA jobs render on Draw Things too. That needs Draw Things' LoRA converter, built from source
  ([steps](#image-generation)).
- Each model's own engine stays available for what Draw Things can't do here (a LoRA it couldn't convert, a
  sampler with no Draw Things match): [ComfyUI](https://github.com/comfyanonymous/ComfyUI) for SDXL / SD 1.5
  (and any checkpoint dropped into the models folder), and a small MLX engine (`mlx_engine.py`, based on
  [mflux](https://github.com/filipstrand/mflux)) for FLUX.2 klein and Krea 2. Both are optional on macOS; on
  Linux, ComfyUI is the engine.
- Search and install Civitai LoRAs from the UI or from chat. Downloads are hash-checked and limited to
  safetensors files.
- When idle, the image models are unloaded to return memory to the LLM.

</details>

<details>
<summary><b>⌨️ Code</b> <i>(optional)</i>: a coding agent in your browser, sandboxed</summary>

&nbsp;

- A web front end for coding agents, with an **agent picker** per session. Code mode talks to agents through an
  adapter interface: the shared [Qwen Code](https://github.com/QwenLM/qwen-code) daemon (`qwen serve`) is built
  in, and agents that speak the Agent Client Protocol run as one private process per session. Definitions live
  in `code_agents.json` (Qwen Code is verified; OpenCode is listed but off until you allow unverified agents),
  and admins choose which are on in `webui.json`.
- File edits inside the project folder are approved automatically. Commands, installs and anything outside
  the folder wait for you to tap Allow, even with no browser open.
- **Sandboxed agents.** Per-session agent processes run in a sandbox: Seatbelt on macOS, bubblewrap on Linux.
  Sessions show their sandbox status and any blocked steps. The shared `qwen serve` daemon can be launched
  sandboxed too.
- **Projects belong to accounts.** Each project has an owner and can be shared with other accounts.
- **Add a project from GitHub.** *Add GitHub repo…* opens a searchable picker of the repositories in your connected
  GitHub account. Private repos clone with that account's token, which never reaches the command line or
  `.git/config`. Shiel Desktop also has *Add local folder…* with a native folder chooser.
- Sessions remember which agent they ran on, and resume where they left off.
- Shiel Desktop mirrors session transcripts, diffs and tool runs for offline reading through a read-only
  `/history` endpoint.

</details>

<details>
<summary><b>🔑 Model API</b> <i>(optional)</i>: use your model from other coding agents</summary>

&nbsp;

- `api_proxy.py` exposes the model under names such as `qwen4-35b-a3b` and `qwen4-35b-a3b-unfiltered`. The
  second name switches the LoRA on, which agents normally can't do because they can't send llama-server's
  per-request `lora` field.
- Each account gets its own API key from Settings. The proxy swaps it for llama-server's key and limits it
  to the model endpoints.

</details>

<details>
<summary><b>📥 Import</b>: bring chats over from Hermes Agent or Open WebUI</summary>

&nbsp;

- **Settings → Import from another app** walks you through getting the export out of the other app, uploading
  it, previewing what will come in, then importing. The server does the work as a background job, so you can
  leave the page and come back.
- **Hermes Agent**: sessions, memories, skills and MCP servers.
- **Open WebUI**: chat trees (as versions and branches), files, notes, prompts and servers, from either storage
  layout. Multi-person sources can be mapped to accounts or limited to your own.
- Imports are idempotent: running one again brings in only what's left. Imported skills and memories wait for
  your OK before they're used.

</details>

<details>
<summary><b>🛡️ Accounts, admin and telemetry</b></summary>

&nbsp;

- Built-in sign-in with email and password, plus GitHub and Discord SSO ([setup](#accounts-and-sign-in)).
  Cloudflare Access still works as an alternative.
- **Admin dashboard** at `/admin`: sign-in sessions, activity, token usage by account, source and model,
  request timing, and CSV export.
- A **System** tab shows live telemetry for the computer Shiel runs on.
- Users, roles, invite links and password resets are managed from `/admin#users` or the `shiel/accounts/auth.py` command line.

</details>

## Obsidian vaults

Open **Settings → Obsidian Vault** to create a private vault on the Shiel host or link a vault already there.
For a private vault, copy the folder path shown in Settings and open it as a vault in Obsidian. Shiel creates
one directory per account under `~/Shiel Vaults/` on the host, outside the app's installation folder.
Back up that directory with your other vaults.

When connecting an existing vault, enter the folders Shiel can read, or enter `.` to allow the whole vault.
You can also designate a Markdown file in those folders as instructions. Shiel searches notes by keyword
and asks before creating a knowledge note. Its new notes and saved memories live under `Shiel/Profiles/` in
the vault, with a folder for each profile. Existing Shiel memories are copied into the vault when it is
connected. Edits made in Obsidian are available on the next read or chat turn.

For a server with sign-in enabled, the host operator can authorize an existing vault by setting
`"obsidian_vault_paths": {"user@example.com": "/absolute/path/to/vault"}` in `webui.json` and restarting Shiel.
The path must be available to the Shiel service. A server using a separate copy of the vault can rely on its
existing bidirectional sync to move changes between devices.

## Architecture

```
browser / Shiel Desktop ──► tunnel (optional) ──► server.py :8090 ──► llama-server :8080   (the model)
                                                     │
                                                     ├──► draw-things-cli        (all three, macOS) default
                                                     ├──► ComfyUI :8188          (SDXL / SD 1.5)   LoRAs, Linux
                                                     ├──► mlx_engine.py :8190    (FLUX.2, Krea 2)  LoRAs, optional
                                                     ├──► qwen serve :4170       (Code mode)       optional
                                                     ├──► ACP agent processes    (Code mode)       optional, sandboxed
                                                     └──► SearXNG :8888          (web search)      optional

coding agents ──► tunnel (optional) ──► api_proxy.py :8081 ──► llama-server :8080               optional
```

All services listen on `127.0.0.1`. The only way in from outside is the tunnel you set up.

## Configuration

All config and secrets live outside the repo, in `~/.config/shiel/` (on Linux `$XDG_CONFIG_HOME/shiel`;
`SHIEL_CONFIG_DIR` overrides both). Every file is optional except `api-key`.

<details>
<summary><b>Config files</b></summary>

&nbsp;

| File | Used by | What it holds |
|---|---|---|
| `api-key` | server.py, api_proxy.py | llama-server's API key (first line). |
| `webui.json` | server.py | Main config ([below](#webuijson)). `SHIEL_WEBUI_CONFIG` overrides the path. |
| `api-proxy.json` | api_proxy.py | Listen address, upstream, model names → LoRA settings. `SHIEL_API_PROXY_CONFIG` overrides the path. |
| `models.json` | shiel/runtime/registry.py, api_proxy.py, server.py | Optional multi-model registry, task aliases (`shiel:fast`, `shiel:code`, `shiel:vision`), and Model Broker swap/yield policy. `SHIEL_MODELS_CONFIG` overrides the path. |
| `api-keys.json` | server.py, api_proxy.py | Per-account API keys, written by the server. `SHIEL_API_KEYS` overrides the path. |
| `imagegen.json` | shiel/image/imagegen.py | Engine URLs, models folder, extra models, disk and idle limits. See `DEFAULT_CFG` in `shiel/image/imagegen.py`. |
| `brave-api-key` | shiel/chat/tools.py | Brave Search API key. Used if SearXNG isn't running. |
| `civitai-api-key` | shiel/image/imagegen.py | Civitai key. Set it from Settings; some downloads need it. |

</details>

<details>
<summary><b><code>webui.json</code></b>: every key, with an example</summary>

<a id="webuijson"></a>&nbsp;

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
| `auth_mode` | `"builtin"` (built-in email/password + GitHub/Discord SSO), `"cloudflare"` (Cloudflare Access JWT), or `"local"` (no auth, `127.0.0.1` only). If omitted, existing `require_access` / `cf_*` configs keep using Cloudflare Access. |
| `trusted_proxies` | List of proxy peer IPs (default `["127.0.0.1", "::1"]`) whose `Cf-Connecting-Ip` / `X-Forwarded-For` headers are trusted for rate limiting and telemetry. |
| `require_access`, `cf_team_domain`, `cf_aud` | Cloudflare Access mode: verify the `Cf-Access-Jwt-Assertion` header on every request. Each Access email becomes an account with its own data. |
| `admins` | Emails that can open `/admin`. Without auth, the `local` account is admin. |
| `code_users` | Emails that get Code mode. |
| `code_agents` | `{"enabled": [...], "default": "..."}`: which Code agents from `code_agents.json` are on. `allow_unverified` turns on definitions marked `"verified": false`. |
| `api_public_url` | Public address of the model API, shown in Settings. |
| `api_key_viewers` | Emails shown llama-server's own key. |
| `api_users` | `"*"` or a list of emails. Matching accounts get a key of their own from Settings. **At startup, keys of accounts no longer listed are deleted.** |
| `api_models_from` | Where Settings lists model names. Point it at `api_proxy.py` to include its extra names and enable Model Broker coordination. |
| `broker`, `use_broker_for_chat` | Optional explicit Model Broker URL (defaults to `api_models_from` for status/control) and flag to route web chat turns through the Broker for multi-model hot-swapping. |
| `model_id`, `model_name` | The model's name on llama-server (`--alias`) and the name the page shows. |
| `code_daemon`, `code_home`, `code_service`, `code_models`, `code_containers` | Code mode overrides. See `shiel/code/codemode.py`. |
| `connectors_stdio_users`, `connectors_local_users` | `"*"` or a list of emails, besides admins, that may add MCP servers that run on this machine, or that live at private-network addresses. |
| `public_url` | This app's public address, used as the OAuth redirect for SSO and connector sign-ins. Without it, the address comes from the request (`Host` and proxy scheme headers). |

</details>

### Accounts and sign-in

<details>
<summary><b>Built-in authentication and SSO</b>: first admin, GitHub, Discord, user management</summary>

&nbsp;

Set `"auth_mode": "builtin"` in `webui.json` to use Shiel's built-in sign-in instead of a Cloudflare Access
redirect. A Cloudflare Tunnel can still route HTTPS traffic to `127.0.0.1:8090` with no Access policy in front.

1. **Initial admin setup:** Start `server.py` and open `/auth/setup` to create the first admin account and pick
   **Whitelist** (invite / pre-approved emails only) or **Open access**. Direct localhost requests can run
   setup immediately; remote requests require the one-time token printed to stdout and saved in
   `~/.config/shiel/setup-token`. Reusing your existing email keeps all existing chats, memories, gallery items
   and API keys.
2. **GitHub and Discord SSO:** Open `/admin#users` → **Access & SSO** to enable either (neither requires app
   review):
   - **GitHub:** Create an OAuth App at <https://github.com/settings/developers> using the callback URL shown in
     `/admin#users` (`<public_url>/auth/sso/github/callback`), then paste the Client ID and Client Secret.
   - **Discord:** Create an application at <https://discord.com/developers/applications>, add
     `<public_url>/auth/sso/discord/callback` under **OAuth2 → Redirects**, then paste the Client ID and Client
     Secret.

   Users can sign in with a password, with SSO, or link both in **Settings → Account**.
3. **Managing users:** Use `/admin#users` (or `venv/bin/python -m shiel.accounts.auth create-admin|invite|reset-password|list-users`)
   to manage roles, whitelisted emails, one-time invite and password reset links, and active sessions.
4. **Cloudflare Access instead:** Keep `"auth_mode": "cloudflare"` (or `"require_access": true` with
   `cf_team_domain` and `cf_aud`) if you prefer delegating authentication to Cloudflare Zero Trust.

</details>

<details>
<summary><b>Upgrading from qwen4-webui</b>: what keeps working after the rename</summary>

&nbsp;

Installs from before the rename to Shiel keep working as they are: with no `~/.config/shiel/`, the app reads
`~/.config/qwen4/`; the old `QWEN4_*` variables still apply; the `local.qwen4.*` launchd agents and `qwen4-*`
systemd units are restarted under those names while the new ones aren't installed; the image gallery stays in
`~/ComfyUI-Shared/output/qwen-webui/` while there's no `output/shiel/`; and the browser's saved `qwen.*` keys
move to `shiel.*` on first load. To move over, rename the folder (and the gallery folder) and reinstall the
services under the new names.

</details>

## Optional components

The Setup Wizard can install and configure all of these. The notes below are for doing it by hand or changing
what the wizard picked.

<details>
<summary><b>Web search</b></summary>

&nbsp;

`shiel/chat/tools.py` tries these in order:

1. A [SearXNG](https://docs.searxng.org/) instance on `127.0.0.1:8888` with the JSON format enabled.
2. The Brave Search API, if `brave-api-key` exists.
3. Keyless `ddgs`.

SafeSearch is set by the server, never by the model. It turns off only while the Unfiltered adapter is on.

</details>

<details>
<summary><b>Image generation</b>: model folders, Draw Things, LoRA converter, benchmarks, MLX</summary>

<a id="image-generation"></a>&nbsp;

Models live in one shared folder, `~/ComfyUI-Shared` by default (the `shared` key in `imagegen.json`):

```
~/ComfyUI-Shared/models/
  checkpoints/   SDXL / SD 1.5 .safetensors (any file here shows up as a model)
  vae/           sdxl-vae-fp16-fix.safetensors
  loras/         Civitai downloads land here
  mlx/           flux2-klein-9b-8bit/, krea2-turbo-q4/   (mflux saves, only for MLX LoRA jobs)
```

Draw Things keeps its own models in the app's folder
(`~/Library/Containers/com.liuliu.draw-things/Data/Documents/Models`), which the CLI uses too. A model shows up
when either its Draw Things copy or its own engine's files are there; with only the Draw Things copy, it's
listed without LoRAs.

**ComfyUI** runs on `127.0.0.1:8188`. Point its `extra_model_paths.yaml` at the shared folder. The built-in SDXL
entry expects `WAI-Nsfw-Illustrious-17.safetensors`. You can change or add models through `"models"` in
`imagegen.json`, using the same shape as `BUILTIN_MODELS`.

**Draw Things** (macOS, the default): the setup wizard installs `draw-things-cli` for you. By hand, download it
from the [draw-things-community releases](https://github.com/drawthingsai/draw-things-community/releases)
(v26.1128 or later: older builds, including the Homebrew formula's at the time of writing, don't know Krea 2)
into `~/.local/bin` and set `drawthings_cli` to it. The Draw Things app isn't needed to render, but the live
previews are: the release CLI lacks the tiny decoders (`*_tae.zip`) they use, and Shiel takes them from the app in
`/Applications` (or from `drawthings_decoders`). Then fetch the models:

```bash
draw-things-cli models ensure --model flux_2_klein_9b_q6p.ckpt   # FLUX.2 klein 9B, 15.8 GB with text encoder and VAE
draw-things-cli models ensure --model krea_2_turbo_i4x.ckpt      # Krea 2 Turbo, 12.4 GB with text encoder and VAE
```

WAI-Illustrious is a Civitai checkpoint, so import it once in the Draw Things app and check that the
prediction objective is epsilon, not v (a v import gives grey, washed-out images). The built-in entry expects
`waiillustrioussdxl_v170_f16.ckpt`.

`imagegen.json` keys: `drawthings` (on/off), `drawthings_cli` (path), `drawthings_models` (folder),
`drawthings_loras` (convert LoRAs, on by default), `drawthings_lora_converter` (path; empty finds the build
below), `drawthings_decoders` (folder with the preview decoders; empty uses the Draw Things app's). Samplers without a faithful Draw Things match (SDXL only), LoRAs without a Draw Things copy and CLI
start failures go to the model's own engine.

<details>
<summary><b>LoRAs on Draw Things</b>: building the converter</summary>

&nbsp;

`draw-things-cli` can't read a Civitai `.safetensors` LoRA, and the release ships without Draw Things' LoRA
converter. Build it from the source at the CLI's version (needs Xcode; about 10 minutes, ~0.6 GB), adding an
executable target for `Apps/LoRAConverter` to `Package.swift` first, since upstream builds it with Bazel only:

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

After a restart, the web UI converts every LoRA without a copy, one at a time, into `<name>_lora_f16.ckpt` in
Draw Things' models folder, and lists it in `custom_lora.json` (so the app sees it too). The LoRA's
`.civitai.json` keeps the copy's file name under `drawthings`, and removing the LoRA removes the copy. `/api`
LoRA lists carry each one's state in `drawthings`: `ready`, `queued`, `converting`, `failed` or `unsupported`.

</details>

<details>
<summary><b>Measured speed and memory</b>: M1 Max 64 GB beside an idle Qwen4 35B</summary>

&nbsp;

1024², measured 2026-12-05/06:

| Model | Draw Things | Other engine |
|---|---|---|
| WAI-Illustrious, 18 steps | 37 s, 2.2 GB peak | ComfyUI 46 s, 11 GB |
| FLUX.2 klein 9B (6-bit), 4 steps | 42 s, 9.9 GB peak, nothing held between images | MLX 4-bit 56 s, 10 GB first image, ~5 GB kept loaded |
| Krea 2 Turbo (4-bit), 8 steps | 130 s, 1.6 GB footprint | MLX 4-bit 147 s, 10 GB |

Draw Things maps weights from disk, so most of its memory is file-backed and the system can reclaim it.

</details>

**MLX engine** (optional; for FLUX.2 klein and Krea 2 LoRAs when Draw Things LoRAs are off): give it its own venv
(`pip install mlx mflux numpy`) and run `python mlx_engine.py` (port 8190).

- Environment variables `MLX_ENGINE_*` override paths, bits, port and cache size. See the top of the file.
- Krea 2 needs an 8-bit text encoder, made once with `python mlx_engine.py --krea-te8 <krea2 folder>`.

> [!IMPORTANT]
> Check the model licenses before you deploy. FLUX.2 [klein] is non-commercial. The Krea 2 Community License
> makes the deployer responsible for filtering content. This repo ships no prompt filter for Krea 2.

</details>

<details>
<summary><b>Code mode</b>: Qwen Code daemon, ACP agents, sandbox</summary>

&nbsp;

- Install Qwen Code and run `qwen serve --port 4170 --no-web --require-auth --workspace <project> ...`. Point
  Qwen Code's own settings at the model API.
- The web UI reads the daemon token from `~/.config/qwen-code/server-token` and the project list from
  `projects.json` in the same folder.
- It restarts the daemon with `launchctl kickstart` on macOS (`local.shiel.code`) or `systemctl --user restart`
  on Linux (`shiel-code`) using the service named in `code_service`. Set `code_service` to `null` to turn that
  off.
- Your messages have the same tools as in Chat (copy, edit), plus **Rewind** (go back to before a message,
  optionally putting back the files changed since) and **Fork** (under each reply: a new session with the
  conversation up to there). They need an agent that can do it: Qwen Code's daemon can; ACP agents don't, and
  the page hides what an agent lacks (`capabilities.rewind` / `.fork`).
- **Other agents:** `code_agents.json` defines agents that speak the Agent Client Protocol (every field is
  documented in `shiel/code/code_acp.py`). Turn them on with `"code_agents": {"enabled": [...], "default": "..."}` in
  `webui.json`. Each session gets its own sandboxed process (Seatbelt on macOS, `bubblewrap` on Linux). On Linux,
  install `bubblewrap`; `docs/linux.md` covers the AppArmor profile newer Ubuntu releases need.

</details>

<details>
<summary><b>Model API proxy</b></summary>

&nbsp;

Copy the example config from the docstring at the top of `api_proxy.py` into `~/.config/shiel/api-proxy.json`,
then run:

```bash
venv/bin/python api_proxy.py
```

Adapter ids are the ones llama-server lists on `GET /lora-adapters`. Manage account keys from a terminal with:

```bash
venv/bin/python -m shiel.accounts.api_keys list
```

</details>

<details>
<summary><b>Cloudflare Tunnel and Access</b>: reaching Shiel from outside</summary>

&nbsp;

- Route one hostname to `http://127.0.0.1:8090` (the UI). If you want the public API, route a second one to
  `:8081`.
- With `auth_mode: "builtin"` the tunnel needs no Access policy. To use Access instead, put an Access
  application in front of the UI hostname, then copy its AUD tag and your team domain into `webui.json`.
- The server sends a keep-alive every 15 s so streams survive Cloudflare's 100-second idle limit.

</details>

<details>
<summary><b>Running as services (macOS)</b>: launchd agents</summary>

&nbsp;

The Setup Wizard installs these for you. Each process runs as a launchd agent in `~/Library/LaunchAgents/`. The
names used here are `local.shiel.server` (llama-server), `local.shiel.app`, `local.shiel.apiproxy`,
`local.shiel.code`, `local.comfyui.engine`, `local.mlx.engine` and the `cloudflared` tunnel. A minimal agent for
the web UI:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.shiel.app</string>
  <key>ProgramArguments</key><array>
    <string>/Users/YOU/.local/share/shiel-app/venv/bin/python</string>
    <string>-I</string>
    <string>/Users/YOU/.local/share/shiel-app/server.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/Users/YOU/Library/Logs/shiel/webui.log</string>
  <key>StandardErrorPath</key><string>/Users/YOU/Library/Logs/shiel/webui.log</string>
</dict></plist>
```

Load the agent:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.shiel.app.plist
```

Restart it after changes:

```bash
launchctl kickstart -k gui/$(id -u)/local.shiel.app
```

`shiel uninstall` boots out and deletes every `local.shiel.*` agent (and, on Linux, disables and deletes the
`shiel-*` user units).

On Linux, use the systemd user units in `deploy/systemd/` instead ([guide](docs/linux.md#4-services-systemd)).

</details>

## Make it yours

<details>
<summary><b>Customization</b>: model name, branding, ports, memory tuning</summary>

&nbsp;

Shiel was tuned for one setup. These are the places to change for yours:

- **Model name.** Set `model_id` (the name sent to llama-server, i.e. its `--alias`) and `model_name` (what
  the page shows) in `webui.json`. They default to `qwen4-35b-a3b` and "Qwen4 35B". Code mode uses `model_id`
  and `model_id-unfiltered`; rename the entries in `api-proxy.json` to match.
- **Branding.** The mark and logo are `static/shiel-*.svg` (source and alternates in `design/shiel-logo/`), the
  app icons are `static/icon*` and `static/favicon*`, and the name appears in `static/index.html`,
  `static/admin.html` and `static/manifest.webmanifest`. The welcome card is in `static/welcome.js`.
- **The Unfiltered profile** expects a LoRA at adapter id 0 (`shiel/chat/profiles.py`, `api_proxy.py`). With no adapter
  loaded, the switch stays hidden.
- **Ports and service names** are defaults in each module, and most can be set in config.
- **Memory tuning.** `MAX_RUNNING` in `server.py`, the idle timeout in `imagegen.json`, and the bit depth and
  tile size in `mlx_engine.py` were tuned for a 64 GB Mac running a ~50 GB model.
- `docs/superpowers/` has the design notes behind each feature. Read them if you want to know why something
  works the way it does.

</details>

<details>
<summary><b>Where your data lives</b> and what to back up</summary>

&nbsp;

Runtime data stays in the repo folder but is git-ignored:

- `data/app.db` holds chats, settings and memories.
- `data/telemetry.db` holds the admin dashboard's data.
- `data/files/` holds uploads.
- `data/activity.json` and `data/push-subs.json` hold activity marks and each device's push subscription. The
  push (VAPID) key pair is made on first use in `~/.config/shiel/vapid.json`.
- `jobs/` holds finished replies for 7 days.

Image gallery files and the LoRA ownership list are stored outside the repo, in
`~/ComfyUI-Shared/output/shiel/`. Back up `data/` and that folder if they matter to you. Secrets are never
stored in the repo.

</details>

## Development

```bash
venv/bin/python -m unittest discover tests
```

Most tests use temporary folders and mocked network calls. CI runs the suite on Python 3.11 and 3.12 (with
bubblewrap installed so the Code sandbox tests really run) and builds the desktop app (macOS, Linux and Windows) when `desktop/` or the
setup files change. Static files are read from disk on each request, so front-end changes show up on reload
without restarting the server.

<details>
<summary><b>Versions and releases</b>: cutting a tagged release</summary>

&nbsp;

The version lives in [`VERSION`](VERSION) (semver; betas are `X.Y.Z-beta.N`). To cut a release:

```bash
python3 scripts/set_version.py 0.1.0-beta.2   # writes VERSION and the desktop app's copies
# add a "## [0.1.0-beta.2]" section to CHANGELOG.md, commit, then:
git tag v0.1.0-beta.2 && git push origin v0.1.0-beta.2
```

The tag runs [`release.yml`](.github/workflows/release.yml): it checks the tag against `VERSION`, builds Shiel
Desktop for macOS, Windows and Linux, and publishes a GitHub Release (a pre-release for `-alpha`/`-beta`/`-rc`)
with the changelog section as its notes. The app shows its version in Settings → Data, and `shiel --version`
prints it.

The release also carries `install.sh` / `install.ps1` pinned to its tag; `shiel update` finds releases through
the GitHub API (drafts skipped, pre-releases only with `--beta` or from a pre-release), orders them by semver,
and runs the chosen release's installer. Release tags must stay `v<VERSION>` for that to work.

</details>

<details>
<summary><b>Design system</b>: how Shiel looks, in four rules</summary>

&nbsp;

Shiel's look is a small, strict system, written down in [DESIGN.md](DESIGN.md) and implemented in
`static/shiel.css`, which every page loads first:

- **Tiles on a black ground.** Working surfaces are rounded tiles separated by a narrow gutter; navigation sits
  on the ground itself.
- **Two voices.** Uncut Sans for titles and large text, [Inter](https://rsms.me/inter/) for everything you read
  or operate.
- **Functional color only.** One cobalt accent, signal orange for "needs your attention", green and red for
  status.
- **The lit doorway.** The mark's dawn gradient appears only on the mark and on "Shiel is working right now"
  states, never on buttons or decoration.

Read DESIGN.md before changing anything in `static/`.

</details>

<details>
<summary><b>Repo layout</b></summary>

&nbsp;

```
server.py          HTTP server, chat jobs, tool loop, routes
api_proxy.py       model-name/LoRA proxy and per-account key swap
mlx_engine.py      standalone MLX image engine (own venv)
shielctl.py        the `shiel` command
setup_plan.py, setup_apply.py, setup_server.py   the Setup Wizard: planning, installs, backend
hostos.py          what differs between macOS and Linux (config dir, caches, service restarts)
filepicker.py      the OS file/folder chooser behind the Browse… buttons
hwprobe.py, gguf_header.py   hardware probe and model fit estimates
lora_gguf.py        converts a PEFT LoRA adapter to the GGUF adapter llama-server loads
version.py, VERSION   the version, written once
catalog.json       downloadable runtimes and models for setup
install.sh, install.ps1, Install Shiel.*   one-command and double-click installers

shiel/             the server's library, grouped by what it is for
  accounts/        auth (sign-in, sessions, GitHub/Discord SSO), api_keys, admin routes
  chat/            store (per-account sqlite), profiles, compaction, media, tools (web_search, fetch_url)
  code/            Code mode: codemode routes, code_bridge, code_policy, code_acp + code_agents(.json),
                   code_sandbox (Seatbelt / bubblewrap), code_env, code_subagents
  image/           imagegen (models, queue, gallery, ComfyUI/MLX/Draw Things, Civitai), imageskill
  importers/       importer (core), import_hermes, import_openwebui
  mcp/             connectors (MCP servers, skills, plugins), mcp_client, mcp_oauth, directory
  ops/             telemetry, sysstats, notify (Web Push), updater, uninstaller
  runtime/         dynamic multi-model registry, OS memory/swap controller, engine adapters, Model Broker

static/            the web app (vendored highlight.js, KaTeX, Mermaid in static/vendor)
desktop/           Shiel Desktop (Tauri v2)
deploy/            systemd user units and the Qwen Code launcher for Linux
tests/             unittest suite
scripts/           version bump, desktop benchmark
design/            logo explorations and the build script for the mark
docs/              Linux guide and fixes, design specs and plans; docs/assets/ holds README images
DESIGN.md          the Shiel design system
```

</details>

## Documentation

| Read | For |
|---|---|
| [docs.shiel.app](https://docs.shiel.app) | The documentation site: setup, every feature, your own domain and troubleshooting |
| [shiel.app](https://shiel.app) | The website, with a live tour of Chat, Image and Code |
| [docs/linux.md](docs/linux.md) | Running Shiel on Linux: GPU drivers, systemd units, ComfyUI, Code sandbox |
| [docs/linux-fixes.md](docs/linux-fixes.md) | The Linux install review: each issue, its fix, and how to check it |
| [desktop/README.md](desktop/README.md) | Shiel Desktop: architecture, offline mirror, building |
| [DESIGN.md](DESIGN.md) | The design system, before touching anything in `static/` |
| [docs/superpowers/](docs/superpowers) | Design specs and plans behind each feature |

## Contributing

Issues and pull requests are welcome. A few things keep changes easy to review:

- Keep it dependency-light. No build step, no front-end framework; new pip packages need a good reason.
- Follow [DESIGN.md](DESIGN.md) for anything visual, and use the tokens in `static/shiel.css` rather than new
  colors or sizes.
- Add or update tests in `tests/` for server changes, and run the suite before opening a pull request.
- Never commit secrets or runtime data. Config lives in `~/.config/shiel/`; `data/` and `jobs/` are
  git-ignored.

## Security

Shiel has three sign-in modes: built-in accounts (`"auth_mode": "builtin"`, with optional GitHub/Discord
sign-in), Cloudflare Access, or none. With none, the server only answers direct requests to `localhost` from
this computer, and whoever uses it there is the admin. If you find a vulnerability, please report it privately
through [GitHub's security advisories](https://github.com/shiel-app/shiel-app/security/advisories/new)
rather than in a public issue.

## License

[MIT](LICENSE). Vendored libraries keep their own licenses: KaTeX (MIT, included), highlight.js (BSD-3-Clause),
Mermaid (MIT), and the Inter and Uncut Sans fonts (SIL Open Font License, included). Image models have their own
licenses too (see [Image generation](#optional-components)).

## Acknowledgements

Shiel is built with [llama.cpp](https://github.com/ggml-org/llama.cpp), [Qwen](https://github.com/QwenLM),
[Qwen Code](https://github.com/QwenLM/qwen-code), [ComfyUI](https://github.com/comfyanonymous/ComfyUI),
[Draw Things](https://drawthings.ai), [MLX](https://github.com/ml-explore/mlx),
[mflux](https://github.com/filipstrand/mflux) and [Tauri](https://tauri.app), and is set in Inter (Rasmus
Andersson, OFL) and Uncut Sans (Kasper Nordkvist, OFL).
