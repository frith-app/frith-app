# Shiel Desktop (Tauri v2)

Part of [Shiel](https://shiel.app); the full documentation is at [docs.shiel.app](https://docs.shiel.app).

A lightweight native desktop client for Shiel on macOS and Linux with full offline access to chat history, Code mode work history, attachments, and Image Gallery.

## Architecture

- **System WebView (Tauri v2):** Uses macOS `WKWebView` / Linux `WebKitGTK` instead of bundling Chromium (~10–20 MB app bundle).
- **Authenticated Loopback Gateway (`src-tauri/src/gateway.rs`):** Serves the bundled `static/` UI and proxies `/api/*` + SSE streams to your Shiel server while passively mirroring responses into a local SQLite database (`mirror.db`) and LRU blob cache (`blobs/`).
- **Offline Access (`src-tauri/src/db.rs` & `sync.rs`):**
  - Full chat documents (including edited branches) + **SQLite FTS5 trigram search** (English & CJK).
  - Full Code mode session transcripts, diffs, and tool runs (synced via `GET /api/code/sessions/<id>/history` and replayed offline as SSE).
  - Cached chat attachments, proxied images, and Image Gallery metadata/thumbnails.
  - Optimistic offline chat rename/pin/delete and settings edits queued in `outbox` and reconciled on reconnect.
- **Built-in One-Click Setup (`src-tauri/src/setup.rs`):** On first launch (or anytime from the tray menu / status popover → **Setup Wizard…**), Shiel Desktop can bootstrap the Python runtime (`install.sh --bootstrap-only` / `install.ps1 -BootstrapOnly`), launch `setup_server.py` behind the loopback gateway, run the interactive **One-Click Express Setup** right inside the native window, and auto-connect to `http://127.0.0.1:8090` as soon as installation finishes.
- **Cloudflare Access & Local Auth (`src-tauri/src/lib.rs`):** Connects directly to local/Tailscale servers, or opens a native sign-in window for Cloudflare Access and extracts `HttpOnly` session cookies automatically.

## Development

Prerequisites:
- Rust stable (`rustc` / `cargo`)
- Node.js 18+ (only for the `@tauri-apps/cli` runner)
- macOS Xcode Command Line Tools (or WebKitGTK dev headers on Linux)

```bash
cd desktop
npm install
npm run dev
```

## Production Build

```bash
cd desktop
npm run build
```

This produces the bundles for the platform you build on under `desktop/src-tauri/target/release/bundle/`:
a macOS `.app` / `.dmg` (`npm run build:macos`), a Linux `.deb` (and `.AppImage` with `npm run build:linux`), or a
Windows `-setup.exe` / `.msi`. The published releases ship the Apple Silicon `.dmg`, the Windows `-setup.exe` and
`.msi`, and the Linux `.deb` (see `.github/workflows/release.yml`).

## Rust Unit Tests

```bash
cd desktop/src-tauri
cargo test
```
