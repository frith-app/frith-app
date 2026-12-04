# Qwen chat — phase 1 design

## Intent
Turn the single-file chat page into the base of a Gemini-style multimodal agent app,
used mainly from a phone (PWA behind Cloudflare Access at chat.feng.works) and a Mac.
Phase 1 = the fundamentals every later feature builds on.

## Goals (user-stated)
1. Photo and video results shown in replies (image grids, video cards), not just links.
2. Embeds where they help: playable YouTube/Vimeo, inline images the model refers to.
3. A settings page, synced across sessions/devices, per account.

## Goals (proposed by Claude, accepted by "keep working on your own")
4. Chats stored on the server per account (sync everywhere; no localStorage size limit).
5. File uploads beyond images: PDF, text/code; video via frames sampled in the browser.
6. Rendering: math (KaTeX), syntax highlighting, Mermaid diagrams — vendored, no build step.
7. Edit a sent message; regenerate with versions you can flip between.
8. Source chips: sources the model read, shown under the reply.
Also folded in (from the setup session): trim context when a tool loop overflows the
65k slot; in-progress jobs survive a web UI restart as "interrupted" rather than vanishing.

## Non-goals (phase 2+)
Code execution, Canvas/side editor, memory across chats, deep research, voice, sharing.
Image generation is a separate view built by another session.

## Anti-goals
- Breaking the live app or losing existing chats (they live in each browser's localStorage today).
- Weakening security: keep the Access JWT check, strict CSP (only adding what embeds need),
  SSRF pinning on all server-side fetches, server-controlled SafeSearch.
- Adding a build step or heavy server dependencies.

## Constraints
- Python stdlib server (+ existing venv: pypdf, pillow, trafilatura, ddgs). sqlite3 is stdlib.
- llama-server :8080, 2 slots x 65,536 tokens, vision via mmproj. Must not be restarted.
- Live UI = LaunchAgent local.qwen4.webui on :8090; restart only when no reply is in flight.
- index.html asset links are content-hashed by server.py; keep that.
- Another session adds an image-generation view: shared files are index.html, app.js, server.py.

## Approach (chosen)
Keep the stack; add modules instead of growing server.py:
- `store.py` — sqlite (data/app.db) + files on disk (data/files/). Account = Access email
  ("local" when Access is off). Tables: settings, chats (doc JSON + rev), files.
- `media.py` — image proxy with disk cache (CSP stays img-src 'self'), file text extraction.
- `tools.py` — web_search gains type images|videos; new read_file tool for long uploads.
- server.py — routes + job changes: the job is started from a stored chat, the server builds
  model messages (attachments inlined, settings applied to the system prompt), and folds the
  finished reply back into the stored chat. Replies land in history even if every browser closed.
- Frontend split into files: markdown.js (extended), chat.js (thread/composer), settings.js,
  shell (index.html) with a mode switcher shared with the image view.

Rejected: a framework rewrite (adds a build step, fights the other session's work);
keeping chats in localStorage with only settings synced (devices disagree, images get dropped).

## Sync model
- Chat doc: {id, title, created, updated, rev, pinned, messages[]}.
- Client caches the list locally for instant load; server is the source of truth.
- Writes carry `rev`; a stale write gets 409 + the current doc, client adopts it.
- Refresh list on focus/visibility and every 60 s.
- One-time import of existing localStorage chats on first load per browser.

## Agent/media behaviour
- System prompt tells the model it can show images with `![alt](img_url)` using image-search
  URLs and show a video by putting its URL alone on a line. The renderer turns those into an
  inline image (via proxy) and a click-to-play embed (youtube-nocookie / vimeo).
- Image/video tool results also render as a gallery strip under the step.

## Calls left to the builder (Claude)
Visual details, setting names, limits (upload size 25 MB, extracted text budget), file layout.
