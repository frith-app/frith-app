"""Connectors: the MCP client against a fake server, per-account storage, permissions, tool policies,
skills and slash commands. No network: the fake server listens on 127.0.0.1."""
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import connectors
import mcp_client
import mcp_oauth
import store


class FakeMcp(BaseHTTPRequestHandler):
    """Streamable HTTP: JSON answers, except tools/call, which answers as an SSE stream."""
    token = None          # when set, requests need "Authorization: Bearer <token>"
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        if self.token and self.headers.get("Authorization") != f"Bearer {self.token}":
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Bearer resource_metadata="http://127.0.0.1/none"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in msg:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        m = msg["method"]
        if m == "initialize":
            res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "prompts": {}},
                   "serverInfo": {"name": "fake", "title": "Fake Server"}}
        elif m == "tools/list":
            res = {"tools": [
                {"name": "echo", "description": "Echo text back", "annotations": {"readOnlyHint": True},
                 "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
                {"name": "delete_thing", "description": "Deletes a thing",
                 "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}},
                {"name": "list_things", "description": "Lists things", "inputSchema": {"type": "object"}}]}
        elif m == "prompts/list":
            res = {"prompts": [{"name": "summarize", "description": "Summarize",
                                "arguments": [{"name": "topic", "required": True}]}]}
        elif m == "prompts/get":
            res = {"messages": [{"role": "user", "content": {"type": "text",
                                                             "text": f"Summarize {msg['params']['arguments'].get('topic')}"}}]}
        elif m == "tools/call":
            FakeMcp.calls.append(msg["params"])
            body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "content": [{"type": "text", "text": "echo: " + json.dumps(msg["params"]["arguments"])}]}})
            data = f"event: message\ndata: {body}\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        else:
            res = None
        out = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res} if res is not None else
                         {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nope"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "s1")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_DELETE(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeMcp)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/mcp"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        FakeMcp.token, FakeMcp.calls = None, []
        self.dir = tempfile.mkdtemp()
        self.store = store.Store(self.dir)
        admins = {"admin@x"}
        self.c = connectors.Connectors(self.store, self.dir, {}, lambda e: e in admins)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Client(Base):
    def test_session_lists_and_calls(self):
        s, used = mcp_client.open_any({"url": self.url}, allow_private=True)
        self.assertEqual(used, "http")
        self.assertEqual([t["name"] for t in s.list_tools()], ["echo", "delete_thing", "list_things"])
        text, failed = mcp_client.result_text(s.call_tool("echo", {"text": "hi"}))   # answered as SSE
        self.assertFalse(failed)
        self.assertIn('"hi"', text)
        s.close()

    def test_auth_required(self):
        FakeMcp.token = "t0k"
        with self.assertRaises(mcp_client.AuthRequired) as cm:
            mcp_client.open_any({"url": self.url}, allow_private=True)
        self.assertIn("resource_metadata", cm.exception.www)

    def test_private_addresses_refused_unless_allowed(self):
        with self.assertRaises(mcp_client.McpError):
            mcp_client.check_url(self.url)
        with self.assertRaises(mcp_client.McpError):
            mcp_client.check_url("https://user:pw@example.com/mcp")
        self.assertEqual(mcp_client.check_url(self.url, allow_private=True), self.url)

    def test_result_text_cuts_and_flags_errors(self):
        text, failed = mcp_client.result_text({"content": [{"type": "text", "text": "x" * 100}], "isError": True}, limit=10)
        self.assertTrue(failed)
        self.assertIn("more characters", text)


class Accounts(Base):
    def test_admin_adds_local_server_and_tools_follow_policy(self):
        doc = self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake"})
        self.assertEqual(doc["status"], "ok")
        pub = self.c.public_server(doc)
        pol = {t["name"]: t["policy"] for t in pub["tools"]}
        self.assertEqual(pol, {"echo": "auto", "delete_thing": "ask", "list_things": "auto"})
        defs, names = self.c.toolset("admin@x")
        self.assertIn("mcp__fake__echo", names)
        # read-only: runs without asking
        asked = []
        text, ui = self.c.run_tool("admin@x", "admin@x", "mcp__fake__echo", {"text": "a"}, names,
                                   lambda info: asked.append(info) or "deny")
        self.assertTrue(ui["ok"])
        self.assertEqual(asked, [])
        # writes ask first; denied means it never reaches the server
        n = len(FakeMcp.calls)
        text, ui = self.c.run_tool("admin@x", "admin@x", "mcp__fake__delete_thing", {"id": "1"}, names, lambda i: "deny")
        self.assertFalse(ui["ok"])
        self.assertEqual(len(FakeMcp.calls), n)
        # "always" runs it and remembers
        text, ui = self.c.run_tool("admin@x", "admin@x", "mcp__fake__delete_thing", {"id": "1"}, names, lambda i: "always")
        self.assertTrue(ui["ok"])
        self.assertEqual(self.c._server("admin@x", "fake")["policy"]["delete_thing"], "auto")
        # off hides it from the model
        self.c.update_server("admin@x", "admin@x", "fake", {"policy": {"echo": "off"}})
        defs, names = self.c.toolset("admin@x")
        self.assertNotIn("mcp__fake__echo", names)

    def test_accounts_are_separate(self):
        self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake"})
        self.c.install_skill("admin@x", {"content": "---\nname: tidy\ndescription: Tidy text\n---\nBe tidy."})
        self.assertEqual(self.c.listing("other@x", "other@x")["servers"], [])
        self.assertEqual(self.c.listing("other@x", "other@x")["skills"], [])
        self.assertEqual(self.c.toolset("other@x"), ([], {}))
        self.assertEqual(self.c.system_prompt("other@x"), "")
        self.assertIsNone(self.c.resolve_slash("other@x", "other@x", "/tidy now"))

    def test_non_admins_get_neither_local_addresses_nor_stdio(self):
        with self.assertRaises(mcp_client.McpError):
            self.c.add_server("u@x", "u@x", {"url": self.url})
        with self.assertRaises(connectors.ConnectorError):
            self.c.add_server("u@x", "u@x", {"stdio": {"command": "true"}})

    def test_secrets_never_listed(self):
        FakeMcp.token = "s3cret"
        self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake", "headers": {"Authorization": "Bearer s3cret"}})
        listing = json.dumps(self.c.listing("admin@x", "admin@x"))
        self.assertNotIn("s3cret", listing)
        self.assertIn('"Authorization"', listing)
        self.assertEqual(self.c._server("admin@x", "fake")["status"], "ok")

    def test_needs_auth_then_headers(self):
        FakeMcp.token = "k"
        doc = self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake"})
        self.assertEqual(doc["status"], "needs_auth")
        doc = self.c.update_server("admin@x", "admin@x", "fake", {"headers": {"Authorization": "Bearer k"}})
        self.assertEqual(doc["status"], "ok")

    def test_many_tools_are_deferred(self):
        self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake"})
        with mock.patch.object(connectors, "MAX_DIRECT", 2):
            defs, names = self.c.toolset("admin@x")
            self.assertEqual({d["function"]["name"] for d in defs}, {"find_tools", "call_tool"})
            found = json.loads(self.c.find_tools("admin@x", "echo text", names))
            self.assertEqual(found["tools"][0]["name"], "mcp__fake__echo")
            text, ui = self.c.run_tool("admin@x", "admin@x", "call_tool",
                                       {"name": "mcp__fake__echo", "arguments": {"text": "z"}}, names, None)
            self.assertTrue(ui["ok"])


class Skills(Base):
    SKILL = "---\nname: Haiku Helper\ndescription: Write haiku.\n---\nCount syllables 5-7-5."

    def test_pasted_skill_and_tools(self):
        k = self.c.install_skill("a@x", {"content": self.SKILL})
        self.assertEqual(k["name"], "haiku-helper")
        self.assertIn("haiku-helper: Write haiku.", self.c.system_prompt("a@x"))
        text, ui = self.c.run_tool("a@x", "a@x", "use_skill", {"name": "haiku-helper"}, {}, None)
        self.assertIn("Count syllables", text)
        self.c.set_skill("a@x", k["id"], {"enabled": False})
        self.assertEqual(self.c.system_prompt("a@x"), "")

    def test_skill_files_stay_inside(self):
        k = self.c._write_skill("a@x", {}, {"SKILL.md": self.SKILL.encode(), "ref/a.md": b"A", "../evil": b"x"})
        self.assertEqual(k["files"], ["ref/a.md"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "connectors", "evil")))
        text, ui = self.c.run_tool("a@x", "a@x", "read_skill_file", {"skill": k["name"], "path": "../../app.db"}, {}, None)
        self.assertFalse(ui["ok"])

    def test_slash_skill_command_app_and_prompt(self):
        self.c.install_skill("admin@x", {"content": self.SKILL})
        self.c._write_skill("admin@x", {"name": "plug:fix", "description": "Fix"},
                            {"COMMAND.md": b"---\ndescription: Fix\n---\nFix $ARGUMENTS now. First: $1"}, kind="command")
        self.c.add_server("admin@x", "admin@x", {"url": self.url, "title": "Fake"})
        e = self.c.resolve_slash("admin@x", "admin@x", "/haiku-helper about rain")
        self.assertEqual(e["kind"], "skill")
        self.assertIn("Count syllables", e["content"])
        e = self.c.resolve_slash("admin@x", "admin@x", "/plug:fix the bug")
        self.assertIn("Fix the bug now. First: the", e["content"])
        e = self.c.resolve_slash("admin@x", "admin@x", "/fake please")
        self.assertEqual(e["kind"], "server")
        e = self.c.resolve_slash("admin@x", "admin@x", "/fake:summarize topic=cats")
        self.assertIn("Summarize cats", e["content"])
        self.assertIsNone(self.c.resolve_slash("admin@x", "admin@x", "/nothing here"))
        self.assertIsNone(self.c.resolve_slash("admin@x", "admin@x", "no slash"))

    def test_expansion_is_kept_per_message(self):
        self.c.install_skill("a@x", {"content": self.SKILL})
        msg = {"id": "m1", "text": "/haiku-helper rain"}
        first = self.c.expand("a@x", None, msg)
        self.c.remove_skill("a@x", "haiku-helper")
        self.assertEqual(self.c.expansion("a@x", msg), first)                 # later turns: same text
        self.assertIsNone(self.c.expansion("a@x", {"id": "m1", "text": "/haiku-helper snow"}))  # edited message


