# Code mode: uploads, effort, permission modes, uncensored, GitHub repos

Builds on `2026-12-04-code-mode-design.md`. Tiger asked for six things and asked Claude to
make the calls; the calls made are marked.

## What Tiger asked for
1. Upload and process files.
2. Select effort.
3. Permission modes: manual, auto, full access. Full access = "accept all changes and
   commands within the work scope; run autonomously and make your own calls; don't ask
   for approval of commands".
4. Toggle the uncensored LoRA on/off (no marking in the sidebar).
5. Add a remote GitHub repository and work off it, treating the MacBook Pro like a cloud
   machine.
6. Files for a remote repo live in temporary containers on the Mac, not in Tiger's folders.

This reverses the first design's anti-goal "nothing runs without a tap": in Full access
it doesn't (Tiger's call).

## Design
All per-session settings live in the bridge (`code_bridge.Session.prefs`, kept in
`~/.config/qwen-code/session-prefs.json`), are shown in the composer and apply right away,
also to a session already running.

| Setting | Values | How |
|---|---|---|
| Permission mode | manual / auto / full | Bridge votes on `permission_request`s (`code_policy.decide`). The daemon stays in its "ask for everything" mode, so only the bridge decides. |
| Effort | none / low / medium / xhigh ("Off/Low/Medium/High") | `POST /session/:id/config-option {configId: reasoning_effort}`, the values Qwen Code offers for this model. |
| Uncensored | on / off | `POST /session/:id/model` → `qwen4-35b-a3b-uncensored`, a second model entry in Qwen Code's settings that goes through the API proxy (:8081), which turns the LoRA on by name. Normal stays on llama.cpp directly (adapter scale defaults to 0). |

### Permission modes (`code_policy.decide`)
- **Manual**: unchanged: edits inside the project (not `.git/.qwen/.agents/.claude`) go ahead.
- **Auto** (Claude's call on what "auto" covers): manual + reads inside the project + web
  fetch/search + shell commands that stay inside the project. A command asks if it installs
  something, uses `sudo`/system tools/remote shells, pushes or publishes, runs inline code
  (`python -c`, `node -e`), uses command substitution, or names a path outside the project
  (absolute, `~`, `$HOME`, `..` escaping it; `/tmp` and `/dev/null` are fine). MCP tool calls ask.
- **Full access**: every command, install, MCP tool call and edit inside the project
  (guarded folders included) goes ahead. File reads/edits outside the project still ask.
  Commands are not path-checked: Tiger asked for all commands to run.
- Switching mode answers requests already waiting that the new mode allows.
- Installs approved by a mode still go in the install log.
- Qwen Code's own "auto" (an LLM classifier) and "yolo" modes are not used: yolo would also
  approve edits outside the project, the classifier costs model time on every step.

### Attachments
Page → `POST /api/code/sessions/:id/attachments` (raw body, `X-File-Name`) → daemon
`POST /session/:id/attachments` (8 MiB cap) → reference `{type, attachmentId, mimeType, size}`
kept on the bridge's session; the prompt names attachment ids and the bridge adds the
references as prompt blocks. Images are downscaled to 1536 px JPEG in the browser. Qwen
Code passes images only to models marked `generationConfig.modalities.image: true`, so both
model entries have it. Files are uploaded when the message is sent (the session may not
exist before).

### GitHub repos as containers (Claude's call: folders, not Docker)
- `POST /api/code/repos {repo}` accepts `owner/name` or a GitHub link; clones in the
  background with `gh repo clone` (the Mac's GitHub sign-in, so private repos work) into
  `~/Library/Caches/Qwen Code/containers/<owner>-<name>-<6 hex>`. One container per repo.
- The repo gets a repo-local git credential helper (`gh auth git-credential`) so Qwen can
  push; nothing global changes.
- The container is added to `projects.json` and registered with the running daemon
  (`POST /workspaces`), so no restart ends live sessions.
- Remove (Settings → Code → GitHub repos) drops it from the list, asks the daemon to drop it
  (a workspace it started with can't be dropped live; it's left out at its next start)
  and deletes the folder, with any unpushed work.
- QWEN.md tells Qwen: work on `qwen/<topic>` branches, commit, push the branch when done,
  never force-push or push the default branch, PRs only when asked.
- Docker containers were not used: Qwen Code runs on the Mac, so isolating only the files
  would need its tools to run inside a container. Tiger asked for the files to stay out of
  his folders, which a folder under Library/Caches does.

## Left out
Attachments over 8 MiB (the daemon's chunked upload isn't wired), several containers of
the same repo, Docker isolation.
