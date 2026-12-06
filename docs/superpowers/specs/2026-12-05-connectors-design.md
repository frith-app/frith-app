# Connectors: MCP servers, skills and plugins per account

Date: 2026-12-05. Built without a design back-and-forth (see the project's "work autonomously" rule);
these are the calls made.

## What a user gets
- A **Connectors** window (composer button, `/connectors`, Settings): what's connected, plus tabs to browse
  MCP servers, skills and plugins, and to add a custom one.
- A **slash menu** in the composer: typing `/` lists the account's skills, plugin commands, MCP servers
  and MCP prompts, plus built-ins (`/connectors`, `/skills`, `/new`).
- Everything is **per account** (the Access email). One account's servers, tokens and skills are never
  visible to, or used for, another.

## Directories used
| What | Source | Why |
|---|---|---|
| MCP servers | Official MCP Registry `registry.modelcontextprotocol.io/v0.1/servers` | public, no key, has remote URLs and header specs |
| MCP featured | curated list in `directory.py` (Notion, Linear, Sentry, Atlassian, GitHub, Hugging Face, Context7, DeepWiki, Cloudflare docs, Exa, …), each checked live on 2026-12-05 | the registry is noisy |
| Skills | skills.sh search API (`/api/search?q=`) | public, ranks by installs, gives `owner/repo` + skill id |
| Skills featured | `anthropics/skills` | |
| Plugins | Claude plugin marketplaces: `anthropics/claude-plugins-official`, `anthropics/skills` | the same format Claude Code uses |
| Files | GitHub trees API (one call per install) + raw.githubusercontent.com | |

Glama needs an API key; claude-plugins.dev was down. Neither is used.

## Decisions
- **Remote MCP only for ordinary accounts** (streamable HTTP, with legacy SSE fallback). Remote URLs must
  resolve to public addresses (same pinned-address check as `fetch_url`). **stdio servers** (npx/docker)
  and private-network URLs are limited to admins (`connectors_stdio_users`, `connectors_local_users`
  override), because they run code / reach services on the host.
- **Auth**: OAuth 2.1 per the MCP auth spec (protected-resource metadata → AS metadata → dynamic client
  registration → PKCE S256, `resource` parameter, refresh tokens), or plain headers (API key / bearer
  token) for servers without dynamic registration (e.g. GitHub). Secrets never go back to the browser.
- **Tool approval** like Claude: tools marked read-only run on their own; others ask first (Allow once /
  Always allow / Deny) in the reply, with a "waiting" activity mark and push. Per-tool policy
  (auto / ask / off) is editable. No answer in 15 minutes = denied.
- **Big toolsets**: up to 30 enabled MCP tools are given to the model directly; beyond that it gets
  `find_tools` + `call_tool` (deferred loading), so a 90-tool server doesn't eat the context.
- **Skills** in chat are instructions: the system prompt lists enabled skills (name + description);
  `use_skill` loads SKILL.md, `read_skill_file` loads its other files. Scripts aren't run in chat.
- **Slash commands** are expanded on the server when the reply starts, and the expansion is stored per
  message (`connector_invocations`), so later turns see the same text and the prompt cache holds.
- **Plugins** install their skills, commands (`commands/*.md`, `$ARGUMENTS`) and remote MCP servers;
  stdio servers inside a plugin are skipped for non-admins. Removing a plugin removes its parts.
- MCP tool results are untrusted content: they don't widen `fetch_url`'s link policy.
- Code mode is unchanged (Qwen Code keeps its own global MCP config).
