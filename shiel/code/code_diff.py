"""Code mode: the full diff of a session's folder, and the three things you can do about it from the diff
drawer: revert one file, commit, and (worktree sessions) merge the worktree's branch back into its base branch.

Routes (shiel/code/codemode.py; same session and project access checks as the other session routes):

  GET  /api/code/sessions/<sid>/diff?project=<path>[&file=<path>]
       {"files": [{"path", "status", "added", "removed", "binary", "truncated", "dirty", "diff"}],
        "count", "truncated", "branch", "base_branch", "ahead"}
       Everything the folder changed: tracked changes (staged and not) against HEAD, plus untracked files shown
       as added. A worktree session compares against the point its branch left base_branch, so commits made in
       the worktree show up too (`ahead` counts them). "status" is M, A, D, ? (untracked) or U (conflict);
       "dirty" is false for a file that only differs by commits (nothing to revert). "diff" is unified text,
       cut after MAX_DIFF bytes per file ("truncated"). Binary files carry no text.
  POST /api/code/sessions/<sid>/revert   {"path"}
       Undoes one file's uncommitted changes: a tracked file is restored from HEAD (a file added to the index
       leaves it and the folder), an untracked file is deleted. The path must be one of the folder's changed
       files and stay inside the session's folder.
  POST /api/code/sessions/<sid>/commit   {"message", "files"?: [path]}
       Stages everything (or just the listed changed files) and commits. Hooks and signing are off.
  POST /api/code/sessions/<sid>/worktree/merge   {"cleanup"?: bool}
       Worktree sessions only. Merges the worktree's branch into base_branch in the project's own folder.

These refuse with 409 while the session's agent is working. Nothing here is ever forced or pushed.

Safety rules
  - git runs as an argument list through code_env.git (no shell, short timeouts, no hooks, no external diff or
    text conversion helpers).
  - The folder is only ever the session's own: its project, or a worktree Shiel made and re-verified. It must be
    the top of its repository.
  - Paths from the client are matched against git's own list of changed files and, for deletion and restore,
    checked to resolve inside the folder without passing through a symlink that leaves it.
  - Merge refuses, with words saying what to do, unless: the worktree has no uncommitted changes; the project
    folder has no uncommitted changes to tracked files, is on base_branch, and is not in the middle of a merge
    or rebase. It never switches branches, never uses --force or reset --hard, and when a merge does not go
    through cleanly it aborts it, so the project folder is exactly as it was.
  - Cleanup (remove the worktree and its branch) happens only after a clean merge, with plain `git worktree
    remove` and `git branch -d` (they refuse, rather than delete, anything unmerged or modified).
"""
import os
import re
import threading

from shiel.code import code_env
from shiel.code.code_env import EnvError, git

MAX_DIFF = 100 * 1024          # bytes of one file's diff text returned
MAX_TOTAL = 3 * 1024 * 1024    # bytes of diff text in one response
MAX_FILES = 200
MAX_UNTRACKED = 400
WRITE_TIMEOUT = 60
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
_merge_lock = threading.Lock()


def _text(out):
    return out.decode("utf-8", "replace")


def _one(path, *args, timeout=code_env.TIMEOUT):
    rc, out, _ = git(path, *args, timeout=timeout)
    return _text(out).strip() if rc == 0 else None


def check_folder(path):
    """Raises EnvError unless path is the top folder of a Git repository."""
    if not code_env.is_git_root(path) or not code_env.is_git(path):
        raise EnvError("This session's folder isn't the top of a Git repository, so there is no diff to show.")


def _has_head(path):
    return git(path, "rev-parse", "--verify", "-q", "HEAD")[0] == 0


def _status(path):
    """{path: (letter, staged)} for every changed file in the folder (what `revert` and `commit` may act on)."""
    rc, raw, _ = git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=all",
                     "--no-renames")
    if rc != 0:
        raise EnvError("Git couldn't read this folder's changes.")
    out = {}
    for xy, name in code_env._parse_status(raw):
        out[name] = code_env._letter(xy)
    return out


