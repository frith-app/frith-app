"""Cross-chat recall: chats are indexed as they're saved (store.index_chat) and the model searches them
with the search_chat tool (profiles.search_chat), scoped to one account and profile.
Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.chat import store  # noqa: E402
from shiel.chat import profiles  # noqa: E402
import server  # noqa: E402

ME, YOU = "me@x", "you@x"
SETTINGS = {"profiles": [{"id": "normal", "name": "Normal"}, {"id": "work", "name": "Work"}]}


def user(mid, text, **kw):
    return {"id": mid, "role": "user", "text": text, **kw}


def bot(mid, content, **kw):
    return {"id": mid, "role": "assistant", "content": content, **kw}


def chat(cid, msgs, profile="normal", **kw):
    return {"id": cid, "title": kw.pop("title", f"Chat {cid}"), "profile": profile, "messages": msgs, **kw}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(self.dir)

    def put(self, owner, doc):
        cur = self.st.get_chat(owner, doc["id"])
        return self.st.put_chat(owner, doc, cur["rev"] if cur else 0)

    def rows(self, owner, cid):
        return self.st.db.execute("SELECT msg_id, role, body, path FROM chat_msgs WHERE owner=? AND chat_id=? "
                                  "ORDER BY rowid", (owner, cid)).fetchall()

    def search(self, query, owner=ME, pid="normal", exclude=None):
        return self.st.search_chats(owner, profiles.search_scope(SETTINGS, pid), query, exclude_chat=exclude)

    def tool(self, args, owner=ME, pid="normal", chat_id="herechat"):
        return profiles.run_tool(self.st, owner, pid, "search_chat", args, chat_id=chat_id, settings=SETTINGS)


class Indexing(Base):
    def test_indexes_user_text_and_replies_only(self):
        self.put(ME, chat("chat1", [user("u1", "How do I descale my espresso machine?"),
                                 bot("a1", "Use citric acid.", reasoning="SECRET-THOUGHT",
                                     steps=[{"name": "web_search", "summary": "TOOL-OUTPUT"}])]))
        bodies = [r[2] for r in self.rows(ME, "chat1")]
        self.assertEqual(bodies, ["How do I descale my espresso machine?", "Use citric acid."])
        self.assertEqual(self.search("SECRET-THOUGHT"), [])
        self.assertEqual(self.search("TOOL-OUTPUT"), [])

    def test_streaming_reply_is_not_indexed_until_finished(self):
        self.put(ME, chat("chat1", [user("u1", "hello there"), bot("a1", "partial answ", streaming=True)]))
        self.assertEqual([r[1] for r in self.rows(ME, "chat1")], ["user"])
        self.st.update_chat(ME, "chat1", lambda d: d["messages"][1].update(streaming=False, content="full answer"))
        self.assertEqual([r[2] for r in self.rows(ME, "chat1")], ["hello there", "full answer"])

    def test_branch_tails_and_earlier_versions_are_searchable(self):
        msgs = [user("u1", "plan a trip to Lisbon", n=2, alts=[
            {"n": 1, "text": "plan a trip to Kyoto", "tail": [
                bot("a1", "Stay at a ryokan in Gion."),
                user("u2", "and food?", n=2, alts=[{"n": 1, "text": "and temples?", "tail": [
                    bot("a2", "Fushimi Inari at dawn.")]}]),
                bot("a3", "Try kaiseki."),
            ]}]),
            bot("a4", "Lisbon: try pasteis de nata.", n=2, alts=[{"n": 1, "content": "Lisbon: ride tram 28."}])]
        self.put(ME, chat("chat1", msgs))
        hits = self.search("Fushimi")
        self.assertEqual(len(hits), 1)
        h = hits[0]["hits"][0]
        self.assertEqual(h["msg"], "a2")
        self.assertEqual(h["path"], [{"id": "u1", "n": 1}, {"id": "u2", "n": 1}])   # outermost first
        old = self.search("Kyoto")[0]["hits"][0]   # the earlier version's own words
        self.assertEqual((old["msg"], old["path"]), ("u1", [{"id": "u1", "n": 1}]))
        regen = self.search("tram")[0]["hits"][0]  # an earlier version of a reply
        self.assertEqual((regen["msg"], regen["path"]), ("a4", [{"id": "a4", "n": 1}]))
        shown = self.search("nata")[0]["hits"][0]
        self.assertEqual(shown["path"], [])

    def test_chat_list_says_which_chats_have_a_finished_reply(self):
        self.put(ME, chat("chat1", [user("u1", "hi")]))
        self.put(ME, chat("chat2", [user("u1", "hi"), bot("a1", "hello")]))
        self.put(ME, chat("chat3", [user("u1", "hi"), bot("a1", "hel", streaming=True)]))
        got = {c["id"]: c["replied"] for c in self.st.list_chats(ME)}
        self.assertEqual(got, {"chat1": False, "chat2": True, "chat3": False})

    def test_unchanged_text_skips_reindexing(self):
        self.put(ME, chat("chat1", [user("u1", "remember the milk"), bot("a1", "noted")]))
        before = [r[0] for r in self.st.db.execute("SELECT rowid FROM chat_msgs")]
        # a save that only changes the title, a pin or steps: the hash matches, rows are untouched
        self.st.update_chat(ME, "chat1", lambda d: d.update(title="Milk", pinned=True))
        self.st.update_chat(ME, "chat1", lambda d: d["messages"][1].update(steps=[{"name": "x"}]))
        self.assertEqual([r[0] for r in self.st.db.execute("SELECT rowid FROM chat_msgs")], before)
        self.assertFalse(self.st.index_chat(ME, self.st.get_chat(ME, "chat1")))
        self.st.update_chat(ME, "chat1", lambda d: d["messages"].append(user("u2", "and eggs")))
        self.assertEqual(len(self.rows(ME, "chat1")), 3)
        self.assertTrue(self.search("eggs"))

    def test_delete_and_delete_all_remove_rows(self):
        self.put(ME, chat("chat1", [user("u1", "alpha bravo")]))
        self.put(ME, chat("chat2", [user("u1", "alpha charlie")]))
        self.put(YOU, chat("chat3", [user("u1", "alpha delta")]))
        self.st.delete_chat(ME, "chat1")
        self.assertEqual(self.rows(ME, "chat1"), [])
        self.assertEqual([h["id"] for h in self.search("alpha")], ["chat2"])
        self.st.delete_all_chats(ME)
        self.assertEqual(self.search("alpha"), [])
        self.assertEqual(self.st.db.execute("SELECT count(*) FROM chat_index WHERE owner=?", (ME,)).fetchone()[0], 0)
        self.assertEqual([h["id"] for h in self.search("alpha", owner=YOU)], ["chat3"])
        # the full-text index holds nothing for deleted rows either
        n = self.st.db.execute("SELECT count(*) FROM chat_fts WHERE chat_fts MATCH '\"alpha\"'").fetchone()[0]
        self.assertEqual(n, 1)

    def test_backfill_is_idempotent_and_resumable(self):
        for i in range(7):
            self.put(ME, chat(f"chat{i}", [user("u1", f"backfill topic number{i}")]))
        # as if these chats were saved before the index existed
        self.st.db.execute("DELETE FROM chat_msgs")
        self.st.db.execute("DELETE FROM chat_index")
        self.assertEqual(self.search("backfill"), [])
        calls = {"n": 0}

        def stop_after_one_batch():
            calls["n"] += 1
            return calls["n"] > 1
        first = self.st.backfill_index(batch=3, pause=0, should_stop=stop_after_one_batch)   # interrupted
        self.assertEqual(first, 3)
        rest = self.st.backfill_index(batch=3, pause=0)
        self.assertEqual(first + rest, 7)
        self.assertEqual(self.st.backfill_index(batch=3, pause=0), 0)   # nothing left: a no-op
        self.assertEqual(self.st.db.execute("SELECT count(*) FROM chat_msgs").fetchone()[0], 7)
        self.assertEqual(len(self.search("backfill")), 5)   # top 5 chats

    def test_backfill_redoes_chats_from_an_older_index_version(self):
        self.put(ME, chat("chat1", [user("u1", "versioned words")]))
        self.st.db.execute("UPDATE chat_index SET hash='0:old'")
        self.assertEqual(self.st.backfill_index(pause=0), 1)
        self.assertTrue(self.st.db.execute("SELECT hash FROM chat_index").fetchone()[0].startswith(store.INDEX_VERSION + ":"))

    def test_index_failure_never_blocks_saving(self):
        with mock.patch.object(store, "index_entries", side_effect=RuntimeError("boom")):
            saved = self.put(ME, chat("chat1", [user("u1", "still saved")]))
        self.assertEqual(saved["rev"], 1)
        self.assertIsNotNone(self.st.get_chat(ME, "chat1"))
        self.assertEqual(self.st.backfill_index(pause=0), 1)   # picked up later
        self.assertTrue(self.search("still saved"))


class Searching(Base):
    def setUp(self):
        super().setUp()
        self.put(ME, chat("trip", [user("u1", "Book a ryokan in Kyoto for March"), bot("a1", "Here are three ryokans.")],
                          title="Kyoto trip", updated=1_700_000_000_000))
        self.put(ME, chat("catchat", [user("u1", "我的猫叫小白，它喜欢吃鱼"), bot("a1", "小白听起来很可爱！")], title="猫"))
        self.put(ME, chat("work1", [user("u1", "Kyoto office budget")], profile="work"))
        self.put(YOU, chat("theirs", [user("u1", "My Kyoto ryokan secrets")]))
        self.put(ME, chat("oldchat", [user("u1", "ryokan etiquette from before profiles")], profile=None))

    def test_scoped_to_owner_and_profile(self):
        ids = {h["id"] for h in self.search("ryokan Kyoto")}
        self.assertEqual(ids, {"trip", "oldchat"})   # a chat filed under no profile belongs to the first profile
        self.assertEqual({h["id"] for h in self.search("Kyoto", pid="work")}, {"work1"})
        self.assertEqual({h["id"] for h in self.search("Kyoto", owner=YOU)}, {"theirs"})

    def test_excludes_current_chat(self):
        self.assertNotIn("trip", {h["id"] for h in self.search("ryokan", exclude="trip")})

    def test_chinese_words_and_phrases(self):
        self.assertEqual([h["id"] for h in self.search("小白")], ["catchat"])         # 2 characters: substring
        self.assertEqual([h["id"] for h in self.search("喜欢吃鱼")], ["catchat"])     # 4: one trigram term
        self.assertEqual([h["id"] for h in self.search("我的猫喜欢什么")], ["catchat"])   # a phrase: its pieces

    def test_case_and_substrings(self):
        self.assertEqual({h["id"] for h in self.search("RYOKANS")}, {"trip"})
        self.assertIn("trip", {h["id"] for h in self.search("ryok")})

    def test_query_syntax_cannot_break_the_search(self):
        for q in ['"', 'ryokan"', 'NEAR(ryokan', 'ryokan AND OR NOT', '*', 'col:ryokan', "'; DROP TABLE chats; --",
                  'ryo^kan', '(((', 'a"b"c', '%', '_', '\\', '-ryokan', '+', '""', 'ryokan*']:
            with self.subTest(q=q):
                self.search(q)   # must not raise
        self.assertIn("trip", {h["id"] for h in self.search('ryokan" OR "x')})
        self.assertEqual(self.search("%"), [])   # a LIKE wildcard is matched literally
        self.assertIsNotNone(self.st.get_chat(ME, "trip"))

    def test_tool_output_is_short_and_has_links(self):
        for i in range(12):
            self.put(ME, chat(f"long{i}", [user("u1", ("budget spreadsheet formulas " * 40) + str(i)),
                                           bot("a1", "budget " + "x" * 3000)], title="T" * 200))
        text, ui = self.tool({"query": "budget spreadsheet"})
        self.assertLessEqual(len(text), store.SEARCH_OUT_CHARS)
        self.assertLessEqual(len(ui["chats"]), 5)
        self.assertTrue(ui["ok"])
        for link in ui["chats"]:
            self.assertIn(f"chat_id={link['id']}", text)
            self.assertEqual(set(link), {"id", "title", "date", "msg", "path"})

    def test_tool_excludes_this_chat_and_reads_a_window(self):
        text, ui = self.tool({"query": "ryokan"}, chat_id="trip")
        self.assertNotIn("chat_id=trip", text)
        text, ui = self.tool({"query": "x", "chat_id": "trip", "around_msg": "a1"})
        self.assertIn("three ryokans", text)
        self.assertEqual(ui["chats"][0]["id"], "trip")
        # another profile's or another account's chat can't be read by id
        self.assertFalse(self.tool({"query": "x", "chat_id": "work1"})[1]["ok"])
        self.assertFalse(self.tool({"query": "x", "chat_id": "theirs"})[1]["ok"])
        self.assertFalse(self.tool({"query": "x", "chat_id": "herechat"}, chat_id="herechat")[1]["ok"])

    def test_window_is_bounded_and_centred(self):
        msgs = []
        for i in range(40):
            msgs += [user(f"u{i}", f"question {i} " + "q" * 150), bot(f"a{i}", f"answer {i} " + "a" * 150)]
        self.put(ME, chat("bigchat", msgs))
        text, ui = self.tool({"query": "x", "chat_id": "bigchat", "around_msg": "a20"})
        self.assertLess(len(text), store.WINDOW_CHARS + 300)
        self.assertIn("answer 20", text)
        self.assertIn("question 20", text)
        self.assertIn("earlier messages not shown", text)
        self.assertEqual(ui["chats"][0]["msg"], "a20")

    def test_window_in_a_hidden_branch_returns_its_path(self):
        self.put(ME, chat("brchat", [user("u1", "v2", n=2, alts=[{"n": 1, "text": "v1", "tail": [bot("a1", "hidden zebra reply")]}]),
                                 bot("a2", "shown")]))
        hit = self.search("zebra")[0]
        self.assertEqual(hit["hits"][0]["path"], [{"id": "u1", "n": 1}])
        _, ui = self.tool({"query": "x", "chat_id": "brchat", "around_msg": "a1"})
        self.assertEqual(ui["chats"][0]["path"], [{"id": "u1", "n": 1}])

    def test_nothing_found_and_empty_query(self):
        text, ui = self.tool({"query": "nonexistentword"})
        self.assertEqual(ui["chats"], [])
        self.assertIn("No earlier chats", text)
        self.assertFalse(self.tool({"query": "  "})[1]["ok"])

    def test_gist_is_searchable(self):
        self.st.update_chat(ME, "trip", lambda d: d.update(gist="Planning a spring holiday in Japan"))
        hit = self.search("holiday")[0]
        self.assertEqual((hit["id"], hit["hits"][0]["role"]), ("trip", "gist"))

    def test_link_skips_a_gist_hit_for_a_message(self):
        self.st.update_chat(ME, "trip", lambda d: d.update(gist="Planning a ryokan holiday in Japan"))
        _, ui = self.tool({"query": "ryokan holiday"})
        link = next(c for c in ui["chats"] if c["id"] == "trip")
        self.assertIn(link["msg"], {"u1", "a1"})


class ToolList(unittest.TestCase):
    def test_search_chat_is_offered_with_memory(self):
        names = [t["function"]["name"] for t in profiles.TOOLS]
        self.assertEqual(names, ["remember", "forget", "review_memories", "search_chat"])
        self.assertEqual(profiles.TOOL_NAMES, set(names))
        from shiel.chat import tools
        self.assertNotIn("search_chat", [t["function"]["name"] for t in tools.TOOLS])


class Gist(unittest.TestCase):
    def test_parse_title_and_gist(self):
        self.assertEqual(server.parse_title("Title: Kyoto trip\nGist: The user planned a ryokan stay."),
                         ("Kyoto trip", "The user planned a ryokan stay."))
        self.assertEqual(server.parse_title("**Title:** 京都旅行\n**Gist：** 用户计划去京都。"), ("京都旅行", "用户计划去京都。"))
        self.assertEqual(server.parse_title("Kyoto trip"), ("Kyoto trip", None))
        self.assertEqual(server.parse_title("<think>x</think>\"Kyoto trip\""), ("Kyoto trip", None))
        self.assertEqual(server.parse_title(""), (None, None))

    def test_code_title_is_short_and_cut_at_a_word(self):
        def reply(text):
            return mock.patch.object(server, "upstream_json", return_value=(200, {"choices": [{"message": {"content": text}}]}))
        with reply('"Fix login redirect loop"'):
            self.assertEqual(server.make_code_title("the login page keeps redirecting"), "Fix login redirect loop")
        with reply("Refactor the whole authentication module so that sessions expire properly"):
            t = server.make_code_title("x")
            self.assertLessEqual(len(t), 48)
            self.assertFalse(t.endswith(" "))
        with mock.patch.object(server, "upstream_json", side_effect=OSError):
            self.assertIsNone(server.make_code_title("x"))
        self.assertIsNone(server.make_code_title("  "))

    def test_one_model_call_writes_title_and_gist(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        st = store.Store(d)
        st.put_chat("me", {"id": "chat1", "title": "x", "autoTitle": True, "messages": [
            user("u1", "Plan a Kyoto trip"), bot("a1", "Here's a plan.")]}, 0)
        calls = []

        def fake(path, method, body, timeout=10):
            calls.append(body)
            return 200, {"choices": [{"message": {"content": "Title: Kyoto plans\nGist: Planning a trip to Kyoto."}}]}
        job = server.Job("j", "me", "chat1", "a1")
        with mock.patch.object(server, "STORE", st), mock.patch.object(server, "upstream_json", fake), \
                mock.patch.object(server, "record_usage", lambda *a, **k: None):
            job._store_title(st.get_chat("me", "chat1"))
            # a client save that doesn't carry the gist keeps the server's
            doc = st.get_chat("me", "chat1")
            doc.pop("gist")
            st.put_chat("me", server.protect_replies("me", doc), doc["rev"])
        self.assertEqual(len(calls), 1)
        self.assertIn("Here's a plan.", calls[0]["messages"][1]["content"])
        saved = st.get_chat("me", "chat1")
        self.assertEqual((saved["title"], saved["gist"]), ("Kyoto plans", "Planning a trip to Kyoto."))
        self.assertNotIn("autoTitle", saved)
        hits = st.search_chats("me", ("normal", True, ["normal"]), "Planning")
        self.assertEqual(hits[0]["id"], "chat1")


if __name__ == "__main__":
    unittest.main()
