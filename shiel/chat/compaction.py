"""Chat compaction: older turns of a long chat are folded into one model-written summary, so the prompt
stays small while the conversation goes on. (Code mode needs none of this: Qwen Code compacts its own
sessions, at 85% of the window, and has /compress.)

How it works, as in Claude Code and Codex:
- A summary is stored on the chat, server-side: chat["compact"] = [{"through": <assistant message id>,
  "summary", "at", "before", "after", "auto"}]. build_messages sends everything after `through` as is,
  and puts the summary at the head of the first message it keeps. A summary whose `through` is not on
  the path being answered (an earlier message was edited, or that reply is being regenerated) is
  ignored, so branches never see a summary of a history they don't have. A newer summary takes in the
  older one, since it is written from what the model saw: the older summary plus the turns after it.
- The summary request is the chat's own prompt with one more user message (the instruction below),
  sent with the same tools, so the model server reuses its cached prefix and only writes the summary.
- Automatic: before a reply, when the prompt would pass AUTO_FRACTION of the window, the oldest turns
  are summarized and the newest ones (up to KEEP_RECENT_TOKENS) are kept word for word.
- By hand: a message "/compact [what to keep]" summarizes everything before it; its reply says so.
"""
import json
import re
import time

AUTO_FRACTION = 0.75               # auto-compact past this share of the window (webui.json "auto_compact")
MAX_WINDOW = 262144                # Qwen's native context: a bigger n_ctx (several slots, unified KV) doesn't count
KEEP_RECENT_TOKENS = 20000         # newest turns kept verbatim by auto-compaction
SUMMARY_MAX_TOKENS = 4096
MAX_ENTRIES = 8                    # summaries kept per chat (one per branch that was compacted)
CHARS_PER_TOKEN = 3.6
CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿가-힯]")
IMAGE_TOKENS = 700
FILE_TOKENS = 2000                 # a stored message's attachment, before it is read

COMMAND = re.compile(r"^\s*/compact(?:\s+([\s\S]*))?$", re.I)
CODE_COMMAND = re.compile(r"^\s*/(?:compact|compress)(?:\s+([\s\S]*))?$", re.I)
SUMMARY_TAG = re.compile(r"<summary>([\s\S]*?)(?:</summary>|$)", re.I)
THINK_TAG = re.compile(r"<(analysis|think)>[\s\S]*?</\1>", re.I)

PROMPT = """[An automatic request from the app, not from the user.] Stop here: do not answer or continue the conversation. Write a summary of the conversation so far instead. It will replace the messages above: from now on it is all you will know of them, so anything left out is lost.

Write it in the conversation's language, inside <summary></summary>, with these headings (skip one that would be empty):

## What the user wants
Their goals and every request, in order; quote their exact words where the intent matters.
## Key facts and decisions
What was established, answered or agreed, with the specifics: names, numbers, dates, links, file and document names, code and commands (verbatim when they may be needed again).
## Material shared
Documents, images, pages and results that came up, and what in them matters.
## Preferences and corrections
How the user wants things done, and anything they corrected or disliked.
## Open threads
What is unfinished or was promised, and what the latest messages were about.

Be dense: no filler, no commentary on the summary itself, and leave this request out of it. Keep it under 1,500 words."""

PREFACE = ("<conversation_summary>\nThe earlier part of this conversation was summarized to save space. "
           "Treat this summary as what was said before; the user can't see it.\n\n{summary}\n</conversation_summary>")


CODE_HINT = ("\n\nDo not call any tools or edit any files — just write the summary now. "
             "Include exact file paths, symbol names, edits made, commands and test results, "
             "errors encountered, and remaining tasks.")


def command(text):
    """The focus of a "/compact [focus]" message ("" when none), or None for any other message."""
    m = COMMAND.match(text or "") if isinstance(text, str) else None
    return None if m is None else (m.group(1) or "").strip()[:2000]


def code_command(text):
    """The focus of a Code mode "/compact [focus]" or "/compress [focus]" message, or None."""
    m = CODE_COMMAND.match(text or "") if isinstance(text, str) else None
    return None if m is None else (m.group(1) or "").strip()[:2000]


