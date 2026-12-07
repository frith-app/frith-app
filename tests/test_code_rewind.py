"""Tests for rewinding and forking Code sessions (code_agents.QwenAdapter, code_bridge.Hub, codemode routes).
Run:  venv/bin/python -m unittest discover tests"""
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_bridge  # noqa: E402
from shiel.code import codemode  # noqa: E402
from shiel.chat import store  # noqa: E402
from test_codemode import Base, run  # noqa: E402


def snap(n, pid, files=0):
    return {"promptId": f"sess-0001########{n}", "daemonPromptId": pid, "turnIndex": n - 1,
            "diffStats": {"filesChanged": files, "insertions": files, "deletions": 0}}


class FakeDaemon:
    """A `qwen serve` that knows snapshots, rewinds and branches; no event stream."""

    def __init__(self):
        self.calls, self.snapshots, self.cwd = [], [snap(1, "p1", 3), snap(2, "p2", 2), snap(3, "p3", 1)], {}
        self.made = []

    def call(self, method, path, body=None, timeout=15, headers=None):
        self.calls.append((method, path, body, (headers or {}).get("X-Qwen-Client-Id")))
        if path == "/session":
            sid = f"sess-{len(self.made) + 1:04d}"
            self.made.append(sid)
            self.cwd[sid] = body["cwd"]
            return 200, {"sessionId": sid, "clientId": "c1", "workspaceCwd": body["cwd"]}
        if path.endswith("/rewind/snapshots"):
            return 200, {"snapshots": self.snapshots}
        if path.endswith("/rewind"):
            i = next((k for k, s in enumerate(self.snapshots) if s["promptId"] == body["promptId"]), -1)
            if i < 0:
                return 404, {"error": "The selected snapshot was not found"}
            self.snapshots = self.snapshots[:i + 1]
            return 200, {"rewound": True, "targetTurnIndex": i,
                         "filesChanged": [f"/p/f{i}.txt"] if body.get("rewindFiles") else [], "filesFailed": []}
        if path.endswith("/branch"):
            if body.get("atRecordId") == "bad":
                return 409, {"error": "Invalid or inactive branch point: bad"}
            sid = f"sess-{len(self.made) + 1:04d}"
            self.made.append(sid)
            self.cwd[sid] = self.cwd.get(path.split("/")[2], "/p")
            return 201, {"sessionId": sid, "displayName": "forked"}
        if path.endswith("/load"):
            return 200, {"sessionId": path.split("/")[2], "clientId": "c2", "workspaceCwd": self.cwd.get(path.split("/")[2], "/p")}
        if path.startswith("/workspace/") and "/sessions?" in path:
            return 200, {"sessions": []}
        return 200, {}

    def stream(self, path, last_id=None):
        raise code_agents.AgentDown("no stream here")


def env(type_, data, prompt=None, id_=1):
    e = {"id": id_, "v": 1, "type": type_, "data": data}
    if prompt:
        e["promptId"] = prompt
    return e


def update(kind, text=None, **kw):
    u = {"sessionUpdate": kind}
    if text is not None:
        u["content"] = {"type": "text", "text": text}
    u.update(kw)
    return {"sessionId": "s", "update": u}


class Convert(unittest.TestCase):
    def setUp(self):
        self.a = code_agents.QwenAdapter(http=FakeDaemon())
        self.live = self.a._begin("s", "c")

    def test_user_message_carries_its_prompt_id(self):
        f = self.a._convert(self.live, env("session_update", update("user_message_chunk", "hi"), "p9"))
        self.assertEqual(f, [{"type": "user_chunk", "text": "hi", "pid": "p9"}])

    def test_turn_end_carries_where_to_fork(self):
        e = env("turn_complete", {"stopReason": "end_turn", "branchPoint": {"assistantRecordUuid": "a", "checkpointUuid": "c1"}}, "p9")
        self.assertEqual(self.a._convert(self.live, e),
                         [{"type": "turn_end", "reason": "complete", "pid": "p9", "branch": "c1", "stop_reason": "end_turn"}])
        # a turn without a branch point (an older daemon, a cancelled turn) is a plain turn_end
        self.assertEqual(self.a._convert(self.live, env("turn_cancelled", {}, None, 2)), [{"type": "turn_end", "reason": "cancelled"}])

    def test_rewound_replays_the_history_left_and_asks_nothing(self):
        replay = [env("session_update", update("user_message_chunk", "one"), "p1", 1),
                  env("permission_request", {"requestId": "r1", "toolCall": {"toolCallId": "t1", "kind": "execute",
                      "rawInput": {"command": "ls"}}, "options": []}, "p1", 2),
                  env("session_update", update("agent_message_chunk", "ok"), "p1", 3)]
        out = self.a._convert(self.live, env("session_rewound", {"promptId": "x", "replay": replay}, None, 50))
        self.assertEqual([f["type"] for f in out], ["rewound", "user_chunk", "permission", "message_chunk"])
        self.assertTrue(out[2]["settled"])        # shown, never voted on
        # the live stream goes on after the event itself, not after the old events replayed inside it
        self.assertEqual(self.live.last_id, 50)


