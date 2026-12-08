"""The running processes a Code session reports to the side panel (Qwen Code's task status, shared daemon and
private ACP process). Claude Code's are covered in test_code_claude.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401
from shiel.code import code_acp  # noqa: E402
from shiel.code import code_agents  # noqa: E402

REPLY = {"v": 1, "sessionId": "s", "tasks": [
    {"kind": "shell", "id": "bg_1", "label": "Dev server", "status": "running", "command": "npm run dev",
     "runtimeMs": 65400},
    {"kind": "agent", "id": "a_1", "label": "scout: find files", "status": "running", "runtimeMs": 900},
    {"kind": "shell", "id": "bg_0", "label": "old", "status": "completed", "command": "ls", "runtimeMs": 5},
    "junk"]}
LISTED = [{"id": "bg_1", "kind": "shell", "label": "Dev server", "command": "npm run dev", "seconds": 65},
          {"id": "a_1", "kind": "agent", "label": "scout: find files", "command": None, "seconds": 0}]


class FakeHTTP:
    def __init__(self, status, reply):
        self.status, self.reply, self.calls = status, reply, []

    def call(self, method, path, body=None, timeout=15, headers=None):
        self.calls.append((method, path, timeout))
        return self.status, self.reply


class QwenDaemon(unittest.TestCase):
    def test_only_running_tasks_are_listed(self):
        http = FakeHTTP(200, REPLY)
        self.assertEqual(code_agents.QwenAdapter(http=http).tasks("s"), LISTED)
        self.assertEqual(http.calls[0][:2], ("GET", "/session/s/tasks"))

    def test_an_older_daemon_lists_nothing(self):
        self.assertEqual(code_agents.QwenAdapter(http=FakeHTTP(404, None)).tasks("s"), [])


class PrivateProcess(unittest.TestCase):
    def adapter(self, method, alive=True):
        asked = []

        class Rpc:
            def request(_, m, params, timeout=60):
                asked.append((m, params))
                return REPLY
        Rpc.alive = alive
        a = code_acp.AcpAdapter.__new__(code_acp.AcpAdapter)
        a.defn = {"tasks_method": method} if method else {}
        s = type("S", (), {"rpc": Rpc(), "agent_sid": "agent-1"})()
        a._sess = lambda sid: s
        return a, asked

    def test_asks_the_agent_when_its_definition_says_how(self):
        a, asked = self.adapter("qwen/status/session/tasks")
        self.assertEqual(a.tasks("s"), LISTED)
        self.assertEqual(asked, [("qwen/status/session/tasks", {"sessionId": "agent-1"})])

    def test_asks_nothing_of_other_agents_or_stopped_processes(self):
        for method, alive in ((None, True), ("qwen/status/session/tasks", False)):
            a, asked = self.adapter(method, alive)
            self.assertEqual((a.tasks("s"), asked), ([], []))

    def test_the_shipped_qwen_definition_names_the_method(self):
        self.assertEqual(code_acp.load_definitions()["qwen-acp"]["tasks_method"], "qwen/status/session/tasks")


if __name__ == "__main__":
    unittest.main()