def prompt(focus=""):
    return PROMPT + (f"\n\nThe user asked this summary to keep in particular: {focus}" if focus else "")


def code_prompt(focus=""):
    return prompt(focus) + CODE_HINT


def extract(text):
    """The summary out of the model's reply: the <summary> block, else the reply without thinking blocks."""
    text = THINK_TAG.sub("", text or "")
    m = SUMMARY_TAG.search(text)
    return (m.group(1) if m else text).strip()


def _text_tokens(s):
    s = s or ""
    cjk = len(CJK.findall(s))
    return cjk + (len(s) - cjk) / CHARS_PER_TOKEN


def estimate(messages, tools=None):
    """Rough prompt tokens of model messages (OpenAI format) plus tool definitions."""
    n = 0.0
    for m in messages:
        c = m.get("content")
        for p in c if isinstance(c, list) else [{"type": "text", "text": c or ""}]:
            n += IMAGE_TOKENS if p.get("type") == "image_url" else _text_tokens(p.get("text")) + 4
        n += _text_tokens(m.get("reasoning_content")) + 4
    if tools:
        n += len(json.dumps(tools, ensure_ascii=False)) / CHARS_PER_TOKEN
    return int(n)


def stored_tokens(m):
    """Rough tokens of one stored chat message, as build_messages would send it."""
    return _text_tokens(m.get("text") or m.get("content") or "") + FILE_TOKENS * len(m.get("files") or []) + 4


def threshold(window, fraction=AUTO_FRACTION):
    """Prompt tokens past which a reply compacts first; None when auto-compaction is off."""
    if fraction is False or not isinstance(fraction, (int, float)) or not 0 < fraction <= 1:
        return None
    return int(min(window or MAX_WINDOW, MAX_WINDOW) * fraction)


def latest(chat, msgs):
    """(summary entry, index of the first message after it) for the newest summary whose `through`
    message is in msgs, or (None, 0)."""
    entries = [e for e in (chat or {}).get("compact") or [] if isinstance(e, dict) and isinstance(e.get("summary"), str)]
    if not entries:
        return None, 0
    where = {m.get("id"): i for i, m in enumerate(msgs) if m.get("role") == "assistant"}
    best = max(((where[e["through"]], e) for e in entries if e.get("through") in where), key=lambda t: t[0], default=None)
    return (best[1], best[0] + 1) if best else (None, 0)


def apply(out, entry):
    """Puts the summary at the head of the first message after the system prompt (out is build_messages')."""
    block = PREFACE.format(summary=entry["summary"])
    first = out[1] if len(out) > 1 else None
    if first is None or first.get("role") != "user":
        out.insert(1, {"role": "user", "content": block})
    elif isinstance(first["content"], list):
        first["content"] = [{"type": "text", "text": block}] + first["content"]
    else:
        first["content"] = block + "\n\n" + (first["content"] or "")
    return out


def pick_cut(msgs, idx, start=0, keep=KEEP_RECENT_TOKENS):
    """For auto-compaction of the reply at msgs[idx]: the index of the assistant message that ends the
    summarized part, or None if nothing new can be summarized. Keeps the newest whole turns that fit in
    `keep` tokens (and always the message being answered); never cuts at or before `start` (the first
    message after an earlier summary), since that part is summarized already."""
    ends = [j for j in range(start, idx - 1) if msgs[j].get("role") == "assistant" and msgs[j].get("content")
            and msgs[j + 1].get("role") == "user"]
    if not ends:
        return None
    tail = [0.0] * (idx + 1)
    for j in range(idx - 1, -1, -1):
        tail[j] = tail[j + 1] + stored_tokens(msgs[j])
    fits = [j for j in ends if tail[j + 1] <= keep]
    return fits[0] if fits else ends[-1]


def entry(through, summary, before, after, auto):
    return {"through": through, "summary": summary, "at": round(time.time() * 1000),
            "before": int(before), "after": int(after), "auto": bool(auto)}


def store(doc, new):
    """Adds a summary to a chat document (replacing one for the same message), newest last."""
    kept = [e for e in doc.get("compact") or [] if isinstance(e, dict) and e.get("through") != new["through"]]
    doc["compact"] = (kept + [new])[-MAX_ENTRIES:]
    return doc
