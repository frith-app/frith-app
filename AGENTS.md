# Agent & Contributor Guidelines

Rules for every coding agent (Claude Code, Codex, Qwen Code, or any other) and every person changing this repo. This is the one shared instruction file: put new rules here, not in a per-agent file.

Shiel is a private, self-hosted AI workspace (Chat, Image, Code). Python 3.11+ server, plain HTML/CSS/JS in `static/` with no build step, and a Tauri desktop app in `desktop/`.

## Before you start

Read what covers the area you are changing:

| Changing | Read first |
|---|---|
| Anything on a machine that has `MAINTENANCE.md` (git-ignored) | That file. The checkout may be a live deployment. |
| UI in `static/` or `desktop/ui/` | [DESIGN.md](DESIGN.md) |
| An existing feature | Its spec in `docs/superpowers/specs/` and the module's docstring |
| Desktop app | [desktop/README.md](desktop/README.md) |
| Linux install or services | [docs/linux.md](docs/linux.md) |
| Where things live | "Repo layout" and "Configuration" in [README.md](README.md) |

## How to work

- **Decide and go.** Make reasonable design calls yourself and say what you chose. Don't stop for design approval.
- **Ask before** anything destructive or outward-facing: deleting user data, pushing, tagging, releasing, publishing, or restarting live services you weren't asked to restart.
- **Stay in scope.** Fix what was asked. Mention other problems you notice instead of changing them.
- **Assume you are not alone.** Other agents may be editing this checkout right now. Check `git status` first, never revert, stash, reset or reformat changes you didn't make, and stage only your own paths.
- **Commit or push only when asked.** Write the summary as one imperative sentence with no `feat:` / `fix:` prefix, like the existing log.
- **Stop processes by PID**, and only ones you started. Never `pkill` / `killall` by name: the real model server and app may be running.
- **Report honestly.** Say what you verified, what you didn't, and paste failing output.

## Code conventions

- **Dependency-light.** Standard library first. A new package needs a good reason and a line in `requirements.txt`. No front-end framework, bundler or build step.
- **Cross-platform.** macOS, Linux and Windows are all supported. Put OS differences in `hostos.py`.
- **Code mode is agent-agnostic.** Shared Code behavior must not assume one agent; keep agent-specific handling in that agent's module.
- **Docstrings are the reference** for routes and on-disk formats. Update them with the code.
- **Static assets:** reference scripts and styles as `src="name.js"` / `href="name.css"`; `server.py` adds the content hash. Static files are read per request, so a reload is enough; Python changes need a server restart.
- **No native dialogs.** Never `alert()`, `confirm()`, `prompt()` or popup windows. Use `Dialog.confirm` / `Dialog.prompt` (`static/dialog.js`) and same-window OAuth.

## UI conventions

[DESIGN.md](DESIGN.md) is the source of truth, including its Banned Patterns Checklist. The rules most often missed:

- Use the tokens and shared components in `static/shiel.css`. No new colors or sizes, no hex values in surface stylesheets.
- Check light and dark themes at `1440×900`, `1024×768` and `390×844` (touch).
- Copy is direct US English: plain verbs, no anthropomorphizing, no trailing periods on headings or short labels.

### Tooltip Standard (Mandatory for All New Buttons)

1. **Icon-only buttons only:** Tooltips (`data-tooltip`) are **strictly for buttons that only have an icon** (no visible text label), such as `.icon-btn`, `.send`, `.arch-act`, `.code-repo-add`, `.stage-btn.icon-only`, `label.icon-btn`, and `.shape-opt`.
   - **Never** add `data-tooltip` or `title` to any button with a visible text label (`.btn`, `.pill`, `.drawer-item`, `.stage-btn` with text, etc.).
   - Buttons whose label is hidden at narrow widths (e.g. `#newChatTop`) are checked dynamically by `tooltip.js` (`isIconOnlyButton`) so the tooltip only appears when the label is hidden and a mouse is used.
2. **Short copy only:** Tooltip text must be a **single word or very short phrase (1–3 words)** describing the action (e.g. `"Refresh"`, `"Delete"`, `"Hide sidebar"`, `"Attach files"`).
   - Never use full sentences, instructions, shortcuts, or dynamic item titles/paths in `data-tooltip`.
   - Put full item-specific context in `aria-label` (e.g., `data-tooltip="Delete"` and `aria-label='Delete "Chat name"'`).
3. **Use `data-tooltip` (not `title`):**
   - Static markup: `<button class="icon-btn" aria-label="..." data-tooltip="Delete">`
   - Dynamic updates: `window.Tooltip?.set(btn, "Stop")`
   - Never use `title` for button tooltips.
4. **Disabled on mobile & touch screens:** Tooltips are suppressed via `@media (hover: none), (pointer: coarse)` in `static/tooltip.css` and touch-input tracking in `static/tooltip.js`.
5. **Surface tokens:** `.tooltip` in `static/tooltip.css` must use `--island` and `--on-island` (never undefined tokens).

## Verification

Run the test suite before saying a change is done, and before committing:

```bash
venv/bin/python -m unittest discover tests -v
```

(Use any Python 3.11+ with `requirements.txt` installed if there is no `venv/`.)

- Add or update tests for server changes.
- A test that imports app code must `import hermetic` **before** any app module, so it never reads or writes real config, keys or model servers.
- `tests/test_tooltips.py` checks tooltip token usage, mobile/touch suppression rules, and `data-tooltip` / `title` compliance across `static/` and `desktop/ui/`. `tests/test_text_clipping.py` checks that truncated text doesn't clip descenders.
- For Rust changes, run `cargo test` in `desktop/src-tauri` (run `npm run stage:static` in `desktop/` first).
- Tests don't prove the UI works. Try UI changes in a scratch server.

### Scratch server

`data/` and `jobs/` sit next to `server.py`, so never start a test server from this folder. Run a copy with its own config:

```bash
S=$(mktemp -d)
rsync -a --exclude data --exclude jobs --exclude venv --exclude .git ./ "$S/app/"
mkdir "$S/config" && echo sk-test > "$S/config/api-key"
echo '{"auth_mode":"local","port":8091,"upstream":"http://127.0.0.1:9"}' > "$S/config/webui.json"
SHIEL_CONFIG_DIR="$S/config" venv/bin/python "$S/app/server.py"
```

Open http://127.0.0.1:8091. Port 9 refuses connections, so no model is reached; point `upstream` at a fake or real one if the change needs replies. Image and Code mode still default to the real engine ports and folders, so override those too before testing them.

## Finishing a change

- **CHANGELOG.md:** add user-visible changes under `## [Unreleased]`, in the same style as the entries there.
- **README.md:** update it when you add a config key, environment variable, service or top-level file.
- **New feature:** add a short spec as `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`.
- **Version:** change it only with `python3 scripts/set_version.py <version>`.

## Secrets and privacy

This repo is public. Never commit secrets, runtime data (`data/`, `jobs/`), or personal hostnames, emails and machine paths. Config lives in `~/.config/shiel/`.
