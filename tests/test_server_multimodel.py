"""Hermetic unit tests for multi-model selection, Broker routing, runtime endpoints,
fast-helper fallback, and internal image reclaim in server.py.
Run:  ./venv/bin/python -m unittest tests/test_server_multimodel.py -v
"""
import copy
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (scratch config dir, never ~/.config/shiel)
import server  # noqa: E402
from shiel.chat import compaction, store  # noqa: E402
from shiel.mcp import connectors  # noqa: E402
from shiel.ops import telemetry as _telemetry  # noqa: E402
from shiel.runtime import registry  # noqa: E402
from test_tool_loop import FakeResp, sse, text_reply  # noqa: E402


class RecordingConn:
    """Fake HTTPConnection/HTTPSConnection that captures host, headers, and JSON body."""

    script = []
    requests = []
    sock = None

    def __init__(self, host, port=None, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None, headers=None):
        parsed = json.loads(body) if body else None
        RecordingConn.requests.append({
            "host": self.host,
            "port": self.port,
            "method": method,
            "path": path,
            "headers": dict(headers or {}),
            "body": parsed,
        })

    def getresponse(self):
        return FakeResp(RecordingConn.script.pop(0))

    def close(self):
        pass


class FakeStartHandler:
    """Minimal Handler stand-in for Handler._start()."""

    def __init__(self, body):
        self.body = body
        self.out = None

    def _json_body(self, *a):
        return self.body

    def _json(self, code, obj):
        self.out = (code, obj)


def _write_models_file(path, models, aliases=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "models": models,
            "aliases": aliases or {},
            "policy": dict(registry.DEFAULT_POLICY),
        }, f)


class MultiModelJobAndRoutingTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(self.dir)
        self.tele = _telemetry.Telemetry(os.path.join(self.dir, "t.db"))
        self.conn = connectors.Connectors(self.st, self.dir, {}, lambda e: False)
        RecordingConn.script = []
        RecordingConn.requests = []
        patches = [
            mock.patch.object(server, "STORE", self.st),
            mock.patch.object(server, "TELE", self.tele),
            mock.patch.object(server, "CONN", self.conn),
            mock.patch.object(server.NOTIFY, "update", lambda *a, **k: None),
            mock.patch.object(server.Job, "save", lambda self: None),
            mock.patch.object(server.Job, "_notify", lambda *a: None),
            mock.patch.object(server, "lora_loaded", lambda: True),
            mock.patch.object(server, "context_window", lambda *a: None),
            mock.patch.object(server.http.client, "HTTPConnection", RecordingConn),
            mock.patch.dict(server.JOBS, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_job_run_and_compact_preserve_req_model(self):
        RecordingConn.script = [text_reply("Summary."), text_reply("Done.")]
        job = server.Job("jobmodel01", None, chat_id="chat-1", msg_id="a1")
        plan = {
            "through": "u0",
            "auto": True,
            "before": 5000,
            "source": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            "rebuild": lambda: [{"role": "system", "content": "sys"}, {"role": "user", "content": "next"}],
        }
        job.run({"model": "custom-7b:unfiltered"}, False, [{"role": "user", "content": "next"}], compact=plan)
        self.assertEqual(job.status, "done")
        self.assertEqual(len(RecordingConn.requests), 2)
        self.assertEqual(RecordingConn.requests[0]["body"]["model"], "custom-7b:unfiltered")
        self.assertEqual(RecordingConn.requests[1]["body"]["model"], "custom-7b:unfiltered")

        RecordingConn.requests.clear()
        RecordingConn.script = [text_reply("Hi")]
        job2 = server.Job("jobmodel02", None, chat_id="chat-2", msg_id="a2")
        job2.run({"model": "qwen-coder-14b"}, False, [{"role": "user", "content": "code"}])
        self.assertEqual(RecordingConn.requests[0]["body"]["model"], "qwen-coder-14b")

    def test_start_selects_chat_model_and_radiance_lora(self):
        captured = []

        def fake_thread(target=None, args=(), **k):
            class T:
                def start(self_t):
                    captured.append(args[0])
            return T()

        owner = store.owner_key("me@x")
        settings = server.ensure_settings(owner)
        unfiltered = next(p for p in settings["profiles"] if p["id"] == "unfiltered")
        self.assertGreater(unfiltered["lora"], 0)

        doc = {
            "id": "chat-m1",
            "title": "Test",
            "profile": "unfiltered",
            "messages": [
                {"id": "u1", "role": "user", "text": "hello"},
                {"id": "a1", "role": "assistant", "content": "", "streaming": True},
            ],
        }
        h = FakeStartHandler({
            "chat": copy.deepcopy(doc),
            "rev": None,
            "assistant_id": "a1",
            "web": False,
            "params": {"model": "  my-model-30b  ", "lora": [{"id": 0, "scale": 1.0}]},
        })
        with mock.patch.object(server.threading, "Thread", fake_thread), \
                mock.patch.dict(server._LORA_PROTO, {"protocol": "radiance", "adapter": "unfiltered"}):
            server.Handler._start(h, "me@x", owner)

        self.assertEqual(h.out[0], 201)
        self.assertEqual(captured[-1]["model"], "my-model-30b:unfiltered")
        self.assertNotIn("lora", captured[-1])
        saved = self.st.get_chat(owner, "chat-m1")
        self.assertEqual(saved["model"], "my-model-30b")

        # Next turn without params.model keeps chat["model"]
        doc2 = copy.deepcopy(saved)
        rev2 = doc2.pop("rev")
        doc2["messages"] += [
            {"id": "u2", "role": "user", "text": "again"},
            {"id": "a2", "role": "assistant", "content": "", "streaming": True},
        ]
        h2 = FakeStartHandler({
            "chat": doc2,
            "rev": rev2,
            "assistant_id": "a2",
            "web": False,
            "params": {},
        })
        with mock.patch.object(server.threading, "Thread", fake_thread):
            server.Handler._start(h2, "me@x", owner)
        self.assertEqual(h2.out[0], 201)
        self.assertEqual(captured[-1]["model"], "my-model-30b")

    def test_round_sends_chat_id_header_and_emits_sse_comment_statuses(self):
        stream = (
            b": loading model...\n\n"
            b": loading model...\n\n"
            b": warming kv cache\n\n"
            + text_reply("Hello ", "world!")
        )
        RecordingConn.script = [stream]
        job = server.Job("jobstatus1", None, chat_id="chat-affinity-42", msg_id="a1")
        job.run({"model": "secondary-7b"}, False, [{"role": "user", "content": "hi"}])

        self.assertEqual(job.status, "done")
        self.assertEqual(RecordingConn.requests[0]["headers"].get("X-Shiel-Chat-Id"), "chat-affinity-42")
        statuses = [e["status"] for e in job.events if "status" in e and not e.get("done")]
        self.assertEqual(statuses, ["loading model...", "warming kv cache"])
        text = "".join(e["c"] for e in job.events if "c" in e)
        self.assertEqual(text, "Hello world!")

    def test_chat_upstream_parts_prefers_broker_when_configured(self):
        with mock.patch.dict(server.CFG, {"broker": "http://127.0.0.1:8088", "api_models_from": ""}, clear=False):
            parts = server._chat_upstream_parts()
            self.assertEqual((parts.hostname, parts.port), ("127.0.0.1", 8088))
        with mock.patch.dict(server.CFG, {"broker": "", "use_broker_for_chat": True, "api_models_from": "http://127.0.0.1:8089"}, clear=False):
            parts = server._chat_upstream_parts()
            self.assertEqual((parts.hostname, parts.port), ("127.0.0.1", 8089))
        with mock.patch.dict(server.CFG, {"broker": "", "use_broker_for_chat": False, "api_models_from": "http://127.0.0.1:8089"}, clear=False):
            self.assertEqual(server._chat_upstream_parts(), server.UP)


class ContextAndFastModelTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.models_path = os.path.join(self.dir, "models.json")
        _write_models_file(
            self.models_path,
            models={
                server.MODEL_ID: {"name": "Primary", "engine": "llama", "ctx": 32768},
                "secondary-16k": {"name": "Secondary 16K", "engine": "llama", "ctx": 16384, "est_total_gb": 8.0},
                "huge-ctx": {"name": "Huge", "engine": "llama", "ctx": 9999999, "est_total_gb": 12.0},
                "fast-2b": {"name": "Fast 2B", "engine": "llama", "ctx": 8192, "pinned": True, "est_total_gb": 2.0},
            },
            aliases={"shiel:fast": "fast-2b"},
        )
        self.reg = registry.RegistryStore(config_path=self.models_path)
        patches = [
            mock.patch.object(server, "RUNTIME_REGISTRY", self.reg),
            mock.patch.dict(server._ctx_window, {"at": 0.0, "value": None}),
            mock.patch.dict(server._ctx_windows, {}, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_context_window_caches_per_model_and_respects_registry_ctx(self):
        props_calls = []

        def fake_upstream_json(path, **k):
            props_calls.append(path)
            return 200, {"default_generation_settings": {"n_ctx": 65536}}

        with mock.patch.object(server, "upstream_json", fake_upstream_json):
            self.assertEqual(server.context_window(), 65536)
            self.assertEqual(server.context_window("secondary-16k"), 16384)
            self.assertEqual(server.context_window("huge-ctx"), compaction.MAX_WINDOW)
            self.assertEqual(len(props_calls), 1)  # secondary models came from registry, not /props

        # Default model falls back to registry ctx when /props is unavailable
        server._ctx_window.update(at=0.0, value=None)
        with mock.patch.object(server, "upstream_json", side_effect=OSError("down")):
            self.assertEqual(server.context_window(), 32768)

    def test_fast_model_helpers_fallback_to_default_model_on_error(self):
        self.assertEqual(server.fast_model_id(), "fast-2b")
        calls = []

        def fake_upstream(path, method, body, timeout=10):
            calls.append(body["model"])
            if body["model"] == "fast-2b":
                return 503, {"error": "busy"}
            return 200, {"choices": [{"message": {"content": "Title: Fallback title\nGist: Worked via primary."}}]}

        chat = {"id": "c1", "messages": [{"role": "user", "text": "hello world"}]}
        with mock.patch.object(server, "upstream_json", fake_upstream), \
                mock.patch.object(server, "record_usage", lambda *a, **k: None):
            title, gist = server.make_title(chat)
        self.assertEqual(calls, ["fast-2b", server.MODEL_ID])
        self.assertEqual((title, gist), ("Fallback title", "Worked via primary."))


class HandlerMultiModelEndpointsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.models_path = os.path.join(self.dir, "models.json")
        _write_models_file(
            self.models_path,
            models={
                server.MODEL_ID: {"name": "Primary 35B", "engine": "llama", "ctx": 65536, "vision": True, "est_total_gb": 22.0},
                "coder-7b": {"name": "Coder 7B", "engine": "llama", "ctx": 32768, "pinned": True, "est_total_gb": 5.0},
            },
            aliases={"shiel:fast": "coder-7b"},
        )
        self.reg = registry.RegistryStore(config_path=self.models_path)
        self.cfg_patch = mock.patch.dict(server.CFG, {
            "admins": ["admin@x"],
            "broker": "",
            "api_models_from": "",
        }, clear=False)
        self.reg_patch = mock.patch.object(server, "RUNTIME_REGISTRY", self.reg)
        self.up_patch = mock.patch.object(server, "upstream_json", side_effect=OSError("no upstream"))
        self.cfg_patch.start()
        self.reg_patch.start()
        self.up_patch.start()
        self.addCleanup(self.cfg_patch.stop)
        self.addCleanup(self.reg_patch.stop)
        self.addCleanup(self.up_patch.stop)

    def req(self, method, path, body=None, email="user@x", headers=None):
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        with mock.patch.object(server.Handler, "_authorize", lambda self: (True, email)):
            c = http.client.HTTPConnection(*self.httpd.server_address, timeout=5)
            c.request(method, path, body=raw, headers=hdrs)
            r = c.getresponse()
            data = json.loads(r.read() or b"null")
            c.close()
            return r.status, data

    def test_greeting_endpoint_answers(self):
        # The handler has no .account (reply jobs do): this crashed, and the tunnel showed a 502.
        with mock.patch.object(server, "greeting_line", return_value="Hi there") as line:
            st, doc = self.req("GET", "/api/profiles/normal/greeting")
        self.assertEqual((st, doc), (200, {"line": "Hi there"}))
        self.assertEqual(line.call_args.args[3], "user@x")

    def test_models_and_config_return_multimodel_metadata(self):
        st, models_doc = self.req("GET", "/api/models", email="user@x")
        self.assertEqual(st, 200)
        self.assertEqual(models_doc["default"], server.MODEL_ID)
        self.assertTrue(models_doc["multi_model"])
        self.assertEqual([m["id"] for m in models_doc["models"]], [server.MODEL_ID, "coder-7b"])
        self.assertIn("shiel:fast", models_doc["aliases"])

        st, cfg_doc = self.req("GET", "/api/config", email="user@x")
        self.assertEqual(st, 200)
        self.assertTrue(cfg_doc["multi_model"])
        self.assertEqual(len(cfg_doc["models"]), 2)

        # Broker-backed /api/models prefers live Broker state when reachable
        broker_reply = {
            "default": server.MODEL_ID,
            "aliases": {"shiel:fast": "coder-7b"},
            "models": [
                {"id": server.MODEL_ID, "name": "Primary 35B", "state": "loaded", "vision": True, "ctx": 65536, "est_total_gb": 22.0},
                {"id": "coder-7b", "name": "Coder 7B", "state": "sleeping", "pinned": True, "ctx": 32768, "est_total_gb": 5.0},
            ],
        }
        with mock.patch.dict(server.CFG, {"broker": "http://127.0.0.1:8088"}, clear=False), \
                mock.patch.object(server, "broker_json", return_value=(200, broker_reply)):
            st, live = self.req("GET", "/api/models", email="user@x")
        self.assertEqual(st, 200)
        self.assertEqual([m["state"] for m in live["models"]], ["loaded", "sleeping"])

    def test_runtime_status_and_discover_enforce_admin_and_fallback(self):
        self.assertEqual(self.req("GET", "/api/runtime/status", email="user@x")[0], 403)
        self.assertEqual(self.req("POST", "/api/models/discover", {}, email="user@x")[0], 403)
        self.assertEqual(self.req("POST", "/api/models/load", {"model": "coder-7b"}, email="user@x")[0], 403)
        self.assertEqual(self.req("PUT", "/api/models", {"aliases": {}}, email="user@x")[0], 403)

        st, status_doc = self.req("GET", "/api/runtime/status", email="admin@x")
        self.assertEqual(st, 200)
        self.assertIn("memory", status_doc)
        self.assertEqual(status_doc["queued_turns"], 0)
        self.assertEqual(len(status_doc["models"]), 2)

        fake_spec = registry.ModelSpec(id="found-gguf", name="Found GGUF", path="/tmp/found.gguf", ctx=8192)
        with mock.patch.object(server.registry, "discover_local_models", return_value=[fake_spec]):
            st, disc = self.req("POST", "/api/models/discover", {}, email="admin@x")
        self.assertEqual(st, 200)
        self.assertEqual([m["id"] for m in disc["models"]], ["found-gguf"])

        # /api/models/load requires a broker when none is configured
        st, err = self.req("POST", "/api/models/load", {"model": "coder-7b"}, email="admin@x")
        self.assertEqual(st, 503)

        # With broker configured, /api/models/load forwards to /api/runtime/models/load
        with mock.patch.dict(server.CFG, {"broker": "http://127.0.0.1:8088"}, clear=False), \
                mock.patch.object(server, "broker_json", return_value=(200, {"state": "loaded"})) as bj:
            st, loaded = self.req("POST", "/api/models/load", {"model": "coder-7b"}, email="admin@x")
        self.assertEqual(st, 200)
        self.assertEqual(loaded["state"], "loaded")
        bj.assert_called_once()
        self.assertEqual(bj.call_args[0][:2], ("POST", "/api/runtime/models/load"))

        # PUT /api/models updates local RegistryStore when no broker is configured
        st, put_res = self.req("PUT", "/api/models", {"aliases": {"shiel:fast": server.MODEL_ID}}, email="admin@x")
        self.assertEqual(st, 200)
        self.assertEqual(self.reg.aliases()["shiel:fast"]["model"], server.MODEL_ID)

    def test_internal_image_reclaim_auth_and_wiring(self):
        fake_svc = mock.Mock()
        fake_svc.reclaim_now.return_value = True

        def call_reclaim(headers=None, peer="127.0.0.1"):
            c = http.client.HTTPConnection(*self.httpd.server_address, timeout=5)
            c.request("POST", "/api/internal/image/reclaim", body=b"{}", headers=headers or {"Content-Type": "application/json"})
            r = c.getresponse()
            data = json.loads(r.read() or b"null")
            c.close()
            return r.status, data

        with mock.patch.object(server.imagegen, "SERVICE", fake_svc):
            # Missing or wrong key rejected (hermetic.py writes sk-test-not-a-real-key)
            self.assertEqual(call_reclaim()[0], 401)
            self.assertEqual(call_reclaim({"Authorization": "Bearer wrong"})[0], 401)
            # Proxy headers rejected even with valid key
            self.assertEqual(call_reclaim({"Authorization": "Bearer sk-test-not-a-real-key", "X-Forwarded-For": "1.2.3.4"})[0], 403)
            # Valid key from loopback succeeds and invokes reclaim_now()
            st, res = call_reclaim({"Authorization": "Bearer sk-test-not-a-real-key"})
            self.assertEqual((st, res), (200, {"reclaimed": True}))
            fake_svc.reclaim_now.assert_called_once()

        # Non-loopback client_address is rejected directly
        h = server.Handler.__new__(server.Handler)
        h.client_address = ("192.168.1.50", 12345)
        h.headers = {"Authorization": "Bearer sk-test-not-a-real-key"}
        sent = []
        h._json = lambda code, obj: sent.append((code, obj))
        h._internal_image_reclaim()
        self.assertEqual(sent[0][0], 403)

        # Startup wiring populates imagegen.CFG["broker"] and reclaim_url when unconfigured
        with mock.patch.dict(server.CFG, {"broker": "http://127.0.0.1:8088", "port": 8099}, clear=False), \
                mock.patch.dict(server.imagegen.CFG, {"broker": "", "reclaim_url": ""}, clear=False):
            server._wire_imagegen_broker()
            self.assertEqual(server.imagegen.CFG["broker"], "http://127.0.0.1:8088")
            self.assertEqual(server.imagegen.CFG["reclaim_url"], "http://127.0.0.1:8099/api/internal/image/reclaim")


if __name__ == "__main__":
    unittest.main()