def base_ref(path, base_branch):
    """(ref the diff compares against, commits ahead of base_branch). A worktree compares against the point its
    branch left base_branch; anything else against HEAD."""
    head = "HEAD" if _has_head(path) else code_env.EMPTY_TREE
    if base_branch and _BRANCH.fullmatch(base_branch):
        mb = _one(path, "merge-base", "--", base_branch, "HEAD")
        if mb:
            n = _one(path, "rev-list", "--count", f"{mb}..HEAD") or "0"
            return mb, int(n) if n.isdigit() else 0
    return head, 0


def ahead_of(path, base_branch):
    """Commits on the worktree's branch that base_branch doesn't have (0 when unknown)."""
    return base_ref(path, base_branch)[1]


def _split_blocks(text):
    """{header line: block text} for each `diff --git` block of a combined diff."""
    blocks, cur, lines = {}, None, []
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            if cur is not None:
                blocks[cur] = "\n".join(lines)
            cur, lines = line, [line]
        elif cur is not None:
            lines.append(line)
    if cur is not None:
        blocks[cur] = "\n".join(lines)
    return blocks


def _count(diff):
    a = r = 0
    inside = False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            inside = True
        elif inside and line.startswith("+"):
            a += 1
        elif inside and line.startswith("-"):
            r += 1
    return a, r


def _cut(diff):
    """(text, truncated): diff cut at a line end once it passes MAX_DIFF bytes."""
    data = diff.encode("utf-8", "replace")
    if len(data) <= MAX_DIFF:
        return diff, False
    head = data[:MAX_DIFF].decode("utf-8", "ignore")
    return head[:head.rfind("\n") + 1] if "\n" in head else head, True


def _read_head(root, rel, limit):
    """(bytes, size) of the start of a regular file inside root: never a symlink, never outside root."""
    import stat
    try:
        full = os.path.join(root, rel)
        st = os.lstat(full)
        if not stat.S_ISREG(st.st_mode):
            return None, 0
        real_root = os.path.realpath(root)
        if os.path.commonpath([real_root, os.path.realpath(full)]) != real_root:
            return None, 0
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(full, flags), "rb") as f:
            return f.read(limit + 1), st.st_size
    except (OSError, ValueError):
        return None, 0


def _new_file_diff(root, rel):
    """(diff text, added, binary, truncated) for an untracked file, as a diff against nothing."""
    data, size = _read_head(root, rel, MAX_DIFF)
    if data is None:
        return "", 0, False, False
    if b"\0" in data[:8192]:
        return "", 0, True, False
    truncated = len(data) > MAX_DIFF or size > MAX_DIFF
    data = data[:MAX_DIFF]
    if truncated:
        data = data[:data.rfind(b"\n") + 1] or data
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    no_nl = bool(text) and not text.endswith("\n") and not truncated
    body = "\n".join("+" + l for l in lines)
    head = f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
    diff = head + (f"@@ -0,0 +1,{len(lines)} @@\n{body}\n" if lines else "") + ("\\ No newline at end of file\n" if no_nl else "")
    return diff, len(lines), False, truncated


