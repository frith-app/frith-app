# Move Frith to the `frith-app` GitHub organization

Status: plan, nothing executed yet. Written 2026-12-06.

## Where things stand

- The repo is already `TigerFeng37/frith-app` (renamed from `chat.feng.works`; GitHub redirects the old
  name). Private, default branch `main`, about 6 MB, 0 open PRs/issues, 0 releases.
- Org `frith-app` exists (created today). `TigerFeng37` is its only member, role **admin**. Free plan,
  no repos yet, base permission `read`, 2FA requirement off.
- Repo has no Actions secrets/variables, environments, webhooks, deploy keys, Pages or self-hosted
  runners, so nothing of that kind has to be recreated.
- CI: `.github/workflows/tests.yml` and `desktop-build.yml` (macOS/Linux/Windows Tauri bundles, uploaded as
  workflow artifacts). Neither names the owner.
- Local: one clone at `~/.local/share/qwen4-webui` with 7 worktrees (4 under `~/.local/share`, 3 under
  `~/.gemini/antigravity`). They share one `.git/config`, so a single `git remote set-url` covers all.

## Decisions (defaults, change any before step 2)

1. **Transfer, don't re-create.** `Settings → Transfer ownership` keeps history, branches, PRs, issues,
   stars, and sets up redirects from `TigerFeng37/frith-app` (and the older `chat.feng.works`) for
   web, git clone/fetch/push and `raw.githubusercontent.com`.
2. **Keep the name**: target is `frith-app/frith-app`.
3. **Keep it private** for now. Note: the one-click installers (`curl … raw.githubusercontent.com/…/install.sh`,
   `irm …/install.ps1`) and the zip/tarball fallbacks only work for anonymous users on a **public** repo.
   Going public is a separate decision, with its own pre-flight (secret scan of history, `LICENSE`,
   README pass).
4. **Only `frith-app` moves.** Other personal repos stay under `TigerFeng37`.
5. Never create a new repo at `TigerFeng37/frith-app` afterwards: that breaks every redirect.

## Steps

### 1. Pre-flight (no outward change)
- Push or delete local-only branches you want kept: `builtin-auth`, `chat-phase1`, `code-mode`,
  `electron_app_offline_support`, `one_click_installer` are not on the remote (the transfer only moves what is
  on GitHub).
- Org settings: turn on **Require 2FA**, keep base permission `read`, set
  `members_can_delete_repositories` and `members_can_change_repo_visibility` off (owners only).
- Note Actions minutes: a free org gets 2,000 private-repo minutes/month; macOS jobs bill at 10×, so
  `desktop-build.yml` on every push can use the budget fast. Consider `workflow_dispatch` / tag-only for
  the macOS leg, or go public (free minutes).

### 2. Transfer (outward: needs your go)
```bash
gh api -X POST repos/TigerFeng37/frith-app/transfer -f new_owner=frith-app
```
(or the web UI). Then verify: `gh repo view frith-app/frith-app`, branch count matches, both
workflows still listed, and `git ls-remote https://github.com/TigerFeng37/frith-app.git` still
resolves through the redirect.

### 3. Re-point local checkouts
```bash
git -C ~/.local/share/qwen4-webui remote set-url origin https://github.com/frith-app/frith-app.git
```
Then `git fetch` from the main clone and one worktree. Any other machine (Linux box, Windows test VM)
with a clone gets the same command.

### 4. Update hardcoded references (one PR on the new repo)
| File | Change |
|---|---|
| `install.sh:5,15` | usage comment URL; `REPO_OWNER` default `TigerFeng37` → `frith-app` |
| `install.ps1:4,23` | usage comment URL; `$RepoOwner` default → `frith-app` |
| `Install Frith.command:9`, `Install Frith.bat:9` | raw URL owner |
| `README.md:159,164,204,546` | install one-liners, `git clone`, security-advisory link |
| `docs/linux.md:110` | `git clone` URL |
| `auth.py:55` | User-Agent `…/TigerFeng37/chat.feng.works` → `…/frith-app/frith-app` |

Everything else matching "github" is third-party (llama.cpp, ComfyUI, Draw Things, vendored JS) or
generic (`codemode.py`, `directory.py`, `setup_apply.py` take the repo as input). Paths like
`~/.local/share/frith-app` are install dirs, not GitHub owners: leave them.
Check: `git grep -nI TigerFeng37` returns nothing except historical plan/spec docs.

### 5. Re-connect integrations
- Claude GitHub App / Claude Code cloud environments: install the app on the `frith-app` org and grant
  the repo; old grants on the personal account don't follow the repo.
- Any personal access tokens, CI badges, bookmarks, or `gh` defaults (`gh repo set-default`) pointing at
  the old owner.
- Users already installed via the scripts: their clones keep working through the redirect; the next
  `git pull` is enough. Optionally have the updater rewrite `origin` when it sees the old owner.

### 6. Afterwards (optional)
- Org profile: description, URL, avatar, `.github` repo with a profile README.
- Branch protection on `main` (free private repos can't use rulesets; becomes available if public or
  on Team plan).
- Decide on going public (see decision 3).

## Rollback
The org admin can transfer the repo back to `TigerFeng37` the same way; redirects follow again.
