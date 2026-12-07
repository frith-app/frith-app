"""The Open WebUI reader on fixtures built from upstream's table definitions (tests/openwebui_fixture.py):
message trees to versions and branches, both storage layouts, tool calls and reasoning, files with and
without uploads, the trust rules, several people mapped by an admin (and only your own for anyone
else), streaming, re-runs, and that no secret or code is ever read."""
import copy
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.mcp import connectors  # noqa: E402
from shiel.importers import import_openwebui as ow  # noqa: E402
from shiel.importers import importer  # noqa: E402
import openwebui_fixture as fx  # noqa: E402
from shiel.chat import store  # noqa: E402

SAM, KIM, ADMIN = "sam@example.com", "kim@example.com", "admin@example.com"


def fake_ingest(name, mime, data):
    if name.endswith((".md", ".txt")):
        return "document", "text/plain", data, data.decode(), {}
    if name.endswith(".pdf"):
        return "document", "application/pdf", data, "", {}        # a PDF with no text layer
    return "image", "image/jpeg", data, None, {"w": 1, "h": 1}


def chats_of(b):
    return {c["id"]: c for c in b["chats"]}


def strip(x):
    """A chat without what differs between inputs (attachment keys and timestamps of the chat)."""
    x = copy.deepcopy(x)
    for k in ("created", "updated", "user", "folder", "tags"):   # an export knows folders and tags by id only
        x.pop(k, None)
    return json.loads(json.dumps(x).replace("sha256:", "file:"))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def data(self, layout="new", uploads=True):
        return fx.make_data(os.path.join(self.dir, f"data-{layout}-{uploads}"), layout, uploads)

    def export(self, fmt="json", user="u-sam"):
        d = os.path.join(self.dir, f"export-{fmt}-{user}")
        os.makedirs(d, exist_ok=True)
        fx.make_export(os.path.join(d, f"chat-export.{fmt}"), fmt, user)
        return d


