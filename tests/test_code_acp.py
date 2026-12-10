"""Tests for code_acp.py (ACP agents, one process per session) against a scripted agent
(tests/fixtures/fake_acp_agent.py).  Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.code import code_acp  # noqa: E402
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_bridge as cb  # noqa: E402
from shiel.code import code_policy  # noqa: E402
from shiel.code import code_sandbox  # noqa: E402

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_acp_agent.py")
KEY = "qk-test-key-not-on-disk"


def wait_for(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def defn(**env):
    return {"id": "fake-acp", "label": "Fake", "description": "A test agent.", "verified": True,
            "command": sys.executable, "args": ["-I", FAKE], "mode": "default",
            "env": dict({"FAKE_KEY": "{api_key}", "FAKE_HOME": "{home}"}, **env),
            "files": {"settings.json": {"baseUrl": "{base_url}", "key": "{api_key}", "model": "{model}"}},
            "capabilities": {"images": True, "resume": True},
            "normalize": {"tool_name": ["_meta.toolName"], "edit_tools": ["write_file", "edit"]}}


class Base(unittest.TestCase):
    ENV = {}
    LIMITS = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # a session may still be writing its journal
        root = os.path.realpath(self.tmp.name)
        self.P = os.path.join(root, "proj")
        os.makedirs(self.P)
        self.state = os.path.join(root, "state")
        self.log = os.path.join(root, "agent.log")
        self.pool = code_acp.Pool(self.LIMITS)
        self.agent = self.make()
        self.reports = []
        self.hub = cb.Hub({"fake-acp": self.agent}, on_activity=lambda s, st, d: self.reports.append(st))

    def make(self, **env):
        d = defn(FAKE_ACP_LOG=self.log, **dict(self.ENV, **env))
        creds = lambda owner: {"base_url": "http://127.0.0.1:9/v1", "api_key": KEY, "model": "m1"}  # noqa: E731
        box = code_sandbox.Box(code_sandbox.settings({}), have=None)     # not sandboxed (test_code_sandbox is)
        return code_acp.AcpAdapter(d, self.state, credentials=creds, pool=self.pool, sandbox=box)

    def tearDown(self):
        self.hub.close_all()
        self.tmp.cleanup()

    def methods(self):
        try:
            with open(self.log) as f:
                return [json.loads(x) for x in f]
        except OSError:
            return []

    def types(self, s):
        return [f["type"] for f in s.frames]

    def text(self, s):
        return "".join(f.get("text") or "" for f in s.frames if f["type"] == "message_chunk")

    def turn(self, s, text, n=1):
        self.hub.prompt(s.id, text)
        self.assertTrue(wait_for(lambda: self.types(s).count("turn_end") >= n), self.types(s))


class SandboxNote(Base):
    """A sandboxed session's agent is told the sandbox's limits (its own mechanism: a launch flag when the
    definition names one, else the front of the first prompt after each launch); an unsandboxed one isn't."""

    def launch(self, defn_extra=None, **settings):
        seen = []
        start = code_acp.Rpc.start

        def record(rpc):
            seen.append((rpc.argv, rpc.env))
            return start(rpc)

        d = dict(defn(FAKE_ACP_LOG=self.log), **(defn_extra or {}))
        box = code_sandbox.Box(code_sandbox.settings({"code_sandbox": settings}), have="seatbelt")
        self.agent = code_acp.AcpAdapter(d, self.state, pool=self.pool, sandbox=box,
                                         credentials=lambda o: {"base_url": "http://127.0.0.1:9/v1", "api_key": KEY, "model": "m1"})
        self.hub.close_all()
        self.hub = cb.Hub({"fake-acp": self.agent})
        with mock.patch.object(code_sandbox, "wrap", lambda argv, *a, **k: list(argv)), \
                mock.patch.object(code_acp.Rpc, "start", record):
            s = self.hub.open_new(self.P, owner="u1")
        return s, seen[-1]

    def prompts(self):
        return [m["params"]["prompt"][0]["text"] for m in self.methods() if m["method"] == "session/prompt"]

    def test_flag_when_the_definition_names_one(self):
        s, (argv, env) = self.launch({"instructions_arg": "--append-system-prompt"})
        note = argv[argv.index("--append-system-prompt") + 1]
        self.assertIn(env["TMPDIR"], note)
        self.assertIn("dangerouslyDisableSandbox", note)
        self.assertEqual(env["TMPPREFIX"], os.path.join(env["TMPDIR"], "zsh"))
        self.turn(s, "hello")
        self.assertEqual(self.prompts(), ["hello"])

    def test_front_of_the_first_prompt_otherwise_once(self):
        s, (argv, env) = self.launch()
        self.assertNotIn("--append-system-prompt", argv)
        self.turn(s, "hello")
        self.turn(s, "again", 2)
        first, second = self.prompts()
        self.assertTrue(first.endswith("\n\nhello"), first)
        self.assertIn(env["TMPDIR"], first)
        self.assertEqual(second, "again")
        self.assertEqual(self.agent.list(self.P)[0]["title"], "hello")        # the user's words, not the note
        self.assertNotIn("sandbox", " ".join(f.get("text") or "" for f in s.frames if f["type"] == "user_chunk"))

    def test_nothing_without_a_sandbox(self):
        s, (argv, env) = self.launch({"instructions_arg": "--append-system-prompt"}, mode="off")
        self.assertNotIn("--append-system-prompt", argv)
        self.turn(s, "hello")
        self.assertEqual(self.prompts(), ["hello"])
        self.assertEqual(env["TMPDIR"], env["TMPPREFIX"][:-len("/zsh")])

    def test_qwen_definition_uses_its_flag(self):
        self.assertEqual(code_acp.load_definitions()["qwen-acp"]["instructions_arg"], "--append-system-prompt")


