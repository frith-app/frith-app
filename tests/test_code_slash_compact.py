"""Tests for Code mode slash commands (skills, commands, apps) and /compact across adapters."""
import json
import os
import queue
import stat
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.chat import compaction  # noqa: E402
from shiel.chat import store as store_mod  # noqa: E402
from shiel.code import code_acp  # noqa: E402
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_bridge as cb  # noqa: E402
from shiel.code import code_claude  # noqa: E402
from shiel.code import code_sandbox  # noqa: E402
from shiel.code import codemode  # noqa: E402
from shiel.mcp import connectors  # noqa: E402

FAKE_ACP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_acp_agent.py")
FAKE_CLAUDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_claude_cli.py")
OWNER = "u1@example.com"


def wait_for(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class FakeReq:
    def __init__(self):
        self.status = None
        self.body = None

    def _json(self, code, data):
        self.status = code
        self.body = data


def call_code(method, path, body=None, email=OWNER):
    h = FakeReq()
    raw = json.dumps(body).encode() if body is not None else b""
    ok = codemode.handle(h, method, path, {}, email, email, lambda: json.loads(raw) if raw else {})
    return ok, h


class StreamingDaemon:
    """In-process qwen serve mock with live SSE stream for testing compaction and prompt wrappers."""

    def __init__(self):
        self.made = []
        self.cwd = {}
        self.prompts = []
        self.streams = {}
        self.next_eid = 1

    def _push(self, sid, typ, data):
        q = self.streams.setdefault(sid, queue.Queue())
        env = {"id": self.next_eid, "type": typ, "data": data}
        self.next_eid += 1
        q.put(env)

    def call(self, method, path, body=None, timeout=15, headers=None):
        if path == "/session":
            sid = f"qwen-{len(self.made) + 1:08d}"
            self.made.append(sid)
            self.cwd[sid] = body["cwd"]
            return 200, {"sessionId": sid, "clientId": "c1", "workspaceCwd": body["cwd"]}
        if path.endswith("/prompt"):
            sid = path.split("/")[2]
            text = "".join(b.get("text", "") for b in (body or {}).get("prompt") or [] if b.get("type") == "text")
            self.prompts.append((sid, text))

            def respond():
                time.sleep(0.01)
                self._push(sid, "session_update", {
                    "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": text}}
                })
                if "Write a summary of the conversation" in text:
                    reply = "<summary>Kept auth logic and edited server.py.</summary>"
                else:
                    reply = f"Got: {text[:120]}"
                self._push(sid, "session_update", {
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply}}
                })
                self._push(sid, "turn_complete", {"stopReason": "end_turn"})

            threading.Thread(target=respond, daemon=True).start()
            return 202, {}
        if path.endswith("/load"):
            return 200, {"sessionId": path.split("/")[2]}
        return 200, {}

    def stream(self, path, last_id=None):
        sid = path.split("/")[2]
        q = self.streams.setdefault(sid, queue.Queue())

        class Resp:
            status = 200

            def __iter__(self_r):
                while True:
                    try:
                        env = q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if env is None:
                        return
                    yield f"data: {json.dumps(env)}\n\n".encode()
                    yield b"\n"

            def close(self_r):
                q.put(None)

        return Resp()


class PureHelpersTests(unittest.TestCase):
    def test_code_command_matches_compact_and_compress(self):
        self.assertEqual(compaction.code_command("/compact"), "")
        self.assertEqual(compaction.code_command("  /Compact keep auth "), "keep auth")
        self.assertEqual(compaction.code_command("/compress"), "")
        self.assertEqual(compaction.code_command("/COMPRESS only tests"), "only tests")
        self.assertIsNone(compaction.code_command("/compactor"))
        self.assertIsNone(compaction.code_command("please /compact"))

    def test_code_prompt_forbids_tools(self):
        p = compaction.code_prompt("keep API keys")
        self.assertIn("keep API keys", p)
        self.assertIn("Do not call any tools", p)


class ConnectorsCodeSlashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = store_mod.Store(os.path.join(self.tmp.name, "shiel.db"))
        self.conn = connectors.Connectors(self.store, self.tmp.name, {"admins": [OWNER]}, lambda e: e == OWNER)

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_code_slash_inlines_skill_files_and_expands_command(self):
        self.conn._write_skill(OWNER, {"name": "audit"}, {
            "SKILL.md": b"---\nname: audit\ndescription: Audit code\n---\nFollow checklist.\n",
            "checklist.md": b"Check auth and inputs.",
        })
        self.conn._write_skill(OWNER, {"name": "fix-bug", "description": "Fix a bug"}, {
            "COMMAND.md": b"---\ndescription: Fix a bug\n---\nFix $1 using $ARGUMENTS.\n",
        }, kind="command")

        chat_exp = self.conn.resolve_slash(OWNER, OWNER, "/audit")
        self.assertIn("read_skill_file", chat_exp["content"])

        code_exp = self.conn.resolve_code_slash(OWNER, OWNER, "/audit")
        self.assertNotIn("read_skill_file", code_exp["content"])
        self.assertIn('<skill name="audit">', code_exp["content"])
        self.assertIn('<skill_file path="checklist.md">', code_exp["content"])
        self.assertIn("Check auth and inputs.", code_exp["content"])

        cmd_exp = self.conn.resolve_code_slash(OWNER, OWNER, "/fix-bug login flow")
        self.assertEqual(cmd_exp["kind"], "command")
        self.assertIn("Fix login using login flow.", cmd_exp["content"])

        exp = self.conn.code_exports(OWNER)
        self.assertEqual(len(exp["skills"]), 2)
        self.assertEqual(sorted(s["name"] for s in exp["skills"]), ["audit", "fix-bug"])


class CodemodeSlashAndQwenCompactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        self.proj = os.path.join(self.home, "Qwen Code")
        os.makedirs(self.proj)
        os.makedirs(os.path.join(self.root, "code-home"))
        with open(os.path.join(self.root, "code-home", "projects.json"), "w") as f:   # no default project: seed one
            json.dump([self.proj], f)
        self.store = store_mod.Store(os.path.join(self.root, "shiel.db"))
        self.conn = connectors.Connectors(self.store, os.path.join(self.root, "conn"), {"admins": [OWNER]}, lambda e: e == OWNER)
        self.conn._write_skill(OWNER, {"name": "review-pr"}, {
            "SKILL.md": b"---\nname: review-pr\ndescription: Review changes\n---\nCheck edge cases and tests.\n",
        })
        self.fake = StreamingDaemon()
        codemode.configure(
            {"code_users": [OWNER], "admins": [OWNER], "code_daemon": "http://127.0.0.1:9",
             "code_home": os.path.join(self.root, "code-home"), "code_service": None,
             "code_containers": os.path.join(self.root, "containers")},
            self.store, home=self.home,
            connectors_fn=self.conn.code_exports,
            slash_fn=self.conn.resolve_code_slash,
        )
        codemode._hub = cb.Hub(
            code_agents.QwenAdapter(http=self.fake),
            summaries=codemode.FileSummaries(os.path.join(self.root, "code-home", "compact-summaries.json")),
            ceiling=codemode._session_ceiling,
            agent_of=codemode._agent_of,
        )

    def tearDown(self):
        codemode.shutdown()
        self.tmp.cleanup()

    def test_slash_skill_expansion_and_wrapper_stripping(self):
        _, h = call_code("POST", "/api/code/sessions", {"project": self.proj})
        self.assertEqual(h.status, 200)
        sid = h.body["id"]

        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt", {"text": "/review-pr src/app.py", "project": self.proj})
        self.assertEqual(h.status, 200)
        s = codemode.hub().get(sid)
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 1), s.frames)

        # Agent received the expanded skill instructions
        sent_sid, sent_text = self.fake.prompts[0]
        self.assertEqual(sent_sid, sid)
        self.assertIn('<skill name="review-pr">', sent_text)
        self.assertIn("Check edge cases and tests.", sent_text)

        # User bubble keeps only the clean typed command
        user_text = "".join(f["text"] for f in s.frames if f["type"] == "user_chunk")
        self.assertEqual(user_text, "/review-pr src/app.py")

        # Unknown slash command passes through untouched
        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt", {"text": "/unknown foo", "project": self.proj})
        self.assertEqual(h.status, 200)
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 2), s.frames)
        self.assertEqual(self.fake.prompts[1][1], "/unknown foo")

    def test_qwen_compact_empty_and_continuation(self):
        _, h = call_code("POST", "/api/code/sessions", {"project": self.proj})
        sid = h.body["id"]

        # Rejects attachments on /compact
        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt",
                         {"text": "/compact", "attachments": ["a1"], "project": self.proj})
        self.assertEqual(h.status, 400)

        # Empty session reports nothing to compact without calling the daemon
        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt", {"text": "/compact", "project": self.proj})
        self.assertEqual(h.status, 200)
        s = codemode.hub().get(sid)
        self.assertEqual(self.fake.prompts, [])
        self.assertTrue(any(f.get("type") == "notice" and "Nothing to compact" in f.get("text", "") for f in s.frames))

        # Run a normal turn, then /compact keep auth
        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt", {"text": "fix auth", "project": self.proj})
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 2), s.frames)

        _, h = call_code("POST", f"/api/code/sessions/{sid}/prompt", {"text": "/compact keep auth", "project": self.proj})
        self.assertEqual(h.status, 200)
        self.assertTrue(wait_for(lambda: any(f.get("type") == "compacted" for f in s.frames)), s.frames)

        compacted = next(f for f in s.frames if f.get("type") == "compacted")
        new_sid = compacted["sid"]
        self.assertNotEqual(new_sid, sid)
        # Raw summary prompt and reply never leaked into the user-visible frames
        all_msgs = "".join(f.get("text") or "" for f in s.frames if f["type"] in ("user_chunk", "message_chunk"))
        self.assertNotIn("Write a summary of the conversation", all_msgs)
        self.assertNotIn("<summary>", all_msgs)

        # Next prompt on the continuation session carries <conversation_summary>, while user_chunk stays clean
        _, h = call_code("POST", f"/api/code/sessions/{new_sid}/prompt", {"text": "continue", "project": self.proj})
        self.assertEqual(h.status, 200)
        new_s = codemode.hub().get(new_sid)
        self.assertTrue(wait_for(lambda: [f["type"] for f in new_s.frames].count("turn_end") >= 1), new_s.frames)
        last_sid, last_prompt = self.fake.prompts[-1]
        self.assertEqual(last_sid, new_sid)
        self.assertIn("<conversation_summary>", last_prompt)
        self.assertIn("Kept auth logic and edited server.py.", last_prompt)
        self.assertTrue(last_prompt.endswith("continue"))
        new_user_text = "".join(f["text"] for f in new_s.frames if f["type"] == "user_chunk")
        self.assertEqual(new_user_text, "continue")


class AcpCompactAndSkillsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = os.path.realpath(self.tmp.name)
        self.proj = os.path.join(self.root, "proj")
        os.makedirs(self.proj)
        self.state = os.path.join(self.root, "state")
        self.log = os.path.join(self.root, "acp.log")
        self.skill_dir = os.path.join(self.root, "skill-src")
        os.makedirs(self.skill_dir)
        with open(os.path.join(self.skill_dir, "SKILL.md"), "w") as f:
            f.write("---\nname: acp-skill\ndescription: Helps ACP\n---\nUse tests.\n")
        self.exports = {
            "mcp_servers": {"local-tool": {"type": "stdio", "command": "echo", "args": ["ok"], "env": {"A": "1"}}},
            "skills": [{"id": "acp-skill", "name": "acp-skill", "kind": "skill", "dir": self.skill_dir}],
        }
        defn = {
            "id": "fake-acp", "label": "Fake", "description": "Test", "verified": True,
            "command": sys.executable, "args": ["-I", FAKE_ACP], "mode": "default",
            "env": {"FAKE_KEY": "{api_key}", "FAKE_HOME": "{home}", "FAKE_ACP_LOG": self.log},
            "capabilities": {"images": True, "resume": True},
            "normalize": {"tool_name": ["_meta.toolName"]},
        }
        box = code_sandbox.Box(code_sandbox.settings({}), have=None)
        self.agent = code_acp.AcpAdapter(
            defn, self.state,
            credentials=lambda owner: {"base_url": "http://127.0.0.1:9/v1", "api_key": "qk-test", "model": "m1"},
            sandbox=box,
            connectors_fn=lambda owner: self.exports,
        )
        self.hub = cb.Hub({"fake-acp": self.agent})

    def tearDown(self):
        self.hub.close_all()
        self.tmp.cleanup()

    def test_acp_syncs_skills_passes_stdio_mcp_and_compacts_in_place(self):
        s = self.hub.open_new(self.proj, owner="u1")
        # Skill synced into Shiel-managed home/skills/acp-skill
        synced = os.path.join(self.agent.home("u1"), "skills", "acp-skill", "SKILL.md")
        self.assertTrue(os.path.isfile(synced))
        # Stdio MCP server passed in session/new
        with open(self.log) as f:
            methods = [json.loads(x) for x in f]
        new1 = next(m for m in methods if m["method"] == "session/new")
        self.assertEqual(new1["params"]["mcpServers"], [
            {"name": "local-tool", "command": "echo", "args": ["ok"], "env": [{"name": "A", "value": "1"}]}
        ])

        # Empty compact emits notice without running a prompt
        self.hub.compact(s.id, "", display_text="/compact")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 1), s.frames)
        self.assertTrue(any(f.get("type") == "notice" and "Nothing to compact" in f.get("text", "") for f in s.frames))

        # Run a turn, then compact in-place
        self.hub.prompt(s.id, "hello")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 2), s.frames)
        old_agent_sid = self.agent.journal.meta(s.id)["agent_sid"]

        self.hub.compact(s.id, "keep hello", display_text="/compact keep hello")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 3), s.frames)

        new_agent_sid = self.agent.journal.meta(s.id)["agent_sid"]
        self.assertNotEqual(new_agent_sid, old_agent_sid)
        self.assertTrue(any(f.get("type") == "notice" and "compacted earlier conversation" in f.get("text", "") for f in s.frames))
        # Summary was not leaked to message_chunk
        msg_text = "".join(f.get("text") or "" for f in s.frames if f["type"] == "message_chunk")
        self.assertNotIn("ACP summary kept.", msg_text)

        # Next prompt on same session s.id gets <conversation_summary> while user_chunk stays clean
        self.hub.prompt(s.id, "next step")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 4), s.frames)
        self.assertIn("saw-summary:next step", "".join(f.get("text") or "" for f in s.frames if f["type"] == "message_chunk"))
        user_chunks = [f["text"] for f in s.frames if f["type"] == "user_chunk"]
        self.assertEqual(user_chunks[-1], "next step")


class ClaudeCompactAndPluginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = os.path.realpath(self.tmp.name)
        self.proj = os.path.join(self.root, "proj")
        os.makedirs(self.proj)
        self.state = os.path.join(self.root, "state")
        self.log = os.path.join(self.proj, ".fake_claude.log")
        self.skill_dir = os.path.join(self.root, "sk1")
        os.makedirs(self.skill_dir)
        with open(os.path.join(self.skill_dir, "SKILL.md"), "w") as f:
            f.write("---\nname: deploy-check\ndescription: Check deploy\n---\nCheck config.\n")
        os.chmod(FAKE_CLAUDE, os.stat(FAKE_CLAUDE).st_mode | stat.S_IXUSR)
        box = code_sandbox.Box(code_sandbox.settings({}), have=None)
        self.adapter = code_claude.ClaudeAdapter(
            self.state, command=FAKE_CLAUDE,
            credentials=lambda owner: {"anthropic_url": "http://127.0.0.1:8081", "auth_token": "qk-test", "model": "sonnet"},
            sandbox=box,
            connectors_fn=lambda owner: {
                "mcp_servers": {},
                "plugin_dirs": [self.skill_dir],
                "skills": [{"id": "deploy-check", "name": "deploy-check", "kind": "skill", "dir": self.skill_dir}],
            },
        )
        self.hub = cb.Hub({"claude": self.adapter})

    def tearDown(self):
        self.hub.close_all()
        self.tmp.cleanup()

    def test_claude_packages_skills_plugin_and_compacts(self):
        s = self.hub.open_new(self.proj, owner="u1")
        # Empty compact
        self.hub.compact(s.id, "", display_text="/compact")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 1), s.frames)
        self.assertTrue(any(f.get("type") == "notice" and "Nothing to compact" in f.get("text", "") for f in s.frames))

        # Normal turn first
        self.hub.prompt(s.id, "hello")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 2), s.frames)

        # Packaged shiel-plugin passed to Claude CLI
        pdir = os.path.join(self.adapter.home("u1"), "shiel-plugin")
        self.assertTrue(os.path.isfile(os.path.join(pdir, ".claude-plugin", "plugin.json")))
        self.assertTrue(os.path.isfile(os.path.join(pdir, "skills", "deploy-check", "SKILL.md")))
        with open(self.log) as f:
            logs = [json.loads(x) for x in f]
        self.assertIn(pdir, logs[0]["argv"])

        # Native /compact triggers compact_boundary notice
        self.hub.compact(s.id, "keep api", display_text="/compact keep api")
        self.assertTrue(wait_for(lambda: [f["type"] for f in s.frames].count("turn_end") >= 3), s.frames)
        self.assertTrue(any(f.get("type") == "notice" and "Claude Code compacted" in f.get("text", "") for f in s.frames))
        with open(self.log) as f:
            logs = [json.loads(x) for x in f]
        self.assertTrue(any(e.get("user") == "/compact keep api" for e in logs))


if __name__ == "__main__":
    unittest.main()
