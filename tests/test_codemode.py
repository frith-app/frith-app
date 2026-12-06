"""Tests for codemode.py (Code mode routes).  Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import codemode  # noqa: E402
import store  # noqa: E402


class FakeHandler:
    def __init__(self):
        self.status = None
        self.body = None

    def _json(self, status, obj):
        self.status, self.body = status, obj


def run(method, path, query=None, body=None, email="me@x.com"):
    h = FakeHandler()
    handled = codemode.handle(h, method, path, query or {}, email, store.owner_key(email), lambda: body)
    return handled, h


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        self.code_home = os.path.join(self.root, "qwen-code")
        os.makedirs(os.path.join(self.home, "Qwen Code"))
        os.makedirs(os.path.join(self.home, "proj"))
        os.makedirs(self.code_home)
        self.store = store.Store(os.path.join(self.root, "data"))
        codemode.configure({"code_users": ["Me@X.com"], "code_daemon": "http://127.0.0.1:9",
                            "code_home": self.code_home, "code_service": None, "require_access": True,
                            "code_containers": os.path.join(self.root, "containers")},
                           self.store, home=self.home)

    def tearDown(self):
        codemode.shutdown()
        self.tmp.cleanup()


class Access(Base):
    def test_allowed(self):
        cfg = {"code_users": ["Me@X.com"], "require_access": True}
        self.assertTrue(codemode.allowed("me@x.com", cfg))
        self.assertTrue(codemode.allowed("ME@x.com", cfg))
        self.assertFalse(codemode.allowed("other@x.com", cfg))
        self.assertFalse(codemode.allowed(None, cfg))
        self.assertTrue(codemode.allowed(None, {"code_users": [], "require_access": False}))
        self.assertFalse(codemode.allowed("me@x.com", {}))

    def test_other_users_get_403(self):
        handled, h = run("GET", "/api/code/status", email="other@x.com")
        self.assertTrue(handled)
        self.assertEqual(h.status, 403)

    def test_other_paths_not_handled(self):
        handled, _ = run("GET", "/api/chats")
        self.assertFalse(handled)


class DaemonDown(Base):
    def test_daemon_down_is_503(self):
        t = time.time()
        handled, h = run("GET", "/api/code/sessions", {"project": [os.path.join(self.home, "Qwen Code")]})
        self.assertTrue(handled)
        self.assertEqual(h.status, 503)
        self.assertIn("error", h.body)
        self.assertLess(time.time() - t, 5)

    def test_status_reports_down(self):
        handled, h = run("GET", "/api/code/status")
        self.assertEqual(h.status, 200)
        self.assertFalse(h.body["up"])
        self.assertEqual([p["path"] for p in h.body["projects"]], [os.path.join(self.home, "Qwen Code")])


class Streams(Base):
    def test_stream_start(self):
        class S:
            epoch, n = "e1", 10
        self.assertEqual(codemode.stream_start(S, 4, "e1"), (4, False))
        self.assertEqual(codemode.stream_start(S, 4, "old"), (0, True))
        self.assertEqual(codemode.stream_start(S, 40, "e1"), (0, True))
        self.assertEqual(codemode.stream_start(S, 0, None), (0, False))

    def test_owner_recorded_for_install_log(self):
        run("POST", "/api/code/sessions/abcdef123456/answer", body={"requestId": "r", "allow": True})
        codemode._logged_install("abcdef123456", "npm install foo", "foo", "allowed")
        self.assertEqual([i["target"] for i in self.store.list_installs("me@x.com")], ["foo"])

    def test_reopen_live(self):
        opened = []

        class StubHub:
            def open(self, sid, project):
                opened.append((sid, project))
        lists = {"/p1": [{"id": "a", "live": True}, {"id": "b", "live": False}], "/p2": [{"id": "c", "live": True}]}
        codemode.reopen_live(StubHub(), ["/p1", "/p2"], lambda p: lists[p])
        self.assertEqual(opened, [("a", "/p1"), ("c", "/p2")])

    def test_non_object_body_is_400(self):
        handled, h = run("POST", "/api/code/sessions", body=["x"])
        self.assertEqual(h.status, 400)


class Repos(Base):
    def test_repo_info_github_remote(self):
        import subprocess
        d = os.path.join(self.home, "proj")
        subprocess.run(["git", "init", "-q", "-b", "feature/x", d], check=True)
        subprocess.run(["git", "-C", d, "remote", "add", "origin", "git@github.com:TigerFeng37/chat.feng.works.git"], check=True)
        self.assertEqual(codemode.repo_info(d), {"repo": "TigerFeng37/chat.feng.works", "branch": "feature/x"})
        subprocess.run(["git", "-C", d, "remote", "set-url", "origin", "https://github.com/a/b"], check=True)
        self.assertEqual(codemode.repo_info(d)["repo"], "a/b")

    def test_repo_info_plain_folder(self):
        self.assertEqual(codemode.repo_info(os.path.join(self.home, "Qwen Code")), {"repo": None, "branch": None})

    def test_list_all_tags_project(self):
        lists = {"/p1": [{"id": "a", "updatedAt": "2026-12-04T10:00:00Z"}],
                 "/p2": [{"id": "b", "updatedAt": "2026-12-04T11:00:00Z"}]}
        got = codemode.list_all(["/p1", "/p2"], lambda p: lists[p])
        self.assertEqual([(x["id"], x["project"]) for x in got], [("b", "/p2"), ("a", "/p1")])

    def test_list_all_skips_failing_project(self):
        def lf(p):
            if p == "/bad":
                raise RuntimeError("nope")
            return [{"id": "a", "updatedAt": "x"}]
        self.assertEqual([x["id"] for x in codemode.list_all(["/bad", "/ok"], lf)], ["a"])


class SelfProject(Base):
    """Admins can add the web UI's own folder as a project; other Code users never see it."""
    def setUp(self):
        super().setUp()
        self.me = os.path.join(self.home, ".local", "share", "qwen4-webui")
        os.makedirs(self.me)
        codemode.configure({"code_users": ["me@x.com", "dev@x.com"], "admins": ["me@x.com"],
                            "code_daemon": "http://127.0.0.1:9", "code_home": self.code_home,
                            "code_service": None, "require_access": True, "code_self_dir": self.me,
                            "code_containers": os.path.join(self.root, "containers")}, self.store, home=self.home)

    def test_non_admin_refused(self):
        _, h = run("PUT", "/api/code/self", body={"on": True}, email="dev@x.com")
        self.assertEqual(h.status, 403)
        self.assertNotIn(self.me, codemode.projects())

    def test_admin_adds_and_removes(self):
        _, h = run("PUT", "/api/code/self", body={"on": True})
        self.assertEqual(h.status, 200)
        self.assertTrue(h.body["on"])
        self.assertIn(self.me, codemode.projects())
        _, h = run("GET", "/api/code/status")
        self.assertTrue(any(p["self"] and p["path"] == self.me for p in h.body["projects"]))
        _, h = run("GET", "/api/code/status", email="dev@x.com")
        self.assertFalse(any(p["path"] == self.me for p in h.body["projects"]))
        self.assertIsNone(h.body["self_dir"])
        _, h = run("POST", "/api/code/sessions", body={"project": self.me}, email="dev@x.com")
        self.assertEqual(h.status, 400)
        _, h = run("PUT", "/api/code/self", body={"on": False})
        self.assertFalse(h.body["on"])
        self.assertNotIn(self.me, codemode.projects())
        self.assertTrue(os.path.isdir(self.me))      # never deleted

    def test_saving_projects_keeps_it(self):
        run("PUT", "/api/code/self", body={"on": True})
        _, h = run("PUT", "/api/code/projects", body={"projects": [os.path.join(self.home, "proj")]}, email="dev@x.com")
        self.assertEqual(h.status, 200)
        self.assertEqual(codemode.projects(), [os.path.join(self.home, "proj"), self.me])


