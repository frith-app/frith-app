"""Edited-message branches: an edited user message keeps its earlier versions in m["alts"], each with
the messages that followed it ("tail"). chat["messages"] stays the path on screen; the server finds a
message by id anywhere (server.find_message), so a reply that finishes after the user switched to
another version is written into its own message in the hidden tail, not lost.
Run:  venv/bin/python -m unittest discover tests"""
import copy
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
import server  # noqa: E402
from shiel.chat import store  # noqa: E402
from shiel.mcp import connectors  # noqa: E402
from shiel.ops import telemetry as _telemetry  # noqa: E402

EMAIL = "me@x"


def user(mid, text, **kw):
    return {"id": mid, "role": "user", "text": text, **kw}


def bot(mid, content="", **kw):
    return {"id": mid, "role": "assistant", "content": content, **kw}


def branched():
    """u1 edited twice; the first version's tail holds u2, itself edited (a branch inside a tail)."""
    return [
        user("u1", "third try", n=3, alts=[
            {"n": 1, "text": "first try", "at": 1000, "tail": [
                bot("a1", "reply to first"),
                user("u2", "follow-up v2", n=2, alts=[
                    {"n": 1, "text": "follow-up v1", "tail": [bot("a2", "deep reply", jobId="J2")]},
                ]),
                bot("a3", "reply to follow-up v2"),
            ]},
            {"n": 2, "text": "second try", "tail": [bot("a4", "reply to second")]},
        ]),
        bot("a5", "reply to third"),
    ]


