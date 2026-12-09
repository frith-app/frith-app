"""Image mode prompt snippets: saved pieces of prompt text (quality tags, artist styles, character tags...).

One JSON file per account, outside the account's gallery folder (whose *.json files are images):
    <gallery>/snippets/<owner hash>.json   (folder 0700, file 0600; same owner hash as the gallery)
    {"snippets": [{"id": "s...", "name": "Soft light", "category": "style", "text": "soft lighting, bloom",
                   "created": 1765000000.0, "updated": 1765000000.0}, ...]}
Newest first. category is one of CATEGORIES (anything else is "other"); name is 1-80 chars (default: the first
words of text); text is 1-4000 chars; at most 500 snippets per account. Writes are atomic (temp file + rename)
under one lock. A missing or unreadable file reads as an empty list.

Routes live in imagegen.handle: GET /api/image/snippets, POST /api/image/snippets (create),
POST /api/image/snippets/<id> (update), DELETE /api/image/snippets/<id>.
"""
import json
import os
import secrets
import tempfile
import threading
import time

from shiel.image import imagegen
from shiel.image.imagegen import ImageError

CATEGORIES = [{"id": "quality", "label": "Quality"}, {"id": "style", "label": "Style"},
              {"id": "artist", "label": "Artist"}, {"id": "character", "label": "Character"},
              {"id": "scene", "label": "Scene"}, {"id": "negative", "label": "Negative"},
              {"id": "other", "label": "Other"}]
_IDS = {c["id"] for c in CATEGORIES}
MAX_SNIPPETS = 500
MAX_NAME = 80
MAX_TEXT = 4000
_lock = threading.Lock()


def _path(owner):
    d = os.path.join(imagegen.GALLERY, "snippets")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, imagegen._owner_hash(owner) + ".json")


def _read(owner):
    try:
        with open(_path(owner), encoding="utf-8") as f:
            items = json.load(f).get("snippets")
    except (OSError, ValueError, AttributeError):
        return []
    return [x for x in items if isinstance(x, dict) and x.get("id")] if isinstance(items, list) else []


def _write(owner, items):
    path = _path(owner)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"snippets": items}, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _default_name(text):
    return " ".join(text.split()[:6])[:MAX_NAME].strip()


def _text(v):
    text = str(v or "").strip()
    if not text:
        raise ImageError("The snippet is empty.")
    if len(text) > MAX_TEXT:
        raise ImageError(f"A snippet can be up to {MAX_TEXT} characters.")
    return text


def _name(v, text):
    return str(v or "").strip()[:MAX_NAME] or _default_name(text)


def _category(v):
    return v if v in _IDS else "other"


def _body(body):
    if not isinstance(body, dict):
        raise ImageError("The snippet is empty.")
    return body


def list_snippets(owner):
    return sorted(_read(owner), key=lambda x: x.get("created") or 0, reverse=True)


def create_snippet(owner, body):
    body = _body(body)
    text = _text(body.get("text"))
    now = time.time()
    sn = {"id": "s" + secrets.token_urlsafe(8), "name": _name(body.get("name"), text),
          "category": _category(body.get("category")), "text": text, "created": now, "updated": now}
    with _lock:
        items = _read(owner)
        if len(items) >= MAX_SNIPPETS:
            raise ImageError(f"You can keep up to {MAX_SNIPPETS} snippets.")
        _write(owner, [sn] + items)
    return sn


def update_snippet(owner, sid, body):
    """Changes the fields present in body (name, category, text). Returns the snippet, or None if there is none."""
    body = _body(body)
    with _lock:
        items = _read(owner)
        sn = next((x for x in items if x["id"] == sid), None)
        if sn is None:
            return None
        if "text" in body:
            sn["text"] = _text(body["text"])
        if "name" in body:
            sn["name"] = _name(body["name"], sn["text"])
        if "category" in body:
            sn["category"] = _category(body["category"])
        sn["updated"] = time.time()
        _write(owner, items)
    return sn


def delete_snippet(owner, sid):
    """True if the snippet existed."""
    with _lock:
        items = _read(owner)
        keep = [x for x in items if x["id"] != sid]
        if len(keep) == len(items):
            return False
        _write(owner, keep)
    return True