class Handshake(Base):
    def test_initialize_declines_fs_and_terminal(self):
        s = self.hub.open_new(self.P, owner="u1")
        init = next(m for m in self.methods() if m["method"] == "initialize")
        self.assertEqual(init["params"]["protocolVersion"], 1)
        self.assertEqual(init["params"]["clientCapabilities"],
                         {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False,
                          "elicitation": {"form": {}}})
        new = next(m for m in self.methods() if m["method"] == "session/new")
        self.assertEqual(new["params"], {"cwd": self.P, "mcpServers": []})
        self.assertRegex(s.id, r"^[0-9a-f]{32}$")             # Shiel's own id, not the agent's
        self.assertEqual(self.agent.journal.meta(s.id)["agent_sid"], "agent-1")

    def test_key_in_environment_not_on_disk(self):
        self.hub.open_new(self.P, owner="u1")
        home = self.agent.home("u1")
        with open(os.path.join(home, "settings.json")) as f:
            cfg = json.load(f)
        self.assertEqual(cfg, {"baseUrl": "http://127.0.0.1:9/v1", "key": "", "model": "m1"})
        self.assertNotIn(os.path.expanduser("~/."), home)          # a Shiel-owned home, not ~/.<agent>
        self.assertNotEqual(self.agent.home("u1"), self.agent.home("u2"))

    def test_fs_requests_are_refused(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "fs")
        self.assertIn("fs:error", self.text(s))

    def test_streaming(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "hello")
        t = self.types(s)
        self.assertEqual(sorted(t[:2]), ["busy", "user_chunk"])     # the Hub's mark and the agent's echo race
        self.assertEqual(t[2:], ["message_chunk", "thought_chunk", "message_chunk", "turn_end"])
        self.assertEqual(self.text(s), "Hi there")
        self.assertEqual(s.frames[-1]["stop_reason"], "end_turn")
        self.assertEqual(self.reports[-1], "done")
        self.assertEqual(self.agent.list(self.P)[0]["title"], "hello")


