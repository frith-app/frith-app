"""Tests for profiles.py and the memory part of store.py.  Run:  venv/bin/python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.chat import profiles  # noqa: E402
from shiel.chat import store  # noqa: E402


class Migration(unittest.TestCase):
    def test_new_account_gets_normal_and_unfiltered(self):
        patch = profiles.migrate({})
        ids = [p["id"] for p in patch["profiles"]]
        self.assertEqual(ids, ["normal", "unfiltered"])
        self.assertEqual(patch["profiles"][0]["lora"], 0.0)
        self.assertEqual(patch["profiles"][1]["lora"], 1.0)
        self.assertEqual(patch["defaults"]["profile"], "normal")

    def test_existing_texts_are_copied_to_both(self):
        s = {"profile": {"name": "Tiger", "about": "I design things."}, "instructions": "Be brief.",
             "defaults": {"effort": "low", "lora": True}}
        patch = profiles.migrate(s)
        for p in patch["profiles"]:
            self.assertEqual(p["about"], "I design things.")
            self.assertEqual(p["instructions"], "Be brief.")
        self.assertEqual(patch["defaults"]["profile"], "unfiltered")
        self.assertEqual(patch["defaults"]["effort"], "low")  # other defaults kept

    def test_new_account_without_adapter_gets_only_normal(self):
        patch = profiles.migrate({"_updated": 0}, unfiltered=False)
        self.assertEqual([p["id"] for p in patch["profiles"]], ["normal"])
        self.assertEqual(patch["defaults"]["profile"], "normal")
        patch = profiles.migrate({}, unfiltered=lambda: True)   # the check runs for a new account
        self.assertEqual([p["id"] for p in patch["profiles"]], ["normal", "unfiltered"])

    def test_older_account_keeps_unfiltered_and_skips_the_check(self):
        def never():
            raise AssertionError("checked the adapter for an account from before profiles")
        s = {"_updated": 123, "instructions": "Be brief.", "defaults": {"lora": True}}
        patch = profiles.migrate(s, unfiltered=never)
        self.assertEqual([p["id"] for p in patch["profiles"]], ["normal", "unfiltered"])
        self.assertEqual(patch["defaults"]["profile"], "unfiltered")

    def test_existing_profiles_untouched_without_adapter(self):
        s = profiles.migrate({})
        self.assertIsNone(profiles.migrate(s, unfiltered=lambda: self.fail("checked")))

    def test_already_migrated_needs_nothing(self):
        s = profiles.migrate({})
        self.assertIsNone(profiles.migrate(s))


class Normalize(unittest.TestCase):
    def test_cleans_and_limits(self):
        out = profiles.normalize([{"id": "normal", "name": " A ", "lora": 7, "about": "x" * 5000,
                                   "files": [{"id": "bad id!", "name": "n"}, {"id": "abcdefgh12", "name": "doc.pdf",
                                                                             "kind": "document", "chars": 10}]}])
        p = out[0]
        self.assertEqual(p["name"], "A")
        self.assertEqual(p["lora"], 1.0)
        self.assertEqual(len(p["about"]), profiles.LIMITS["about"])
        self.assertEqual([f["id"] for f in p["files"]], ["abcdefgh12"])
        self.assertTrue(p["memory"])

    def test_rejects_bad_ids_duplicates_and_empty(self):
        self.assertEqual([p["id"] for p in profiles.normalize([{"id": "a"}, {"id": "a"}, {"id": "B C"}])], ["a"])
        with self.assertRaises(ValueError):
            profiles.normalize([])
        with self.assertRaises(ValueError):
            profiles.normalize("nope")


class ForChat(unittest.TestCase):
    S = profiles.migrate({})

    def test_explicit_profile(self):
        self.assertEqual(profiles.for_chat(self.S, {"profile": "unfiltered", "messages": []})["id"], "unfiltered")

    def test_old_chat_infers_from_latest_reply(self):
        chat = {"messages": [{"role": "user"}, {"role": "assistant", "lora": True}, {"role": "user"},
                             {"role": "assistant", "lora": False}]}
        # the last message is the reply being written now: it doesn't count
        self.assertEqual(profiles.for_chat(self.S, chat, upto=3)["id"], "unfiltered")
        self.assertEqual(profiles.for_chat(self.S, chat)["id"], "normal")

    def test_deleted_profile_falls_back_to_first(self):
        self.assertEqual(profiles.for_chat(self.S, {"profile": "gone", "messages": []})["id"], "normal")

    def test_new_chat_uses_active(self):
        s = dict(self.S, defaults={"profile": "unfiltered"})
        self.assertEqual(profiles.active(s)["id"], "unfiltered")
        self.assertEqual(profiles.active(dict(self.S, defaults={"profile": "gone"}))["id"], "normal")


class Prompt(unittest.TestCase):
    def test_memory_section_lists_ids(self):
        txt = profiles.memory_prompt({"name": "Normal"}, [{"id": 3, "text": "Has a dog named Mochi"}])
        self.assertIn("[m3] Has a dog named Mochi", txt)

    def test_empty_memory(self):
        self.assertIn("empty", profiles.memory_prompt({"name": "Normal"}, []))

    def test_profile_prompt_has_texts(self):
        p = {"name": "Work", "about": "PM at a startup", "instructions": "Use bullet points", "notes": "Q3 goals: X"}
        txt = profiles.profile_prompt(p)
        for s in ("PM at a startup", "Use bullet points", "Q3 goals: X"):
            self.assertIn(s, txt)

    def test_sent_stamp_is_stable(self):
        a = profiles.sent_stamp(1764855120000)
        self.assertEqual(a, profiles.sent_stamp(1764855120000))
        self.assertTrue(a.startswith("[Sent "))


class Memories(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = store.Store(self.tmp.name)

    def tearDown(self):
        self.st.db.close()
        self.tmp.cleanup()

    def test_add_list_delete_isolated_by_profile_and_owner(self):
        a = self.st.add_memory("me", "normal", "Likes tea")
        self.st.add_memory("me", "unfiltered", "Secret hobby")
        self.st.add_memory("you", "normal", "Other person")
        self.assertEqual([m["text"] for m in self.st.list_memories("me", "normal")], ["Likes tea"])
        # another profile or account can't delete it
        self.assertFalse(self.st.delete_memory("me", "unfiltered", a["id"]))
        self.assertFalse(self.st.delete_memory("you", "normal", a["id"]))
        self.assertTrue(self.st.delete_memory("me", "normal", a["id"]))
        self.assertEqual(self.st.list_memories("me", "normal"), [])
        self.assertEqual(len(self.st.list_memories("me", "unfiltered")), 1)

    def test_duplicates_and_limits(self):
        a = self.st.add_memory("me", "normal", "Likes tea")
        b = self.st.add_memory("me", "normal", "  likes   TEA ")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(self.st.list_memories("me", "normal")), 1)
        with self.assertRaises(ValueError):
            self.st.add_memory("me", "normal", "   ")
        self.assertEqual(len(self.st.add_memory("me", "normal", "y" * 999)["text"]), store.MEMORY_CHARS)
        for i in range(store.MAX_MEMORIES - 2):
            self.st.add_memory("me", "normal", f"fact {i}")
        with self.assertRaises(ValueError):
            self.st.add_memory("me", "normal", "one too many")

    def test_clear(self):
        self.st.add_memory("me", "normal", "a")
        self.st.add_memory("me", "unfiltered", "b")
        self.st.clear_memories("me", "normal")
        self.assertEqual(self.st.list_memories("me", "normal"), [])
        self.assertEqual(len(self.st.list_memories("me", "unfiltered")), 1)

    def test_memory_tools(self):
        text, ui = profiles.run_tool(self.st, "me", "normal", "remember", {"text": "Lives in Toronto"})
        self.assertTrue(ui["ok"])
        mid = self.st.list_memories("me", "normal")[0]["id"]
        self.assertIn(f"m{mid}", text)
        text, ui = profiles.run_tool(self.st, "me", "normal", "forget", {"id": f"m{mid}"})
        self.assertTrue(ui["ok"])
        self.assertEqual(self.st.list_memories("me", "normal"), [])
        text, ui = profiles.run_tool(self.st, "me", "normal", "forget", {"id": "m999"})
        self.assertFalse(ui["ok"])

    def test_chat_profile_column(self):
        self.st.put_chat("me", {"id": "chat1", "messages": [], "profile": "unfiltered"}, 0)
        self.assertEqual(self.st.list_chats("me")[0]["profile"], "unfiltered")

    def test_old_chats_are_filed_by_their_latest_reply(self):
        self.st.put_chat("me", {"id": "old1", "messages": [{"role": "user"}, {"role": "assistant", "lora": True}]}, 0)
        self.st.put_chat("me", {"id": "old2", "messages": [{"role": "user"}, {"role": "assistant"}]}, 0)
        got = {c["id"]: c["profile"] for c in self.st.list_chats("me")}
        self.assertEqual(got, {"old1": "unfiltered", "old2": None})

    def test_backfill_on_open(self):
        self.st.put_chat("me", {"id": "old1", "messages": [{"role": "assistant", "lora": True}]}, 0)
        self.st.db.execute("UPDATE chats SET profile=NULL")  # as stored before profiles existed
        self.st.db.close()
        self.st = store.Store(self.tmp.name)
        self.assertEqual(self.st.list_chats("me")[0]["profile"], "unfiltered")

    def test_old_profile_id_is_renamed_on_open(self):
        old = store.OLD_UNFILTERED_ID
        self.st.put_settings("me", {"profiles": [{"id": "normal", "name": "Normal"}, {"id": old, "name": "Uncensored"}],
                                    "defaults": {"profile": old}})
        self.st.put_settings("you", {"profiles": [{"id": old, "name": "Unlocked"}]})
        self.st.put_chat("me", {"id": "chat1", "messages": [], "profile": old}, 0)
        self.st.add_memory("me", old, "Secret hobby")
        self.st.db.close()
        self.st = store.Store(self.tmp.name)
        me = self.st.get_settings("me")
        self.assertEqual(me["profiles"][1], {"id": "unfiltered", "name": "Unfiltered"})
        self.assertEqual(me["defaults"]["profile"], "unfiltered")
        self.assertEqual(self.st.get_settings("you")["profiles"][0], {"id": "unfiltered", "name": "Unlocked"})
        self.assertEqual(self.st.list_chats("me")[0]["profile"], "unfiltered")
        self.assertEqual(self.st.get_chat("me", "chat1")["profile"], "unfiltered")
        self.assertEqual(len(self.st.list_memories("me", "unfiltered")), 1)


if __name__ == "__main__":
    unittest.main()
