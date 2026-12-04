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
                            "code_home": self.code_home, "code_service": None, "require_access": True},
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
            "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]}}}
        with open(os.path.join(self.code_home, "settings.json"), "w") as f:
            json.dump(settings, f)
        self.store.add_install("me@x.com", "s1", "qwen mcp add fetch -- uvx mcp-server-fetch", "fetch", "allowed")
        handled, h = run("GET", "/api/code/plugins")
        self.assertEqual(h.status, 200)
        self.assertEqual(sorted(p["name"] for p in h.body["plugins"]), ["fetch", "github"])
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