class FindMessage(unittest.TestCase):
    def test_visible_and_hidden_at_any_depth(self):
        msgs = branched()
        for mid in ("u1", "a5", "a1", "u2", "a3", "a4", "a2"):
            self.assertEqual(server.find_message(msgs, mid)["id"], mid)
        self.assertEqual(server.find_message(msgs, "a2")["content"], "deep reply")
        self.assertIsNone(server.find_message(msgs, "nope"))
        self.assertIsNone(server.find_message(msgs, None))

    def test_role_filter(self):
        msgs = branched()
        self.assertIsNone(server.find_message(msgs, "u2", role="assistant"))
        self.assertEqual(server.find_message(msgs, "a2", role="assistant")["id"], "a2")

    def test_returns_the_stored_object(self):
        msgs = branched()
        server.find_message(msgs, "a2")["content"] = "changed"
        self.assertEqual(msgs[0]["alts"][0]["tail"][1]["alts"][0]["tail"][0]["content"], "changed")

    def test_old_chats_and_junk(self):
        flat = [user("u1", "hi"), bot("a1", "hello")]   # from before branches: no alts on user messages
        self.assertEqual(server.find_message(flat, "a1")["content"], "hello")
        junk = [None, 3, "x", user("u1", "hi", alts=[None, {"n": 1, "tail": "nope"}, {"n": 2, "tail": [None, bot("a9")]}])]
        self.assertEqual(server.find_message(junk, "a9")["id"], "a9")
        self.assertIsNone(server.find_message(None, "a1"))
        self.assertIsNone(server.find_message({"not": "a list"}, "a1"))
        # assistant alts (regenerated replies) hold no messages, even if a tail key is there
        regen = [user("u1", "hi"), bot("a1", "v2", n=2, alts=[{"n": 1, "content": "v1", "tail": [bot("ax")]}])]
        self.assertIsNone(server.find_message(regen, "ax"))

    def test_deep_nesting_does_not_recurse(self):
        msgs = tail = []
        for i in range(3000):   # far past Python's recursion limit
            inner = []
            tail.append(user(f"u{i}", "x", n=2, alts=[{"n": 1, "text": "y", "tail": inner}]))
            tail = inner
        tail.append(bot("bottom", "found"))
        self.assertEqual(server.find_message(msgs, "bottom")["content"], "found")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.owner = store.owner_key(EMAIL)
        self.st = store.Store(self.dir)
        self.conn = connectors.Connectors(self.st, self.dir, {}, lambda e: False)
        self.runs = []
        patches = [
            mock.patch.object(server, "STORE", self.st),
            mock.patch.object(server, "CONN", self.conn),
            mock.patch.object(server, "TELE", _telemetry.Telemetry(os.path.join(self.dir, "t.db"))),
            mock.patch.object(server, "JOBS_DIR", os.path.join(self.dir, "jobs")),
            mock.patch.object(server.NOTIFY, "update", lambda *a, **k: None),
            mock.patch.object(server.Job, "save", lambda self: None),
            mock.patch.object(server.Job, "run", lambda job, *a: self.runs.append((job, a))),
            mock.patch.dict(server.JOBS, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def put(self, messages, **extra):
        doc = {"id": "chat0001", "title": "t", "messages": messages, **extra}
        return self.st.put_chat(self.owner, doc, None)

    def stored(self):
        return self.st.get_chat(self.owner, "chat0001")


class StoreResult(Base):
    def job(self, jid, msg_id, text):
        j = server.Job(jid, EMAIL, "chat0001", msg_id)
        j.events = [{"r": "hmm"}, {"c": text}]
        return j

    def test_reply_lands_in_hidden_tail(self):
        # the user switched u1 to another version while a2 (deep in the old one) was being written
        msgs = branched()
        server.find_message(msgs, "a2").update(content="", streaming=True)
        self.put(msgs)
        self.assertIsNotNone(self.job("J2", "a2", "finished late").store_result({"done": True, "status": "done"}))
        a2 = server.find_message(self.stored()["messages"], "a2")
        self.assertEqual(a2["content"], "finished late")
        self.assertEqual(a2["reasoning"], "hmm")
        self.assertFalse(a2["streaming"])
        self.assertEqual(a2["jobId"], "J2")
        # the path on screen is untouched
        self.assertEqual([m["id"] for m in self.stored()["messages"]], ["u1", "a5"])
        self.assertEqual(self.stored()["messages"][1]["content"], "reply to third")

    def test_visible_reply_still_works(self):
        self.put([user("u1", "hi"), bot("a1", streaming=True, jobId="J1")])
        self.job("J1", "a1", "hello").store_result({"done": True, "status": "done"})
        self.assertEqual(self.stored()["messages"][1]["content"], "hello")

    def test_newer_job_wins_in_tail_too(self):
        msgs = branched()   # a2 belongs to job J2
        self.put(msgs)
        rev = self.stored()["rev"]
        self.job("OLD", "a2", "stale").store_result({"done": True, "status": "done"})
        self.assertEqual(self.stored()["rev"], rev)
        self.assertEqual(server.find_message(self.stored()["messages"], "a2")["content"], "deep reply")

    def test_message_gone(self):
        self.put([user("u1", "hi"), bot("a1", "x")])
        rev = self.stored()["rev"]
        self.job("J9", "missing", "x").store_result({"done": True, "status": "done"})
        self.assertEqual(self.stored()["rev"], rev)


class ProtectReplies(Base):
    def test_server_copy_wins_in_tail(self):
        msgs = branched()   # stored: a2 finished by job J2
        self.put(msgs, ctx={"memory": "kept"})
        client = copy.deepcopy(msgs)
        server.find_message(client, "a2").update(content="partial", streaming=True)   # a stale device
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client, "ctx": {"memory": "forged"}})
        a2 = server.find_message(out["messages"], "a2")
        self.assertEqual(a2["content"], "deep reply")
        self.assertFalse(a2.get("streaming"))
        self.assertEqual(out["ctx"], {"memory": "kept"})   # the server's context snapshot, as before

    def test_running_job_keeps_server_copy_in_tail(self):
        msgs = branched()
        server.find_message(msgs, "a2").update(content="so far", streaming=True)
        self.put(msgs)
        job = server.Job("J2", EMAIL, "chat0001", "a2")
        server.JOBS["J2"] = job   # still running
        client = copy.deepcopy(msgs)
        server.find_message(client, "a2").update(content="", streaming=True)
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client})
        self.assertEqual(server.find_message(out["messages"], "a2")["content"], "so far")

    def test_jobless_placeholder_in_tail_is_closed(self):
        self.put([user("u1", "hi")])
        client = [user("u1", "edited", n=2, alts=[{"n": 1, "text": "hi", "tail": [bot("a1", streaming=True)]}]),
                  bot("a2", streaming=True)]
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client}, keep_streaming="a2")
        a1 = server.find_message(out["messages"], "a1")
        self.assertFalse(a1["streaming"])
        self.assertIn("didn't start", a1["error"])
        self.assertTrue(server.find_message(out["messages"], "a2")["streaming"])   # the one being started

    def test_send_time_restored_in_tail(self):
        msgs = branched()
        server.find_message(msgs, "u2")["at"] = 5000
        self.put(msgs)
        client = copy.deepcopy(msgs)
        del server.find_message(client, "u2")["at"]
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client})
        self.assertEqual(server.find_message(out["messages"], "u2")["at"], 5000)

    def test_send_time_kept_when_switching_versions(self):
        # stored: version 2 on screen, stamped by the server; the page never saw that stamp
        self.put([user("u1", "second", n=2, at=7000, alts=[{"n": 1, "text": "first", "at": 1000, "tail": [bot("a1")]}]),
                  bot("a2", "r2")])
        # the page switches back to version 1: version 2 (without its stamp) goes into alts
        client = [user("u1", "first", n=1, at=1000, alts=[{"n": 2, "text": "second", "tail": [bot("a2", "r2")]}]),
                  bot("a1")]
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client})
        u1 = out["messages"][0]
        self.assertEqual(u1["at"], 1000)
        self.assertEqual(u1["alts"][0]["at"], 7000)
        self.assertEqual(u1["alts"][0]["tail"], [bot("a2", "r2")])

    def test_edited_version_is_not_given_the_old_send_time(self):
        self.put([user("u1", "first", at=1000), bot("a1", "r1")])
        client = [user("u1", "second", n=2, edited=True, alts=[{"n": 1, "text": "first", "at": 1000, "tail": [bot("a1", "r1")]}]),
                  bot("a2", streaming=True)]
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client}, keep_streaming="a2")
        self.assertNotIn("at", out["messages"][0])

    def test_junk_dropped_from_tails(self):
        self.put([user("u1", "hi")])
        client = [None, user("u1", "b", n=2, alts=[{"n": 1, "text": "a", "tail": [7, bot("a1", "x")]}]), bot("a2", "y")]
        out = server.protect_replies(self.owner, {"id": "chat0001", "messages": client})
        self.assertEqual([m["id"] for m in out["messages"]], ["u1", "a2"])
        self.assertEqual(out["messages"][0]["alts"][0]["tail"], [bot("a1", "x")])


