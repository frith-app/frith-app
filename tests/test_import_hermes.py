"""The Hermes Agent reader on fixtures built from hermes-agent's own schema (tests/hermes_fixture.py):
compression chains merged, tool calls folded into steps, undone rows as earlier versions, bundled
skills skipped, secrets never read, and the session export and older schemas understood."""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermes_fixture as hf  # noqa: E402
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.importers import import_hermes as ih  # noqa: E402
from shiel.importers import importer  # noqa: E402


class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.home = hf.make_home(os.path.join(cls.dir, "home"))
        cls.b = ih.read(cls.home)
        cls.chats = {c["id"]: c for c in cls.b["chats"]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def test_compression_chain_is_one_chat(self):
        c = self.chats["s1"]
        self.assertEqual(c["ids"], ["s1", "s2"])
        self.assertNotIn("s2", self.chats)
        texts = [m.get("text") or m.get("content") for m in c["messages"]]
        self.assertFalse(any("Summary of the earlier" in t for t in texts), "the model's summary row is left out")
        self.assertEqual(sum(1 for t in texts if t.startswith("Yes, Pena Palace")), 1, "the kept tail isn't repeated")
        self.assertEqual(c["messages"][-2]["text"], "What will the weather be like?")
        self.assertEqual(c["title"], "Trip to Lisbon")
        self.assertEqual(c["created"], int(hf.T0 * 1000))

    def test_tool_calls_folded_into_steps(self):
        last = self.chats["s1"]["messages"][-1]
        self.assertEqual(last["role"], "assistant")
        self.assertEqual(last["content"], "Let me check.\n\nExpect sunny days around 22°C. Pack a light jacket for the evenings.")
        self.assertEqual(last["reasoning"], "Search result says 22C.")
        steps = last["steps"]
        self.assertEqual([(s["name"], s["ok"]) for s in steps], [("web_search", True), ("terminal", False)])
        self.assertEqual(steps[0]["args"], {"query": "Lisbon weather May"})
        self.assertIn("22C", steps[0]["output"])

    def test_undone_rows_become_earlier_versions_and_archived_rows_show(self):
        msgs = self.chats["s3"]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user", "assistant"])
        self.assertEqual(msgs[0]["text"], "How long should sourdough proof?", "compaction-archived rows are shown")
        retry = msgs[2]
        self.assertEqual(len(retry["alts"]), 1)
        self.assertEqual(retry["alts"][0]["tail"][0]["content"], "Old answer: about 8 hours.")
        self.assertEqual(msgs[3]["content"], "12 to 16 hours in the fridge works well.")
        self.assertTrue(self.chats["s3"]["pinned"])

    def test_branch_helper_empty(self):
        self.assertEqual(self.chats["s4"]["title"], "Sourdough (branch)")
        self.assertEqual(self.chats["s4"]["branch_of"], "s3")
        self.assertNotIn("s5", self.chats)
        self.assertNotIn("s7", self.chats)
        names = " ".join(s["name"] for s in self.b["skipped"])
        self.assertIn("helper run", names)
        self.assertIn("empty session", names)

    def test_picture_becomes_attachment(self):
        u = self.chats["s6"]["messages"][0]
        self.assertEqual(u["text"], "What is in this picture?")
        self.assertEqual(self.b["attachments"][u["files"][0]]["data"], hf.PNG)

    def test_profiles_memories(self):
        self.assertEqual([p["id"] for p in self.b["profiles"]], ["default", "coder"])
        self.assertEqual(self.chats["c1"]["profile"], "coder")
        texts = [m["text"] for m in self.b["memories"]]
        self.assertIn("User's name is Sam", texts)
        self.assertIn(hf.LONG_NOTE, texts)
        self.assertIn("Codes in Rust", texts)

    def test_skills_bundled_skipped_hub_flagged_code_left_out(self):
        k = {s["name"]: s for s in self.b["skills"]}
        self.assertEqual(sorted(k), ["hub-skill", "my-notes"])
        self.assertEqual(k["hub-skill"]["hub"]["identifier"], "someone/skills/hub-skill")
        self.assertNotIn("hub", k["my-notes"])
        self.assertEqual(list(k["my-notes"]["files"]), ["references/guide.md"])
        names = " ".join(s["name"] for s in self.b["skipped"])
        self.assertIn("built-in Hermes skill", names)
        self.assertIn("scripts/run.py", names)

    def test_servers_without_secrets_and_other_things_listed(self):
        dump = json.dumps(self.b, default=str)
        self.assertNotIn(hf.SECRET, dump)
        self.assertNotIn(hf.HEADER_SECRET, dump)
        s = {x["name"]: x for x in self.b["servers"]}
        self.assertEqual(s["github"]["needs"], ["GITHUB_PERSONAL_ACCESS_TOKEN"])
        self.assertEqual(s["github"]["args"], ["-y", "@modelcontextprotocol/server-github"])
        self.assertEqual(s["tracker"]["needs"], ["Authorization"])
        self.assertEqual(s["tracker"]["transport"], "sse")
        self.assertTrue(s["notion"]["oauth"])
        kinds = {x["kind"] for x in self.b["skipped"]}
        self.assertTrue({"scheduled", "command", "profile"} <= kinds)
        self.assertIn("Morning summary", " ".join(x["name"] for x in self.b["skipped"]))

    def test_zip_through_the_core(self):
        z = hf.make_zip(os.path.join(self.dir, "h.zip"), self.home)
        out = os.path.join(self.dir, "unz")
        st = importer.unpack(z, out, ih.wanted)
        self.assertTrue(os.path.isfile(os.path.join(out, ".hermes", "state.db")))
        self.assertGreater(st["files"], 5)
        b = ih.read(out)
        self.assertEqual(sorted(c["id"] for c in b["chats"]), sorted(self.chats))


class OtherShapes(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_sessions_export_jsonl(self):
        d = os.path.join(self.dir, "u")
        os.makedirs(d)
        hf.export_jsonl(os.path.join(d, "sessions.jsonl"))
        b = ih.read(d)
        self.assertEqual([c["title"] for c in b["chats"]], ["Exported chat", "Second chat question"])
        self.assertEqual(b["chats"][0]["messages"][1]["reasoning"], "Greet back.")

    def test_older_schema_without_newer_columns(self):
        d = os.path.join(self.dir, "old")
        os.makedirs(d)
        hf.make_state_db(os.path.join(d, "state.db"),
                         drop_columns=("active", "compacted", "_compressed_summary", "message_uid", "display_kind",
                                       "reasoning_content", "pinned", "archived", "hidden"))
        b = ih.read(d)
        self.assertIn("s1", {c["id"] for c in b["chats"]})

    def test_not_hermes(self):
        d = os.path.join(self.dir, "x")
        os.makedirs(d)
        open(os.path.join(d, "readme.txt"), "w").close()
        with self.assertRaises(importer.ImportProblem):
            ih.read(d)

    def test_yaml_subset(self):
        text = ("a: 1\nmcp_servers:\n  one:\n    command: uvx  # run\n    args: [\"x\", 'y, z']\n    env: {K: v}\n"
                "  two:\n    url: \"https://h/mcp\"\n    list:\n    - a\n    - b: 2\n      c: 3\n  three: {}\nnext: x\n")
        s = ih.yaml_section(text, "mcp_servers")
        self.assertEqual(s["one"], {"command": "uvx", "args": ["x", "y, z"], "env": {"K": "v"}})
        self.assertEqual(s["two"], {"url": "https://h/mcp", "list": ["a", {"b": 2, "c": 3}]})
        self.assertEqual(s["three"], {})
        self.assertEqual(ih.yaml_section("mcp_servers: {}\n", "mcp_servers"), {})
        self.assertIsNone(ih.yaml_section("other: 1\n", "mcp_servers"))


if __name__ == "__main__":
    unittest.main()
