# Admin dashboard

`/admin` shows who is connected, their sign-in sessions, what they did, how many model tokens went
where, and request telemetry over time. Built autonomously on 2026-12-04; the calls made:

- **Who can open it:** the emails in `admins` in `~/.config/qwen4/webui.json` (set to the owner's
  Access email), or the local account when Access is off. Everyone else gets 404 for `/admin` and
  `/api/admin/*`, so the page's existence isn't revealed. Read only. Settings → Your data shows a link
  for admins (`/api/config` says `admin: true`).
- **Storage:** `data/telemetry.db`, separate from `app.db` so telemetry writes never wait on chat
  saves. Writes go through a queue and one writer thread, so a request never waits for them.
  Requests are kept 30 days; sessions, activity and tokens a year (the janitor prunes).
- **Sessions:** one per Cloudflare Access login and browser (the token's `sub` + `iat` + user agent).
  Without Access: per address and browser, renewed after 12 quiet hours. "Connected now" = seen in the
  last 150 s; the app already polls `/api/config` every 60 s, so no new heartbeat was needed.
- **Activity:** replies (with tokens, time, speed, tools used), uploads, queued images, and every
  change request mapped to a named action (`admin.ACTIONS`). No message text, prompts or file names
  are stored: sizes and counts only. Chat autosaves (`PUT /api/chats/:id`) are not activity.
- **Tokens:** read from llama-server's `timings` (prompt incl. cached, cached, written) or OpenAI /
  Anthropic `usage`. Chat replies are recorded per model call (each tool round); titles and the image
  skill's prompt writer count as "helper". Coding agents and the public API are measured in
  `api_proxy.py`: requests that came through Cloudflare are "api", local ones "code" (Qwen Code).
  They share one API key, so they have no account. Qwen Code's base model now goes through the proxy
  too (`~/.config/qwen-code/settings.json`, baseUrl :8081, same adapter-off setting), so all of
  Code mode is counted once `local.qwen4.code` restarts.
- **Charts:** hand-drawn SVG (no chart library; CSP is `script-src 'self'`). Categorical order blue,
  orange, aqua, yellow, validated for colour-blind separation in light and dark; every chart has a
  hover tooltip and a "Show as table" view.
