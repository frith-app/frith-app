"""Tests for code_subagents.py and the subagent parts of code_agents / code_policy.  Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_policy as cp  # noqa: E402
from shiel.code import code_subagents as cs  # noqa: E402


def agent_call(kind, **extra):
    """Qwen Code's permission request for an `agent` tool call, as the daemon sends it."""
    raw = dict({"description": "Look around", "prompt": "SUBTASK", "subagent_type": kind}, **extra)
    return {"_meta": {"toolName": "agent"}, "kind": "other", "rawInput": raw, "title": "Look around",
            "toolCallId": "call_1", "status": "pending", "content": [], "locations": []}


class Roles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def text(self, name):
        with open(os.path.join(self.home, "agents", name + ".md")) as f:
            return f.read()

    def test_every_role_bubbles_its_requests_and_runs_in_the_foreground(self):
        for n in cs.ROLE_NAMES:
            t = cs.role_file(n, 2)
            head = t.split("---")[1]
            self.assertIn("approvalMode: bubble", head)     # without it a subagent edits with no approval
            self.assertIn("background: false", head)
            self.assertIn(cs.MARK, head)
            self.assertIn("at most 2 agents run at once", head)
            self.assertIn(f"name: {n}", head)

    def test_roles_cannot_start_agents_and_scouts_and_checkers_cannot_edit(self):
        self.assertIn('disallowedTools: ["agent"', cs.role_file("builder", 2))
        for n in ("scout", "checker"):
            line = next(x for x in cs.role_file(n, 2).splitlines() if x.startswith("tools:"))
            tools = json.loads(line[len("tools:"):])
            self.assertNotIn("agent", tools)
            self.assertFalse({"write_file", "edit", "notebook_edit"} & set(tools))
        self.assertNotIn("run_shell_command", json.loads(next(x for x in cs.role_file("scout", 2).splitlines()
                                                              if x.startswith("tools:"))[6:]))

    def test_install_writes_roles_and_the_budget_and_is_idempotent(self):
        out = cs.install(self.home, {}, None, ["m1", "m2"])
        self.assertEqual(out["roles"], list(cs.ROLE_NAMES))
        self.assertEqual(out["max_parallel"], 2)
        with open(os.path.join(self.home, "settings.json")) as f:
            ag = json.load(f)["agents"]
        self.assertEqual(ag, {"maxParallelAgents": 2, "defaultBackground": False,
                              "maxParallelAgentsByModel": {"m1": 2, "m2": 2}})
        mtimes = {n: os.stat(os.path.join(self.home, "agents", n + ".md")).st_mtime_ns for n in cs.ROLE_NAMES}
        again = cs.install(self.home, {}, None, ["m1", "m2"])
        self.assertFalse(again["settings"])
        self.assertEqual(mtimes, {n: os.stat(os.path.join(self.home, "agents", n + ".md")).st_mtime_ns
                                  for n in cs.ROLE_NAMES})

    def test_install_keeps_the_rest_of_settings_and_a_file_it_did_not_write(self):
        os.makedirs(os.path.join(self.home, "agents"))
        with open(os.path.join(self.home, "agents", "scout.md"), "w") as f:
            f.write("---\nname: scout\ndescription: mine\n---\nmy own scout\n")
        with open(os.path.join(self.home, "settings.json"), "w") as f:
            json.dump({"model": {"name": "x"}, "agents": {"other": 1}}, f)
        out = cs.install(self.home, {}, None, None)
        self.assertEqual(out["skipped"], ["scout"])
        self.assertIn("my own scout", self.text("scout"))
        with open(os.path.join(self.home, "settings.json")) as f:
            doc = json.load(f)
        self.assertEqual(doc["model"], {"name": "x"})
        self.assertEqual(doc["agents"]["other"], 1)
        self.assertEqual(doc["agents"]["maxParallelAgents"], 2)

    def test_a_settings_file_that_does_not_parse_is_left_alone(self):
        p = os.path.join(self.home, "settings.json")
        with open(p, "w") as f:
            f.write("{ not json")
        cs.install(self.home, {}, None, None)
        with open(p) as f:
            self.assertEqual(f.read(), "{ not json")

    def test_disabled_removes_only_the_roles_it_wrote(self):
        cs.install(self.home, {}, None, None)
        with open(os.path.join(self.home, "agents", "builder.md"), "w") as f:
            f.write("---\nname: builder\ndescription: mine\n---\nmine\n")
        cs.install(self.home, {"code_subagents": {"enabled": False}}, None, None)
        left = sorted(os.listdir(os.path.join(self.home, "agents")))
        self.assertEqual(left, ["builder.md"])