class Adapter(unittest.TestCase):
    def setUp(self):
        self.d = FakeDaemon()
        self.a = code_agents.QwenAdapter(http=self.d)
        self.a._begin("sess-0001", "c1")

    def test_points_say_what_a_rewind_would_change(self):
        self.assertEqual(self.a.rewind_points("sess-0001"),
                         [{"pid": "p1", "files": 3, "insertions": 3, "deletions": 0},
                          {"pid": "p2", "files": 2, "insertions": 2, "deletions": 0},
                          {"pid": "p3", "files": 1, "insertions": 1, "deletions": 0}])

    def test_rewinding_files_goes_back_one_turn_at_a_time_newest_first(self):
        r = self.a.rewind("sess-0001", "p1", True)
        rewinds = [c for c in self.d.calls if c[1].endswith("/rewind")]
        self.assertEqual([c[2]["promptId"][-1] for c in rewinds], ["3", "2", "1"])
        self.assertTrue(all(c[2]["rewindFiles"] and c[3] == "c1" for c in rewinds))
        self.assertEqual(r, {"files": ["/p/f2.txt", "/p/f1.txt", "/p/f0.txt"], "failed": []})

    def test_conversation_only_is_one_rewind_that_leaves_files_alone(self):
        r = self.a.rewind("sess-0001", "p2", False)
        rewinds = [c for c in self.d.calls if c[1].endswith("/rewind")]
        self.assertEqual([(c[2]["promptId"][-1], c[2]["rewindFiles"]) for c in rewinds], [("2", False)])
        self.assertEqual(r["files"], [])

    def test_unknown_message_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.a.rewind("sess-0001", "nope", True)
        self.assertFalse([c for c in self.d.calls if c[1].endswith("/rewind")])

    def test_fork_branches_at_the_checkpoint(self):
        sid = self.a.fork("sess-0001", "/p", "c1")
        self.assertEqual(sid, self.d.made[-1])
        self.assertEqual([c[2] for c in self.d.calls if c[1].endswith("/branch")], [{"atRecordId": "c1"}])
        with self.assertRaisesRegex(RuntimeError, "branch point"):
            self.a.fork("sess-0001", "/p", "bad")


class Plain:
    """An adapter that can't rewind or fork."""
    name, label = "plain", "Plain agent"
    capabilities = {"resume": False, "options": {}}

    def open(self, project, prefs=None):
        return "plain-0001", project

    def load(self, sid, project):
        return [], project

    def events(self, sid, stopped):
        while not stopped():
            time.sleep(0.02)
        return
        yield


class Rewinding(Plain):
    capabilities = {"resume": False, "options": {}, "rewind": True, "fork": True}

    def __init__(self):
        self.q, self.cond, self.rewound, self.forked = [], threading.Condition(), [], []

    def push(self, *frames):
        with self.cond:
            self.q.extend(frames)
            self.cond.notify_all()

    def events(self, sid, stopped):
        while not stopped():
            with self.cond:
                if not self.q:
                    self.cond.wait(0.05)
                    continue
                f = self.q.pop(0)
            yield f

    def rewind_points(self, sid):
        return [{"pid": "p1", "files": 1, "insertions": 1, "deletions": 0}]

    def rewind(self, sid, pid, files=True):
        self.rewound.append((sid, pid, files))
        self.push({"type": "rewound"}, {"type": "user_chunk", "text": "kept", "pid": "p0"})
        return {"files": [], "failed": []}

    def fork(self, sid, project, at):
        self.forked.append((sid, at))
        return "plain-0002"


