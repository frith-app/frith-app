"""Tests for the reply's tool loop in server.py (fake model server, no network).
Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
import server  # noqa: E402
import tempfile as _tempfile  # noqa: E402
from shiel.ops import telemetry as _telemetry  # noqa: E402

# keep test replies out of the real admin dashboard
server.TELE = _telemetry.Telemetry(os.path.join(_tempfile.mkdtemp(), "telemetry.db"))


def sse(*chunks):
    """A streamed /v1/chat/completions body made of the given chunk dicts."""
    out = b""
    for c in chunks:
        out += b"data: " + json.dumps(c).encode() + b"\n\n"
    return out + b"data: [DONE]\n\n"


def tool_call_reply(n):
    return sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"call_{n}", "function": {
        "name": "web_search", "arguments": json.dumps({"query": f"q{n}"})}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})


def text_reply(*pieces):
    return sse(*[{"choices": [{"delta": {"content": p}}]} for p in pieces],
               {"choices": [{"delta": {}, "finish_reason": "stop"}]})


class FakeResp:
    status = 200

    def __init__(self, data):
        self.data = data

    def read1(self, n):
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk


class FakeConn:
    """Stands in for http.client.HTTPConnection: replays scripted replies, records request bodies."""
    script = []
    bodies = []
    sock = None

    def __init__(self, *a, **k):
        pass

    def request(self, method, path, body=None, headers=None):
        FakeConn.bodies.append(json.loads(body))

    def getresponse(self):
        return FakeResp(FakeConn.script.pop(0))

    def close(self):
        pass


class ToolLoop(unittest.TestCase):
    def setUp(self):
        FakeConn.script, FakeConn.bodies = [], []
        patches = [
            mock.patch.object(server.http.client, "HTTPConnection", FakeConn),
            mock.patch.object(server.tools, "run_tool", lambda name, args, **k: ("some results", {"ok": True})),
            mock.patch.object(server.Job, "save", lambda self: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_job(self):
        job = server.Job("testjob00000", None)
        messages = [{"role": "user", "content": "find things"}]
        job.run({}, True, messages)
        text = "".join(e["c"] for e in job.events if "c" in e)
        return job, text

    def test_last_round_keeps_tools_but_forbids_them_and_asks_for_an_answer(self):
        FakeConn.script = [tool_call_reply(i) for i in range(server.MAX_TOOL_ROUNDS)] + [text_reply("Answer.")]
        job, text = self.run_job()
        self.assertEqual(len(FakeConn.bodies), server.MAX_TOOL_ROUNDS + 1)
        for b in FakeConn.bodies[:-1]:
            self.assertIn("tools", b)
            self.assertNotIn("tool_choice", b)
        last = FakeConn.bodies[-1]
        self.assertIn("tools", last)                  # same prompt prefix, so the prompt cache is reused
        self.assertEqual(last["tool_choice"], "none")
        self.assertEqual(last["messages"][-1]["role"], "tool")
        self.assertTrue(last["messages"][-1]["content"].endswith(server.TOOL_LIMIT_NOTE))
        self.assertEqual(text, "Answer.")
        self.assertEqual(job.status, "done")

    def test_stray_tool_call_text_is_hidden_and_explained(self):
        FakeConn.script = [tool_call_reply(i) for i in range(server.MAX_TOOL_ROUNDS)] + [text_reply(
            "Here is what I found so far.", "\n\n", "<tool_call>", "\n<function=web_search>\n<parameter=query>\nmore\n",
            "</parameter>\n</function>\n", "</tool_call>")]
        job, text = self.run_job()
        self.assertNotIn("<tool_call>", text)
        self.assertNotIn("<function=", text)
        self.assertTrue(text.startswith("Here is what I found so far."))
        self.assertIn(str(server.MAX_TOOL_ROUNDS), text)  # the notice names the limit

    def test_stray_tool_call_split_across_pieces_is_hidden(self):
        FakeConn.script = [text_reply("Checking.", "<tool", "_call>\n<function=web_search>", "</tool_call>")]
        job, text = self.run_job()
        self.assertNotIn("<tool", text)
        self.assertTrue(text.startswith("Checking."))

    def test_ordinary_reply_is_untouched(self):
        FakeConn.script = [tool_call_reply(0), text_reply("A <b>tag</b> and a < sign.")]
        job, text = self.run_job()
        self.assertEqual(text, "A <b>tag</b> and a < sign.")
        self.assertNotIn("tool_choice", FakeConn.bodies[-1])


if __name__ == "__main__":
    unittest.main()