class Trees(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.new = ow.read(fx.make_data(os.path.join(cls.tmp, "new"), "new"), {})
        cls.old = ow.read(fx.make_data(os.path.join(cls.tmp, "old"), "old"), {})
        d = os.path.join(cls.tmp, "exp")
        os.makedirs(d)
        fx.make_export(os.path.join(d, "e.json"))
        cls.exp = ow.read(d, {})
        cls.c = chats_of(cls.new)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_main_line_is_the_path_to_the_message_on_screen(self):
        msgs = self.c["c-sourdough"]["messages"]
        self.assertEqual([m["id"] for m in msgs], ["u1", "a2", "u2", "a3"])

    def test_regenerations_and_other_models_are_reply_versions_labelled_by_model(self):
        a2 = self.c["c-sourdough"]["messages"][1]
        self.assertEqual(a2["n"], 2)
        self.assertEqual([(v["n"], v["content"], v["model"]) for v in a2["alts"]],
                         [(1, "Version one: feed the starter.", "Llama 3"), (3, "Qwen's answer about loaves.", "Qwen 2")])
        self.assertEqual(a2["model"], "Llama 3")

    def test_user_edits_keep_their_tails_nested(self):
        u1, _, u2, _ = self.c["c-sourdough"]["messages"]
        self.assertEqual((u1["n"], u1["alts"][0]["n"], u1["alts"][0]["text"]), (1, 2, "How do I bake any bread?"))
        self.assertEqual([m["content"] for m in u1["alts"][0]["tail"]], ["Flour, water, yeast."])
        alt = u2["alts"][0]
        self.assertEqual((u2["n"], alt["n"], alt["text"]), (2, 1, "And spelt?"))
        tail = alt["tail"]
        self.assertEqual([m["id"] for m in tail], ["a4", "u5b", "a5b"], "the version shows its latest replies")
        self.assertEqual(tail[1]["alts"][0]["text"], "Thanks")
        self.assertEqual(tail[1]["alts"][0]["tail"][0]["content"], "You're welcome.")

    def test_a_continued_reply_version_becomes_a_branch_chat(self):
        br = self.c["c-sourdough/branch/a6"]
        self.assertEqual(br["branch_of"], "c-sourdough")
        self.assertEqual(br["title"], "Sourdough (branch)")
        self.assertEqual([m["id"] for m in br["messages"]], ["u1", "a1", "u3", "a6"])
        self.assertFalse(any(m.get("alts") for m in br["messages"]), "versions live in the main chat only")

    def test_broken_trees_read_as_far_as_they_go_and_reported(self):
        msgs = self.c["c-broken"]["messages"]
        self.assertEqual([m["id"] for m in msgs], ["o1", "o2"], "the loop on screen falls back to the latest reply")
        self.assertEqual(msgs[0]["alts"][0]["text"], "Hello")
        names = [s["name"] for s in self.new["skipped"]]
        self.assertIn("2 messages that lost their place", names)
        self.assertTrue(any("pointed at an earlier message" in w for w in self.new["warnings"]))

    def test_trees_with_no_start_or_odd_parents_dont_crash(self):
        ps = ow._Pass(type("S", (), {"bundle": {}, "static_skipped": [], "static_warnings": []})())
        src = type("S", (), {"limits": {}})()
        loop = {"a": {"role": "user", "parentId": "b", "content": "A"}, "b": {"role": "assistant", "parentId": "a"}}
        self.assertEqual(list(ow.Tree(src, {}, loop, "a", None, ps).chats({"id": "x", "title": "t"}))[0]["messages"], [])
        self_parent = {"a": {"role": "user", "parentId": "a", "content": "A", "childrenIds": ["a", "zz"]}}
        out = list(ow.Tree(src, {}, self_parent, None, None, ps).chats({"id": "x", "title": "t"}))
        self.assertEqual([m["text"] for m in out[0]["messages"]], ["A"])
        ps.publish()

    def test_both_layouts_and_the_export_read_the_same(self):
        old = chats_of(self.old)
        exp = chats_of(self.exp)
        for cid in ("c-sourdough", "c-sourdough/branch/a6", "c-tools", "c-broken", "c-pinned"):
            self.assertEqual(strip(self.c[cid]), strip(old[cid]), cid)
            self.assertEqual(strip(self.c[cid]), strip(exp[cid]), cid)

    def test_tool_calls_and_reasoning_never_left_in_the_text(self):
        a3 = self.c["c-sourdough"]["messages"][3]
        self.assertEqual(a3["content"], "Rye ferments faster.")
        self.assertEqual(a3["reasoning"], "Rye has less gluten.")
        st = a3["steps"][0]
        self.assertEqual((st["name"], st["args"], st["ok"]), ("web_search", {"query": "rye bread"}, True))
        self.assertTrue(st["output"].startswith("Rye guide"))
        web = next(s for s in a3["steps"] if s.get("sources"))
        self.assertEqual(web["sources"], [{"title": "Rye guide", "url": "https://rye.example.org/guide"}])
        self.assertIn("handbook.md", a3["steps"][-1]["output"])
        a2 = self.c["c-sourdough"]["messages"][1]
        self.assertEqual(a2["reasoning"], "The user wants a recipe.\nKeep it short.")
        self.assertNotIn("details", a2["content"])
        r1, r2 = self.c["c-tools"]["messages"][1], self.c["c-tools"]["messages"][3]
        self.assertEqual((r1["content"], r1["reasoning"]), ("It's 12C and raining.", "Look up Leeds."))
        self.assertEqual([(s["name"], s["args"], s["output"], s["ok"]) for s in r1["steps"]],
                         [("get_weather", {"city": "Leeds"}, "12C, rain", True)])
        self.assertEqual((r2["content"], r2["steps"][0]["name"], r2["steps"][0]["args"]["code"]),
                         ("It's 4.", "code_interpreter", "print(2 + 2)"))

    def test_parse_helpers_on_odd_input(self):
        text, why, steps = ow.parse_content('<details type="tool_calls" done="false" id="c" name="x" arguments="&quot;{}&quot;">\n'
                                            '<summary>Executing...</summary>\n</details>\nDone <thinking>hmm</thinking>'
                                            '<details type="web_thing">keep me</details>')
        self.assertEqual(steps, [{"id": "c", "name": "x", "args": {}}])
        self.assertEqual(why, "hmm")
        self.assertIn("keep me", text, "a block of a kind it doesn't know is kept")
        _, _, steps = ow.parse_output([{"type": "function_call_output", "call_id": "z", "output": "Error: boom"}, None,
                                       {"type": "web_search_call", "id": "w", "action": {"query": "q"}}])
        self.assertEqual([(s["name"], s.get("ok")) for s in steps], [("tool", False), ("web_search", None)])

    def test_pinned_archived_folder_and_tags(self):
        c = self.c["c-pinned"]
        self.assertEqual((c["pinned"], c["archived"], c["folder"], c["tags"]), (True, True, "Baking", ["Work"]))
        self.assertEqual(chats_of(self.exp)["c-pinned"]["folder"], "fold1", "an export knows only the folder's id")


class Files(Base):
    def test_files_from_the_data_folder_with_their_text(self):
        b = ow.read(self.data("new"), {})
        fu = chats_of(b)["c-files"]["messages"][0]
        att = b["attachments"]
        self.assertEqual([att[k]["name"] for k in fu["files"]], ["report.pdf", "image.png", "notes.docx.txt"])
        with open(att["file:f-report"]["text_path"]) as f:
            self.assertEqual(f.read(), "Report text: sales rose 4%.")
        self.assertIn("gone.xlsx was attached in Open WebUI; it wasn't brought over", fu["text"])
        self.assertIn("Knowledge collection attached in Open WebUI: Team handbook", fu["text"])
        names = [s["name"] for s in b["skipped"]]
        self.assertIn("2 attached files (gone.xlsx, holidays.pdf)", names)
        kn = chats_of(b)["knowledge:k1"]
        self.assertEqual(kn["title"], "Knowledge: Team handbook")
        self.assertEqual([att[k]["name"] for k in kn["messages"][0]["files"]], ["handbook.md"])
        self.assertIn("holidays.pdf", kn["messages"][0]["text"])

    def test_without_uploads_or_from_an_export_files_are_listed(self):
        b = ow.read(self.data("new", uploads=False), {})
        self.assertTrue(any("no uploads folder" in w for w in b["warnings"]))
        fu = chats_of(b)["c-files"]["messages"][0]
        self.assertEqual([b["attachments"][k]["name"] for k in fu["files"]], ["report.pdf.txt", "image.png",
                                                                           "notes.docx.txt"])
        e = ow.read(self.export(), {})
        fu = chats_of(e)["c-files"]["messages"][0]
        self.assertEqual([e["attachments"][k]["name"] for k in fu["files"]], ["image.png"], "an image inside the chat comes")
        self.assertIn("report.pdf was attached", fu["text"])
        self.assertIn("3 attached files (report.pdf, notes.docx, gone.xlsx)", [s["name"] for s in e["skipped"]])

    def test_imported_file_uses_open_webui_text_when_shiel_finds_none(self):
        st = store.Store(os.path.join(self.dir, "shiel"))
        importer.Writer(st, None, SAM, SAM, ingest=fake_ingest, can_map=False).run(ow.read(self.data("new"), {}), write=True)
        doc = st.get_chat(SAM, importer.chat_id_for("openwebui", "c-files"))
        pdf = doc["messages"][0]["files"][0]
        self.assertEqual((pdf["name"], pdf["chars"]), ("report.pdf", len("Report text: sales rose 4%.")))


class Trust(Base):
    def test_no_secret_or_code_is_read(self):
        reads = []
        real = ow.open_sqlite

        def watched(path):
            con = real(path)

            def auth(action, table, column, *_):
                if action == sqlite3.SQLITE_READ:
                    reads.append((table, column))
                return sqlite3.SQLITE_OK
            con.set_authorizer(auth)
            return con
        ow.open_sqlite = watched
        self.addCleanup(setattr, ow, "open_sqlite", real)
        for layout in ("old", "new"):
            b = ow.read(self.data(layout), {})
            dump = json.dumps({**b, "chats": list(b["chats"])}, default=str)
            for s in fx.SECRETS:
                self.assertNotIn(s, dump, f"{layout}: {s}")
        touched = {t for t, _ in reads}
        self.assertFalse(touched & {"auth", "api_key", "oauth_session"})
        self.assertLessEqual({c for t, c in reads if t == "user"}, {"id", "email", "name", "role"})
        self.assertLessEqual({c for t, c in reads if t in ("tool", "function")}, {"name", "type"})
        self.assertLessEqual({c for t, c in reads if t == "model"}, {"id", "name", "base_model_id", "params", "meta"})
        self.assertLessEqual({c for t, c in reads if t == "config"}, {"key", "value", "data", "id"})

    def test_notes_commands_skills_wait_servers_off_code_listed(self):
        st = store.Store(os.path.join(self.dir, "shiel"))
        cx = connectors.Connectors(st, os.path.join(self.dir, "shiel"), {}, lambda e: e == ADMIN)
        st.approvers["skill"] = importer.approve_skill(cx)
        rep = importer.Writer(st, cx, SAM, SAM, ingest=fake_ingest, can_map=False).run(ow.read(self.data("new"), {}), write=True)
        props = st.list_proposals(SAM)
        kinds = sorted((p["kind"], p["payload"].get("skill_kind")) for p in props)
        self.assertEqual(kinds, [("memory", None), ("skill", "command"), ("skill", "skill")])
        cmd = next(p for p in props if p["payload"].get("skill_kind") == "command")
        self.assertEqual(cmd["payload"]["body"], "Summarize {{CLIPBOARD}} in three lines.")
        self.assertEqual([s for s in cx._skills(SAM) if not s.get("builtin")], [], "nothing is installed before an OK")
        srv = cx._servers(SAM)
        self.assertEqual(len(srv), 1)
        self.assertFalse(srv[0]["enabled"])
        self.assertEqual(srv[0]["needs"], ["Authorization", "X-Team"])
        names = " | ".join(s["name"] for s in rep["skipped"])
        for what in ("OpenAPI tool server (Weather API)", "1 tool (Weather tool)", "1 function (filter)", "Model “Baker”"):
            self.assertIn(what, names)
        for root, _, files in os.walk(os.path.join(self.dir, "shiel")):
            for fn in files:
                with open(os.path.join(root, fn), "rb") as f:
                    blob = f.read()
                for s in fx.SECRETS:
                    self.assertNotIn(s.encode(), blob, f"{fn}: {s}")


class People(Base):
    def setUp(self):
        super().setUp()
        self.st = store.Store(os.path.join(self.dir, "shiel"))
        self.cx = connectors.Connectors(self.st, os.path.join(self.dir, "shiel"), {}, lambda e: e == ADMIN)

    def w(self, email, admin, **kw):
        return importer.Writer(self.st, self.cx, store.owner_key(email), email, ingest=fake_ingest, can_map=admin, **kw)

    def titles(self, who):
        return sorted(c["title"] for c in self.st.list_chats(who))

    def test_admin_maps_people_and_unmapped_are_skipped(self):
        b = ow.read(self.data("new"), {})
        self.assertEqual([u["email"] for u in b["users"]], [ADMIN, SAM, KIM], "only people with something to import")
        accounts = {"u-sam": SAM, "u-kim": "kim@shiel.example"}      # the admin left their own row empty
        pre = self.w(ADMIN, True, accounts=accounts).run(b, write=False)
        rep = self.w(ADMIN, True, accounts=accounts).run(b, write=True)
        self.assertEqual(pre["counts"], rep["counts"])
        self.assertEqual(self.titles("kim@shiel.example"), ["Kim's plan"])
        self.assertIn("Sourdough", self.titles(SAM))
        self.assertEqual(self.titles(ADMIN), [])
        skipped = [i for i in rep["items"]["chats"] if i["status"] == "skipped"]
        self.assertEqual([i["name"] for i in skipped], ["Admin notes"])
        self.assertEqual(skipped[0]["reason"], "No Shiel account was chosen for this person.")
        self.assertEqual([p["payload"]["text"] for p in self.st.list_proposals("kim@shiel.example")], ["Kim likes tea"])

    def test_someone_else_brings_in_only_their_own_from_any_input(self):
        for root in (self.data("new"), self.data("old")):
            rep = self.w(SAM, False).run(ow.read(root, {}), write=True)
            self.assertNotIn("Kim's plan", self.titles(SAM))
            self.assertNotIn("Admin notes", self.titles(SAM))
            self.assertIn("Sourdough", self.titles(SAM))
            self.assertEqual(self.st.list_chats(KIM), [])
            self.assertTrue(any("Only an admin" in (i.get("reason") or "") for i in rep["items"]["chats"]))
            self.assertEqual([p["payload"]["text"] for p in self.st.list_proposals(SAM) if p["kind"] == "memory"],
                             ["Prefers metric units"])
        everyone = self.export("json", user=None)       # an admin's export of all chats, people by id only
        b = ow.read(everyone, {})
        self.assertEqual(len(b["users"]), 2)
        rep = self.w("eve@example.com", False).run(b, write=True)
        self.assertEqual(self.st.list_chats("eve@example.com"), [])
        self.assertEqual(set(rep["counts"]["chats"]), {"skipped"})

    def test_one_persons_export_goes_to_whoever_imports_it(self):
        b = ow.read(self.export("ndjson"), {})
        self.assertEqual(b["users"], [])
        self.w(KIM, False).run(b, write=True)
        self.assertIn("Sourdough", self.titles(KIM))

    def test_jobs_end_to_end(self):
        imp = importer.Importer(self.st, self.cx, os.path.join(self.dir, "shiel"), lambda e: e == ADMIN, ingest=fake_ingest)
        z = fx.make_zip(os.path.join(self.dir, "d.zip"), self.data("new"))
        with open(z, "rb") as f:
            data = f.read()

        def wait(j, state):
            for _ in range(400):
                if j.state != state:
                    return
                time.sleep(0.05)
        # someone who isn't an admin: their own things only, and they can't map people or read the server
        j = imp.from_upload(SAM, SAM, "openwebui", "d.zip", io.BytesIO(data), len(data))
        wait(j, "reading")
        self.assertEqual(j.state, "ready", j.error)
        with self.assertRaises(PermissionError):
            imp.start(SAM, SAM, j.id, {"u-kim": SAM})
        with self.assertRaises(PermissionError):
            imp.from_path(SAM, SAM, "openwebui", os.path.join(self.dir, "data-new-True"))
        imp.start(SAM, SAM, j.id)
        wait(j, "importing")
        self.assertEqual(j.state, "done", j.error)
        self.assertEqual(j.preview["counts"], j.result["counts"])
        self.assertNotIn("Kim's plan", self.titles(SAM))
        # an admin, from the server path: maps Kim, skips Sam
        j = imp.from_path(ADMIN, ADMIN, "openwebui", os.path.join(self.dir, "data-new-True"))
        wait(j, "reading")
        self.assertEqual(j.state, "ready", j.error)
        self.assertEqual({u["id"] for u in j.preview["users"]}, {"u-admin", "u-sam", "u-kim"})
        imp.start(ADMIN, ADMIN, j.id, {"u-kim": KIM, "u-sam": "", "u-admin": ADMIN})
        wait(j, "importing")
        self.assertEqual(j.state, "done", j.error)
        self.assertEqual(self.titles(KIM), ["Kim's plan"])
        self.assertEqual(self.titles(ADMIN), ["Admin notes"])
        self.assertGreater(j.result["counts"]["chats"]["skipped"], 0)


class Reruns(Base):
    def test_preview_equals_import_and_a_rerun_changes_nothing(self):
        for root in (self.data("old"), self.export("json")):
            st = store.Store(os.path.join(self.dir, "shiel-" + os.path.basename(root)))
            b = ow.read(root, {})
            pre = importer.Writer(st, None, SAM, SAM, ingest=fake_ingest, can_map=False).run(b, write=False)
            self.assertEqual(st.list_chats(SAM), [])
            real = importer.Writer(st, None, SAM, SAM, ingest=fake_ingest, can_map=False).run(b, write=True)
            self.assertEqual(pre["counts"], real["counts"])
            self.assertEqual(pre["summary"], real["summary"])
            self.assertEqual(len(st.list_chats(SAM)), pre["summary"]["chats"])
            again = importer.Writer(st, None, SAM, SAM, ingest=fake_ingest, can_map=False).run(ow.read(root, {}), write=True)
            self.assertEqual(set(again["counts"]["chats"]) - {"skipped"}, {"unchanged"})
            self.assertEqual(again["summary"]["chats"], 0)
            self.assertEqual(len(st.list_chats(SAM)), pre["summary"]["chats"])

    def test_versions_switch_and_search_finds_every_branch(self):
        st = store.Store(os.path.join(self.dir, "shiel"))
        importer.Writer(st, None, SAM, SAM, ingest=fake_ingest).run(ow.read(self.export("json"), {}), write=True)
        cid = importer.chat_id_for("openwebui", "c-sourdough")
        doc = st.get_chat(SAM, cid)
        a2 = doc["messages"][1]
        self.assertEqual((a2["n"], [(v["n"], v["model"]) for v in a2["alts"]]), (2, [(1, "Llama 3"), (3, "Qwen 2")]))
        scope = ("normal", True, ["normal", "unfiltered"])
        for q in ("rye ferments", "spelt milder", "welcome", "Qwen answer loaves", "flour water yeast"):
            self.assertIn(cid, [h["id"] for h in st.search_chats(SAM, scope, q)], q)


class Streaming(Base):
    def test_a_big_json_export_is_read_one_chat_at_a_time(self):
        items = fx.export_items()
        big = copy.deepcopy(items[0])
        big["id"] = "c-big"
        big["chat"]["history"]["messages"]["a3"]["content"] = "Long. " * 400000      # ~2.4 MB, over a read chunk
        d = os.path.join(self.dir, "big")
        os.makedirs(d)
        with open(os.path.join(d, "e.json"), "w") as f:
            json.dump(items + [big], f)
        got = [x["id"] for x in ow._json_array(os.path.join(d, "e.json"))]
        self.assertEqual(got, [x["id"] for x in items] + ["c-big"])
        b = ow.read(d, {})
        self.assertEqual(len(b["chats"]), len(items) + 1)
        self.assertTrue(isinstance(b["chats"], ow.Chats), "chats are streamed, not held in a list")

    def test_bad_ndjson_lines_are_reported(self):
        d = self.export("ndjson")
        with open(os.path.join(d, "chat-export.ndjson"), "a") as f:
            f.write("{not json\n")
        b = ow.read(d, {})
        list(b["chats"])
        self.assertTrue(any("1 line of the export couldn't be read" in w for w in b["warnings"]))

    def test_not_open_webui_data_explains(self):
        d = os.path.join(self.dir, "x")
        os.makedirs(d)
        with open(os.path.join(d, "x.json"), "w") as f:
            json.dump([{"title": "a ChatGPT export"}], f)
        with self.assertRaises(importer.ImportProblem) as e:
            ow.read(d, {})
        self.assertIn("Export Chats", str(e.exception))

    def test_which_files_are_unpacked(self):
        self.assertTrue(ow.wanted("data/webui.db") and ow.wanted("data/webui.db-wal") and ow.wanted("x/uploads/a_b.pdf"))
        self.assertFalse(ow.wanted("data/vector_db/chroma.sqlite3") or ow.wanted("data/cache/x.json")
                         or ow.wanted("data/config.json") or ow.wanted("data/tools/t.py"))
        self.assertTrue(ow.prune("data/vector_db") and ow.optional("data/uploads/x"))
        self.assertFalse(ow.optional("data/webui.db"))


if __name__ == "__main__":
    unittest.main()
