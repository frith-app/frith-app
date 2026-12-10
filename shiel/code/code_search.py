"""Full-text search over Code sessions: what the user wrote and what the agent replied, read from the
sessions' on-disk journals (code_acp.Journal: one JSON frame per line, user_chunk / message_chunk frames
carry the text). Nothing is indexed; a search reads at most MAX_FILES journals and MAX_BYTES of each,
newest session first, and stops at `limit` sessions. The caller passes only the sessions the asking account
owns (codemode.search_sessions): this module never decides who may see what.
Sessions on the shared Qwen Code daemon keep no journal here and aren't searched."""
import json
import os
import re

MAX_FILES = 300
MAX_BYTES = 2 * 1024 * 1024     # per journal; later frames of a very long session aren't searched
WIDTH = 90
TEXT_FRAMES = ("user_chunk", "message_chunk")


def terms_of(query):
    """Lower-case words of a query (up to 8). A session matches when every one is in a single frame."""
    return list(dict.fromkeys(w.lower() for w in re.findall(r"\S+", str(query or ""))[:8]))


def snippet(text, terms, width=WIDTH):
    """About `width` characters of text around the first term, on one line."""
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    low = flat.lower()
    at = min([i for i in (low.find(t) for t in terms) if i >= 0] or [0])
    start = max(0, at - width // 3)
    end = min(len(flat), start + width)
    start = max(0, end - width)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def scan_journal(path, terms):
    """(snippet, frame number) of the first user or agent text in the journal at path that holds every
    term, or None. Chunks are written merged, so a phrase is rarely split across frames."""
    seen = 0
    try:
        with open(path, "rb") as f:
            for n, line in enumerate(f, 1):
                seen += len(line)
                if seen > MAX_BYTES:
                    return None
                try:
                    fr = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(fr, dict) or fr.get("type") not in TEXT_FRAMES:
                    continue
                text = fr.get("text")
                if isinstance(text, str) and text and all(t in text.lower() for t in terms):
                    return snippet(text, terms), n
    except OSError:
        pass
    return None


def search(journals, sessions, query, limit=20):
    """Results for query among `sessions` ([{id, title, updated, project, ...}], already restricted to one
    account), reading each from the first of `journals` (code_acp.Journal) that has it. A result is
    {"id", "kind": "code", "title", "snippet", "msg_id": None, "updated", "project"}, newest first."""
    terms = terms_of(query)
    if not terms:
        return []
    out = []
    ranked = sorted(sessions, key=lambda s: s.get("updated") or 0, reverse=True)[:MAX_FILES]
    for s in ranked:
        if len(out) >= limit:
            break
        for j in journals:
            try:
                path = j._p(s["id"], ".jsonl")
            except (ValueError, KeyError):
                continue
            if not os.path.exists(path):
                continue
            hit = scan_journal(path, terms)
            if hit:
                out.append({"id": s["id"], "kind": "code", "title": s.get("title") or "Session",
                            "snippet": hit[0], "msg_id": None, "updated": s.get("updated"),
                            "project": s.get("project")})
            break
    return out
