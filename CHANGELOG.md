# Changelog

Frith follows [Semantic Versioning](https://semver.org). The version lives in [`VERSION`](VERSION);
`python3 scripts/set_version.py <version>` copies it into the desktop app, and pushing a tag
`v<version>` builds Frith Desktop for macOS, Windows and Linux and publishes it as a GitHub Release
(`.github/workflows/release.yml`). Versions with `-alpha.N`, `-beta.N` or `-rc.N` are published as
pre-releases.

## [Unreleased]

### Setup wizard
- **Express picks a model by quality.** It walks the models from best to smallest and takes the first that
  fits at Q4_K_M or better, shrinking context before stepping down: 16–24 GB get Qwen3 8B, 32–36 GB get
  Qwen3 30B (was Qwen4 35B at IQ2_M), 48 GB+ get Qwen4 35B. A computer too small for any local model
  (8 GB Macs) gets a clear message pointing to Ollama or another server instead of a plan that fails.
- **ComfyUI installs download the image models** (WAI-Illustrious, FLUX.2 klein and their VAE / text
  encoders) into `~/ComfyUI-Shared/models`, with checksums where published. Gated FLUX weights need a
  Hugging Face token and the licence accepted on the `FLUX.2-klein-9b-fp8` page; the step says so.
- **Code mode configures Qwen Code**: `~/.config/qwen-code/settings.json` gets a provider for your model
  (merged into an existing file), and the subagent roles.
- **A custom SearXNG address is saved** (`searxng_url` in `webui.json`) and used by web search.
- The "Unfiltered adapter" step only appears for models with a downloadable adapter (none yet), and new
  accounts get the Unfiltered profile only while llama-server has an adapter loaded.

### Updating and uninstalling
- Re-running `install.sh` / `install.ps1` updates an existing install, git or archive, to
  `FRITH_REPO_BRANCH` (a branch or tag), keeping `venv/`, `models/`, `data/` and other runtime folders.
- `frith update [--check] [--beta] [--version vX]` installs a newer release; `frith uninstall
  [--dry-run] [--keep-config] [--yes]` removes services, the `frith` command and the app (Qwen Code and
  ComfyUI only when Frith installed them).
- Settings → Data has a **Check for updates** link (asks GitHub only when you click it).

## [0.1.0-beta.2] - 2026-12-06

Fixes found while writing the Frith docs, plus a refreshed README.

### Downloads

| Platform | File |
|---|---|
| macOS (Apple Silicon) | `Frith_0.1.0-beta.2_aarch64.dmg` |
| Windows (64-bit) | `Frith_0.1.0-beta.2_x64-setup.exe` (or the `.msi`) |
| Linux (Debian, Ubuntu) | `Frith_0.1.0-beta.2_amd64.deb` |
| Command line (macOS, Linux) | `curl -fsSL https://github.com/frith-app/frith-app/releases/download/v0.1.0-beta.2/install.sh \| bash` |
| Command line (Windows) | `irm https://github.com/frith-app/frith-app/releases/download/v0.1.0-beta.2/install.ps1 \| iex` |

The install notes for beta.1 below still apply: the macOS build is not notarized (open it once, then
**System Settings → Privacy & Security → Open Anyway**), and Windows SmartScreen needs **More info → Run anyway**.

### Fixed

- **Windows:** the server starts (an import that only exists on macOS and Linux was loaded at start-up).
- `frith status` and `frith open` see a running app when sign-in is on, and use the port from `webui.json`;
  `frith open` no longer starts a second copy.
- `frith start` (without system services, as on Windows) also restarts the model API proxy.
- Setup wizard: a custom ComfyUI address is saved where Image mode reads it; choosing Tailscale turns on
  built-in sign-in with your tailnet address (instead of a setup that refused every request); Linux services
  keep running after you log out.
- Qwen4 35B downloads from a mirror of the same model when the official repository isn't available, instead
  of falling back to Qwen3 30B.
- Connector sign-in uses the same http/https rule as the rest of the app.
- Clearer wording in the admin dashboard's Tokens tab and the local-server connector form.
- Release builds: the three platforms no longer cancel each other.

### Known limitations

- Some wizard choices are not applied yet: the Unfiltered adapter download, Qwen Code's own settings,
  ComfyUI model downloads and a custom SearXNG address.
- Express setup can pick a low-quality quantization on 32–36 GB Macs, and 8 GB machines fail its check.
- No updater or uninstaller yet; reinstall a new version from the Releases page.

## [0.1.0-beta.1] - 2026-12-06

The first public beta of Frith: a private, self-hosted AI workspace for a local model, with Chat, Image
and Code in one app.

### Downloads

| Platform | File |
|---|---|
| macOS (Apple Silicon) | `Frith_0.1.0-beta.1_aarch64.dmg` |
| Windows (64-bit) | `Frith_0.1.0-beta.1_x64-setup.exe` (or the `.msi`) |
| Linux (Debian, Ubuntu) | `Frith_0.1.0-beta.1_amd64.deb` |
| Command line (macOS, Linux) | `curl -fsSL https://github.com/frith-app/frith-app/releases/download/v0.1.0-beta.1/install.sh \| bash` |
| Command line (Windows) | `irm https://github.com/frith-app/frith-app/releases/download/v0.1.0-beta.1/install.ps1 \| iex` |

The desktop app and the installers attached here install this release's server code (`v0.1.0-beta.1`),
not the latest `main`.

`SHA256SUMS.txt` lists the checksum of every file.

### Before you install

- **macOS:** this beta is not notarized by Apple, so macOS says it can't verify Frith. Drag Frith to
  Applications and open it once, then go to **System Settings → Privacy & Security** and click
  **Open Anyway**. Or run `xattr -dr com.apple.quarantine /Applications/Frith.app` once.
- **Windows:** the installer is not code-signed, so SmartScreen may warn. Choose **More info → Run anyway**.
- **Linux:** `sudo apt install ./Frith_0.1.0-beta.1_amd64.deb`.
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
- **Frith Desktop** (Tauri): a small native app with a first-run setup wizard that checks your computer,
  picks a model that fits your memory and installs everything, plus offline reading and search of your
  chats and Code history.
- The app reports its version: Settings → Data, `/api/config`, `frith --version` and the server's
  start-up line.

### Hardened for the beta

- With no sign-in configured, the server now answers only this computer: requests with a foreign `Host`
  (DNS rebinding) or proxy/tunnel forwarding headers are refused. Turn on built-in sign-in to reach it
  from elsewhere, or list extra names in `"allowed_hosts"`.
- The model is no longer offered image tools on a computer with no image model, and Image mode explains
  how to add one instead of showing an error.
- Frith no longer writes Qwen Code's subagent files on a computer without Qwen Code.
- The setup wizard shows a clear message when its service can't be reached, instead of a preview with
  sample data.

### Known limitations

- Beta software: back up `~/.config/frith` and the app's `data/` folder before upgrading.
- No automatic updates yet; download new versions from the Releases page.
