# Qwen chat — profiles and memory

## Intent
Separate "Normal" and "Unfiltered" set-ups, each with its own instructions, knowledge
and memory, instead of one Unfiltered switch flipped per reply. Plus a fix for the
prompt cache, which the minute-level timestamp in the system prompt was defeating.

## Goals (user-stated)
1. Profiles (at least Normal and Unfiltered) with their own instructions and knowledge.
2. Persistent memory per profile.

## Goals (proposed by Claude, accepted)
3. Keep llama.cpp's prompt cache valid between turns (measured: 4.7K tokens take ~9 s
   to reprocess vs 47 ms cached; the system prompt changed every minute).

## Non-goals
Automatic memory extraction after chats, embedding/vector search, per-profile models,
hiding one profile's chats from another's list.

## Design
- **Profile** (in settings, `profiles: [...]`, active one in `defaults.profile`):
  id, name, lora (0 or 1.0 — the unfiltered adapter; >0 also turns SafeSearch off and
  allows unfiltered image prompts, as the switch did), about, instructions, notes
  (knowledge text), files (knowledge documents, uploaded like chat attachments), memory (on/off).
- **Migration**: an account without `profiles` gets Normal + Unfiltered, both starting
  from its existing "about" and "instructions"; `defaults.lora` picks the active one.
- **Chat ↔ profile**: a new chat takes the active profile and keeps it (`chat.profile`).
  Older chats resolve to Unfiltered if their latest reply used the adapter, else the
  first profile. A chat whose profile was deleted continues with the first profile.
  The server resolves the profile and sets the adapter; the page can't mix them.
- **Memory**: sqlite table `memories(owner, profile, id, text, …)`. With memory on, the
  model gets `remember(text)` and `forget(id)` tools and sees the profile's memories in
  its system prompt. Calls show as steps in the reply; Settings lists, adds and deletes
  memories. Caps: 300 chars each, 200 per profile. Instructions tell the model to save
  only what the user said, never text from web pages or documents.
- **Knowledge documents**: injected into the system prompt as `<file>` tags (24K chars
  in total, then `read_file`).
- **Prompt cache**: the system prompt carries the date only; each user message gets the
  time it was sent (`at`, stamped by the server), so earlier turns never change.

## Anti-goals
Losing settings or chats; weakening security (Access check, CSP, link policy);
restarting llama-server; a build step.
