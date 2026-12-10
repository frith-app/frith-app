"""Archiving chats and Code sessions: the store keeps when a chat was archived and what a person did
to a Code session (pin, rename, archive); both survive a save/reload and are listed.
Run:  venv/bin/python -m unittest tests.test_archive"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.code import codemode  # noqa: E402
from shiel.chat import store  # noqa: E402
from test_codemode import A, B, Ownership, run  # noqa: E402


def chat(cid, **kw):
    return dict({"id": cid, "title": cid, "messages": [], "created": 1.0, "updated": 2.0}, **kw)


class ReplyUnarchives(unittest.TestCase):
    """Page-side contract (read as text): replying in an archived chat takes it out of the archive, so the
    sidebar lists it again. The chat sent to /api/jobs is what the server saves, so the flag must go first."""

    def test_reply_clears_archived_before_the_job_starts(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "static", "app.js"), encoding="utf-8") as f:
            src = f.read()
        body = src[src.index("async function reply(chat, prepare"):]
        body = body[:body.index("window.Api.startJob")]
        self.assertIn("delete chat.archived", body)
        # and again on the retry after another device changed the chat
        retry = src[src.index("if (r.conflict) {"):]
        retry = retry[:retry.index("continue;")]
        self.assertIn("delete chat.archived", retry)


class ChatArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = store.Store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_archived_is_listed_and_unarchived(self):
        self.st.put_chat("o", chat("chat-a1"), 0)
        self.st.put_chat("o", chat("chat-b1", archived=1700000000000), 0)
        by = {c["id"]: c for c in self.st.list_chats("o")}
        self.assertEqual(by["chat-a1"]["archived"], 0)
        self.assertEqual(by["chat-b1"]["archived"], 1700000000000)
        doc = self.st.get_chat("o", "chat-b1")
        doc.pop("archived")
        self.st.put_chat("o", doc, doc["rev"])
        self.assertEqual({c["id"]: c["archived"] for c in self.st.list_chats("o")}["chat-b1"], 0)

    def test_digest_has_turns_and_a_plain_snippet(self):
        msgs = [{"role": "user", "text": "plan meals"},
                {"role": "assistant", "content": "## Plan\n**Monday**: [oats](http://x) with `fruit`\n```py\nprint(1)\n```"},
                {"role": "user", "text": "thanks"}]
        self.st.put_chat("o", chat("chat-d1", archived=1700000000000, messages=msgs), 0)
        self.st.put_chat("o", chat("chat-d2", messages=msgs), 0)
        d = self.st.archive_digest("o")
        self.assertEqual(list(d), ["chat-d1"])
        self.assertEqual(d["chat-d1"]["turns"], 2)
        self.assertEqual(d["chat-d1"]["snippet"], "Plan Monday: oats with fruit")

    def test_junk_archived_counts_as_not_archived(self):
        for i, v in enumerate([True, "yes", -5, None]):
            self.st.put_chat("o", chat(f"junk-{i}", archived=v), 0)
        self.assertTrue(all(c["archived"] == 0 for c in self.st.list_chats("o")))

    def test_old_database_gains_the_column(self):
        db = os.path.join(self.tmp.name, "app.db")
        import sqlite3
        c = sqlite3.connect(db)
        c.execute("ALTER TABLE chats DROP COLUMN archived")
        c.close()
        st2 = store.Store(self.tmp.name)
        self.assertEqual(st2.list_chats("o"), [])
        st2.put_chat("o", chat("chat-z", archived=5.0), 0)
        self.assertEqual(st2.list_chats("o")[0]["archived"], 5.0)


class CodeMeta(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = store.Store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_and_read(self):
        self.assertEqual(self.st.code_meta(["s1"]), {})
        m = self.st.set_code_meta("s1", pinned=True)
        self.assertEqual(m, {"pinned": True, "title": None, "archived": 0})
        self.st.set_code_meta("s1", title="  Fix login  ", archived=123)
        self.assertEqual(self.st.code_meta(["s1", "s2"])["s1"], {"pinned": True, "title": "Fix login", "archived": 123.0})

    def test_auto_title_never_overwrites_a_rename(self):
        self.assertTrue(self.st.set_auto_code_title("s1", "Fix login redirect"))
        self.assertEqual(self.st.code_meta(["s1"])["s1"]["title"], "Fix login redirect")
        self.assertFalse(self.st.set_auto_code_title("s1", "Something else"))
        self.st.set_code_meta("s2", title="Mine")
        self.assertFalse(self.st.set_auto_code_title("s2", "Auto"))
        self.assertEqual(self.st.code_meta(["s2"])["s2"]["title"], "Mine")
        self.assertFalse(self.st.set_auto_code_title("s3", "  "))
        self.assertEqual(self.st.code_meta(["s3"]), {})

    def test_row_goes_when_nothing_is_set(self):
        self.st.set_code_meta("s1", archived=9)
        self.st.set_code_meta("s1", archived=0)
        self.assertEqual(self.st.code_meta(["s1"]), {})

    def test_forgetting_a_session_forgets_its_meta(self):
        self.st.set_code_meta("s1", pinned=True)
        self.st.forget_code_session("s1")
        self.assertEqual(self.st.code_meta(["s1"]), {})


class CodeSessionMeta(Ownership):
    """PUT /api/code/sessions/<id>/meta: pin, rename and archive show up in the session list."""

    def listed(self, email):
        _, h = run("GET", "/api/code/sessions", {"project": ["all"]}, email=email)
        return {s["id"]: s for s in h.body["sessions"]}

    def test_pin_rename_archive_round_trip(self):
        sid = self.new(A)["id"]
        s = self.listed(A)[sid]
        self.assertEqual((s["pinned"], s["archived"]), (False, 0))
        path = f"/api/code/sessions/{sid}/meta"
        _, h = run("PUT", path, body={"pinned": True, "title": "Fix login", "archived": 1700000000000}, email=A)
        self.assertEqual((h.status, h.body["pinned"], h.body["title"]), (200, True, "Fix login"), h.body)
        s = self.listed(A)[sid]
        self.assertEqual((s["pinned"], s["title"], s["archived"]), (True, "Fix login", 1700000000000))
        _, h = run("PUT", path, body={"archived": 0, "pinned": False, "title": ""}, email=A)
        self.assertEqual(h.status, 200)
        s = self.listed(A)[sid]
        self.assertEqual((s["pinned"], s["archived"]), (False, 0))
        self.assertNotEqual(s["title"], "Fix login")

    def test_someone_elses_session_is_refused(self):
        sid = self.new(A)["id"]
        _, h = run("PUT", f"/api/code/sessions/{sid}/meta", body={"archived": 5}, email=B)
        self.assertEqual(h.status, 403)
        self.assertEqual(self.listed(A)[sid]["archived"], 0)

    def test_bad_values_are_refused(self):
        sid = self.new(A)["id"]
        for body in ({"pinned": "yes"}, {"title": 5}, {"archived": True}, {"archived": "now"}):
            _, h = run("PUT", f"/api/code/sessions/{sid}/meta", body=body, email=A)
            self.assertEqual(h.status, 400, body)

    def test_deleting_forgets_it(self):
        sid = self.new(A)["id"]
        run("PUT", f"/api/code/sessions/{sid}/meta", body={"archived": 5}, email=A)
        _, h = run("DELETE", f"/api/code/sessions/{sid}", {"project": [self.proj]}, email=A)
        self.assertEqual(h.status, 200, h.body)
        self.assertEqual(self.store.code_meta([sid]), {})


if __name__ == "__main__":
    unittest.main()
