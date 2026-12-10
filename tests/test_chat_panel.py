"""GET /api/chat-context: what is loaded into a chat's model context (the chat-mode session panel).
Run:  venv/bin/python -m unittest discover tests"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.mcp import connectors  # noqa: E402
from shiel.chat import profiles  # noqa: E402
import server  # noqa: E402
from shiel.chat import store  # noqa: E402
from shiel.ops import telemetry as _telemetry  # noqa: E402

EMAIL, OTHER = "me@x", "you@x"
SKILL = "---\nname: Haiku Helper\ndescription: Write haiku.\n---\nCount syllables 5-7-5."
KEYS = {"chat", "profile", "settings", "memories", "knowledge", "skills", "usage", "breakdown", "tools", "connectors",
        "compact", "auto_compact_at"}


class ChatPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(self.dir)
        self.tele = _telemetry.Telemetry(os.path.join(self.dir, "t.db"))
        self.conn = connectors.Connectors(self.st, self.dir, {}, lambda e: False)
        self.owner = store.owner_key(EMAIL)
        self.window = 8192
        for p in (mock.patch.object(server, "STORE", self.st), mock.patch.object(server, "CONN", self.conn),
                  mock.patch.object(server, "TELE", self.tele),
                  mock.patch.object(server, "upstream_json",
                                    lambda path, **k: (200, {"default_generation_settings": {"n_ctx": self.window}})),
                  mock.patch.dict(server._ctx_window, {"at": 0.0, "value": None})):
            p.start()
            self.addCleanup(p.stop)

    def get(self, query="", email=EMAIL):
        with mock.patch.object(server.Handler, "_authorize", lambda self: (True, email)):
            c = http.client.HTTPConnection(*self.httpd.server_address)
            c.request("GET", "/api/chat-context" + query)
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"null")

    def set_profile(self, pid="normal", **patch):
        s = server.ensure_settings(self.owner)
        ps = [dict(p, **patch) if p["id"] == pid else p for p in s["profiles"]]
        self.st.put_settings(self.owner, {"profiles": ps})

    def save_chat(self, cid="chat0001", messages=None, **extra):
        self.st.put_chat(self.owner, {"id": cid, "title": "t", "messages": messages or [], **extra}, None)
        return cid

    def doc(self, name, text):
        return self.st.save_file(self.owner, name, "text/plain", "document", text.encode(), text=text)["id"]

    # ---- shape
    def test_shape_has_every_field(self):
        self.set_profile(about="I like tea.", instructions="Be brief.", notes="n" * 10)
        self.save_chat(messages=[{"id": "u1", "role": "user", "text": "hi"},
                                 {"id": "a1", "role": "assistant", "content": "yo"}])
        st, b = self.get("?chat=chat0001")
        self.assertEqual(st, 200)
        self.assertEqual(set(b), KEYS)
        self.assertEqual(b["chat"], "chat0001")
        self.assertEqual(b["profile"], {"id": "normal", "name": "Normal", "unfiltered": False, "about_chars": 11,
                                        "instructions_chars": 9, "notes_chars": 10, "has_instructions": True})
        self.assertEqual(set(b["settings"]), {"model", "thinking", "mode", "web", "memory", "review", "reply_font"})
        # a new account uses simple controls: Answers (Balanced), no thinking level
        self.assertEqual((b["settings"]["mode"], b["settings"]["thinking"]), ("balanced", None))
        self.assertEqual(b["settings"]["model"], server.CFG["model_name"])
        self.assertIs(b["settings"]["memory"], True)
        self.assertEqual(set(b["memories"]), {"enabled", "count", "chars", "items", "frozen_at", "stale"})
        self.assertEqual(b["memories"]["frozen_at"], None)
        self.assertEqual(b["knowledge"], [])
        # the built-in skill ships with the app, so every new chat lists it
        self.assertEqual(b["skills"], [{"name": "create-image", "kind": "skill"}])
        self.assertEqual(b["usage"], {"calls": 0, "prompt": 0, "cached": 0, "completion": 0, "last_prompt": 0,
                                      "context_window": 8192, "context_pct": 0.0})

    def test_new_chat_uses_requested_or_active_profile(self):
        st, b = self.get("")
        self.assertEqual((st, b["chat"], b["profile"]["id"]), (200, None, "normal"))
        st, b = self.get("?profile=unfiltered")
        self.assertEqual((st, b["chat"], b["profile"]["id"], b["profile"]["unfiltered"]), (200, None, "unfiltered", True))

    def test_unknown_and_foreign_chat_404(self):
        self.save_chat("chat0001")
        st, b = self.get("?chat=nosuchchat")
        self.assertEqual(st, 404)
        self.assertIn("error", b)
        st, b = self.get("?chat=chat0001", email=OTHER)   # exists, but belongs to another account
        self.assertEqual(st, 404)

    # ---- memories
    def test_memories_capped_to_50_newest_and_cut(self):
        for i in range(60):
            self.st.add_memory(self.owner, "normal", f"note {i} " + "x" * 290)
        st, b = self.get()
        m = b["memories"]
        self.assertEqual((m["enabled"], m["count"]), (True, 60))
        self.assertEqual(len(m["items"]), 50)
        self.assertIn("note 59 ", m["items"][0]["text"])
        self.assertIn("note 10 ", m["items"][-1]["text"])
        self.assertTrue(all(len(i["text"]) <= 300 and isinstance(i["at"], float) for i in m["items"]))
        self.assertEqual(m["chars"], sum(len(x["text"]) for x in self.st.list_memories(self.owner, "normal")))

    def test_memory_off_lists_nothing(self):
        self.st.add_memory(self.owner, "normal", "likes tea")
        self.set_profile(memory=False)
        _, b = self.get()
        self.assertEqual((b["memories"]["enabled"], b["memories"]["count"], b["memories"]["items"]), (False, 0, []))

    def test_frozen_memory_and_stale_without_mutating_chat(self):
        self.st.add_memory(self.owner, "normal", "likes tea")
        self.save_chat()
        prof = profiles.get(server.ensure_settings(self.owner), "normal")
        self.st.update_chat(self.owner, "chat0001", lambda d: server.chat_context(self.owner, d, prof))   # the first turn
        frozen = self.st.get_chat(self.owner, "chat0001")["ctx"]
        _, b = self.get("?chat=chat0001")
        self.assertEqual((b["memories"]["frozen_at"], b["memories"]["stale"]), (frozen["at"], False))
        self.assertEqual([i["text"] for i in b["memories"]["items"]], ["likes tea"])
        self.st.add_memory(self.owner, "normal", "owns a cat")      # a later change: the chat keeps the old set
        _, b = self.get("?chat=chat0001")
        self.assertTrue(b["memories"]["stale"])
        self.assertEqual([i["text"] for i in b["memories"]["items"]], ["likes tea"])
        self.assertEqual(self.st.get_chat(self.owner, "chat0001")["ctx"], frozen)   # read-only

    def test_unsaved_ctx_is_not_frozen_by_reading(self):
        self.save_chat()
        self.get("?chat=chat0001")
        self.assertNotIn("ctx", self.st.get_chat(self.owner, "chat0001"))

    # ---- knowledge and skills
    def test_knowledge_profile_and_chat_documents(self):
        small, big = self.doc("small.txt", "s" * 1000), self.doc("big.txt", "b" * (server.PROFILE_DOC_CHARS + 500))
        self.set_profile(files=[{"id": small, "name": "small.txt", "kind": "document"},
                                {"id": big, "name": "big.txt", "kind": "document"}])
        attached = self.doc("mine.txt", "m" * (server.DOC_INLINE_CHARS + 1))
        self.save_chat(messages=[{"id": "u1", "role": "user", "text": "see", "files": [
            {"id": attached, "name": "mine.txt", "kind": "document"}, {"id": "img", "name": "p.png", "kind": "image"}]}])
        _, b = self.get("?chat=chat0001")
        k = b["knowledge"]
        self.assertEqual([(d["name"], d["source"]) for d in k],
                         [("small.txt", "profile"), ("big.txt", "profile"), ("mine.txt", "chat")])
        self.assertEqual((k[0]["chars"], k[0]["shown_chars"], k[0]["truncated"]), (1000, 1000, False))
        self.assertEqual((k[1]["shown_chars"], k[1]["truncated"]), (server.DOC_HEAD_CHARS, True))   # over the budget left
        self.assertEqual((k[2]["chars"], k[2]["shown_chars"], k[2]["truncated"]),
                         (server.DOC_INLINE_CHARS + 1, server.DOC_HEAD_CHARS, True))
        # the same numbers the prompt builder uses
        prompt = server.knowledge_prompt(self.owner, profiles.get(server.ensure_settings(self.owner), "normal"))
        self.assertIn(f'chars="{k[1]["chars"]}"', prompt)
        self.assertIn(f"Showing characters 0–{k[1]['shown_chars']} of", prompt)

    def test_skills_listed_from_connectors(self):
        self.conn._save_skill(self.owner, {"id": "k1", "kind": "skill", "name": "Haiku Helper", "enabled": True,
                                           "description": "Write haiku."})
        self.save_chat()
        _, b = self.get("?chat=chat0001")
        self.assertEqual(b["skills"], [{"name": "create-image", "kind": "skill"},   # the app's built-in
                                       {"name": "Haiku Helper", "kind": "skill"}])

    def test_loaded_skills_parser_reads_apps_and_skills(self):
        text = ("\n\nConnected apps (MCP servers the user added): Linear (mcp__abc__…), Notion, Inc (mcp__def__…). "
                "Use their tools when a request involves those apps.\n\nSkills the user installed (x)\n"
                "- Haiku Helper: Write haiku.\n- Other: thing")
        self.assertEqual(server._loaded_skills(text), [
            {"name": "Linear", "kind": "app"}, {"name": "Notion, Inc", "kind": "app"},
            {"name": "Haiku Helper", "kind": "skill"}, {"name": "Other", "kind": "skill"}])
        self.assertEqual(server._loaded_skills(""), [])

    # ---- usage
    def test_usage_sums_the_chats_jobs_only(self):
        self.save_chat(messages=[
            {"id": "u1", "role": "user", "text": "a"}, {"id": "a1", "role": "assistant", "content": "x", "jobId": "job-aaaa1111"},
            {"id": "u2", "role": "user", "text": "b"}, {"id": "a2", "role": "assistant", "content": "y", "jobId": "job-bbbb2222"}])
        self.tele.usage(self.owner, "chat", "m", 100, 40, 10, ref="job-aaaa1111")
        self.tele.usage(self.owner, "chat", "m", 120, 100, 20, ref="job-aaaa1111")
        self.tele.usage(self.owner, "chat", "m", 300, 200, 30, ref="job-bbbb2222")
        self.tele.usage(self.owner, "chat", "m", 999, 0, 99, ref="job-other999")        # another chat
        self.tele.usage(self.owner, "title", "m", 50, 0, 5, ref="job-aaaa1111")         # not a chat round
        self.tele.usage(store.owner_key(OTHER), "chat", "m", 777, 0, 7, ref="job-aaaa1111")   # another account
        self.tele.flush()
        _, b = self.get("?chat=chat0001")
        self.assertEqual({k: b["usage"][k] for k in ("prompt", "cached", "completion", "calls", "last_prompt")},
                         {"prompt": 520, "cached": 340, "completion": 60, "calls": 3, "last_prompt": 300})
        self.assertEqual((b["usage"]["context_window"], b["usage"]["context_pct"]), (8192, 3.7))

    # ---- breakdown, tools, connectors
    def cats(self, b):
        return {c["key"]: c["tokens"] for c in b["breakdown"]["categories"]}

    def test_breakdown_new_chat_is_uncalibrated_and_ordered(self):
        self.set_profile(about="I like tea.", instructions="Be brief.")
        self.st.add_memory(self.owner, "normal", "likes tea")
        self.conn._save_skill(self.owner, {"id": "k1", "kind": "skill", "name": "Haiku Helper", "enabled": True,
                                           "description": "Write haiku."})
        st, b = self.get("")
        self.assertEqual((st, b["tools"], b["connectors"]), (200, [], []))
        bd = b["breakdown"]
        self.assertEqual((bd["estimated"], bd["size"], bd["calibrated"]), (True, 8192, False))
        order = [k for k, _ in server.BREAKDOWN_LABELS]
        keys = [c["key"] for c in bd["categories"]]
        self.assertEqual(keys, [k for k in order if k in keys])
        for k in ("system", "tools", "instructions", "memory", "skills"):
            self.assertIn(k, keys)
        for k in ("knowledge", "messages", "tool_results"):
            self.assertNotIn(k, keys)
        self.assertEqual(bd["used"], sum(c["tokens"] for c in bd["categories"]))
        self.assertTrue(all(isinstance(c["label"], str) and c["tokens"] > 0 for c in bd["categories"]))

    def test_breakdown_counts_messages_documents_and_images(self):
        doc = self.doc("a.txt", "d" * 3600)
        img = self.st.save_file(self.owner, "p.jpg", "image/jpeg", "image", b"\xff\xd8jpeg")["id"]
        self.save_chat(messages=[
            {"id": "u1", "role": "user", "text": "u" * 360, "files": [
                {"id": doc, "name": "a.txt", "kind": "document"}, {"id": img, "name": "p.jpg", "kind": "image"}]},
            {"id": "a1", "role": "assistant", "content": "c" * 360, "reasoning": "r" * 360}])
        _, b = self.get("?chat=chat0001")
        c = self.cats(b)
        self.assertGreaterEqual(c["knowledge"], 1000)                       # 3600 chars of document, plus tags
        self.assertGreaterEqual(c["messages"], 700 + 300)                   # an image, 360+360+360 chars, stamps
        self.assertNotIn("tool_results", c)
        self.assertEqual(b["breakdown"]["used"], sum(c.values()))

    def test_breakdown_calibrates_to_last_prompt(self):
        self.save_chat(messages=[{"id": "u1", "role": "user", "text": "hi " * 200},
                                 {"id": "a1", "role": "assistant", "content": "yo " * 300, "jobId": "job-aaaa1111"}])
        _, raw = self.get("?chat=chat0001")
        self.assertFalse(raw["breakdown"]["calibrated"])
        self.tele.usage(self.owner, "chat", "m", 4321, 0, 10, ref="job-aaaa1111")
        self.tele.flush()
        _, b = self.get("?chat=chat0001")
        bd = b["breakdown"]
        self.assertEqual((bd["calibrated"], bd["used"], bd["size"]), (True, 4321, 8192))
        self.assertEqual(sum(c["tokens"] for c in bd["categories"]), 4321)
        # the ratios of the estimate are kept
        r0, r1 = self.cats(raw), self.cats(b)
        self.assertAlmostEqual(r1["messages"] / r1["system"], r0["messages"] / r0["system"], delta=0.05)

    def test_breakdown_does_not_freeze_or_change_ctx(self):
        self.st.add_memory(self.owner, "normal", "likes tea")
        self.save_chat()
        self.get("?chat=chat0001")
        self.assertNotIn("ctx", self.st.get_chat(self.owner, "chat0001"))
        prof = profiles.get(server.ensure_settings(self.owner), "normal")
        self.st.update_chat(self.owner, "chat0001", lambda d: server.chat_context(self.owner, d, prof))
        frozen = self.st.get_chat(self.owner, "chat0001")["ctx"]
        self.st.add_memory(self.owner, "normal", "owns a cat " + "x" * 400)
        _, b = self.get("?chat=chat0001")
        self.assertEqual(self.st.get_chat(self.owner, "chat0001")["ctx"], frozen)
        _, fresh = self.get("")
        self.assertGreater(self.cats(fresh)["memory"], self.cats(b)["memory"])   # the chat still has the old block

    def test_breakdown_tools_follow_web_and_memory(self):
        _, on = self.get("")
        self.set_profile(memory=False)
        s = server.ensure_settings(self.owner)
        self.st.put_settings(self.owner, {"defaults": {**(s.get("defaults") or {}), "web": False}})
        _, off = self.get("")
        self.assertGreater(self.cats(on)["tools"], self.cats(off).get("tools", 0))   # none left on a machine without image tools

    def test_tools_aggregate_calls_errors_and_tokens(self):
        a = {"id": "a1", "role": "assistant", "content": "ok", "steps": [
            {"id": "s1", "name": "web_search", "args": {"query": "q" * 100}, "ok": True, "summary": "3 results"},
            {"id": "s2", "name": "web_search", "args": {"query": "z"}, "ok": False, "error": "timeout"},
            {"id": "s3", "name": "fetch_url", "args": {"url": "https://x.y/" + "p" * 300}, "ok": True,
             "summary": "5,000 characters"},
            {"id": "s4", "name": "remember", "args": {"text": "likes tea"}, "ok": True, "summary": "likes tea"},
            {"id": "s5", "name": "generate_image", "args": {"prompt": "cat"}, "ok": True}]}
        self.save_chat(messages=[{"id": "u1", "role": "user", "text": "go"}, a])
        _, b = self.get("?chat=chat0001")
        t = {x["name"]: x for x in b["tools"]}
        self.assertEqual((t["web_search"]["calls"], t["web_search"]["errors"], t["web_search"]["kind"]), (2, 1, "builtin"))
        self.assertEqual((t["fetch_url"]["calls"], t["fetch_url"]["errors"]), (1, 0))
        self.assertEqual(t["remember"]["kind"], "memory")
        self.assertEqual(t["generate_image"]["kind"], "image")
        self.assertEqual(t["web_search"]["label"], "Web search")
        self.assertTrue(all(x["connector"] is None for x in b["tools"]))
        self.assertEqual(b["connectors"], [])                              # builtin tools are not connectors
        toks = [x["tokens"] for x in b["tools"]]
        self.assertEqual(toks, sorted(toks, reverse=True))
        self.assertEqual(b["tools"][0]["name"], "fetch_url")               # the biggest call arguments first
        self.assertGreaterEqual(t["fetch_url"]["tokens"], round(300 / 3.6))
        self.assertEqual(set(b["tools"][0]), {"name", "label", "connector", "kind", "calls", "errors", "tokens"})

    def test_tools_capped_to_30(self):
        steps = [{"id": f"s{i}", "name": f"tool_{i}", "args": {"i": i}, "ok": True} for i in range(40)]
        self.save_chat(messages=[{"id": "a1", "role": "assistant", "content": "x", "steps": steps}])
        _, b = self.get("?chat=chat0001")
        self.assertEqual(len(b["tools"]), 30)

    def test_connectors_detected_from_app_and_skill_steps(self):
        a = {"id": "a1", "role": "assistant", "content": "ok", "steps": [
            {"id": "s1", "name": "mcp__linear__create_issue", "args": {"title": "t"}, "ok": True, "app": "Linear",
             "tool": "Create issue", "summary": "done"},
            {"id": "s2", "name": "mcp__linear__list_issues", "args": {}, "ok": False, "app": "Linear",
             "error": "not allowed"},
            {"id": "s3", "name": "call_tool", "args": {"name": "mcp__notion__search", "arguments": {"q": "x"}},
             "ok": True, "app": "Notion"},
            {"id": "s4", "name": "find_tools", "args": {"query": "notion"}, "ok": True},
            {"id": "s5", "name": "use_skill", "args": {"name": "haiku-helper"}, "ok": True, "skill": "Haiku Helper"},
            {"id": "s6", "name": "mcp__other__ping", "args": {}, "ok": True}]}
        self.save_chat(messages=[{"id": "u1", "role": "user", "text": "go"}, a])
        _, b = self.get("?chat=chat0001")
        self.assertEqual(sorted((c["name"], c["kind"], c["calls"], c["tools"]) for c in b["connectors"]),
                         [("Haiku Helper", "skill", 1, 1), ("Linear", "app", 2, 2), ("Notion", "app", 1, 1),
                          ("other", "app", 1, 1)])
        t = {x["name"]: x for x in b["tools"]}
        self.assertEqual((t["mcp__linear__create_issue"]["connector"], t["mcp__linear__create_issue"]["kind"],
                          t["mcp__linear__create_issue"]["label"]), ("Linear", "connector", "Create issue"))
        self.assertEqual(t["mcp__linear__list_issues"]["errors"], 1)
        self.assertEqual(t["mcp__notion__search"]["connector"], "Notion")   # call_tool is shown as the tool it ran
        self.assertIsNone(t["find_tools"]["connector"])
        self.assertEqual(t["use_skill"]["connector"], "Haiku Helper")
        self.assertNotIn("call_tool", t)

    def test_context_window_unknown_when_server_down(self):
        def down(path, **k):
            raise OSError("down")
        with mock.patch.object(server, "upstream_json", down):
            st, b = self.get()
        self.assertEqual(st, 200)
        self.assertEqual((b["usage"]["context_window"], b["usage"]["context_pct"]), (None, None))

    def test_telemetry_usage_by_refs_edge_cases(self):
        self.assertEqual(self.tele.usage_by_refs(self.owner, []),
                         {"calls": 0, "prompt": 0, "cached": 0, "completion": 0, "last_prompt": 0})
        self.assertEqual(self.tele.usage_by_refs(self.owner, ["x'; DROP TABLE usage;--", None])["calls"], 0)


if __name__ == "__main__":
    unittest.main()