class EditAndSend(Base):
    """The page edits u1 (old version + reply kept in alts) and starts a reply on the new path."""
    def test_edit_starts_reply_on_visible_path_and_keeps_tail(self):
        self.put([user("u1", "first", at=1000), bot("a1", "first reply", jobId="J1")])
        doc = copy.deepcopy(self.stored())
        rev = doc.pop("rev")
        old = doc["messages"]
        doc["messages"] = [user("u1", "second", edited=True, n=2,
                                alts=[{"n": 1, "text": "first", "at": 1000, "tail": old[1:]}]),
                           bot("a2", streaming=True)]
        h = _Fake({"chat": doc, "rev": rev, "assistant_id": "a2", "web": False})
        server.Handler._start(h, EMAIL, self.owner)
        self.assertEqual(h.out[0], 201, h.out)
        saved = self.stored()
        self.assertEqual([m["id"] for m in saved["messages"]], ["u1", "a2"])
        self.assertTrue(saved["messages"][1]["streaming"])
        self.assertEqual(saved["messages"][1]["jobId"], h.out[1]["id"])
        self.assertIsInstance(saved["messages"][0]["at"], (int, float))   # stamped afresh, not the old 1000
        self.assertNotEqual(saved["messages"][0]["at"], 1000)
        self.assertEqual(server.find_message(saved["messages"], "a1")["content"], "first reply")
        # the model sees only the path on screen
        sent = self.runs[-1][1][2]
        users = [m["content"] for m in sent if m["role"] == "user"]
        self.assertEqual(len(users), 1)
        self.assertTrue(users[0].startswith("second"))

    def test_target_in_hidden_tail_is_refused(self):
        self.put([user("u1", "x")])
        doc = {"id": "chat0001", "title": "t", "messages": [
            user("u1", "b", n=2, alts=[{"n": 1, "text": "a", "tail": [bot("a1", streaming=True)]}]), bot("a2", "done")]}
        h = _Fake({"chat": doc, "rev": self.stored()["rev"], "assistant_id": "a1", "web": False})
        server.Handler._start(h, EMAIL, self.owner)
        self.assertEqual(h.out[0], 400)


class _Fake:
    def __init__(self, body):
        self.body, self.out = body, None

    def _json_body(self, *a):
        return self.body

    def _json(self, code, obj):
        self.out = (code, obj)


if __name__ == "__main__":
    unittest.main()