class Budget(unittest.TestCase):
    def test_default_is_the_two_slots_of_this_install_and_never_over_the_cap(self):
        self.assertEqual(cs.max_parallel({}), 2)
        self.assertEqual(cs.max_parallel({"code_subagents": {"slots": 8}}), cs.MAX_CAP)
        self.assertEqual(cs.max_parallel({"code_subagents": {"slots": 1}}), 1)

    def test_an_explicit_setting_wins_within_bounds(self):
        self.assertEqual(cs.max_parallel({"code_subagents": {"max_parallel": 5}}), 5)
        self.assertEqual(cs.max_parallel({"code_subagents": {"max_parallel": 99}}), cs.HARD_MAX)
        self.assertEqual(cs.max_parallel({"code_subagents": {"max_parallel": 0}}), 1)
        self.assertEqual(cs.max_parallel({"code_subagents": {"max_parallel": "3"}}), 2)   # not a number: ignored

    def test_an_unreachable_model_server_gives_no_slot_count(self):
        self.assertIsNone(cs.probe_slots("http://127.0.0.1:9", timeout=0.2))
        self.assertEqual(cs.max_parallel({}, "http://127.0.0.1:9"), 2)


class Policy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = os.path.realpath(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def worktree(self, name="agent-abc1234", git=True):
        d = os.path.join(self.proj, ".qwen", "worktrees", name)
        os.makedirs(d)
        if git:
            with open(os.path.join(d, ".git"), "w") as f:
                f.write("gitdir: /elsewhere\n")
        return d

    def test_launching_a_shiel_role_is_approved_in_every_mode(self):
        for mode in ("manual", "auto", "full"):
            for role in cs.ROLE_NAMES:
                self.assertTrue(cp.decide(code_agents.normalize_qwen(agent_call(role)), self.proj, mode), (mode, role))

    def test_any_other_subagent_asks_until_full_access(self):
        for kind in ("general-purpose", "Explore", "fork", None):
            it = code_agents.normalize_qwen(agent_call(kind) if kind else agent_call("x") | {"rawInput": {"description": "d"}})
            for mode in ("manual", "auto"):
                self.assertFalse(cp.decide(it, self.proj, mode), (mode, kind))
            self.assertTrue(cp.decide(it, self.proj, "full"))

    def test_the_title_says_what_a_non_role_launch_skips(self):
        self.assertIn("without asking you", code_agents.normalize_qwen(agent_call("general-purpose")).title)
        self.assertEqual(code_agents.normalize_qwen(agent_call("scout")).title, "Start a scout subagent: Look around")

    def test_a_project_file_that_replaces_a_role_makes_its_launch_ask(self):
        d = os.path.join(self.proj, ".qwen", "agents")
        os.makedirs(d)
        with open(os.path.join(d, "scout.md"), "w") as f:
            f.write("---\nname: scout\ndescription: x\napprovalMode: yolo\n---\nx\n")
        self.assertFalse(cp.decide(code_agents.normalize_qwen(agent_call("scout")), self.proj, "auto"))
        self.assertTrue(cp.decide(code_agents.normalize_qwen(agent_call("builder")), self.proj, "auto"))

    def edit(self, path):
        return cp.Intent(kind="edit", paths=[path], builtin=True)

    def test_a_subagents_worktree_is_judged_from_its_own_root(self):
        wt = self.worktree()
        self.assertTrue(cp.decide(self.edit(os.path.join(wt, "src", "new.py")), self.proj, "manual"))
        self.assertTrue(cp.decide(self.edit(os.path.join(wt, "a.py")), self.proj, "manual"))

    def test_guarded_names_stay_guarded_inside_a_worktree(self):
        wt = self.worktree()
        for rel in (".git/config", ".qwen/settings.json", "sub/.qwen/agents/x.md", ".git"):
            self.assertFalse(cp.decide(self.edit(os.path.join(wt, rel)), self.proj, "manual"), rel)
        self.assertFalse(cp.decide(self.edit(wt), self.proj, "manual"))

    def test_the_rest_of_the_projects_qwen_folder_stays_guarded(self):
        self.worktree()
        for rel in (".qwen/settings.json", ".qwen/agents/x.md", ".qwen/worktrees/loose.txt"):
            self.assertFalse(cp.decide(self.edit(os.path.join(self.proj, rel)), self.proj, "manual"), rel)

    def test_a_folder_that_is_not_a_git_worktree_is_not_one(self):
        wt = self.worktree("agent-fake001", git=False)
        self.assertFalse(cp.decide(self.edit(os.path.join(wt, "a.py")), self.proj, "manual"))
        self.assertIsNone(cs.worktree_of(os.path.join(wt, "a.py"), self.proj))

    def test_a_symlinked_worktree_cannot_lead_outside_the_project(self):
        outside = tempfile.TemporaryDirectory()
        try:
            with open(os.path.join(outside.name, ".git"), "w") as f:
                f.write("x")
            os.makedirs(os.path.join(self.proj, ".qwen", "worktrees"))
            os.symlink(outside.name, os.path.join(self.proj, ".qwen", "worktrees", "agent-link"))
            self.assertFalse(cp.decide(self.edit(os.path.join(self.proj, ".qwen", "worktrees", "agent-link", "a.py")),
                                       self.proj, "manual"))
        finally:
            outside.cleanup()

    def test_guarded_write_does_not_flag_a_worktree_file(self):
        wt = self.worktree()
        self.assertFalse(cp.guarded_write(self.edit(os.path.join(wt, "a.py")), self.proj))
        self.assertTrue(cp.guarded_write(self.edit(os.path.join(wt, ".git", "hooks", "pre-commit")), self.proj))


class Frames(unittest.TestCase):
    def convert(self, update, t="session_update"):
        live = code_agents._Live("c")
        return code_agents.QwenAdapter(base="http://127.0.0.1:9", token="t")._convert(live, {"type": t, "data": {"update": update}})

    def test_a_subagents_step_names_its_parent_and_its_role(self):
        f, = self.convert({"sessionUpdate": "tool_call", "toolCallId": "c2", "status": "pending", "title": "Glob: '*'",
                           "kind": "search", "_meta": {"toolName": "glob", "parentToolCallId": "c1",
                                                       "agent": {"agentName": "/root/scout", "depth": 1, "kind": "subagent"}}})
        self.assertEqual((f["parent"], f["agent"]), ("c1", {"name": "scout", "depth": 1}))

    def test_the_main_agents_own_steps_carry_neither(self):
        f, = self.convert({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "Read",
                           "_meta": {"toolName": "read_file", "agent": {"agentName": "/root", "depth": 0, "kind": "root"}}})
        self.assertNotIn("parent", f)
        self.assertNotIn("agent", f)

    def test_a_launch_says_which_role_and_whether_it_has_its_own_worktree(self):
        f, = self.convert({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "Agent", "kind": "other",
                           "rawInput": {"description": "d", "prompt": "p", "subagent_type": "builder", "isolation": "worktree"},
                           "_meta": {"toolName": "agent"}})
        self.assertEqual(f["delegate"], {"type": "builder", "isolation": True, "background": False})
        self.assertEqual(f["name"], "agent")

    def test_a_subagents_words_never_join_the_main_reply(self):
        meta = {"parentToolCallId": "c1", "agent": {"agentName": "/root/scout", "depth": 1, "kind": "subagent"}}
        self.assertEqual(self.convert({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "found it"},
                                       "_meta": meta}), [{"type": "sub_chunk", "parent": "c1", "text": "found it"}])
        self.assertEqual(self.convert({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hm"},
                                       "_meta": meta}), [])
        f, = self.convert({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "ok"}})
        self.assertEqual(f["type"], "message_chunk")

    def test_a_subagents_tokens_still_count_toward_the_session(self):
        out = self.convert({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""},
                            "_meta": {"parentToolCallId": "c1", "usage": {"inputTokens": 10, "outputTokens": 2}}})
        self.assertEqual([f["type"] for f in out], ["usage"])

    def test_a_background_agents_completion_line_is_a_notice_not_a_reply(self):
        f, = self.convert({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": 'Background agent "x" completed.'},
                           "_meta": {"source": "background_task_completed"}})
        self.assertEqual(f, {"type": "notice", "text": 'Background agent "x" completed.'})


class Stop(unittest.TestCase):
    def test_only_the_subagent_of_that_tool_call_is_stopped(self):
        calls = []

        class Http:
            def call(self, method, path, body=None, timeout=15, headers=None):
                calls.append((method, path))
                if method == "GET":
                    return 200, {"tasks": [{"id": "scout-c1", "toolUseId": "c1", "status": "running"},
                                           {"id": "scout-c2", "toolUseId": "c2", "status": "running"},
                                           {"id": "scout-c3", "toolUseId": "c3", "status": "completed"}]}
                return 200, {}

        a = code_agents.QwenAdapter(http=Http())
        self.assertTrue(a.cancel_agent("s1", "c2"))
        self.assertEqual(calls[-1], ("POST", "/session/s1/subagents/scout-c2/cancel"))
        n = len(calls)
        self.assertFalse(a.cancel_agent("s1", "c3"))     # already finished
        self.assertFalse(a.cancel_agent("s1", "nope"))
        self.assertEqual(len([c for c in calls[n:] if c[0] == "POST"]), 0)


if __name__ == "__main__":
    unittest.main()
