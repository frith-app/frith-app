# Memory Changes: one card for many memory decisions

## Why
Each suggested `remember` / `forget` showed as its own card (Remember / Edit / Not now). With several, or when
cleaning up memory, that is a lot of clicking. One card with a Keep / Forget choice per row and one Save is faster.

## What
- **Card** (`static/learning.js`, layout from the user's mockup): "Memory changes", Keep and Forget columns, one row
  per note with a green (keep) or red (forget) dot, Save at the bottom right. Long lists scroll inside the card. Notes are 13px and stop at two lines.
- **Shared components only:** the `.learn-card` surface and `.learn-q` heading of the other approval cards,
  `btn-primary small` for Save, `.tag` for "New", an `.icon-btn` pencil to edit an unsaved note. The two dots
  are the one control specific to this card.
- **Keep / Forget** mean the same for every row: after Save, the note is in memory or it isn't.
  New note: Keep adds it, Forget drops the suggestion. Saved note: Keep leaves it, Forget deletes it.
- **When**: two or more notes waiting under one reply, or in a profile's Memory settings. A single
  `remember` / `forget` keeps its old card.
- **Tool** `review_memories(remember: [text], forget: [id], check: [id])`, up to 48 rows. Always asks, even with
  "Ask me before remembering" off. `check` lists saved notes preselected to Keep ("what do you know about me?").
- **Storage**: the existing `proposals` table. A `check` row is a `forget` proposal with `payload.suggest = "keep"`.
- **Save**: `POST /api/proposals/decide {"decisions": [{"id", "keep", "text"?}]}`. Deletions run first (they free
  room), then additions. A row that fails (memory full, too long) stays waiting with its reason; the rest apply.

## Safety
Rows that came up while the reply read web pages, apps or vault notes default to no change (new: Forget,
saved: Keep), and the card says why. Save never applies a planted suggestion the user didn't select.

## Not included
Code mode: its agents keep their own memory files, not Shiel memories. Obsidian knowledge notes keep their
own approval.
