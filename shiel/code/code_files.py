"""File names of a Code project, for the composer's `@` mentions (GET /api/code/files, codemode.py).

A Git project lists what Git knows: tracked files plus untracked ones that are not ignored
(`git ls-files --cached --others --exclude-standard`). Any other folder is walked at most WALK_DEPTH
folders deep, skipping SKIP_DIRS and symlinked folders, and stops at MAX_FILES. The listing is kept per
project for CACHE_S seconds. Only project-relative paths come out (never absolute, never "..").

Ranking: file name starts with the query, then a path segment starts with it, then the file name
contains it, then the path contains it; ties go to the shorter path, then alphabetical order.
"""
import os
import threading
import time

from shiel.code import code_env

WALK_DEPTH = 5
MAX_FILES = 20000
CACHE_S = 10
CACHE_MAX = 16
SKIP_DIRS = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build"})

_cache = {}   # real project path -> (time, [relative paths])
_lock = threading.Lock()


def _clean(rel):
    """A project-relative POSIX path, or None for anything absolute, escaping or empty."""
    if not rel or rel.startswith("/") or "\\" in rel or "�" in rel:
        return None
    parts = rel.split("/")
    return rel if all(p not in ("", ".", "..") for p in parts) else None


def _git_listing(root):
    rc, out, _ = code_env.git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", timeout=8)
    if rc != 0:
        return None
    seen, files = set(), []
    for raw in out.split(b"\0"):
        rel = _clean(raw.decode("utf-8", "replace"))
        if rel and rel not in seen:
            seen.add(rel)
            files.append(rel)
    return files


def _walk_listing(root):
    files = []
    base = root.rstrip(os.sep)
    for cur, dirs, names in os.walk(root, followlinks=False):
        depth = 0 if cur == root else cur[len(base):].count(os.sep)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and depth < WALK_DEPTH
                         and not os.path.islink(os.path.join(cur, d)))
        rel_dir = "" if cur == root else cur[len(base) + 1:].replace(os.sep, "/")
        for n in sorted(names):
            rel = _clean(f"{rel_dir}/{n}" if rel_dir else n)
            if rel:
                files.append(rel)
            if len(files) >= MAX_FILES:
                return files
    return files


def listing(root):
    """Every file of the project at root, as relative paths (cached for CACHE_S seconds)."""
    root = os.path.realpath(root)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(root)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    files = _git_listing(root)
    if files is None:
        files = _walk_listing(root)
    with _lock:
        if len(_cache) >= CACHE_MAX:
            _cache.pop(min(_cache, key=lambda k: _cache[k][0]), None)
        _cache[root] = (now, files)
    return files


def forget(root=None):
    """Drops the kept listing of one project (or all)."""
    with _lock:
        if root is None:
            _cache.clear()
        else:
            _cache.pop(os.path.realpath(root), None)


def score(rel, q):
    """Rank of a match (lower is better), or None when rel doesn't match the lowercase query q."""
    low = rel.lower()
    name = low.rsplit("/", 1)[-1]
    if not q:
        return 4
    if name.startswith(q):
        return 0
    if any(seg.startswith(q) for seg in low.split("/")):
        return 1
    if q in name:
        return 2
    if q in low:
        return 3
    return None


def search(root, q="", limit=50):
    """[{path, dir, name}] of the best `limit` files matching q, best first."""
    q = (q or "").strip().lower()[:200]
    limit = max(1, min(int(limit), 100))
    ranked = []
    for rel in listing(root):
        s = score(rel, q)
        if s is not None:
            ranked.append((s, rel.count("/") if not q else len(rel), rel))
    ranked.sort()
    out = []
    real = os.path.realpath(root)
    for _, _, rel in ranked:
        # a file Git still lists but that is gone (or a submodule folder) is not worth offering
        p = os.path.join(real, rel)
        if not os.path.lexists(p) or os.path.isdir(p):
            continue
        d, _, n = rel.rpartition("/")
        out.append({"path": rel, "dir": d, "name": n})
        if len(out) >= limit:
            break
    return out
