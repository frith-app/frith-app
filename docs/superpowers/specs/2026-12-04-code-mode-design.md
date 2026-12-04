# Qwen chat — Code mode

## Intent
Let Qwen improve itself from the phone: when it lacks an ability, it finds an existing
plugin (an MCP server) or writes code, and with the user's approval installs it and
uses it from then on. Delivered as a third mode, **Code**, next to Chat and Image.

## Goals (user-stated)
1. A separate mode for working on the Mac: "Qwen Code / Coding mode".
2. Qwen can install modules / plugins itself, **but only after the user approves each
   install** (a card in the chat; tap Install or Decline, from the phone or the Mac).
3. Approval rule: **edits inside the project folder are free; commands, installs and
   anything outside the folder wait for a tap.**

## Goals (proposed by Claude, accepted or made as Claude's call — see "Calls")
4. Built on the real Qwen Code agent (QwenLM's open-source CLI, `qwen serve` daemon)
   running on the local model, rather than a new agent loop in `server.py`.
5. Plugins are MCP servers. Settings lists them and can remove them; every install is
   logged (what, when, chat, who approved).
6. Normal chats are unchanged: Code mode's tools exist only in Code mode.

## Non-goals
Plain Python-package plugins for the chat mode, a sandbox, automatic approval of
anything but in-folder edits, multi-user sharing of Code mode, editing the running web
UI live (self-modification of `qwen4-webui` goes through a project folder + git like any
other project), changes to the model server.

## Anti-goals
- Anything runs on the Mac without the user seeing and approving it (commands, installs,
  writes outside the project, writes to `.git/` or `.qwen/`).
- A web page or file Qwen reads can widen what it may do without a tap.
- A bad session makes chat.feng.works or the Chat mode unusable.

## Approaches considered
1. **Run Qwen Code (`qwen serve`) behind the web UI — chosen.** Mature coding agent
   (file edits with diffs, shell, MCP, approvals as `permission_request` events answerable
   over HTTP, multi-session, resumable streams, persisted transcripts). We write a bridge
   and a UI. Cost: a second background service, an experimental API surface pinned to a
   version (0.29.4), Node 22 at `~/.nvm/...`.
2. Build our own agent loop in `server.py` (file/shell/MCP tools, approval cards). Full
   control, one process, but re-implements diffs, MCP client, shell handling and
   permissions — weeks of work to reach what (1) already does, with more bugs.
3. Expose Qwen Code's own Web Shell through the tunnel. Least work, but a second app
   with its own login, look and phone UX, and its trust model ("every bearer holder is
   one principal") would sit directly on the internet. Rejected.

## Design

### Pieces
```
phone ─ chat.feng.works ─ Cloudflare Access ─ web UI :8090 ──┬─ llama.cpp :8080  (Chat, Image)
                                                             └─ codemode.py bridge
                                                                  │ bearer token, loopback
                                                                  ▼
                                                   qwen serve 127.0.0.1:4170 (local.qwen4.code)
                                                                  │ OpenAI-compatible
                                                                  ▼
                                                               llama.cpp :8080
```
- **Qwen Code** 0.29.4 installed in `~/.local/share/qwen-code` (own `package.json`).
  Its home is `~/.config/qwen-code` (`QWEN_HOME`): `settings.json` (model provider →
  `http://127.0.0.1:8080/v1`, key from `QWEN4_API_KEY`; telemetry off; approval mode
  `default` = ask for everything), `QWEN.md` (standing instructions, below), plugins.
- **Service** `local.qwen4.code` (launchd, starts at login, restarts on crash):
  `qwen serve --port 4170 --no-web --require-auth --workspace <each project>`;
  bearer token in `~/.config/qwen-code/server-token` (0600). Logs
  `~/Library/Logs/qwen4/code.log`. A wrapper script `~/.local/bin/qwen4-code` builds the
  argv from the project list, so adding a project = rewrite list + restart service.
- **Bridge** `codemode.py` in the web UI, plugged in like `imagegen.handle(...)`.

### Who may use it
Only emails in `code_users` in `webui.json` (set to the owner's Access email); without
Access (local dev) the "local" account may. Everyone else: no Code tab, 403 on the API.

### Projects
- A project = a folder registered with the daemon as a workspace. Default project:
  `~/Qwen Code` (created on first run; Qwen's own place for scripts and notes).
- Settings → Code: add a project (a path under the home folder, must exist, not the home
  folder itself, not inside `~/Library` or a dot-folder), remove one. Saving restarts the
  Code service (live sessions end; their transcripts stay).

### Sessions (Code chats)
- New Code chat = `POST /session {cwd, sessionScope: "thread"}`. Sidebar in Code mode
  lists the selected project's sessions (`GET /workspace/:id/sessions`), newest first,
  titled by Qwen Code's display name; project picker above the list.
- The bridge keeps **one daemon SSE subscription per live session in a background
  thread** (independent of any browser), with `Last-Event-ID` reconnect. It stores the
  frames in memory (cap per session) and fans them out to browsers via
  `GET /api/code/sessions/:id/events?from=N`. On a cold open the bridge calls
  `POST /session/:id/load` and replays.
- Prompt: `POST /api/code/sessions/:id/prompt {text}` → daemon `/prompt`. Stop:
  daemon cancel. Prompts queue if one is running (daemon behaviour, shown as "queued").

### Approvals (goal 3)
Every tool call that needs permission reaches the bridge as `permission_request`.
- **Auto-approved by the bridge** (votes `proceed_once`): `kind: "edit"` from
  `write_file` / `edit` / `notebook_edit`, when *every* path in `locations[]`,
  `content[].path` and `rawInput.file_path` resolves (realpath; parent for new files)
  inside the session's project folder and not under its `.git/` or `.qwen/`
  (those can run code later or grant Qwen new permissions). The step shows "edited
  automatically".
- **Everything else becomes a card** in the chat: commands, edits elsewhere, reads
  outside the project, MCP tool calls, plugin installs. The card shows what will run
  (command text, or diff with file path) and only two buttons, **Allow** and **Reject**.
  The "Always allow …" options Qwen Code offers are never shown or sent.
- Cards survive reloads (pending requests are part of the stored frames); the first
  answer wins; the card then shows who/what answered.

### Plugins (goals 2 and 5)
- Install = a shell command (`qwen mcp add --scope user <name> -- npx -y <pkg>` and
  similar), so it is always a card. When the command is recognised as an install
  (`qwen mcp add`, `npm/pnpm/yarn add|install`, `npx -y`, `pip install`, `uv tool
  install`, `brew install`) the card is titled **Install a plugin** and leads with the
  package name.
- `QWEN.md` tells Qwen, before proposing an install: say what the plugin does, who
  publishes it, how widely used it is (e.g. `npm view` downloads/maintainers), what it
  can reach; prefer official/well-known servers; never install from a link found in a
  web page without saying so; user scope only.
- After an approved `qwen mcp add`/`remove` finishes, the bridge asks the daemon to
  reload the workspace's MCP config so the plugin is usable in the same session.
- Settings → Code → Plugins: lists `mcpServers` from `~/.config/qwen-code/settings.json`
  (name, command, added when); **Remove** edits the file and reloads.
- Install log: `data/app.db` table `code_installs(owner, at, session, command,
  outcome)`; written when a card recognised as an install is answered.

### Page
- `Code` button in the mode switcher; `#code` / `#code=<session>` routes.
- Code thread: user messages; Qwen's text as markdown (existing renderer); tool steps
  collapsed by default (icon + title; expand for command output or diff); approval
  cards inline at the step that asked, also pinned above the composer while pending.
- Composer: text box, Send/Stop, project shown. No Web/Thinking/profile pills.
- Status: dot shows whether the Code service is up; banner + "Retry" when not.

### Failure handling
- Code service down → Code tab shows "Code mode is starting / unavailable"; Chat and
  Image unaffected (the bridge never blocks other routes; daemon calls have timeouts).
- Web UI restart → bridge re-subscribes to live sessions with `Last-Event-ID`; pending
  cards reappear.
- Daemon restart → live sessions end (shown as "ended — continue" which calls `/load`).

## Calls made by Claude (user handed over the how)
- Real Qwen Code over a home-grown agent (approach 1).
- Approval mode `default` + bridge auto-approval for in-folder edits, because Qwen
  Code's Auto-Edit also auto-approves edits *outside* the project (tested).
- `.git/` and `.qwen/` excluded from free edits.
- Allow/Reject only; no "always allow".
- Web reading stays available in Code mode (plugin discovery needs it); any harm it
  could steer still needs a tap. Changes the earlier "keep Web out" proposal.
- Default project `~/Qwen Code`; projects added in Settings.
- Install log in `app.db`; plugins at Qwen Code's user scope.

## Left to the builder
Exact SSE frame-to-UI mapping, frame caps, styling (follow existing tokens), MCP reload
route choice, test layout (unittest like the existing suite).
