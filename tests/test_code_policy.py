"""Tests for code_policy.py (Code mode approvals).  Run:  venv/bin/python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import code_policy as cp  # noqa: E402
import store  # noqa: E402


def edit(path, tool="write_file", kind="edit", where=("locations", "rawInput", "content")):
    tc = {"kind": kind, "_meta": {"toolName": tool}}
    if "locations" in where:
        tc["locations"] = [{"path": path}]
    if "rawInput" in where:
        tc["rawInput"] = {"file_path": path, "content": "x"}
    if "content" in where:
        tc["content"] = [{"type": "diff", "path": path, "oldText": "", "newText": "x"}]
    return tc


class AutoAllow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.P = os.path.realpath(self.tmp.name)
        os.makedirs(os.path.join(self.P, "src"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_edit_inside_allows(self):
        self.assertTrue(cp.auto_allow(edit(self.P + "/a.txt"), self.P))
        self.assertTrue(cp.auto_allow(edit(self.P + "/src/b.py", tool="edit"), self.P))

    def test_edit_outside_asks(self):
        inside, outside = self.P + "/a.txt", "/tmp/x.txt"
        for where in ("locations", "rawInput", "content"):
            tc = edit(inside)
            mixed = edit(outside, where=(where,))
            tc.update({k: v for k, v in mixed.items() if k not in ("kind", "_meta")})
            self.assertFalse(cp.auto_allow(tc, self.P), where)
        self.assertFalse(cp.auto_allow(edit(outside), self.P))

    def test_git_and_qwen_dirs_ask(self):
        self.assertFalse(cp.auto_allow(edit(self.P + "/.git/hooks/pre-commit"), self.P))
        self.assertFalse(cp.auto_allow(edit(self.P + "/.qwen/settings.json"), self.P))
        self.assertFalse(cp.auto_allow(edit(self.P + "/.git"), self.P))

    def test_symlink_escape_asks(self):
        os.symlink("/tmp", os.path.join(self.P, "link"))
        self.assertFalse(cp.auto_allow(edit(self.P + "/link/x"), self.P))

    def test_new_file_in_new_subdir_allows(self):
        self.assertTrue(cp.auto_allow(edit(self.P + "/new/dir/f.py"), self.P))

    def test_no_paths_asks(self):
        self.assertFalse(cp.auto_allow({"kind": "edit", "_meta": {"toolName": "write_file"}}, self.P))
        self.assertFalse(cp.auto_allow(edit(self.P + "/a.txt", kind="execute"), self.P))
        self.assertFalse(cp.auto_allow(edit(self.P + "/a.txt", tool="run_shell_command"), self.P))
        self.assertFalse(cp.auto_allow({"kind": "edit", "_meta": {"toolName": "edit"}, "locations": [{"path": 3}]}, self.P))
        self.assertFalse(cp.auto_allow(edit("relative/a.txt"), self.P))

    def test_symlink_then_dotdot_asks(self):
        outside = os.path.join(self.P, "..", os.path.basename(self.P) + "-outside", "sub")
        os.makedirs(outside)
        try:
            os.symlink(outside, os.path.join(self.P, "link"))
            self.assertFalse(cp.auto_allow(edit(self.P + "/link/../evil"), self.P))
            self.assertFalse(cp.auto_allow(edit(self.P + "/./a.txt"), self.P))
        finally:
            import shutil
            shutil.rmtree(os.path.dirname(outside))

    def test_guarded_dirs_any_case_any_depth(self):
        for rel in (".GIT/hooks/pre-commit", ".Qwen/settings.json", "vendor/lib/.git/hooks/x",
                    ".agents/skills/x/SKILL.md", "sub/.claude/settings.json", ".AGENTS/skills/y/SKILL.md"):
            self.assertFalse(cp.auto_allow(edit(self.P + "/" + rel), self.P), rel)
        self.assertTrue(cp.auto_allow(edit(self.P + "/src/gitignore.py"), self.P))
        os.makedirs(os.path.join(self.P, ".git", "hooks"))
        os.symlink(os.path.join(self.P, ".git", "hooks"), os.path.join(self.P, "hooks"))
        self.assertFalse(cp.auto_allow(edit(self.P + "/hooks/pre-commit"), self.P))

    def test_dotdot_asks(self):
        self.assertFalse(cp.auto_allow(edit(self.P + "/../x"), self.P))
        self.assertFalse(cp.auto_allow(edit(self.P + "/src/../../x"), self.P))


class InstallTarget(unittest.TestCase):
    def test_install_target(self):
        cases = {
            "qwen mcp add --scope user github -- npx -y @modelcontextprotocol/server-github": "github",
            "npm install -g foo": "foo",
            "cd x && pip install requests==2": "requests==2",
            "npx -y @scope/pkg arg": "@scope/pkg",
            "brew install jq": "jq",
            "uv tool install ruff": "ruff",
            "pnpm add left-pad": "left-pad",
            "pip3 install --user rich": "rich",
        }
        for cmd, want in cases.items():
            self.assertEqual(cp.install_target(cmd), want, cmd)
        self.assertEqual(cp.install_target("qwen mcp add --timeout 30000 --description 'Time' time -- uvx mcp-server-time"), "time")
        self.assertEqual(cp.install_target("qwen mcp add --include-tools a,b --trust t2 -- npx -y x"), "t2")
        for cmd in ("ls -la", "npm run build", "python3 hello.py", "git commit -m 'npm install x'", "", "npm install"):
            self.assertIsNone(cp.install_target(cmd), cmd)


class Trust(unittest.TestCase):
    def test_trust_flag(self):
        self.assertTrue(cp.grants_trust("qwen mcp add --trust time -- uvx mcp-server-time"))
        self.assertTrue(cp.grants_trust("cd x && qwen mcp add -s user --trust t -- npx -y y"))
        self.assertFalse(cp.grants_trust("qwen mcp add time -- uvx mcp-server-time"))
        self.assertFalse(cp.grants_trust("echo --trust"))


class CheckProject(unittest.TestCase):
    def test_check_project(self):
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            for d in ("Qwen Code", "Library/x", ".ssh"):
                os.makedirs(os.path.join(home, d))
            self.assertIsNone(cp.check_project(os.path.join(home, "Qwen Code"), home))
            for bad in (home, os.path.join(home, "library/x"), os.path.join(home, "Library/x"), os.path.join(home, ".ssh"), "/tmp",
                        os.path.join(home, "missing"), "relative/path"):
                self.assertIsInstance(cp.check_project(bad, home), str, bad)


class PickOption(unittest.TestCase):
    OPTS = [{"kind": "allow_always", "name": "Always Allow in project: python3 *", "optionId": "proceed_always_project"},
            {"kind": "allow_always", "name": "Always Allow for user: python3 *", "optionId": "proceed_always_user"},
            {"kind": "allow_once", "name": "Allow", "optionId": "proceed_once"},
            {"kind": "reject_once", "name": "Reject", "optionId": "cancel"}]

    def test_pick_option(self):
        self.assertEqual(cp.pick_option(self.OPTS, True), "proceed_once")
        self.assertEqual(cp.pick_option(self.OPTS, False), "cancel")
        self.assertIsNone(cp.pick_option(self.OPTS[:2], True))
        self.assertIsNone(cp.pick_option([], False))


class InstallLog(unittest.TestCase):
    def test_install_log_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            st = store.Store(d)
            st.add_install("a@x", "s1", "npm install foo", "foo", "allowed")
            st.add_install("a@x", "s2", "brew install jq", "jq", "rejected")
            st.add_install("b@x", "s3", "pip install rich", "rich", "allowed")
            rows = st.list_installs("a@x")
            self.assertEqual([r["target"] for r in rows], ["jq", "foo"])
            self.assertEqual(rows[0]["outcome"], "rejected")
            self.assertEqual(rows[1]["session"], "s1")
            self.assertEqual(rows[1]["command"], "npm install foo")
            self.assertIsInstance(rows[0]["at"], float)
            self.assertEqual([r["target"] for r in st.list_installs("b@x")], ["rich"])
            self.assertEqual(len(st.list_installs("a@x", limit=1)), 1)


if __name__ == "__main__":
    unittest.main()