def diff(path, base_branch=None, only=None):
    """The folder's full diff (see the module docstring). only: one changed file's path."""
    check_folder(path)
    status = _status(path)
    ref, ahead = base_ref(path, base_branch)
    # tracked changes against ref (a worktree's commits too), no rename pairing so every path stands alone
    rc, raw, _ = git(path, "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                     "--ignore-submodules=all", ref, "--")
    entries = {}
    if rc == 0:
        parts = _text(raw).split("\0")
        for i in range(0, len(parts) - 1, 2):
            letter, name = parts[i][:1], parts[i + 1]
            entries[name] = {"T": "M", "C": "A"}.get(letter, letter) if letter in "MADTC" else "M"
    for name, (letter, _staged) in status.items():
        if letter == "?":
            entries[name] = "?"
        elif letter == "U":
            entries[name] = "U"
        else:
            entries.setdefault(name, letter)
    if only is not None:
        entries = {k: v for k, v in entries.items() if k == only}
    names = sorted(entries)
    listed = names[:MAX_FILES]
    tracked = [n for n in listed if entries[n] != "?"]
    blocks = {}
    if tracked and only is None:
        rc, raw, _ = git(path, "-c", "core.quotepath=off", "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                         "--ignore-submodules=all", "--no-color", ref, "--", timeout=20)
        if rc == 0:
            blocks = _split_blocks(_text(raw))
    files, total, untracked = [], 0, 0
    for name in listed:
        letter = entries[name]
        text, binary, truncated = "", False, False
        if letter == "?":
            added = removed = 0
            if untracked < MAX_UNTRACKED:
                untracked += 1
                text, added, binary, truncated = _new_file_diff(path, name)
        else:
            text = blocks.get(f"diff --git a/{name} b/{name}")
            if text is None:               # a name git quotes, or a single-file request
                rc, raw, _ = git(path, "-c", "core.quotepath=off", "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                                 "--no-color", ref, "--", name, timeout=20)
                text = _text(raw) if rc == 0 else ""
            binary = bool(re.search(r"^(Binary files |GIT binary patch)", text, re.M))
            added, removed = _count(text)
            if binary:
                text = ""
        if letter == "?":
            removed = 0
        text, cut = _cut(text)
        truncated = truncated or cut
        if total + len(text) > MAX_TOTAL:
            text, truncated = "", True
        total += len(text)
        files.append({"path": name, "status": letter, "added": added, "removed": removed, "binary": binary,
                      "truncated": truncated, "dirty": name in status, "diff": text})
    info = code_env.branch_info(path)
    return {"files": files, "count": len(names), "truncated": len(names) > len(listed), "branch": info["branch"],
            "base_branch": base_branch, "ahead": ahead}


# ---------------------------------------------------------------- acting on files
def contained(root, rel):
    """The path of rel inside root, or None: relative, no `..` or empty parts, and its folder resolves inside
    root (so a symlinked folder pointing out is refused). The file itself may be a symlink: it is acted on,
    never followed."""
    if not isinstance(rel, str) or not rel or "\0" in rel or "\n" in rel or os.path.isabs(rel) \
            or any(p in ("", ".", "..") for p in rel.split("/")) or "\\" in rel:
        return None
    full = os.path.join(root, rel)
    real_root = os.path.realpath(root)
    parent = os.path.realpath(os.path.dirname(full))
    try:
        if os.path.commonpath([real_root, parent]) != real_root:
            return None
    except ValueError:
        return None
    return os.path.join(parent, os.path.basename(full))


def revert(path, rel):
    """Undoes one file's uncommitted changes. Returns {"path", "action": "restored" | "removed"}."""
    check_folder(path)
    status = _status(path)
    if not isinstance(rel, str) or rel not in status:
        raise EnvError("That file has no uncommitted changes to revert.")
    full = contained(path, rel)
    if not full:
        raise EnvError("That path isn't inside this session's folder.")
    letter, _staged = status[rel]
    if letter == "U":
        raise EnvError("This file has a merge conflict. Resolve it first, then revert if you still want to.")
    if letter == "?":
        try:
            if os.path.isdir(full) and not os.path.islink(full):
                raise EnvError("That is a folder. Revert its files one by one.")
            os.unlink(full)
        except FileNotFoundError:
            pass
        except OSError as e:
            raise EnvError(f"Couldn't delete the file: {e.strerror or 'permission denied'}.")
        return {"path": rel, "action": "removed"}
    in_head = _has_head(path) and git(path, "cat-file", "-e", f"HEAD:{rel}")[0] == 0
    if in_head:
        rc, _, err = git(path, "checkout", "HEAD", "--", rel, timeout=WRITE_TIMEOUT)
        action = "restored"
    else:           # added since the last commit: out of the index and out of the folder
        rc, _, err = git(path, "rm", "-f", "-q", "--", rel, timeout=WRITE_TIMEOUT)
        action = "removed"
    if rc != 0:
        raise EnvError("Git couldn't revert that file: " + ((err.splitlines() or ["unknown error"])[-1])[:200])
    return {"path": rel, "action": action}


def commit(path, message, files=None):
    """Stages everything (or the listed changed files) and commits. Returns {"commit": short hash, "files": n}."""
    check_folder(path)
    if not isinstance(message, str) or not message.strip() or "\0" in message:
        raise EnvError("Write a commit message first.")
    message = message.strip()[:5000]
    status = _status(path)
    if files is not None:
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files) or len(files) > 500:
            raise EnvError("Choose which files to commit.")
        for f in files:
            if f not in status:
                raise EnvError(f"{f} has no uncommitted changes.")
            if status[f][0] == "U":
                raise EnvError("A file has a merge conflict. Resolve it first.")
    elif any(l == "U" for l, _ in status.values()):
        raise EnvError("A file has a merge conflict. Resolve it first.")
    if not status:
        raise EnvError("There are no changes to commit.")
    scope = list(dict.fromkeys(files)) if files is not None else None
    rc, _, err = git(path, "add", "-A", "--", *(scope or ["."]), timeout=WRITE_TIMEOUT)
    if rc != 0:
        raise EnvError("Git couldn't stage the changes: " + ((err.splitlines() or ["unknown error"])[-1])[:200])
    args = ["commit", "--no-gpg-sign", "-q", "-m", message]
    if scope:
        args += ["--only", "--"] + scope
    rc, _, err = git(path, *args, timeout=WRITE_TIMEOUT)
    if rc != 0:
        low = err.lower()
        if "tell me who you are" in low or "unable to auto-detect" in low or "empty ident" in low:
            raise EnvError("Git doesn't know who you are. Run git config --global user.name and user.email once, then try again.")
        raise EnvError("Git couldn't commit: " + ((err.splitlines() or ["unknown error"])[-1])[:200])
    head = _one(path, "rev-parse", "--short=7", "HEAD")
    return {"commit": head, "files": len(scope) if scope else len(status)}


# ---------------------------------------------------------------- merging a worktree
def _dirty_tracked(path):
    rc, raw, _ = git(path, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--ignore-submodules=all")
    return rc != 0 or bool(raw.strip(b"\0"))


def _abort_merge(project):
    """Leaves the project folder as it was before a merge that didn't finish."""
    if git(project, "rev-parse", "-q", "--verify", "MERGE_HEAD")[0] == 0:
        if git(project, "merge", "--abort", timeout=WRITE_TIMEOUT)[0] != 0:
            git(project, "reset", "--merge", timeout=WRITE_TIMEOUT)


def merge(project, rec, root, other_users=0, cleanup=False):
    """Merges the worktree branch of rec into its base branch in project. Returns {"merged", "head", "base",
    "branch", "fast_forward", "removed", "note"}; raises EnvError (plain words, with the next step) when it
    can't or when it didn't go through (then nothing has changed)."""
    wt, branch, base = rec.get("path"), rec.get("branch"), rec.get("base_branch")
    if not (isinstance(branch, str) and _BRANCH.fullmatch(branch)) or not (isinstance(base, str) and _BRANCH.fullmatch(base)):
        raise EnvError("This worktree doesn't record which branch it came from, so Shiel can't merge it. Merge it in a terminal.")
    if branch == base:
        raise EnvError("The worktree's branch is the base branch itself. There is nothing to merge.")
    check_folder(project)
    check_folder(wt)
    if not code_env.links_to(project, wt):
        raise EnvError("This worktree no longer belongs to the project. Nothing was changed.")
    with _merge_lock:
        if _dirty_tracked(wt):
            raise EnvError(f"The worktree has uncommitted changes that a merge would leave behind. Commit them "
                           f"(or revert them) first, then merge into {base}.")
        if _one(project, "symbolic-ref", "--short", "-q", "HEAD") != base:
            on = _one(project, "symbolic-ref", "--short", "-q", "HEAD") or "no branch"
            raise EnvError(f"The project folder is on {on}, not {base}. Switch it to {base} (git switch {base}), "
                           f"then merge again. Nothing was changed.")
        if any(git(project, "rev-parse", "-q", "--verify", ref)[0] == 0 for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")) \
                or any(os.path.isdir(os.path.join(project, ".git", d)) for d in ("rebase-merge", "rebase-apply")):
            raise EnvError("The project folder is in the middle of a merge or rebase. Finish or abort it first. Nothing was changed.")
        if _dirty_tracked(project):
            raise EnvError(f"The project folder has uncommitted changes. Commit or stash them, then merge into "
                           f"{base}. Nothing was changed.")
        if git(project, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] != 0:
            raise EnvError(f"The branch {branch} no longer exists. Nothing was changed.")
        before = _one(project, "rev-parse", "HEAD")
        count = _one(project, "rev-list", "--count", f"{base}..{branch}") or "0"
        fast = False
        if count != "0":
            fast = git(project, "merge-base", "--is-ancestor", base, branch)[0] == 0
            rc, out, err = git(project, "merge", "--no-edit", "--no-gpg-sign", "--", branch, timeout=WRITE_TIMEOUT)
            if rc != 0:
                conflicts = _one(project, "diff", "--name-only", "--diff-filter=U") or ""
                _abort_merge(project)
                if _dirty_tracked(project) or _one(project, "rev-parse", "HEAD") != before:
                    raise EnvError(f"The merge stopped and Shiel couldn't restore the project folder on its own. "
                                   f"Run git merge --abort (or git reset --merge) in it. The project was at {before[:7] if before else 'its previous commit'} before.")
                if conflicts:
                    names = ", ".join(conflicts.splitlines()[:5])
                    raise EnvError(f"{branch} conflicts with {base} in {names}. Nothing was changed. Ask the agent "
                                   f"to merge {base} into this worktree and resolve the conflicts, then merge again.")
                low = err.lower()
                if "tell me who you are" in low or "unable to auto-detect" in low or "empty ident" in low:
                    raise EnvError("Git doesn't know who you are. Run git config --global user.name and user.email once, then try again. Nothing was changed.")
                raise EnvError("Git couldn't merge: " + ((err.splitlines() or ["unknown error"])[-1])[:200] + " Nothing was changed.")
        head = _one(project, "rev-parse", "--short=7", "HEAD")
        removed, note = False, None
        if cleanup:
            if git(project, "merge-base", "--is-ancestor", branch, base)[0] != 0:
                note = "The worktree was kept: its branch isn't fully in the base branch."
            elif other_users > 0:
                note = "The worktree was kept: another session works in it."
            elif not code_env.confined(wt, root):
                note = "The worktree was kept: its folder isn't one Shiel made."
            else:
                rc, _, err = git(project, "worktree", "remove", "--", wt, timeout=WRITE_TIMEOUT)
                if rc != 0:
                    why = (err.splitlines() or ["git refused"])[-1][:160]
                    note = f"The worktree was kept: {why}"
                else:
                    removed = True
                    git(project, "worktree", "prune")
                    rc, _, err = git(project, "branch", "-d", "--", branch)
                    if rc != 0:
                        note = f"The worktree was removed. Branch {branch} was kept: {(err.splitlines() or ['not fully merged'])[-1][:120]}"
        return {"merged": True, "nothing_to_merge": count == "0", "head": head, "base": base, "branch": branch,
                "fast_forward": fast, "removed": removed, "note": note}
