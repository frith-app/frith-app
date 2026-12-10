"""Notifications are headed by the session's title as the sidebar shows it (generated or renamed),
not by the first line of the prompt."""
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
import server  # noqa: E402
from shiel.chat import store  # noqa: E402
from shiel.code import codemode  # noqa: E402
from shiel.mcp import connectors  # noqa: E402
from shiel.ops import notify  # noqa: E402

PROMPT = "can you tell me how long a house cat usually lives"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.owner = store.owner_key(None)
        self.st = store.Store(self.dir)
        self.n = notify.Notifier(self.dir, vapid_path=os.path.join(self.dir, "v.json"), sender=lambda s, m: 201)
        self.pushed = []     # titles of the system notifications
        self.n.push = lambda owner, kind, title, body, url, **k: self.pushed.append(title)

    def patch(self, *patches):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def item(self, key):
        return self.n.get(self.owner, key)


class Chat(Base):
    def setUp(self):
        super().setUp()
        self.patch(
            mock.patch.object(server, "STORE", self.st),
            mock.patch.object(server, "NOTIFY", self.n),
            mock.patch.object(server, "CONN", connectors.Connectors(self.st, self.dir, {}, lambda e: False)),
            mock.patch.object(server, "TELE", mock.Mock()),
            mock.patch.object(server, "make_title", lambda chat, account=None: ("Cat lifespan", None)),
            mock.patch.object(server, "images_installed", lambda: False),
            mock.patch.object(server.imagegen, "tools_for", lambda *a: []),
            mock.patch.object(server.Job, "save", lambda job: None),
            mock.patch.object(server.Job, "store_result", lambda job, done: None),
            mock.patch.object(server.Job, "_round", lambda job, body, **kw: ("About 15 years.", "", [], "stop", False)),
            mock.patch.dict(server.JOBS, clear=True),
        )

    def start(self, title, auto):
        self.st.put_chat(self.owner, {"id": "chat-1", "title": title, "autoTitle": auto,
                                      "messages": [{"id": "u1", "role": "user", "text": PROMPT}]}, 0)
        job = server.Job("job000000001", None, "chat-1", "a1")
        server.JOBS[job.id] = job
        self.n.update(self.owner, "chat:chat-1", "running", title=title, url="/#c=chat-1")
        return job

    def test_first_reply_is_announced_under_the_generated_title(self):
        job = self.start(PROMPT, True)
        job.run({}, False, [{"role": "user", "content": PROMPT}], title_for=self.st.get_chat(self.owner, "chat-1"))
        self.assertEqual(self.item("chat:chat-1")["title"], "Cat lifespan")
        self.assertEqual(self.pushed, ["Cat lifespan"])

    def test_a_rename_during_the_reply_is_used(self):
        job = self.start("Old name", False)
        self.st.update_chat(self.owner, "chat-1", lambda d: d.update(title="My cat") or True)
        job.run({}, False, [{"role": "user", "content": PROMPT}])
        self.assertEqual(self.item("chat:chat-1")["title"], "My cat")
        self.assertEqual(self.pushed, ["My cat"])

    def test_a_follow_up_sent_while_the_title_is_written_stays_running(self):
        job = self.start(PROMPT, True)

        def follow_up(chat, account=None):
            nxt = server.Job("job000000002", None, "chat-1", "a2")
            server.JOBS[nxt.id] = nxt
            self.n.update(self.owner, "chat:chat-1", "running")
            return "Cat lifespan", None
        with mock.patch.object(server, "make_title", follow_up):
            job.run({}, False, [{"role": "user", "content": PROMPT}], title_for=self.st.get_chat(self.owner, "chat-1"))
        self.assertEqual(self.item("chat:chat-1")["state"], "running")
        self.assertEqual(self.pushed, [])


class Code(Base):
    sid = "code-session-1"

    def setUp(self):
        super().setUp()
        self.patch(
            mock.patch.object(codemode, "_store", self.st),
            mock.patch.object(codemode, "_notifier", self.n),
            mock.patch.dict(codemode._titles, {}, clear=True),
            mock.patch.object(codemode, "_title_tried", set()),
        )
        self.st.claim_code_session(self.sid, self.owner)
        self.session = types.SimpleNamespace(id=self.sid, project="/tmp/proj")
        self.key = f"code:{self.sid}"

    def test_generated_title_wins_over_the_agents_prompt_line(self):
        codemode._titles[self.sid] = PROMPT          # what the agent lists the session as
        self.st.set_auto_code_title(self.sid, "Cat lifespan")
        codemode._activity(self.session, "done", {"text": "ok"})
        self.assertEqual(self.item(self.key)["title"], "Cat lifespan")
        self.assertEqual(self.pushed, ["Cat lifespan"])

    def test_title_written_after_the_card_is_up_replaces_its_heading(self):
        codemode._activity(self.session, "waiting", {"text": "Run tests"})
        with mock.patch.object(codemode, "titler", lambda text, owner: "Cat lifespan"):
            codemode._auto_title(self.sid, PROMPT, self.owner)
            deadline = time.time() + 2
            while self.item(self.key)["title"] != "Cat lifespan" and time.time() < deadline:
                time.sleep(0.01)
        self.assertEqual(self.item(self.key)["title"], "Cat lifespan")
        self.assertEqual(self.item(self.key)["state"], "waiting")
        self.assertEqual(len(self.pushed), 1)        # renaming the card notifies nobody again


if __name__ == "__main__":
    unittest.main()