class Projects(Base):
    def test_projects_validation(self):
        handled, h = run("PUT", "/api/code/projects", body={"projects": [os.path.join(self.home, "proj"), "/etc"]})
        self.assertEqual(h.status, 400)
        self.assertIn("/etc", h.body["error"])
        self.assertFalse(os.path.exists(os.path.join(self.code_home, "projects.json")))

    def test_projects_saved(self):
        want = [os.path.join(self.home, "Qwen Code"), os.path.join(self.home, "proj")]
        handled, h = run("PUT", "/api/code/projects", body={"projects": want})
        self.assertEqual(h.status, 200)
        with open(os.path.join(self.code_home, "projects.json")) as f:
            self.assertEqual(json.load(f), want)
        self.assertEqual(codemode.projects(), want)

    def test_nested_projects_refused(self):
        os.makedirs(os.path.join(self.home, "proj", "inner"))
        handled, h = run("PUT", "/api/code/projects", body={"projects": [os.path.join(self.home, "proj"),
                                                                         os.path.join(self.home, "proj", "inner")]})
        self.assertEqual(h.status, 400)
        self.assertIn("inside", h.body["error"])
        self.assertFalse(os.path.exists(os.path.join(self.code_home, "projects.json")))

    def test_empty_list_refused(self):
        handled, h = run("PUT", "/api/code/projects", body={"projects": []})
        self.assertEqual(h.status, 400)

    def test_unknown_project_refused(self):
        handled, h = run("POST", "/api/code/sessions", body={"project": os.path.join(self.home, "proj")})
        self.assertEqual(h.status, 400)


