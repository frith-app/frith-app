"""Tests for code_env.py (session environments: git status report, worktrees) and its wiring in codemode.py.
Run:  venv/bin/python -m unittest tests.test_code_env"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_bridge  # noqa: E402
from shiel.code import code_env  # noqa: E402
from shiel.code import codemode  # noqa: E402
from shiel.chat import store  # noqa: E402
from test_codemode import FakeDaemon, FakeHandler, run  # noqa: E402

ENV = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@x.com", GIT_COMMITTER_NAME="T",
           GIT_COMMITTER_EMAIL="t@x.com", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def g(path, *args, check=True):
    r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, env=ENV)
    if check and r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr}")
    return r.stdout.strip()


def write(path, rel, text="", mode="w"):
    full = os.path.join(path, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, mode) as f:
        f.write(text)


def make_repo(root, name="proj", files=None):
    path = os.path.join(root, name)
    os.makedirs(path)
    subprocess.run(["git", "init", "-q", "-b", "main", path], check=True, env=ENV)
    for rel, text in (files or {"a.txt": "one\ntwo\nthree\n", "b.txt": "x\ny\n"}).items():
        write(path, rel, text)
    g(path, "add", "-A")
    g(path, "commit", "-q", "-m", "first")
    return path


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self._t.name)

    def tearDown(self):
        self._t.cleanup()


class Changes(Tmp):
    def test_clean_repo(self):
        repo = make_repo(self.root)
        self.assertEqual(code_env.changes(repo), {"files": [], "added": 0, "removed": 0, "count": 0, "truncated": False})
        info = code_env.branch_info(repo)
        self.assertEqual(info["branch"], "main")
        self.assertEqual(len(info["head"]), 7)
        self.assertEqual((info["upstream"], info["ahead"], info["behind"]), (None, 0, 0))

    def test_modified_added_deleted_untracked(self):
        repo = make_repo(self.root)
        write(repo, "a.txt", "one\nTWO\nthree\nfour\n")             # +2 -1
        g(repo, "rm", "-q", "b.txt")                                  # staged delete, -2
        write(repo, "new.txt", "p\nq\n")
        g(repo, "add", "new.txt")                                     # staged add, +2
        write(repo, "dir/untracked.txt", "1\n2\n3")                   # untracked, no trailing newline: 3 lines
        write(repo, "blob.bin", b"\0\1\2\3", mode="wb")               # untracked binary: 0/0
        got = code_env.changes(repo)
        by = {f["path"]: f for f in got["files"]}
        self.assertEqual(sorted(by), ["a.txt", "b.txt", "blob.bin", "dir/untracked.txt", "new.txt"])
        self.assertEqual(list(by), sorted(by))                        # sorted by path
        self.assertEqual((by["a.txt"]["status"], by["a.txt"]["added"], by["a.txt"]["removed"], by["a.txt"]["staged"]),
                         ("M", 2, 1, False))
        self.assertEqual((by["b.txt"]["status"], by["b.txt"]["added"], by["b.txt"]["removed"], by["b.txt"]["staged"]),
                         ("D", 0, 2, True))
        self.assertEqual((by["new.txt"]["status"], by["new.txt"]["added"], by["new.txt"]["staged"]), ("A", 2, True))
        self.assertEqual((by["dir/untracked.txt"]["status"], by["dir/untracked.txt"]["added"],
                          by["dir/untracked.txt"]["staged"]), ("?", 3, False))
        self.assertEqual((by["blob.bin"]["status"], by["blob.bin"]["added"], by["blob.bin"]["removed"]), ("?", 0, 0))
        self.assertEqual((got["added"], got["removed"], got["count"], got["truncated"]), (7, 3, 5, False))

    def test_rename_is_one_file_under_its_new_name(self):
        repo = make_repo(self.root, files={"old.txt": "l1\nl2\nl3\nl4\nl5\n"})
        g(repo, "mv", "old.txt", "moved.txt")
        write(repo, "moved.txt", "l1\nl2\nl3\nl4\nl5\nl6\n")
        g(repo, "add", "moved.txt")
        got = code_env.changes(repo)
        self.assertEqual([f["path"] for f in got["files"]], ["moved.txt"])
        f = got["files"][0]
        self.assertEqual((f["status"], f["added"], f["removed"], f["staged"]), ("R", 1, 0, True))

    def test_staged_and_modified_again(self):
        repo = make_repo(self.root)
        write(repo, "a.txt", "one\nchanged\nthree\n")
        g(repo, "add", "a.txt")
        write(repo, "a.txt", "one\nchanged\nthree\nmore\n")
        got = code_env.changes(repo)
        self.assertEqual(got["count"], 1)
        f = got["files"][0]
        self.assertEqual((f["status"], f["staged"], f["added"], f["removed"]), ("M", True, 2, 1))   # against HEAD

    def test_merge_conflict_is_u(self):
        repo = make_repo(self.root)
        g(repo, "checkout", "-q", "-b", "other")
        write(repo, "a.txt", "other\n")
        g(repo, "commit", "-qam", "other")
        g(repo, "checkout", "-q", "main")
        write(repo, "a.txt", "main\n")
        g(repo, "commit", "-qam", "main")
        g(repo, "merge", "other", check=False)
        self.assertEqual([f["status"] for f in code_env.changes(repo)["files"]], ["U"])

    def test_truncates_the_list_but_not_the_totals(self):
        repo = make_repo(self.root)
        for i in range(code_env.MAX_FILES + 5):
            write(repo, f"n/f{i:03}.txt", "x\n")
        got = code_env.changes(repo)
        self.assertEqual((len(got["files"]), got["count"], got["truncated"]), (code_env.MAX_FILES, code_env.MAX_FILES + 5, True))
        self.assertEqual(got["added"], code_env.MAX_FILES + 5)

    def test_repo_without_commits(self):
        path = os.path.join(self.root, "empty")
        os.makedirs(path)
        subprocess.run(["git", "init", "-q", "-b", "main", path], check=True, env=ENV)
        write(path, "x.txt", "a\nb\n")
        g(path, "add", "x.txt")
        got = code_env.changes(path)
        self.assertEqual([(f["path"], f["status"], f["added"]) for f in got["files"]], [("x.txt", "A", 2)])
        self.assertEqual(code_env.branch_info(path)["head"], None)

    def test_large_and_symlinked_untracked_files_are_not_read(self):
        repo = make_repo(self.root)
        write(repo, "big.txt", "x\n" * (code_env.MAX_FILE // 2 + 10))
        outside = os.path.join(self.root, "secret.txt")
        write(self.root, "secret.txt", "a\nb\nc\n")
        os.symlink(outside, os.path.join(repo, "link.txt"))
        by = {f["path"]: f for f in code_env.changes(repo)["files"]}
        self.assertEqual(by["big.txt"]["added"], 0)
        self.assertEqual((by["link.txt"]["status"], by["link.txt"]["added"]), ("?", 0))
        self.assertEqual(code_env.count_lines(repo, "link.txt"), (0, 0))
        self.assertEqual(code_env.count_lines(repo, "../secret.txt"), (0, 0))

    def test_not_a_repo(self):
        plain = os.path.join(self.root, "plain")
        os.makedirs(plain)
        self.assertFalse(code_env.is_git(plain))
        self.assertFalse(code_env.is_git_root(plain))
        env, ch = code_env.report(plain, plain)
        self.assertFalse(env["is_git"])
        self.assertEqual((env["branch"], env["head"], env["repo"], env["dirty"]), (None, None, None, False))
        self.assertEqual(ch["count"], 0)

    def test_hooks_of_the_repo_are_not_run(self):
        repo = make_repo(self.root)
        marker = os.path.join(self.root, "ran")
        hook = os.path.join(repo, ".git", "hooks", "post-checkout")
        write(os.path.join(repo, ".git"), "hooks/post-checkout", f"#!/bin/sh\ntouch '{marker}'\n")
        os.chmod(hook, 0o755)
        with open(os.path.join(repo, ".git", "config"), "a") as f:
            f.write(f"[core]\n\tfsmonitor = touch {marker}\n")
        code_env.report(repo, repo)
        code_env.create_worktree(repo, os.path.join(self.root, "wts"))
        self.assertFalse(os.path.exists(marker))


class Remote(Tmp):
    def test_ahead_behind_upstream_and_repo(self):
        bare = os.path.join(self.root, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True, env=ENV)
        repo = make_repo(self.root)
        g(repo, "remote", "add", "origin", "git@github.com:acme/widgets.git")
        g(repo, "remote", "set-url", "--push", "origin", bare)
        g(repo, "push", "-q", "-u", "origin", "main", check=False)
        g(repo, "config", "remote.origin.url", bare)
        g(repo, "push", "-q", "-u", "origin", "main")
        write(repo, "c.txt", "c\n")
        g(repo, "add", "c.txt")
        g(repo, "commit", "-qm", "local 1")
        write(repo, "d.txt", "d\n")
        g(repo, "add", "d.txt")
        g(repo, "commit", "-qm", "local 2")
        other = os.path.join(self.root, "other")
        subprocess.run(["git", "clone", "-q", bare, other], check=True, env=ENV)
        write(other, "e.txt", "e\n")
        g(other, "add", "e.txt")
        g(other, "commit", "-qm", "remote 1")
        g(other, "push", "-q")
        g(repo, "fetch", "-q")
        info = code_env.branch_info(repo)
        self.assertEqual((info["branch"], info["upstream"], info["ahead"], info["behind"]), ("main", "origin/main", 2, 1))
        g(repo, "config", "remote.origin.url", "https://github.com/acme/widgets.git")
        self.assertEqual(code_env.repo_slug(repo), "acme/widgets")
        env, _ = code_env.report(repo, repo)
        self.assertEqual((env["kind"], env["ahead"], env["behind"], env["repo"], env["is_git"]), ("local", 2, 1, "acme/widgets", True))


class Branches(Tmp):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root)
        self.origin = os.path.join(self.root, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True, env=ENV)
        g(self.repo, "remote", "add", "origin", self.origin)
        g(self.repo, "branch", "feature/a")
        g(self.repo, "checkout", "-q", "-b", "far")
        write(self.repo, "far.txt", "f\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-qm", "far")
        g(self.repo, "push", "-q", "origin", "main", "far")
        g(self.repo, "checkout", "-q", "main")
        g(self.repo, "branch", "-D", "far")
        g(self.repo, "fetch", "-q", "origin")

    def test_list_puts_the_checkout_first_and_flags_remote_only(self):
        info = code_env.list_branches(self.repo)
        self.assertEqual(info["current"], "main")
        self.assertEqual(info["branches"][0], {"name": "main", "remote": False})
        got = {b["name"]: b["remote"] for b in info["branches"]}
        self.assertEqual(got, {"main": False, "feature/a": False, "far": True})     # no "origin" (origin/HEAD), no duplicates

    def test_switch_to_a_local_and_a_remote_only_branch(self):
        code_env.switch_branch(self.repo, "feature/a")
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "feature/a")
        code_env.switch_branch(self.repo, "far")
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "far")
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "far.txt")))
        code_env.switch_branch(self.repo, "far")                                    # already there: nothing to do

    def test_switch_refuses_a_dirty_folder_and_unknown_names(self):
        write(self.repo, "a.txt", "edited\n")
        with self.assertRaises(code_env.EnvError) as e:
            code_env.switch_branch(self.repo, "feature/a")
        self.assertIn("uncommitted changes", str(e.exception))
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
        for bad in ["nope", "-c", "a..b"]:
            with self.assertRaises(code_env.EnvError):
                code_env.switch_branch(self.repo, bad)


class Worktrees(Tmp):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root)
        self.wts = os.path.join(self.root, "wts")

    def test_create_default_branch(self):
        wt = code_env.create_worktree(self.repo, self.wts)
        self.assertTrue(code_env.confined(wt["path"], self.wts))
        self.assertTrue(os.path.isfile(os.path.join(wt["path"], "a.txt")))
        self.assertRegex(wt["branch"], r"^shiel/[0-9a-f]{8}$")
        self.assertEqual((wt["base_branch"], len(wt["head"])), ("main", 7))
        self.assertEqual(g(wt["path"], "symbolic-ref", "--short", "HEAD"), wt["branch"])
        self.assertTrue(os.path.basename(wt["path"]).startswith("proj-"))
        # the project itself stays on its own branch and clean
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(code_env.changes(self.repo)["count"], 0)
        # the worktree reports as its own checkout
        write(wt["path"], "a.txt", "changed\n")
        env, ch = code_env.report(wt["path"], self.repo, dict(wt, kind="worktree", project=self.repo))
        self.assertEqual((env["kind"], env["branch"], env["base_branch"], env["dirty"], env["name"]),
                         ("worktree", wt["branch"], "main", True, "proj"))
        self.assertEqual((ch["count"], ch["files"][0]["path"]), (1, "a.txt"))

    def test_create_named_branch(self):
        wt = code_env.create_worktree(self.repo, self.wts, "feature/login-fix")
        self.assertEqual(wt["branch"], "feature/login-fix")
        self.assertIn("feature/login-fix", g(self.repo, "branch", "--list", "feature/*"))

    def test_worktree_starts_from_the_chosen_branch(self):
        g(self.repo, "branch", "side")
        g(self.repo, "checkout", "-q", "side")
        write(self.repo, "side.txt", "s\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-qm", "side")
        g(self.repo, "checkout", "-q", "main")
        wt = code_env.create_worktree(self.repo, self.wts, None, "side")
        self.assertEqual(wt["base_branch"], "side")
        self.assertTrue(os.path.isfile(os.path.join(wt["path"], "side.txt")))
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "main")      # the project stays put
        for bad in ["nope", "-x", "a..b", "$(id)"]:
            with self.assertRaises(code_env.EnvError):
                code_env.create_worktree(self.repo, self.wts, None, bad)

    def test_branch_names_are_validated(self):
        for bad in ["-x", "--detach", "a b", "a..b", "x;rm -rf", "a@{1}", "a\nb", "$(id)", "a~1", "a:b", "a^", "a/",
                    "a.lock", "", "x" * 150, "/abs", "a//b", "main"]:
            self.assertIsNotNone(code_env.check_branch(self.repo, bad), bad)
            if bad:
                with self.assertRaises(code_env.EnvError):
                    code_env.create_worktree(self.repo, self.wts, bad)
        self.assertIsNone(code_env.check_branch(self.repo, "ok-name_1.2/sub"))
        self.assertFalse(os.path.exists(self.wts) and os.listdir(self.wts))

    def test_existing_branch_is_refused(self):
        code_env.create_worktree(self.repo, self.wts, "dup")
        with self.assertRaises(code_env.EnvError) as e:
            code_env.create_worktree(self.repo, self.wts, "dup")
        self.assertIn("already exists", str(e.exception))

    def test_non_git_folder_is_refused_in_plain_words(self):
        plain = os.path.join(self.root, "plain")
        os.makedirs(plain)
        with self.assertRaises(code_env.EnvError) as e:
            code_env.create_worktree(plain, self.wts)
        self.assertIn("isn't a Git repository", str(e.exception))
        self.assertFalse(os.path.exists(self.wts))

    def test_subfolder_of_a_repo_is_refused(self):
        write(self.repo, "sub/x.txt", "1\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-qm", "sub")
        with self.assertRaises(code_env.EnvError) as e:
            code_env.create_worktree(os.path.join(self.repo, "sub"), self.wts)
        self.assertIn("top folder", str(e.exception))

    def test_repo_without_commits_is_refused(self):
        path = os.path.join(self.root, "empty")
        os.makedirs(path)
        subprocess.run(["git", "init", "-q", path], check=True, env=ENV)
        with self.assertRaises(code_env.EnvError) as e:
            code_env.create_worktree(path, self.wts)
        self.assertIn("no commits", str(e.exception))

    def test_confined(self):
        wt = code_env.create_worktree(self.repo, self.wts)
        self.assertTrue(code_env.confined(wt["path"], self.wts))
        self.assertFalse(code_env.confined(self.repo, self.wts))                              # not inside the root
        self.assertFalse(code_env.confined(self.wts, self.wts))                               # the root itself
        self.assertFalse(code_env.confined(os.path.join(wt["path"], "sub"), self.wts))        # too deep
        self.assertFalse(code_env.confined(wt["path"] + "/../" + os.path.basename(wt["path"]), self.wts))
        self.assertFalse(code_env.confined("relative/path", self.wts))
        self.assertFalse(code_env.confined(None, self.wts))
        link = os.path.join(self.wts, "sneaky")
        os.symlink(self.repo, link)                                                           # a symlink out of the root
        self.assertFalse(code_env.confined(link, self.wts))

    def test_rollback_only_removes_our_fresh_worktree(self):
        wt = code_env.create_worktree(self.repo, self.wts, "temp-branch")
        code_env.remove_fresh_worktree(self.repo, wt, self.wts)
        self.assertFalse(os.path.exists(wt["path"]))
        self.assertEqual(g(self.repo, "branch", "--list", "temp-branch"), "")
        self.assertEqual(g(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)
        # a path outside the root is never touched
        code_env.remove_fresh_worktree(self.repo, {"path": self.repo, "branch": "main"}, self.wts)
        self.assertTrue(os.path.isdir(os.path.join(self.repo, ".git")))
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "main")

    def test_worktree_redirected_to_another_repo_is_not_trusted(self):
        wt = code_env.create_worktree(self.repo, self.wts)
        other = make_repo(self.root, "other")
        self.assertTrue(code_env.links_to(self.repo, wt["path"]))
        grants = code_env.sandbox_grants(self.repo, wt["path"])
        common = os.path.join(self.repo, ".git")
        self.assertEqual(grants["read"], [common])
        self.assertIn(os.path.join(common, "objects"), grants["write"])
        self.assertTrue(all(not w.endswith(("hooks", "config")) for w in grants["write"]))
        # the agent rewrites the worktree's .git file to point at the other repo's .git
        with open(os.path.join(wt["path"], ".git"), "w") as f:
            f.write(f"gitdir: {os.path.join(other, '.git')}\n")
        self.assertFalse(code_env.links_to(self.repo, wt["path"]))
        self.assertEqual(code_env.sandbox_grants(self.repo, wt["path"]), {"read": [], "write": []})
        env, ch = code_env.report(wt["path"], self.repo, dict(wt, kind="worktree", project=self.repo))
        self.assertFalse(env["is_git"])
        self.assertEqual(ch["files"], [])


class Frames(unittest.TestCase):
    def test_qwen_usage_and_context_frames(self):
        a = code_agents.QwenAdapter(http=object())
        live = code_agents._Live("c")
        usage = {"inputTokens": 1200, "outputTokens": 80, "totalTokens": 1280, "cachedReadTokens": 1000}
        env = {"id": 1, "type": "session_update",
               "data": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""},
                                   "_meta": {"usage": usage}}}}
        frames = a._convert(live, env)
        self.assertEqual(frames[-1], {"type": "usage", "prompt": 1200, "cached": 1000, "completion": 80, "calls": 1})
        env = {"id": 2, "type": "session_update", "data": {"update": {"sessionUpdate": "usage_update", "used": 5000, "size": 32768}}}
        self.assertEqual(a._convert(live, env), [{"type": "context", "used": 5000, "size": 32768}])
        env = {"id": 3, "type": "session_update", "data": {"update": {"sessionUpdate": "usage_update", "used": "x", "size": 0}}}
        self.assertEqual(a._convert(live, env), [])
        plain = {"id": 4, "type": "session_update",
                 "data": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}}}
        self.assertEqual(a._convert(live, plain), [{"type": "message_chunk", "text": "hi"}])

    def test_hub_adds_usage_up_and_keeps_it_out_of_the_frames(self):
        hub = code_bridge.Hub(code_agents.QwenAdapter(http=object()))
        s = code_bridge.Session("s1", "/p")
        hub._take(s, {"type": "usage", "prompt": 100, "cached": 40, "completion": 10, "calls": 1})
        hub._take(s, {"type": "usage", "prompt": 150, "cached": 100, "completion": 20, "calls": 1})
        hub._take(s, {"type": "context", "used": 150, "size": 1000})
        hub._take(s, {"type": "usage", "prompt": -5, "cached": "x", "completion": True, "calls": 1.5})
        self.assertEqual(s.usage, {"prompt": 250, "cached": 140, "completion": 30, "calls": 2})
        self.assertEqual(s.context, {"used": 150, "size": 1000})
        self.assertEqual(s.frames, [])


class AcpAgent(Tmp):
    """An ACP agent (one process per session) in a worktree, and the usage it reports."""

    def setUp(self):
        super().setUp()
        import test_code_acp as ta
        self.ta = ta
        self.proj = os.path.join(self.root, "proj")
        os.makedirs(self.proj)
        self.wt = os.path.join(self.root, "wt")
        os.makedirs(self.wt)
        self.log = os.path.join(self.root, "agent.log")
        from shiel.code import code_acp
        from shiel.code import code_sandbox
        creds = lambda owner: {"base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m1"}  # noqa: E731
        self.agent = code_acp.AcpAdapter(ta.defn(FAKE_ACP_LOG=self.log), os.path.join(self.root, "state"), credentials=creds,
                                         sandbox=code_sandbox.Box(code_sandbox.settings({}), have=None))
        self.hub = code_bridge.Hub({"fake-acp": self.agent})

    def tearDown(self):
        self.hub.close_all()
        super().tearDown()

    def test_session_runs_in_the_worktree_but_is_filed_under_the_project(self):
        s = self.hub.open_new(self.proj, owner="u1", cwd=self.wt)
        self.assertEqual((s.project, s.cwd), (self.proj, self.wt))
        with open(self.log) as f:
            new = next(m for m in map(json.loads, f) if m["method"] == "session/new")
        self.assertEqual(new["params"]["cwd"], self.wt)
        self.assertEqual([i["id"] for i in self.agent.list(self.proj)], [s.id])
        self.assertEqual(self.agent.list(self.wt), [])
        self.assertEqual(self.agent.journal.meta(s.id)["cwd"], self.wt)

    def test_usage_and_context_frames_from_the_agent(self):
        s = self.hub.open_new(self.proj, owner="u1")
        sess = self.agent._sess(s.id)
        call = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""},
                "_meta": {"usage": {"inputTokens": 500, "outputTokens": 20, "cachedReadTokens": 300}}}
        for u in (call, {"sessionUpdate": "usage_update", "used": 520, "size": 4096}):
            self.agent._notify(sess, sess.rpc, "session/update", {"sessionId": sess.agent_sid, "update": u})
        self.assertTrue(self.ta.wait_for(lambda: s.context is not None))
        self.assertEqual(s.usage, {"prompt": 500, "cached": 300, "completion": 20, "calls": 1})
        self.assertTrue(s.usage_seen)
        self.assertEqual(s.context, {"used": 520, "size": 4096})
        self.assertNotIn("usage", [f["type"] for f in s.frames])
        self.assertNotIn("usage", [f["type"] for f in self.agent.journal.frames(s.id)])


class Wired(unittest.TestCase):
    """The routes: environment report, worktree sessions, listing, status."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self._t.name)
        self.home = os.path.join(self.root, "home")
        self.code_home = os.path.join(self.root, "qwen-code")
        os.makedirs(os.path.join(self.home, "Qwen Code"))
        os.makedirs(self.code_home)
        self.repo = make_repo(self.home, "repo")
        self.plain = os.path.join(self.home, "plain")
        os.makedirs(self.plain)
        with open(os.path.join(self.code_home, "projects.json"), "w") as f:
            json.dump([self.repo, self.plain], f)
        self.wts = os.path.join(self.root, "wts")
        self.store = store.Store(os.path.join(self.root, "data"))
        self.cfg = {"code_users": ["a@x.com", "b@x.com"], "code_daemon": "http://127.0.0.1:9", "code_home": self.code_home,
                    "code_service": None, "require_access": True, "code_worktrees": self.wts,
                    "code_containers": os.path.join(self.root, "containers")}
        codemode.configure(self.cfg, self.store, home=self.home)
        self.fake = FakeDaemon()
        codemode._hub = code_bridge.Hub(code_agents.QwenAdapter(http=self.fake), ceiling=codemode._session_ceiling,
                                        agent_of=codemode._agent_of, cwd_of=codemode._cwd_of,
                                        prepare_cwd=codemode._prepare_cwd)

    def tearDown(self):
        codemode.shutdown()
        self._t.cleanup()

    def new(self, email="a@x.com", **body):
        _, h = run("POST", "/api/code/sessions", body=dict({"project": self.repo}, **body), email=email)
        return h

    def env(self, sid, email="a@x.com", project=None):
        _, h = run("GET", f"/api/code/sessions/{sid}/environment", {"project": [project or self.repo]}, email=email)
        return h

    def test_local_environment_report(self):
        h = self.new()
        self.assertEqual((h.status, h.body["environment"], h.body["path"], h.body["project"]), (200, "local", self.repo, self.repo))
        sid = h.body["id"]
        write(self.repo, "a.txt", "one\nTWO\nthree\n")
        write(self.repo, "z.txt", "1\n2\n")
        e = self.env(sid)
        self.assertEqual(e.status, 200, e.body)
        b = e.body
        self.assertEqual(set(b), {"environment", "changes", "session", "context", "usage", "breakdown", "tools",
                          "connectors", "tasks"})
        self.assertEqual(b["tasks"], [])
        env = b["environment"]
        self.assertEqual((env["kind"], env["path"], env["project"], env["name"], env["branch"], env["base_branch"],
                          env["is_git"], env["dirty"], env["upstream"], env["ahead"], env["behind"]),
                         ("local", self.repo, self.repo, "repo", "main", None, True, True, None, 0, 0))
        self.assertEqual(set(env), {"kind", "path", "project", "name", "host", "branch", "base_branch", "head", "upstream",
                                    "ahead", "behind", "repo", "is_git", "dirty", "sandboxed", "mode"})
        self.assertEqual((env["mode"], env["sandboxed"], len(env["head"]), bool(env["host"])), ("Manual", False, 7, True))
        self.assertEqual((b["changes"]["count"], b["changes"]["added"], b["changes"]["removed"]), (2, 3, 1))
        self.assertEqual([f["path"] for f in b["changes"]["files"]], ["a.txt", "z.txt"])
        self.assertEqual(b["session"], {"agent": "qwen", "label": "Qwen Code", "model": "qwen4-35b-a3b", "alive": True, "busy": False})
        self.assertEqual(b["context"], {"used": None, "size": None, "pct": None})
        self.assertEqual(b["usage"], {"prompt": 0, "cached": 0, "completion": 0, "calls": 0, "available": True})

    def test_context_and_usage_come_from_the_agent(self):
        sid = self.new().body["id"]
        s = codemode.hub().get(sid)
        codemode.hub()._take(s, {"type": "usage", "prompt": 900, "cached": 600, "completion": 40, "calls": 1})
        codemode.hub()._take(s, {"type": "context", "used": 8192, "size": 32768})
        b = self.env(sid).body
        self.assertEqual(b["context"], {"used": 8192, "size": 32768, "pct": 25.0})
        self.assertEqual(b["usage"], {"prompt": 900, "cached": 600, "completion": 40, "calls": 1, "available": True})

    def test_unknown_usage_is_flagged_unavailable(self):
        class NoUsage(code_agents.QwenAdapter):
            reports_usage = False
        codemode._hub = code_bridge.Hub(NoUsage(http=self.fake), cwd_of=codemode._cwd_of)
        sid = self.new().body["id"]
        u = self.env(sid).body["usage"]
        self.assertEqual(u, {"prompt": 0, "cached": 0, "completion": 0, "calls": 0, "available": False})

    def test_environment_needs_the_session_and_its_owner(self):
        sid = self.new().body["id"]
        self.assertEqual(self.env(sid, email="b@x.com").status, 403)
        self.assertEqual(self.env("nonexistent-session", project=self.repo).status, 403)    # no owner on record
        self.assertEqual(self.env(sid, email="other@x.com").status, 403)

    def test_worktree_session(self):
        h = self.new(environment="worktree", branch="feat/panel")
        self.assertEqual(h.status, 200, h.body)
        sid, path = h.body["id"], h.body["path"]
        self.assertEqual((h.body["environment"], h.body["branch"], h.body["project"]), ("worktree", "feat/panel", self.repo))
        self.assertTrue(code_env.confined(path, self.wts))
        self.assertEqual(self.fake.cwd[sid], path)                                   # the agent runs in the worktree
        s = codemode.hub().get(sid)
        self.assertEqual((s.project, s.cwd, s.root), (self.repo, path, path))
        self.assertEqual(codemode._state(s)["environment"], "worktree")
        # filed under the project for owners and listing
        self.assertEqual(codemode._owner_of(sid), "a@x.com")
        _, lst = run("GET", "/api/code/sessions", {"project": [self.repo]}, email="a@x.com")
        self.assertEqual([i["id"] for i in lst.body["sessions"]], [sid])
        _, lst = run("GET", "/api/code/sessions", {"project": ["all"]}, email="a@x.com")
        self.assertEqual([(i["id"], i["project"]) for i in lst.body["sessions"]], [(sid, self.repo)])
        self.assertEqual(run("GET", "/api/code/sessions", {"project": [self.repo]}, email="b@x.com")[1].body["sessions"], [])
        # the report is about the worktree
        write(path, "new.py", "print(1)\n")
        b = self.env(sid).body
        env = b["environment"]
        self.assertEqual((env["kind"], env["path"], env["project"], env["branch"], env["base_branch"], env["name"]),
                         ("worktree", path, self.repo, "feat/panel", "main", "repo"))
        self.assertEqual([(f["path"], f["status"]) for f in b["changes"]["files"]], [("new.py", "?")])
        self.assertEqual(code_env.changes(self.repo)["count"], 0)                    # the project stayed clean
        # after a restart the record still says where it runs (a fresh hub loads it from the file)
        codemode._hub = code_bridge.Hub(code_agents.QwenAdapter(http=self.fake), ceiling=codemode._session_ceiling,
                                        agent_of=codemode._agent_of, cwd_of=codemode._cwd_of,
                                        prepare_cwd=codemode._prepare_cwd)
        self.assertEqual(self.env(sid).body["environment"]["path"], path)
        s2 = codemode.hub().get(sid)
        self.assertEqual((s2.project, s2.cwd), (self.repo, path))
        # approvals are judged against the worktree: an edit there goes ahead, one in the project doesn't
        from shiel.code import code_policy
        edit = lambda p: code_policy.Intent(kind="edit", paths=[p], builtin=True)   # noqa: E731
        self.assertTrue(code_policy.decide(edit(os.path.join(path, "x.py")), s2.root, "manual"))
        self.assertFalse(code_policy.decide(edit(os.path.join(self.repo, "x.py")), s2.root, "manual"))

    def test_worktree_delete_keeps_the_folder_and_branch(self):
        h = self.new(environment="worktree")
        sid, path, branch = h.body["id"], h.body["path"], h.body["branch"]
        _, d = run("DELETE", f"/api/code/sessions/{sid}", {"project": [self.repo]}, email="a@x.com")
        self.assertEqual(d.status, 200, d.body)
        self.assertTrue(os.path.isdir(path))
        self.assertIn(branch, g(self.repo, "branch", "--list"))
        self.assertEqual(self.fake.deleted, [sid])
        self.assertIsNone(codemode.envs().get(sid))

    def test_worktree_on_a_plain_folder_is_400(self):
        h = self.new(project=self.plain, environment="worktree")
        self.assertEqual(h.status, 400)
        self.assertIn("isn't a Git repository", h.body["error"])
        self.assertEqual(self.fake.made, [])
        self.assertFalse(os.path.exists(self.wts))

    def test_bad_environment_and_branch_are_400(self):
        for body in [{"environment": "cloud"}, {"environment": 5}, {"environment": "worktree", "branch": "a b"},
                     {"environment": "worktree", "branch": "--detach"}, {"environment": "worktree", "branch": ["x"]},
                     {"environment": "worktree", "branch": "main"}]:
            h = self.new(**body)
            self.assertEqual(h.status, 400, (body, h.body))
        self.assertEqual(self.fake.made, [])
        self.assertFalse(os.path.exists(self.wts) and os.listdir(self.wts))

    def test_branches_route_and_base_of_a_new_session(self):
        g(self.repo, "branch", "side")
        _, h = run("GET", "/api/code/branches", {"project": [self.repo]}, email="a@x.com")
        self.assertEqual((h.status, h.body["current"], [b["name"] for b in h.body["branches"]]), (200, "main", ["main", "side"]))
        _, h = run("GET", "/api/code/branches", {"project": [self.plain]}, email="a@x.com")
        self.assertEqual(h.status, 400)
        # a worktree is cut from the chosen branch; Local checks it out in the project folder
        h = self.new(environment="worktree", base="side")
        self.assertEqual(h.status, 200, h.body)
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(self.env(h.body["id"]).body["environment"]["base_branch"], "side")
        h = self.new(environment="local", base="side")
        self.assertEqual(h.status, 200, h.body)
        self.assertEqual(g(self.repo, "symbolic-ref", "--short", "HEAD"), "side")
        # a branch that doesn't exist, a dirty folder and a non-string are refused before any session starts
        made = len(self.fake.made)
        write(self.repo, "a.txt", "dirty\n")
        self.assertEqual(self.new(environment="local", base="main").status, 400)
        g(self.repo, "checkout", "--", "a.txt")
        for base in ["nope", ["x"], 5]:
            self.assertEqual(self.new(environment="local", base=base).status, 400, base)
        self.assertEqual(len(self.fake.made), made)

    def test_failed_start_rolls_the_new_worktree_back(self):
        def boom(*a, **k):
            raise RuntimeError("daemon says no")
        self.fake_call = self.fake.call
        self.fake.call = lambda method, path, *a, **k: boom() if path == "/session" else self.fake_call(method, path, *a, **k)
        h = self.new(environment="worktree", branch="will-fail")
        self.assertEqual(h.status, 502)
        self.assertEqual(os.listdir(self.wts), [])
        self.assertEqual(g(self.repo, "branch", "--list", "will-fail"), "")

    def test_default_is_local_and_null_environment_is_local(self):
        for body in [{}, {"environment": None}, {"environment": "local"}]:
            h = self.new(**body)
            self.assertEqual((h.status, h.body["environment"], h.body["path"]), (200, "local", self.repo))
        self.assertFalse(os.path.exists(self.wts))

    def test_a_tampered_record_is_ignored(self):
        h = self.new(environment="worktree")
        sid = h.body["id"]
        codemode.envs().put(sid, {"kind": "worktree", "project": self.repo, "path": os.path.join(self.home, "plain"),
                                  "branch": "x", "base_branch": None})
        self.assertIsNone(codemode._env_rec(sid))
        self.assertIsNone(codemode._cwd_of(sid))
        codemode.envs().put(sid, {"kind": "worktree", "project": self.repo, "path": "../../etc", "branch": "x"})
        self.assertIsNone(codemode._cwd_of(sid))

    def test_status_says_which_projects_are_git(self):
        _, h = run("GET", "/api/code/status", email="a@x.com")
        self.assertEqual({p["path"]: p["git"] for p in h.body["projects"]}, {self.repo: True, self.plain: False})

    def test_sandbox_box_gives_a_worktree_its_git_data_but_not_hooks(self):
        from shiel.code import code_sandbox
        h = self.new(environment="worktree")
        path = h.body["path"]
        box = codemode.sandbox_box()
        box.settings = dict(box.settings, mode="on")
        box._have = "sandbox-exec"
        seen = {}
        orig = code_sandbox.plan

        def spy(project, tmp, agent_dir, s, **kw):
            seen.update(project=project, read=list(s["read"]), write=list(s["write"]), others=list(kw["others"]))
            return orig(project, tmp, agent_dir, s, **kw)
        code_sandbox.plan = spy
        try:
            tmp = os.path.join(self.root, "tmp")
            os.makedirs(tmp)
            box.launch(["/bin/echo"], path, tmp, os.path.join(self.root, "agent"), os.path.join(self.root, "agents"))
        finally:
            code_sandbox.plan = orig
        common = os.path.join(self.repo, ".git")
        self.assertIn(common, seen["read"])
        self.assertIn(os.path.join(common, "objects"), seen["write"])
        self.assertNotIn(os.path.join(common, "hooks"), seen["write"])
        self.assertNotIn(self.repo, seen["others"])
        self.assertEqual(os.path.realpath(seen["project"]), path)



