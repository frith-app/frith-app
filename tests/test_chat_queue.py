"""Tests for chat queue, mid-session steer/interrupt backend support, and UI contracts.
Run:  venv/bin/python -m unittest tests.test_chat_queue -v"""
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import hermetic  # noqa: E402,F401
import server  # noqa: E402
from shiel.accounts import admin  # noqa: E402
from shiel.ops import telemetry as _telemetry  # noqa: E402

server.TELE = _telemetry.Telemetry(os.path.join(tempfile.mkdtemp(), "telemetry.db"))


def _sse(*chunks):
    out = b""
    for c in chunks:
        out += b"data: " + json.dumps(c).encode() + b"\n\n"
    return out + b"data: [DONE]\n\n"


class _SteerableResp:
    status = 200

    def __init__(self, chunks, gate=None):
        self.chunks = list(chunks)
        self.gate = gate
        self.idx = 0

    def read1(self, n):
        if self.gate and self.idx == 1:
            self.gate.wait(timeout=2)
        if self.idx >= len(self.chunks):
            return b""
        piece = self.chunks[self.idx]
        self.idx += 1
        return piece


class _FakeSock:
    def __init__(self):
        self.shutdown_calls = 0

    def shutdown(self, how):
        self.shutdown_calls += 1


class _FakeConn:
    script = []
    socks = []

    def __init__(self, *a, **k):
        self.sock = _FakeSock()
        _FakeConn.socks.append(self.sock)

    def request(self, method, path, body=None, headers=None):
        pass

    def getresponse(self):
        item = _FakeConn.script.pop(0)
        return item() if callable(item) else item

    def close(self):
        pass


class JobSteerTests(unittest.TestCase):
    def setUp(self):
        _FakeConn.script = []
        _FakeConn.socks = []
        patches = [
            mock.patch.object(server.http.client, "HTTPConnection", _FakeConn),
            mock.patch.object(server.Job, "save", lambda self: None),
            mock.patch.object(server.Job, "_notify", lambda self, *a: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_steer_during_tool_finishes_active_tool_and_skips_remaining(self):
        calls_run = []
        two_tools = _sse(
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "c1", "function": {"name": "web_search", "arguments": '{"query":"a"}'}},
                {"index": 1, "id": "c2", "function": {"name": "web_search", "arguments": '{"query":"b"}'}},
            ]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        )
        _FakeConn.script = [_SteerableResp([two_tools])]
        job = server.Job("steerjob1", None)

        def fake_tool(name, args, **kw):
            calls_run.append(args["query"])
            # User steers while the first tool is executing: active tool must finish cleanly!
            self.assertFalse(kw["should_stop"]())
            job.steer()
            self.assertFalse(kw["should_stop"]())
            return "tool-result-a", {"ok": True}

        with mock.patch.object(server.tools, "run_tool", fake_tool):
            job.run({}, True, [{"role": "user", "content": "search two things"}])

        self.assertEqual(calls_run, ["a"])
        self.assertEqual(job.status, "steered")
        self.assertEqual(len(_FakeConn.socks), 1)
        # In-tool steer must NOT shut down the HTTP socket while the tool runs
        self.assertEqual(_FakeConn.socks[0].shutdown_calls, 0)
        done_evs = [e for e in job.events if e.get("done")]
        self.assertEqual(done_evs[-1]["status"], "steered")
        folded = server.fold_events(job.events)
        self.assertTrue(folded.get("steered"))
        self.assertFalse(folded.get("stopped"))
        self.assertEqual(len(folded.get("steps", [])), 1)
        self.assertTrue(folded["steps"][0]["ok"])

    def test_steer_during_streaming_stops_stream_and_keeps_partial_content(self):
        gate = threading.Event()
        chunk1 = b"data: " + json.dumps({"choices": [{"delta": {"content": "Partial text."}}]}).encode() + b"\n\n"
        chunk2 = b"data: " + json.dumps({"choices": [{"delta": {"content": "never reached"}}]}).encode() + b"\n\n"
        _FakeConn.script = [_SteerableResp([chunk1, chunk2], gate=gate)]
        job = server.Job("steerjob2", None)

        t = threading.Thread(target=job.run, args=({}, True, [{"role": "user", "content": "write essay"}]))
        t.start()
        # Wait until first chunk is emitted
        deadline = threading.Event()
        while not any("c" in e for e in job.events):
            deadline.wait(0.01)
        job.steer()
        gate.set()
        t.join(timeout=3)

        self.assertEqual(job.status, "steered")
        self.assertGreaterEqual(_FakeConn.socks[0].shutdown_calls, 1)
        folded = server.fold_events(job.events)
        self.assertEqual(folded["content"], "Partial text.")
        self.assertTrue(folded.get("steered"))
        self.assertFalse(folded.get("error"))

    def test_steer_http_endpoint_and_admin_action(self):
        self.assertEqual(admin.action_kind("POST", "/api/jobs/:id/steer"), "chat.steer")
        job = server.Job("steerhttp1", "local")
        with server.JOBS_LOCK:
            server.JOBS[job.id] = job
        self.addCleanup(lambda: server.JOBS.pop(job.id, None))

        handler = server.Handler.__new__(server.Handler)
        handler.path = f"/api/jobs/{job.id}/steer"
        handler.headers = {"Host": "localhost"}
        handler.client_address = ("127.0.0.1", 12345)
        handler.wfile = io.BytesIO()
        sent = {}
        handler._authorize = lambda: (True, "local")
        handler._same_origin = lambda: True
        handler._json = lambda code, obj: sent.update(code=code, obj=obj)

        handler.do_POST()
        self.assertEqual(sent, {"code": 200, "obj": {"ok": True}})
        self.assertTrue(job.steered)

        sent.clear()
        handler.path = "/api/jobs/nonexistent_job_xyz/steer"
        handler.do_POST()
        self.assertEqual(sent["code"], 404)


class ChatQueueUIContractTests(unittest.TestCase):
    def test_index_html_places_queue_above_composer_controls(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        q_idx = html.index('id="chatQueue"')
        comp_idx = html.index('id="composer"')
        bar_idx = html.index('class="composer-bar"')
        self.assertLess(q_idx, comp_idx)
        self.assertLess(comp_idx, bar_idx)
        self.assertIn('id="stopReply"', html)
        self.assertIn('class="box-actions"', html)

    def test_chat_css_elevates_queue_and_provides_mobile_more_menu(self):
        css = (ROOT / "static" / "chat.css").read_text(encoding="utf-8")
        self.assertIn(".chat-queue", css)
        self.assertIn("var(--shadow-pop)", css)
        self.assertIn(".cq-tools", css)
        self.assertIn(".cq-more", css)
        self.assertRegex(css, r"@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)")

    def test_settings_and_app_js_include_mid_session_modes_and_shortcuts(self):
        api_js = (ROOT / "static" / "api.js").read_text(encoding="utf-8")
        settings_js = (ROOT / "static" / "settings.js").read_text(encoding="utf-8")
        app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for key in ("midSession", "pauseQueueOnStop", "upArrowEditsQueue"):
            self.assertIn(key, api_js)
            self.assertIn(key, settings_js)
            self.assertIn(key, app_js)
        for mode in ('"queue"', '"steer"', '"interrupt"'):
            self.assertIn(mode, settings_js)
            self.assertIn(mode, app_js)
        self.assertIn("/steer", app_js)
        self.assertIn("openQueueMenu", app_js)
        self.assertIn("ArrowUp", app_js)


if __name__ == "__main__":
    unittest.main()