class Helpers(unittest.TestCase):
    def test_frontmatter(self):
        f, body = connectors.frontmatter("---\nname: x\ndescription: >\n  long\n  text\n---\nBody")
        self.assertEqual(f["name"], "x")
        self.assertEqual(f["description"], "long text")
        self.assertEqual(body, "Body")

    def test_model_name_fits(self):
        n = connectors.model_name("server", "t" * 100)
        self.assertLessEqual(len(n), 64)
        self.assertRegex(n, r"^[A-Za-z0-9_-]+$")

    def test_read_only_guess(self):
        self.assertTrue(connectors.is_read_only({"name": "search_issues"}))
        self.assertTrue(connectors.is_read_only({"name": "getUser"}))
        self.assertFalse(connectors.is_read_only({"name": "create_issue"}))
        self.assertFalse(connectors.is_read_only({"name": "get_and_delete", "annotations": {"destructiveHint": True}}))

    def test_public_origin(self):
        class H:
            def __init__(self, **h):
                self.headers = h
        self.assertEqual(connectors.public_origin(H(Host="127.0.0.1:8090"), {}), "http://127.0.0.1:8090")
        self.assertEqual(connectors.public_origin(H(Host="chat.example.com", **{"Cf-Visitor": '{"scheme":"https"}'}), {}),
                         "https://chat.example.com")
        self.assertEqual(connectors.public_origin(H(Host="x"), {"public_url": "https://a.b/"}), "https://a.b")
        with self.assertRaises(connectors.ConnectorError):
            connectors.public_origin(H(Host="evil.com/x?"), {})

    def test_oauth_start_uses_pkce_and_resource(self):
        url, verifier = mcp_oauth.start({"authorization_endpoint": "https://as/authorize", "resource": "https://r/mcp",
                                         "scope": "read"}, {"client_id": "c", "redirect_uri": "https://app/cb"}, "st")
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("resource=https%3A%2F%2Fr%2Fmcp", url)
        self.assertIn("state=st", url)
        self.assertGreater(len(verifier), 40)


if __name__ == "__main__":
    unittest.main()