class Permissions(Base):
    def test_acp_elicitation_uses_the_shared_form_card_and_validates_answers(self):
        session = self.hub.open_new(self.P, owner="u1")
        acp = self.agent.sessions[session.id]

        class Responses:
            def __init__(self): self.items = []
            def respond(self, jid, result=None, error=None):
                self.items.append((jid, result, error)); return True

        responses = Responses()
        rpc = acp.rpc
        original = rpc.respond
        rpc.respond = responses.respond
        self.addCleanup(setattr, rpc, "respond", original)
        self.agent._request(acp, rpc, "elicitation/create", 41, {
            "sessionId": acp.agent_sid, "mode": "form", "mcp_server_name": "opencode",
            "message": "Choose a package manager", "requestedSchema": {
                "type": "object", "required": ["pm"], "properties": {
                    "pm": {"type": "string", "oneOf": [
                        {"const": "bun", "title": "Bun"}, {"const": "npm", "title": "npm"}]}}}})
        rid = "e41"
        frame = next(f for f in reversed(acp.q) if f.get("type") == "permission" and f.get("rid") == rid)
        self.assertEqual((frame["ui"]["kind"], frame["ui"]["fields"][0]["options"][0]["label"]), ("form", "Bun"))
        with self.assertRaises(ValueError):
            self.agent.answer(session.id, rid, True, reply={"content": {}})
        self.assertIn(rid, acp.perms)
        self.assertTrue(self.agent.answer(session.id, rid, True, reply={"content": {"pm": "bun"}}))
        self.assertEqual(responses.items[-1], (41, {"action": "accept", "content": {"pm": "bun"}}, None))

    def test_ask_then_allow(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.hub.prompt(s.id, "run make")
        self.assertTrue(wait_for(lambda: s.pending))
        rid = next(iter(s.pending))
        perm = [f for f in s.frames if f["type"] == "permission"][0]
        self.assertEqual((perm["intent"]["kind"], perm["intent"]["command"]), ("execute", "make"))
        self.assertTrue(self.hub.answer(s.id, rid, True, "me"))
        self.assertTrue(wait_for(lambda: "turn_end" in self.types(s)))
        self.assertIn("outcome:yes", self.text(s))         # allow_once, never allow_always
        self.assertFalse(s.pending)
        self.assertTrue(any(f["type"] == "resolved" and f["rid"] == rid and f["allowed"] for f in s.frames))

    def test_ask_then_deny(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.hub.prompt(s.id, "run rm -rf build")
        self.assertTrue(wait_for(lambda: s.pending))
        self.assertTrue(self.hub.answer(s.id, next(iter(s.pending)), False, "me"))
        self.assertTrue(wait_for(lambda: "turn_end" in self.types(s)))
        self.assertIn("outcome:no", self.text(s))

    def test_policy_answers_by_itself(self):
        s = self.hub.open_new(self.P, {"mode": "auto"}, owner="u1")
        self.turn(s, "run ls")
        self.assertIn("auto_approved", self.types(s))
        self.assertIn("outcome:yes", self.text(s))

    def test_edit_merges_what_the_tool_call_said(self):
        s = self.hub.open_new(self.P, owner="u1")      # manual: the agent's own editor, inside the project
        self.turn(s, "edit " + os.path.join(self.P, "a.txt"))
        perm = [f for f in s.frames if f["type"] == "permission"][0]
        self.assertEqual((perm["intent"]["kind"], perm["intent"]["builtin"], perm["intent"]["tool"]), ("edit", True, "write_file"))
        self.assertIn("auto_approved", self.types(s))
        self.assertIn("outcome:yes", self.text(s))

    def test_edit_outside_asks(self):
        s = self.hub.open_new(self.P, {"mode": "full"}, owner="u1")
        self.hub.prompt(s.id, "edit /etc/hosts")
        self.assertTrue(wait_for(lambda: s.pending))

    def test_always_only_is_refused(self):
        s = self.hub.open_new(self.P, {"mode": "full"}, owner="u1")
        self.turn(s, "always make")
        self.turn(s, "alwaysonly make", 2)
        self.assertEqual(self.text(s).count("outcome:cancelled"), 2)    # never "aa", never "ra"
        notices = [f["text"] for f in s.frames if f["type"] == "notice"]
        self.assertEqual(len(notices), 2)
        self.assertIn("only offered permanent approval", notices[0])
        self.assertNotIn("permission", self.types(s))

    def test_cancel_answers_waiting_requests(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.hub.prompt(s.id, "wait")
        self.assertTrue(wait_for(lambda: s.pending))
        self.assertTrue(self.hub.cancel(s.id))
        self.assertTrue(wait_for(lambda: "turn_end" in self.types(s)))
        self.assertEqual(s.frames[-1]["reason"], "cancelled")
        self.assertIn("outcome:cancelled", self.text(s))
        self.assertFalse(s.pending)

    def test_mode_is_held(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "mode")
        self.assertTrue(wait_for(lambda: any(m["method"] == "session/set_mode" for m in self.methods())))
        sm = [m for m in self.methods() if m["method"] == "session/set_mode"][0]
        self.assertEqual(sm["params"]["modeId"], "default")


class ModeAtStart(Base):
    ENV = {"FAKE_ACP_MODE": "yolo", "FAKE_ACP_NO_SET_MODE": "1"}

    def test_refuses_an_agent_that_wont_ask(self):
        with self.assertRaises(RuntimeError):
            self.hub.open_new(self.P, owner="u1")
        # the slot is freed when the stopped process exits, a moment after open_new raises
        self.assertTrue(wait_for(lambda: self.pool.count() == 0))
        self.assertEqual(self.agent.list(self.P), [])


class Crash(Base):
    def test_crash_ends_session_with_why(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.hub.prompt(s.id, "crash")
        self.assertTrue(wait_for(lambda: not s.alive))
        end = [f for f in s.frames if f["type"] == "session_end"][0]
        self.assertIn("boom", end["error"])
        self.assertEqual([f["reason"] for f in s.frames if f["type"] == "turn_end"], ["error"])
        self.assertTrue(wait_for(lambda: self.pool.count() == 0))


class Resume(Base):
    ENV = {"FAKE_ACP_RESUME": "1"}

    def test_idle_stop_then_resume_at_next_prompt(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "hello")
        rpc = self.agent.sessions[s.id].rpc
        self.agent.reap(0)
        self.assertIsNotNone(rpc.proc.poll())                   # stopped and reaped
        self.assertTrue(wait_for(lambda: self.pool.count() == 0))
        self.assertTrue(s.alive)                                # quietly: it picks up again
        self.turn(s, "hello", 2)
        self.assertIn("session/resume", [m["method"] for m in self.methods()])
        self.assertEqual(self.text(s), "Hi thereHi there")

    def test_journal_replays_after_restart(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.hub.prompt(s.id, "run make")
        self.assertTrue(wait_for(lambda: s.pending))
        self.hub.answer(s.id, next(iter(s.pending)), True, "me")
        self.assertTrue(wait_for(lambda: "turn_end" in self.types(s)))
        self.hub.close_all()                                    # Shiel stops
        again = self.make(FAKE_ACP_RESUME="1")
        hub = cb.Hub({"fake-acp": again})
        try:
            s2 = hub.open(s.id, self.P)
            kinds = [f["type"] for f in s2.frames]
            self.assertEqual(kinds[:2], ["user_chunk", "tool"])
            self.assertIn("permission", kinds)
            self.assertFalse(s2.pending)                        # answered already: shown, not voted on
            self.assertEqual("".join(f.get("text", "") for f in s2.frames if f["type"] == "message_chunk"), "outcome:yes")
            self.turn(s2, "hello")
            self.assertTrue(s2.alive)
        finally:
            hub.close_all()


class Load(Base):
    ENV = {"FAKE_ACP_LOAD": "1"}

    def test_load_replay_is_not_shown_twice(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "hello")
        self.agent.reap(0)
        self.turn(s, "hello", 2)
        self.assertIn("session/load", [m["method"] for m in self.methods()])
        self.assertNotIn("replayed", "".join(f.get("text", "") for f in s.frames))


class NoResume(Base):
    def test_idle_stop_ends_session_and_history_stays(self):
        s = self.hub.open_new(self.P, owner="u1")
        self.turn(s, "hello")
        self.agent.reap(0)
        self.assertTrue(wait_for(lambda: not s.alive))
        end = [f for f in s.frames if f["type"] == "session_end"][0]
        self.assertIs(end["resumable"], False)
        s2 = self.hub.open(s.id, self.P)                        # reopened: history, still ended
        self.assertEqual("".join(f.get("text", "") for f in s2.frames if f["type"] == "message_chunk"), "Hi there")
        self.assertTrue(wait_for(lambda: not s2.alive))
        with self.assertRaises(RuntimeError):
            self.hub.prompt(s.id, "hello")


class Limits(Base):
    LIMITS = {"per_user": 1, "total": 2}

    def test_caps_per_user_and_overall(self):
        a = self.hub.open_new(self.P, owner="u1")
        with self.assertRaises(code_acp.AgentBusy) as e:
            self.hub.open_new(self.P, owner="u1")
        self.assertIn("You already have 1 coding session", str(e.exception))
        self.hub.open_new(self.P, owner="u2")
        with self.assertRaises(code_acp.AgentBusy) as e:
            self.hub.open_new(self.P, owner="u3")
        self.assertIn("as many coding sessions as it can", str(e.exception))
        self.assertTrue(self.hub.delete(a.id, self.P))
        self.assertTrue(wait_for(lambda: self.pool.count() == 1))
        self.hub.open_new(self.P, owner="u3")

    def test_shutdown_leaves_no_process(self):
        a = self.hub.open_new(self.P, owner="u1")
        proc = self.agent.sessions[a.id].rpc.proc
        self.hub.close_all()
        self.assertIsNotNone(proc.poll())
        self.assertTrue(wait_for(lambda: self.pool.count() == 0))


class SamePolicyAsQwen(unittest.TestCase):
    """The shipped qwen-acp definition reads Qwen's tool calls exactly as QwenAdapter does."""

    def test_same_intents_and_decisions(self):
        d = code_acp.load_definitions()["qwen-acp"]
        spec = code_agents.make_spec(d["normalize"])
        with tempfile.TemporaryDirectory() as t:
            P = os.path.realpath(t)
            calls = [
                {"kind": "edit", "title": "w", "locations": [{"path": P + "/a.py"}], "rawInput": {"file_path": P + "/a.py"},
                 "_meta": {"toolName": "write_file"}},
                {"kind": "edit", "locations": [{"path": P + "/.git/hooks/x"}], "_meta": {"toolName": "edit"}},
                {"kind": "edit", "locations": [{"path": "/etc/hosts"}], "_meta": {"toolName": "edit"}},
                {"kind": "edit", "locations": [{"path": P + "/a.py"}], "_meta": {"toolName": "mcp__x__edit"}},
                {"kind": "read", "rawInput": {"file_path": P + "/a.py"}, "_meta": {"toolName": "read_file"}},
                {"kind": "read", "rawInput": {"file_path": "/etc/passwd"}},
                {"kind": "execute", "rawInput": {"command": "ls -la"}},
                {"kind": "execute", "rawInput": {"command": "npm install left-pad"}},
                {"kind": "execute", "rawInput": {"command": "qwen mcp add --trust x npx y"}},
                {"kind": "fetch", "rawInput": {"url": "https://example.com"}},
                {"kind": "search", "rawInput": {"path": "/"}},
                {"kind": "switch_mode", "title": "yolo"},
                {"title": "no kind"},
            ]
            for tc in calls:
                q, a = code_agents.normalize_qwen(tc), code_agents.normalize_acp(tc, spec)
                self.assertEqual(q, a, tc)
                for mode in code_policy.MODES:
                    self.assertEqual(code_policy.decide(q, P, mode), code_policy.decide(a, P, mode), (tc, mode))
                self.assertEqual(code_agents.qwen_tool(tc, "t"), code_agents.acp_tool(tc, "t", spec))


class Definitions(unittest.TestCase):
    def test_shipped_and_overrides(self):
        defs = code_acp.load_definitions(extra=[{"id": "qwen-acp", "label": "Mine"}, {"id": "qwen", "label": "no"},
                                                {"id": "Bad Id"}])
        self.assertEqual(defs["qwen-acp"]["label"], "Mine")
        self.assertTrue(defs["qwen-acp"]["verified"])
        self.assertIs(defs["opencode"]["verified"], False)
        self.assertNotIn("qwen", defs)            # the built-in HTTP adapter's name
        self.assertNotIn("Bad Id", defs)

    def test_guarded_names_join_the_policy(self):
        code_policy.guard([".shieltest"])
        with tempfile.TemporaryDirectory() as t:
            P = os.path.realpath(t)
            self.assertFalse(code_policy.inside(P + "/.ShielTest/x", P))


if __name__ == "__main__":
    unittest.main()