def tool(tid, name=None, status=None, **kw):
    f = {"type": "tool", "id": tid}
    if name:
        f["name"] = name
    if status:
        f["status"] = status
    f.update(kw)
    return f


def out(text):
    return [{"type": "text", "text": text}]


class Insights(unittest.TestCase):
    """breakdown / tools / connectors, from a fake transcript."""

    def setUp(self):
        code_env._cache.clear()

    def frames(self):
        return [
            {"type": "user_chunk", "text": "x" * 360},
            {"type": "message_chunk", "text": "y" * 180}, {"type": "message_chunk", "text": "y" * 180},
            {"type": "thought_chunk", "text": "z" * 5000},
            tool("t1", "read_file", "pending", path="/p/a.py"),
            tool("t1", "read_file", "completed", content=out("r" * 720)),
            tool("t2", "run_shell_command", "pending", command="c" * 36),
            tool("t2", "run_shell_command", "failed", content=out("e" * 36)),
            tool("t3", "mcp__github__search_issues", "completed", title="Search", content=out("g" * 360)),
            tool("t4", "mcp__github__get_issue", "completed", content=out("g" * 36)),
            tool("t5", "mcp__github__get_issue", "failed"),
            tool("t6", "mcp__linear__list_teams", "completed", content=out("l" * 72)),
            tool("t7", "agent", "completed", delegate={"type": "scout"}, content=out("s" * 36)),
            tool("t8", "grep_search", "completed", parent="t7", content=out("p" * 3600)),
            {"type": "permission", "rid": "r1", "tool": {"content": out("q" * 9999)}},
            {"type": "turn_end", "reason": "complete"},
        ]

    def test_transcript_tokens_and_tools(self):
        st = code_env.transcript(self.frames())
        self.assertEqual(st["messages"], 200)            # 720 chars / 3.6; thoughts and permissions don't count
        # read_file 720+path, shell 72, mcp 360 + 36 + 72, agent 36 (the subagent's own grep is not main context)
        self.assertFalse(st["truncated"])
        tools = {t["name"]: t for t in st["tools"]}
        self.assertEqual([t["name"] for t in st["tools"]][0], "grep_search")          # sorted by tokens, desc
        self.assertEqual(tools["grep_search"], {"name": "grep_search", "label": "Grep search", "connector": None,
                                                "kind": "builtin", "calls": 1, "errors": 0, "tokens": 1000})
        self.assertEqual(tools["mcp__github__get_issue"]["calls"], 2)
        self.assertEqual(tools["mcp__github__get_issue"]["errors"], 1)
        self.assertEqual((tools["mcp__github__search_issues"]["connector"], tools["mcp__github__search_issues"]["kind"],
                          tools["mcp__github__search_issues"]["label"]), ("github", "mcp", "Search issues"))
        self.assertEqual(tools["agent"]["kind"], "agent")
        self.assertEqual((tools["run_shell_command"]["errors"], tools["run_shell_command"]["calls"]), (1, 1))
        self.assertEqual(tools["read_file"]["tokens"], 202)                           # 720 + 7 chars of path
        self.assertEqual(st["connectors"], [{"name": "github", "kind": "mcp", "calls": 3, "tools": 2},
                                           {"name": "linear", "kind": "mcp", "calls": 1, "tools": 1}])
        main = (720 + 7) + 72 + 360 + 36 + 72 + 36          # the subagent's own grep is left out
        self.assertEqual(st["tool_results"], code_env._tok(main))
        for t in st["tools"]:
            self.assertEqual(set(t), {"name", "label", "connector", "kind", "calls", "errors", "tokens"})

    def test_split_names(self):
        self.assertEqual(code_env.split_tool_name("mcp__my-server__do__thing"), ("my-server", "do__thing"))
        self.assertEqual(code_env.split_tool_name("read_file"), (None, "read_file"))
        self.assertEqual(code_env.split_tool_name("mcp__x"), ("x", "x"))
        self.assertEqual(code_env.split_tool_name(None), (None, None))

    def test_unknown_used_is_a_sum_of_the_estimates(self):
        b = code_env.breakdown(code_env.transcript(self.frames()))
        self.assertTrue(b["estimated"])
        self.assertFalse(b["calibrated"])
        self.assertIsNone(b["size"])
        self.assertEqual([c["key"] for c in b["categories"]], ["messages", "tools_shell", "tools_read", "tools_agents", "tools_mcp"])
        self.assertEqual(b["used"], sum(c["tokens"] for c in b["categories"]))

    def test_calibrated_remainder_is_the_system_part(self):
        st = code_env.transcript(self.frames())
        b = code_env.breakdown(st, 5000, 32768)
        self.assertTrue(b["calibrated"])
        self.assertEqual((b["used"], b["size"]), (5000, 32768))
        cats = {c["key"]: c["tokens"] for c in b["categories"]}
        self.assertEqual(cats["messages"], st["messages"])
        self.assertEqual(cats["system"], 5000 - st["messages"] - st["tool_results"])
        self.assertEqual(code_env.tool_group("web_search", {}), "tools_web")
        self.assertEqual(code_env.tool_group("grep_search", {}), "tools_search")
        self.assertEqual(code_env.tool_group("write_file", {}), "tools_edit")
        self.assertEqual(code_env.tool_group("zzz", {"kind": "execute"}), "tools_shell")
        self.assertEqual(sum(cats.values()), 5000)
        self.assertEqual([c["key"] for c in b["categories"]], ["messages", "tools_shell", "tools_read", "tools_agents", "tools_mcp", "system"])
        self.assertEqual(sum(v for k, v in cats.items() if k.startswith("tools_")), 5000 - cats["system"] - cats["messages"])
        self.assertTrue(all({"key", "label", "tokens"} == set(c) for c in b["categories"]))

    def test_estimate_never_exceeds_used(self):
        st = code_env.transcript(self.frames())
        b = code_env.breakdown(st, 100, 200)             # the agent compacted: far less in context than the history
        cats = {c["key"]: c["tokens"] for c in b["categories"]}
        self.assertNotIn("system", cats)
        self.assertLessEqual(sum(cats.values()), 100)
        self.assertGreater(sum(cats.values()), 90)
        self.assertEqual(b["used"], 100)

    def test_loaded_parts_come_out_of_the_system_remainder(self):
        st = code_env.transcript(self.frames())
        b = code_env.breakdown(st, 5000, 32768, {"memory": 300, "skills": 100, "agents": 0})
        cats = {c["key"]: c["tokens"] for c in b["categories"]}
        self.assertEqual((cats["memory"], cats["skills"]), (300, 100))
        self.assertNotIn("agents", cats)
        self.assertEqual(sum(cats.values()), 5000)
        self.assertEqual([c["key"] for c in b["categories"]][-3:], ["system", "skills", "memory"])
        tiny = code_env.breakdown(st, 5000, 32768, {"memory": 99999})
        self.assertEqual(sum(c["tokens"] for c in tiny["categories"]), 5000)

    def test_empty_session(self):
        b, tools, conns = code_env.insights("s", "e", 0, lambda: [])
        self.assertEqual((b["categories"], b["used"], b["calibrated"], b["truncated"]), ([], 0, False, False))
        self.assertEqual((tools, conns), ([], []))
        b, _, _ = code_env.insights("s2", "e", 0, lambda: [], 3000, 8000)    # nothing said yet: all system
        self.assertEqual(b["categories"], [{"key": "system", "label": b["categories"][0]["label"], "tokens": 3000}])

    def test_odd_frames_are_skipped(self):
        st = code_env.transcript([None, "x", {"type": "tool"}, {"type": "tool", "id": 5, "name": 7},
                                  {"type": "message_chunk", "text": 5}, {"type": "tool", "id": "a", "content": "no"}])
        self.assertEqual(st["messages"], 0)
        self.assertTrue(all(t["calls"] > 0 for t in st["tools"]))

    def test_caps_mark_truncated(self):
        many = [{"type": "message_chunk", "text": "a" * 36}] * (code_env.MAX_FRAMES + 10)
        st = code_env.transcript(many)
        self.assertTrue(st["truncated"])
        self.assertEqual(st["messages"], code_env.MAX_FRAMES * 10)
        big = [{"type": "message_chunk", "text": "b" * (code_env.MAX_CHARS // 2)}] * 3
        st = code_env.transcript(big)
        self.assertTrue(st["truncated"])
        self.assertEqual(st["messages"], code_env._tok(code_env.MAX_CHARS // 2 * 2))
        self.assertTrue(code_env.transcript([{"type": "history_trimmed"}])["truncated"])

    def test_tools_are_capped_at_thirty(self):
        frames = [tool(f"t{i}", f"tool_{i:02d}", "completed", content=out("x" * (i + 1))) for i in range(45)]
        tools = code_env.transcript(frames)["tools"]
        self.assertEqual(len(tools), code_env.MAX_TOOLS)
        self.assertEqual(tools[0]["name"], "tool_44")

    def test_cached_per_session_epoch_and_frame_count(self):
        calls = []

        def get():
            calls.append(1)
            return self.frames()
        code_env.insights("s", "e1", 10, get, 1000, 2000)
        code_env.insights("s", "e1", 10, get, 1500, 2000)       # same transcript, new context figure: no re-scan
        self.assertEqual(len(calls), 1)
        code_env.insights("s", "e1", 11, get)
        code_env.insights("s", "e2", 10, get)
        self.assertEqual(len(calls), 3)


class WiredInsights(Wired):
    """The keys on the environment route, with frames the Hub holds for the session."""

    def test_report_has_breakdown_tools_and_connectors(self):
        sid = self.new().body["id"]
        s = codemode.hub().get(sid)
        for f in Insights.frames(Insights()):
            codemode.hub()._take(s, f)
        codemode.hub()._take(s, {"type": "context", "used": 6000, "size": 32768})
        b = self.env(sid).body
        self.assertEqual(b["breakdown"]["used"], 6000)
        self.assertTrue(b["breakdown"]["calibrated"])
        self.assertEqual(b["breakdown"]["size"], 32768)
        self.assertEqual(b["breakdown"]["categories"][0]["key"], "messages")
        self.assertIn("mcp__github__get_issue", [t["name"] for t in b["tools"]])
        self.assertEqual([c["name"] for c in b["connectors"]], ["github", "linear"])
        self.assertEqual(b["context"]["used"], 6000)
        again = self.env(sid).body
        self.assertEqual(again["tools"], b["tools"])

    def test_fresh_session_has_empty_keys(self):
        b = self.env(self.new().body["id"]).body
        self.assertEqual((b["tools"], b["connectors"], b["breakdown"]["categories"]), ([], [], []))

if __name__ == "__main__":
    unittest.main()