def wait_for(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class HubRewind(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.P = os.path.realpath(self.tmp.name)
        self.agent = Rewinding()
        self.hub = code_bridge.Hub({"plain": self.agent})
        self.s = self.hub.open_new(self.P)

    def tearDown(self):
        self.hub.close_all()
        self.tmp.cleanup()

    def test_rewound_resets_pages_and_leaves_only_the_history_kept(self):
        self.agent.push({"type": "user_chunk", "text": "one", "pid": "p1"}, {"type": "message_chunk", "text": "a"})
        self.assertTrue(wait_for(lambda: len(self.s.frames) == 2))
        before = self.s.n
        self.hub.rewind(self.s.id, "p1", True)
        self.assertTrue(wait_for(lambda: any(f.get("text") == "kept" for f in self.s.frames)))
        self.assertEqual([f["type"] for f in self.s.frames], ["reset", "user_chunk"])
        # numbering goes on, so a page that had reached `before` still gets the reset
        self.assertGreater(self.s.frames[0]["n"], before)
        self.assertEqual(self.agent.rewound, [(self.s.id, "p1", True)])

    def test_not_while_the_agent_is_working_or_waiting(self):
        self.s.busy = True
        with self.assertRaisesRegex(RuntimeError, "Wait for the reply"):
            self.hub.rewind(self.s.id, "p1")
        self.s.busy = False
        self.s.pending["r1"] = {}
        with self.assertRaisesRegex(RuntimeError, "Wait for the reply"):
            self.hub.rewind(self.s.id, "p1")
        self.assertEqual(self.agent.rewound, [])

    def test_fork_keeps_the_sessions_settings(self):
        self.hub.set_prefs(self.s.id, {"mode": "auto", "effort": "low"})
        new = self.hub.fork(self.s.id, self.P, "c9")
        self.assertEqual((new, self.agent.forked), ("plain-0002", [(self.s.id, "c9")]))
        self.assertEqual(self.hub.prefs.get(new)["effort"], "low")

    def test_an_agent_without_the_feature_says_so(self):
        hub = code_bridge.Hub({"plain": Plain()})
        s = hub.open_new(self.P)
        for call in (lambda: hub.rewind(s.id, "p1"), lambda: hub.fork(s.id, self.P, "c"), lambda: hub.rewind_points(s.id)):
            with self.assertRaisesRegex(RuntimeError, "can't"):
                call()
        hub.close_all()


class Routes(Base):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.home, "Qwen Code")
        self.fake = FakeDaemon()
        codemode._hub = code_bridge.Hub(code_agents.QwenAdapter(http=self.fake), ceiling=codemode._session_ceiling,
                                        agent_of=codemode._agent_of)

    def new(self, email="me@x.com"):
        _, h = run("POST", "/api/code/sessions", body={"project": self.proj}, email=email)
        self.assertEqual(h.status, 200, h.body)
        return h.body["id"]

    def test_points_then_rewind(self):
        sid = self.new()
        _, h = run("GET", f"/api/code/sessions/{sid}/rewind", {"project": [self.proj]})
        self.assertEqual((h.status, [p["pid"] for p in h.body["points"]]), (200, ["p1", "p2", "p3"]))
        _, h = run("POST", f"/api/code/sessions/{sid}/rewind", body={"project": self.proj, "prompt": "p2", "files": False})
        self.assertEqual(h.status, 200, h.body)
        self.assertEqual([(c[2]["promptId"][-1], c[2]["rewindFiles"]) for c in self.fake.calls if c[1].endswith("/rewind")],
                         [("2", False)])

    def test_rewind_needs_a_message_and_the_owner(self):
        sid = self.new()
        _, h = run("POST", f"/api/code/sessions/{sid}/rewind", body={"project": self.proj})
        self.assertEqual(h.status, 400)
        codemode.configure({"code_users": ["Me@X.com", "B@x.com"], "code_daemon": "http://127.0.0.1:9",
                            "code_home": self.code_home, "code_service": None, "require_access": True,
                            "code_containers": os.path.join(self.root, "containers")}, self.store, home=self.home)
        codemode._hub = code_bridge.Hub(code_agents.QwenAdapter(http=self.fake), ceiling=codemode._session_ceiling,
                                        agent_of=codemode._agent_of)
        for method, path, body in [("GET", "rewind", None), ("POST", "rewind", {"prompt": "p1", "project": self.proj}),
                                   ("POST", "fork", {"at": "c1", "project": self.proj})]:
            _, h = run(method, f"/api/code/sessions/{sid}/{path}", {"project": [self.proj]}, body=body, email="b@x.com")
            self.assertEqual(h.status, 403, (path, h.body))
        self.assertEqual([c for c in self.fake.calls if c[1].endswith("/rewind") or c[1].endswith("/branch")], [])

    def test_fork_is_a_new_session_of_the_same_owner_and_agent(self):
        sid = self.new()
        _, h = run("POST", f"/api/code/sessions/{sid}/fork", body={"project": self.proj, "at": "c1"})
        self.assertEqual(h.status, 200, h.body)
        new = h.body["id"]
        self.assertNotEqual(new, sid)
        self.assertEqual((h.body["agent"], h.body["environment"], h.body["project"]), ("qwen", "local", self.proj))
        self.assertEqual(codemode._owner_of(new), codemode._owner_of(sid))
        self.assertEqual(codemode._agent_of(new), "qwen")
        _, h = run("POST", f"/api/code/sessions/{sid}/fork", body={"project": self.proj})
        self.assertEqual(h.status, 400)
        _, h = run("POST", f"/api/code/sessions/{sid}/fork", body={"project": self.proj, "at": "bad"})
        self.assertEqual(h.status, 502)
        self.assertIn("branch point", h.body["error"])


if __name__ == "__main__":
    unittest.main()
