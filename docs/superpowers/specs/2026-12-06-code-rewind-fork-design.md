# Code mode: message tools, rewind and fork

Decided 2026-12-06 (built without a design Q&A, per the working agreement).

## What the user gets
- Each of **your messages** in a Code session has the same row as Chat: Copy and Edit, plus **Rewind to here**.
- Under each finished **reply**: Copy reply and **Fork from here**.
- Everything is hidden for an agent that lacks it (`capabilities.rewind` / `capabilities.fork`), and while the agent is working.

## Behaviour (decisions)
- **Edit** = rewind to just before the message, then send the new words. Chat keeps old versions side by side; a
  Code session can't (the agent's transcript is one line), so the edit box says the replies after it are removed and
  points to Fork to keep them. A checkbox (on by default) also undoes the file changes made after the message.
  Attachments aren't sent again. If the rewind worked but the send failed, the words go back into the message box.
- **Rewind** opens an in-app dialog (no native dialogs): "Conversation and code" (says how many files and lines would be
  put back) or "Conversation only". Afterwards the message box holds the removed message so it can be sent again.
- **Fork** copies the conversation up to a reply into a new session of the same owner, agent, settings and folder (a
  fork of a worktree session shares that worktree), opens it, and leaves the original alone.

## How it works
- Qwen Code's daemon already has `GET /session/:id/rewind/snapshots`, `POST /session/:id/rewind {promptId, rewindFiles}` and
  `POST /session/:id/branch {atRecordId}`. `QwenAdapter` maps them to `rewind_points`, `rewind` and `fork` (code_agents.py).
- Frames carry the ids the page needs: `user_chunk.pid` (the daemon's prompt id) and `turn_end.pid` / `turn_end.branch`
  (the turn's `branchPoint.checkpointUuid`; the branch API accepts that and not the assistant record's id).
- The daemon restores only the files the **named turn** changed, so `rewind(files=True)` rewinds newest turn first down to the
  target; the last call is the one that ends the conversation there. (Checked with a scratch daemon: rewinding to turn 1 of 3
  put back only turn 1's file.)
- The daemon announces a rewind with a `session_rewound` event that carries the transcript left. The adapter yields
  `{"type": "rewound"}` plus those frames (all permission frames `settled`, so nothing is voted on); the Hub drops its stored
  frames and adds `reset`, keeping frame numbers going so every open page redraws.
- Routes (codemode.py): `GET sessions/<id>/rewind` (points), `POST sessions/<id>/rewind {prompt, files}`,
  `POST sessions/<id>/fork {at}`. Same access rules as prompting; a rewind is refused while the session is busy or waiting.

## Known limits
- A daemon-branched session replays without turn-end events, so its older replies have no Fork button until a new turn
  finishes there, and its rewind snapshots start empty (Rewind then says it can't go back to that message).
- ACP agents (`code_acp.py`) have no rewind or fork; the buttons don't appear, and so doesn't Edit (it needs a rewind).
- Rewinding files puts back what the daemon tracked (edits made through the agent's file tools). Files changed by shell commands were not tested and may not be put back.