class Plugins(Base):
    def test_plugins_list_and_remove(self):
        settings = {"model": {"name": "m"}, "mcpServers": {
            "fetch": {"command": "uvx", "args": ["mcp-server-fetch"]},
            "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"], "trust": True}}}
        with open(os.path.join(self.code_home, "settings.json"), "w") as f:
            json.dump(settings, f)
        self.store.add_install("me@x.com", "s1", "qwen mcp add fetch -- uvx mcp-server-fetch", "fetch", "allowed")
        handled, h = run("GET", "/api/code/plugins")
        self.assertEqual(h.status, 200)
        self.assertEqual(sorted(p["name"] for p in h.body["plugins"]), ["fetch", "github"])
        self.assertEqual({p["name"]: p["trust"] for p in h.body["plugins"]}, {"fetch": False, "github": True})
        self.assertEqual(h.body["installs"][0]["target"], "fetch")
        handled, h = run("DELETE", "/api/code/plugins/github")
        self.assertEqual(h.status, 200)
        with open(os.path.join(self.code_home, "settings.json")) as f:
            after = json.load(f)
        self.assertEqual(list(after["mcpServers"]), ["fetch"])
        self.assertEqual(after["model"], {"name": "m"})
        handled, h = run("DELETE", "/api/code/plugins/nope")
        self.assertEqual(h.status, 404)


if __name__ == "__main__":
    unittest.main()


class GitHubRepos(Base):
    def fake_git(self, fail=False):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[:3] == ["git", "clone", cmd[2]] or cmd[1:3] == ["repo", "clone"]:
                if fail:
                    return type("R", (), {"returncode": 1, "stdout": "", "stderr": "fatal: repository not found"})()
                dest = cmd[-1]
                os.makedirs(os.path.join(dest, ".git"))
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        return run, calls

    def test_bad_repo_is_400(self):
        _, h = run("POST", "/api/code/repos", body={"repo": "not a repo"})
        self.assertEqual(h.status, 400)

    def test_clone_goes_into_a_container_and_becomes_a_project(self):
        fake, calls = self.fake_git()
        registered = []
        job = codemode.add_repo("octo/hello", run=fake, register=registered.append)
        self.assertTrue(wait(lambda: registered))
        dest = job["path"]
        self.assertTrue(dest.startswith(codemode.containers_root() + os.sep))
        self.assertNotIn(self.home, dest)
        self.assertIn(dest, codemode.projects())
        self.assertTrue(codemode.is_container(dest))
        self.assertEqual(registered, [dest])
        self.assertNotIn("octo/hello", codemode._clones)

    def test_failed_clone_reports_and_cleans_up(self):
        fake, _ = self.fake_git(fail=True)
        job = codemode.add_repo("octo/missing", run=fake, register=lambda p: None)
        self.assertTrue(wait(lambda: job["state"] == "error"))
        self.assertIn("not found", job["error"])
        self.assertFalse(os.path.exists(job["path"]))
        self.assertNotIn(job["path"], codemode.projects())
        codemode._clones.clear()

    def test_remove_deletes_container_only(self):
        fake, _ = self.fake_git()
        registered = []
        job = codemode.add_repo("octo/hello", run=fake, register=registered.append)
        self.assertTrue(wait(lambda: registered))
        _, h = run("DELETE", "/api/code/repos", query={"path": [os.path.join(self.home, "proj")]})
        self.assertEqual(h.status, 404)
        self.assertTrue(os.path.isdir(os.path.join(self.home, "proj")))
        self.assertTrue(codemode.remove_repo(job["path"]))
        self.assertFalse(os.path.exists(job["path"]))
        self.assertNotIn(job["path"], codemode.projects())

    def test_saving_folders_keeps_containers(self):
        fake, _ = self.fake_git()
        registered = []
        job = codemode.add_repo("octo/hello", run=fake, register=registered.append)
        self.assertTrue(wait(lambda: registered))
        _, h = run("PUT", "/api/code/projects", body={"projects": [os.path.join(self.home, "proj")]})
        self.assertEqual(h.status, 200, h.body)
        self.assertEqual(codemode.projects(), [os.path.join(self.home, "proj"), job["path"]])


class Prefs(Base):
    def test_file_prefs_roundtrip(self):
        fp = codemode.FilePrefs(os.path.join(self.code_home, "p.json"))
        self.assertIsNone(fp.get("a"))
        fp.put("a", {"mode": "full"})
        self.assertEqual(codemode.FilePrefs(fp.path).get("a"), {"mode": "full"})


def wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False
