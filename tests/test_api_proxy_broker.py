"""End-to-end HTTP integration tests for api_proxy.py + ModelBroker multi-model routing.
Run: ./venv/bin/python -m unittest tests/test_api_proxy_broker.py -v
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: scratch config dir, never ~/.config/shiel)
import api_proxy  # noqa: E402
from shiel.accounts import api_keys  # noqa: E402
from shiel.runtime import MemorySnapshot, ModelBroker, RegistryStore  # noqa: E402


def _make_worker_handler(name, expected_key=None):
    """Build an HTTP handler class for a fake upstream model server."""

    class _WorkerHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        worker_name = name
        seen = []

        def log_message(self, *args):
            pass

        def _send_json(self, status, obj):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _check_auth(self):
            if not expected_key:
                return True
            auth = self.headers.get("Authorization") or ""
            xkey = self.headers.get("x-api-key") or ""
            if auth == f"Bearer {expected_key}" or xkey == expected_key:
                return True
            self._send_json(401, {"error": {"message": "Unauthorized"}})
            return False

        def do_GET(self):
            if self.path == "/health":
                return self._send_json(200, {"status": "ok", "worker": self.worker_name})
            if not self._check_auth():
                return
            if self.path == "/props":   # llama-server (shiel/runtime/compat.py probes it)
                return self._send_json(200, {"default_generation_settings": {"n_ctx": 4096}})
            if self.path == "/v1/models":
                return self._send_json(200, {
                    "object": "list",
                    "data": [
                        {"id": self.worker_name, "object": "model", "owned_by": "fake-worker"},
                        {"id": f"{self.worker_name}-extra", "object": "model", "owned_by": "fake-worker"},
                    ],
                })
            self._send_json(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            doc = json.loads(raw)
            self.seen.append({
                "path": self.path,
                "body": doc,
                "auth": self.headers.get("Authorization"),
                "x_api_key": self.headers.get("x-api-key"),
            })
            if not self._check_auth():
                return
            if doc.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                chunks = [
                    f'data: {{"worker":"{self.worker_name}","delta":"hi"}}\n\n'.encode("utf-8"),
                    b"data: [DONE]\n\n",
                ]
                for c in chunks:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(c), c))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                return
            self._send_json(200, {
                "worker": self.worker_name,
                "model": doc.get("model"),
                "lora": doc.get("lora"),
                "ok": True,
            })

    return _WorkerHTTPHandler


class _FakeBrokerWorker:
    """Fake EngineWorker mapping model IDs to real local ThreadingHTTPServer URLs."""

    def __init__(self, endpoints, *, load_delay_s=0.0, supports_checkpoint=True):
        self._lock = threading.RLock()
        self.endpoints = dict(endpoints)
        self.load_delay_s = float(load_delay_s)
        self.supports_checkpoint = supports_checkpoint
        self.loaded = set()
        self.sleeping = set()
        self.fail_load = set()
        self.events = []
        self.saved_slots = []
        self.restored_slots = []

    def load_model(self, spec, timeout_s=120.0):
        if self.load_delay_s > 0:
            time.sleep(self.load_delay_s)
        with self._lock:
            if spec.id in self.fail_load:
                raise RuntimeError(f"simulated load failure for {spec.id}")
            self.sleeping.discard(spec.id)
            self.loaded.add(spec.id)
            self.events.append(("load", spec.id))
            return self.endpoints[spec.id]

    def wake_model(self, model_id, spec=None, timeout_s=120.0):
        if self.load_delay_s > 0:
            time.sleep(self.load_delay_s)
        with self._lock:
            if model_id in self.fail_load:
                raise RuntimeError(f"simulated wake failure for {model_id}")
            self.sleeping.discard(model_id)
            self.loaded.add(model_id)
            self.events.append(("wake", model_id))
            return self.endpoints[model_id]

    def sleep_model(self, model_id):
        with self._lock:
            self.loaded.discard(model_id)
            if self.supports_checkpoint:
                self.sleeping.add(model_id)
            self.events.append(("sleep", model_id))
            return True

    def unload_model(self, model_id):
        with self._lock:
            self.loaded.discard(model_id)
            self.sleeping.discard(model_id)
            self.events.append(("unload", model_id))
            return True

    def is_sleeping(self, model_id):
        with self._lock:
            return model_id in self.sleeping

    def endpoint_url(self, model_id):
        with self._lock:
            return self.endpoints.get(model_id) if model_id in self.loaded else None

    def save_slot(self, model_id, slot_id, filename):
        self.saved_slots.append((model_id, slot_id, filename))
        return True

    def restore_slot(self, model_id, slot_id, filename):
        self.restored_slots.append((model_id, slot_id, filename))
        return True

    def stop_all(self):
        with self._lock:
            self.loaded.clear()
            self.sleeping.clear()


def _gpu_24gb():
    return MemorySnapshot(
        platform="linux",
        unified=False,
        total_ram_gb=64.0,
        used_ram_gb=16.0,
        avail_ram_gb=48.0,
        vram_total_gb=24.0,
        vram_used_gb=2.0,
        vram_free_gb=22.0,
    )


def _write_models_json(tmpdir, models, aliases=None, policy=None):
    path = os.path.join(tmpdir, "models.json")
    payload = {
        "models": models,
        "aliases": aliases or {},
        "policy": {
            "min_residency_s": 0.0,
            "max_batch_window_s": 0.0,
            "max_wait_s": 0.0,
            "sleep_idle_s": 0,
            "safety_margin_gb": 2.0,
            **(policy or {}),
        },
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    return path


class ApiProxyLegacyCompatibilityTests(unittest.TestCase):
    """Ensure legacy single-upstream behavior is 100% preserved when broker is None."""

    @classmethod
    def setUpClass(cls):
        cls.handler_cls = _make_worker_handler("legacy-worker", expected_key="k-legacy")
        cls.up = ThreadingHTTPServer(("127.0.0.1", 0), cls.handler_cls)
        threading.Thread(target=cls.up.serve_forever, daemon=True).start()
        cls.cfg = {
            "upstream": f"http://{cls.up.server_address[0]}:{cls.up.server_address[1]}",
            "models": {
                "model-a": {"lora": [{"id": 0, "scale": 0.0}]},
                "model-a-unfiltered": {"model": "model-a", "lora": [{"id": 0, "scale": 1.0}]},
            },
        }
        cls.proxy = api_proxy.make_server("127.0.0.1", 0, cls.cfg)
        threading.Thread(target=cls.proxy.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.proxy, cls.up):
            s.shutdown()
            s.server_close()

    def setUp(self):
        self.handler_cls.seen.clear()

    def _call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
        hdrs = {"Authorization": "Bearer k-legacy", **(headers or {})}
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        if raw is not None:
            hdrs["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_legacy_lora_aliasing_and_anthropic_refusal(self):
        st, _, raw = self._call("POST", "/v1/chat/completions", {"model": "model-a-unfiltered", "messages": []})
        self.assertEqual(st, 200)
        reply = json.loads(raw)
        self.assertEqual(reply["model"], "model-a")
        self.assertEqual(reply["lora"], [{"id": 0, "scale": 1.0}])

        st, _, raw = self._call(
            "POST",
            "/v1/messages",
            {"model": "model-a-unfiltered", "max_tokens": 8, "messages": []},
            headers={"Authorization": "", "x-api-key": "k-legacy"},
        )
        self.assertEqual(st, 400)
        err = json.loads(raw)
        self.assertEqual(err["type"], "error")
        self.assertEqual(err["error"]["type"], "invalid_request_error")


class ApiProxyBrokerRoutingTests(unittest.TestCase):
    """Multi-model dynamic routing, SSE keepalives, /v1/models enrichment, and /api/runtime/*."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.master_key = "master-secret-key"
        self.key_path = os.path.join(self.tmpdir.name, "api-key")
        with open(self.key_path, "w", encoding="utf-8") as f:
            f.write(self.master_key + "\n")

        self.keys_file = api_keys.KeyFile(os.path.join(self.tmpdir.name, "api-keys.json"))
        self.account_key = self.keys_file.issue("coder@example.com")["key"]

        self.h_a = _make_worker_handler("model-a", expected_key="worker-a-key")
        self.h_b = _make_worker_handler("model-b", expected_key=self.master_key)
        self.srv_a = ThreadingHTTPServer(("127.0.0.1", 0), self.h_a)
        self.srv_b = ThreadingHTTPServer(("127.0.0.1", 0), self.h_b)
        threading.Thread(target=self.srv_a.serve_forever, daemon=True).start()
        threading.Thread(target=self.srv_b.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.srv_a.shutdown(), self.srv_a.server_close()))
        self.addCleanup(lambda: (self.srv_b.shutdown(), self.srv_b.server_close()))

        self.ep_a = f"http://{self.srv_a.server_address[0]}:{self.srv_a.server_address[1]}"
        self.ep_b = f"http://{self.srv_b.server_address[0]}:{self.srv_b.server_address[1]}"

        self.models_path = _write_models_json(
            self.tmpdir.name,
            models=[
                {
                    "id": "model-a",
                    "engine": "llama",
                    "est_vram_gb": 16.0,
                    "est_total_gb": 16.0,
                    "api_key": "worker-a-key",
                    "slot_save": True,
                },
                {
                    "id": "model-b",
                    "engine": "llama",
                    "est_vram_gb": 16.0,
                    "est_total_gb": 16.0,
                },
            ],
            aliases={
                "shiel:fast": {"model": "model-a"},
                "model-a-unfiltered": {"model": "model-a", "lora": [{"id": 0, "scale": 1.0}]},
            },
            policy={"keepalive_s": 0.05},
        )
        self.reg = RegistryStore(config_path=self.models_path)
        self.worker = _FakeBrokerWorker({"model-a": self.ep_a, "model-b": self.ep_b})
        self.broker = ModelBroker(
            self.reg,
            worker_factory=lambda _spec: self.worker,
            snapshot_fn=_gpu_24gb,
            slot_save_dir=os.path.join(self.tmpdir.name, "slots"),
        )
        self.addCleanup(self.broker.shutdown)

        self.cfg_path = os.path.join(self.tmpdir.name, "api-proxy.json")
        self.cfg = {
            "upstream": self.ep_a,
            "api_key_path": self.key_path,
            "models": {
                "model-a-cfg-alias": {"model": "model-a", "lora": [{"id": 1, "scale": 0.5}]},
            },
        }
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f)

        self.proxy = api_proxy.make_server("127.0.0.1", 0, self.cfg, broker=self.broker, cfg_path=self.cfg_path)
        self.proxy.keys = api_keys.KeyFile(self.keys_file.path)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.proxy.shutdown(), self.proxy.server_close()))

    def _call(self, method, path, body=None, headers=None, key=None):
        conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
        hdrs = {}
        if key is not None:
            hdrs["Authorization"] = f"Bearer {key}"
        elif headers is None or ("Authorization" not in headers and "x-api-key" not in headers):
            hdrs["Authorization"] = f"Bearer {self.master_key}"
        if headers:
            hdrs.update(headers)
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_dynamic_routing_and_hot_swap_between_workers(self):
        # First request routes to model-a (using spec.api_key)
        st, _, raw = self._call(
            "POST",
            "/v1/chat/completions",
            {"model": "model-a", "messages": [{"role": "user", "content": "hi"}]},
            headers={"X-Shiel-Chat-Id": "chat-42"},
        )
        self.assertEqual(st, 200)
        res_a = json.loads(raw)
        self.assertEqual(res_a["worker"], "model-a")
        self.assertEqual(res_a["model"], "model-a")
        self.assertEqual(self.h_a.seen[-1]["auth"], "Bearer worker-a-key")
        self.assertEqual(len(self.h_b.seen), 0)

        # Second request for model-b triggers hot-swap (sleep model-a + save slot, load model-b)
        st, _, raw = self._call(
            "POST",
            "/v1/embeddings",
            {"model": "model-b", "input": "hello"},
        )
        self.assertEqual(st, 200)
        res_b = json.loads(raw)
        self.assertEqual(res_b["worker"], "model-b")
        self.assertEqual(self.h_b.seen[-1]["auth"], f"Bearer {self.master_key}")
        self.assertTrue(any(ev == ("save", "model-a") or ev[0] == "model-a" for ev in [(s[0],) for s in self.worker.saved_slots]))
        self.assertEqual(self.broker.status()["stats"]["swaps"], 1)

        # Verify model-a is sleeping and model-b is loaded
        states = {m["model_id"]: m["state"] for m in self.broker.status()["models"]}
        self.assertEqual(states["model-a"], "sleeping")
        self.assertEqual(states["model-b"], "loaded")

    def test_alias_resolution_lora_refusal_and_unknown_model_404(self):
        # Registry alias model-a-unfiltered resolves to model-a + lora on OpenAI API
        st, _, raw = self._call("POST", "/v1/chat/completions", {"model": "model-a-unfiltered", "messages": []})
        self.assertEqual(st, 200)
        res = json.loads(raw)
        self.assertEqual(res["worker"], "model-a")
        self.assertEqual(res["model"], "model-a")
        self.assertEqual(res["lora"], [{"id": 0, "scale": 1.0}])

        # Registry LoRA alias is refused on Anthropic /v1/messages
        st, _, raw = self._call(
            "POST",
            "/v1/messages",
            {"model": "model-a-unfiltered", "max_tokens": 5, "messages": []},
            headers={"x-api-key": self.master_key},
        )
        self.assertEqual(st, 400)
        err = json.loads(raw)
        self.assertEqual(err["type"], "error")
        self.assertIn("/v1/chat/completions", err["error"]["message"])

        # shiel:fast alias resolves to model-a
        st, _, raw = self._call("POST", "/v1/completions", {"model": "shiel:fast", "prompt": "hi"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["worker"], "model-a")

        # Unknown model returns 404 in OpenAI or Anthropic format
        st, _, raw = self._call("POST", "/v1/chat/completions", {"model": "does-not-exist", "messages": []})
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(raw)["error"]["code"], 404)

        st, _, raw = self._call(
            "POST",
            "/v1/messages",
            {"model": "does-not-exist", "max_tokens": 5, "messages": []},
            headers={"x-api-key": self.master_key},
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(raw)["type"], "error")

    def test_sse_keepalive_during_slow_swap_and_fast_path(self):
        # Preload model-a so fast-path streaming produces zero keepalive comments
        self.broker.load_model("model-a")
        st, hdrs, raw = self._call(
            "POST",
            "/v1/chat/completions",
            {"model": "model-a", "stream": True, "messages": []},
        )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("Content-Type"), "text/event-stream")
        self.assertFalse(raw.startswith(b": "), f"Unexpected keepalive on fast path: {raw!r}")
        self.assertEqual(raw, b'data: {"worker":"model-a","delta":"hi"}\n\ndata: [DONE]\n\n')

        # Now make worker load slow (0.22s > keepalive_s=0.05s) and swap to model-b
        self.worker.load_delay_s = 0.22
        st, hdrs, raw = self._call(
            "POST",
            "/v1/chat/completions",
            {"model": "model-b", "stream": True, "messages": []},
        )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("Content-Type"), "text/event-stream")
        self.assertTrue(raw.startswith(b": "), f"Expected SSE keepalive comment prefix, got: {raw!r}")
        self.assertIn(b'data: {"worker":"model-b","delta":"hi"}\n\n', raw)
        self.assertTrue(raw.endswith(b"data: [DONE]\n\n"))

    def test_sse_error_chunk_when_load_fails_after_keepalive_sent(self):
        self.worker.load_delay_s = 0.15
        self.worker.fail_load.add("model-b")
        st, hdrs, raw = self._call(
            "POST",
            "/v1/chat/completions",
            {"model": "model-b", "stream": True, "messages": []},
        )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("Content-Type"), "text/event-stream")
        self.assertTrue(raw.startswith(b": "))
        self.assertIn(b'data: {"error":', raw)
        self.assertIn(b"simulated load failure", raw)

    def test_v1_models_lists_loaded_unloaded_aliases_and_merges_live_upstream(self):
        # Load only model-a; model-b remains unloaded
        self.broker.load_model("model-a")
        st, _, raw = self._call("GET", "/v1/models", key=self.account_key)
        self.assertEqual(st, 200)
        listing = json.loads(raw)
        ids = [m["id"] for m in listing["data"]]
        # Contains loaded model-a, unloaded model-b, registry aliases, cfg alias, and upstream extra
        self.assertIn("model-a", ids)
        self.assertIn("model-b", ids)
        self.assertIn("shiel:fast", ids)
        self.assertIn("model-a-unfiltered", ids)
        self.assertIn("model-a-cfg-alias", ids)
        self.assertIn("model-a-extra", ids)
        # Deduplicated by id
        self.assertEqual(len(ids), len(set(ids)))

        by_id = {m["id"]: m for m in listing["data"]}
        self.assertEqual(by_id["model-a"]["shiel"]["status"], "loaded")
        self.assertEqual(by_id["model-b"]["shiel"]["status"], "unloaded")

    def test_runtime_auth_rejects_account_key_and_allows_master_key(self):
        # Account qk- key gets 403 on all /api/runtime/* routes
        for method, route, body in (
            ("GET", "/api/runtime/status", None),
            ("GET", "/api/runtime/models", None),
            ("POST", "/api/runtime/models/load", {"model": "model-a"}),
            ("POST", "/api/runtime/gpu/acquire", {"requester": "comfy", "peak_gb": 8}),
        ):
            st, _, _ = self._call(method, route, body, key=self.account_key)
            self.assertEqual(st, 403, route)

        # Missing or wrong key gets 401 when master key is configured
        st, _, _ = self._call("GET", "/api/runtime/status", headers={"Authorization": ""})
        self.assertEqual(st, 401)
        st, _, _ = self._call("GET", "/api/runtime/status", key="wrong-key")
        self.assertEqual(st, 401)

        # Master key succeeds
        st, _, raw = self._call("GET", "/api/runtime/status", key=self.master_key)
        self.assertEqual(st, 200)
        status_doc = json.loads(raw)
        self.assertIn("models", status_doc)
        self.assertIn("memory", status_doc)

    def test_runtime_model_lifecycle_and_put_config_and_hot_reload(self):
        # GET /api/runtime/models
        st, _, raw = self._call("GET", "/api/runtime/models")
        self.assertEqual(st, 200)
        doc = json.loads(raw)
        self.assertEqual({m["id"] for m in doc["models"]}, {"model-a", "model-b"})
        self.assertEqual(doc["default"], "model-a")

        # POST /api/runtime/models/load
        st, _, raw = self._call("POST", "/api/runtime/models/load", {"model": "model-a"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["state"], "loaded")

        # POST /api/runtime/models/sleep
        st, _, raw = self._call("POST", "/api/runtime/models/sleep", {"model": "model-a"})
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["ok"])
        states = {m["model_id"]: m["state"] for m in self.broker.status()["models"]}
        self.assertEqual(states["model-a"], "sleeping")

        # POST /api/runtime/models/unload
        st, _, raw = self._call("POST", "/api/runtime/models/unload", {"model": "model-a"})
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["ok"])
        states = {m["model_id"]: m["state"] for m in self.broker.status()["models"]}
        self.assertEqual(states["model-a"], "unloaded")

        # POST /api/runtime/models/discover
        gguf_dir = os.path.join(self.tmpdir.name, "ggufs")
        os.makedirs(gguf_dir)
        with open(os.path.join(gguf_dir, "tiny-test-q4_k_m.gguf"), "wb") as f:
            f.write(b"\x00" * 1024)
        st, _, raw = self._call("POST", "/api/runtime/models/discover", {"extra_dirs": [gguf_dir]})
        self.assertEqual(st, 200)
        discovered_ids = {m["id"] for m in json.loads(raw)["models"]}
        self.assertIn("tiny-test-q4_k_m", discovered_ids)

        # PUT /api/runtime/models updates registry
        st, _, raw = self._call("PUT", "/api/runtime/models", {
            "models": {
                "model-a": {"engine": "llama", "est_vram_gb": 16.0, "est_total_gb": 16.0, "api_key": "worker-a-key"},
                "model-b": {"engine": "llama", "est_vram_gb": 16.0, "est_total_gb": 16.0},
            },
            "aliases": {"fast-alias": {"model": "model-a"}},
        })
        self.assertEqual(st, 200)
        self.assertIn("fast-alias", json.loads(raw)["aliases"])

        # Hot-reload api-proxy.json on mtime change
        new_cfg = {**self.cfg, "models": {"reloaded-alias": {"model": "model-b"}}}
        time.sleep(0.02)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(new_cfg, f)
        st, _, raw = self._call("GET", "/v1/models")
        self.assertEqual(st, 200)
        ids = {m["id"] for m in json.loads(raw)["data"]}
        self.assertIn("reloaded-alias", ids)

    def test_make_default_sets_alias_persists_and_rejects_unknown_or_alias(self):
        with open(self.models_path, encoding="utf-8") as f:
            before = json.load(f)
        st, _, raw = self._call("POST", "/api/runtime/models/default", {"model": "model-b"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["default"], "model-b")
        with open(self.models_path, encoding="utf-8") as f:
            after = json.load(f)
        self.assertEqual(after["aliases"]["shiel:default"], "model-b")
        self.assertEqual(after["aliases"]["shiel:fast"], before["aliases"]["shiel:fast"])
        self.assertEqual(after["aliases"]["model-a-unfiltered"], before["aliases"]["model-a-unfiltered"])
        self.assertEqual(after["models"], before["models"])
        self.assertEqual(self.reg.default_model_id(), "model-b")
        # the default rides on the models list and the status payload; nothing was loaded
        st, _, raw = self._call("GET", "/api/runtime/models")
        self.assertEqual(json.loads(raw)["default"], "model-b")
        st, _, raw = self._call("GET", "/api/runtime/status")
        self.assertEqual(json.loads(raw)["default"], "model-b")
        self.assertEqual(self.worker.loaded, set())
        # unknown ids and aliases are refused, and the default stays
        for bad in ("nope", "shiel:fast", "model-a-unfiltered"):
            st, _, _ = self._call("POST", "/api/runtime/models/default", {"model": bad})
            self.assertEqual(st, 404, bad)
        st, _, _ = self._call("POST", "/api/runtime/models/default", {})
        self.assertEqual(st, 400)
        self.assertEqual(self.reg.default_model_id(), "model-b")
        # an account key can't change it
        st, _, _ = self._call("POST", "/api/runtime/models/default", {"model": "model-a"}, key=self.account_key)
        self.assertIn(st, (401, 403))
        self.assertEqual(self.reg.default_model_id(), "model-b")

    def test_runtime_gpu_acquire_release_and_loopback_ssrf_validation(self):
        # Load model-a first so exclusive GPU acquire must yield it
        self.broker.load_model("model-a")

        reclaim_calls = []
        comfy_resident_gb = [0.0]
        self.broker._snapshot_fn = lambda: MemorySnapshot(
            platform="linux",
            unified=False,
            total_ram_gb=64.0,
            used_ram_gb=16.0,
            avail_ram_gb=48.0,
            vram_total_gb=24.0,
            vram_used_gb=2.0 + comfy_resident_gb[0],
            vram_free_gb=22.0 - comfy_resident_gb[0],
        )

        class _ReclaimHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                comfy_resident_gb[0] = 0.0
                reclaim_calls.append({
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                })
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        reclaim_srv = ThreadingHTTPServer(("127.0.0.1", 0), _ReclaimHandler)
        threading.Thread(target=reclaim_srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (reclaim_srv.shutdown(), reclaim_srv.server_close()))

        # Acquire GPU for 14 GB -> triggers LLM yield of 16 GB model-a
        st, _, raw = self._call("POST", "/api/runtime/gpu/acquire", {
            "requester": "comfyui",
            "peak_gb": 14.0,
            "engine": "comfy",
            "timeout_s": 5.0,
        })
        self.assertEqual(st, 200)
        acq = json.loads(raw)
        self.assertTrue(acq["exclusive"])
        self.assertEqual(acq["yielded_models"], ["model-a"])
        lease_id = acq["lease_id"]
        comfy_resident_gb[0] = 12.0

        # Reject non-loopback reclaim_url (SSRF protection)
        for bad_url in (
            "http://example.com/reclaim",
            "http://169.254.169.254/latest/meta-data",
            "file:///etc/passwd",
            "http://user:pass@127.0.0.1:8188/free",
        ):
            st, _, _ = self._call("POST", "/api/runtime/gpu/release", {
                "lease_id": lease_id,
                "still_resident": True,
                "reclaim_url": bad_url,
            })
            self.assertEqual(st, 400, bad_url)

        # Valid loopback reclaim_url succeeds with still_resident=True
        reclaim_url = f"http://127.0.0.1:{reclaim_srv.server_address[1]}/free?all=1"
        st, _, raw = self._call("POST", "/api/runtime/gpu/release", {
            "lease_id": lease_id,
            "still_resident": True,
            "reclaim_url": reclaim_url,
        })
        self.assertEqual(st, 200)
        rel = json.loads(raw)
        self.assertTrue(rel["released"])
        self.assertFalse(rel["llm_waiting"])
        self.assertEqual(reclaim_calls, [])

        # Subsequent LLM turn for model-b triggers idle GPU reclaim callback with master key header!
        st, _, _ = self._call("POST", "/v1/chat/completions", {"model": "model-b", "messages": []})
        self.assertEqual(st, 200)
        self.assertEqual(len(reclaim_calls), 1)
        self.assertEqual(reclaim_calls[0]["path"], "/free?all=1")
        self.assertEqual(reclaim_calls[0]["auth"], f"Bearer {self.master_key}")

    def test_memory_limit_returns_503_and_default_model_routes_when_omitted(self):
        # Omitted model resolves to default model-a
        st, _, raw = self._call("POST", "/v1/chat/completions", {"messages": []})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["model"], "model-a")

        # Unload model-a and shrink available VRAM so model-b cannot fit -> HTTP 503
        self.broker.unload_model("model-a")
        self.broker._snapshot_fn = lambda: MemorySnapshot(
            platform="linux",
            unified=False,
            total_ram_gb=64.0,
            used_ram_gb=16.0,
            avail_ram_gb=48.0,
            vram_total_gb=24.0,
            vram_used_gb=20.0,
            vram_free_gb=4.0,
        )
        st, _, raw = self._call("POST", "/v1/chat/completions", {"model": "model-b", "messages": []})
        self.assertEqual(st, 503)
        self.assertEqual(json.loads(raw)["error"]["code"], 503)

    def test_client_disconnect_while_queued_cancels_turn_without_leaking(self):
        # Hold an active turn on model-a while requesting streaming model-b, then drop client socket
        with self.broker.acquire_turn("model-a"):
            conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
            conn.request(
                "POST",
                "/v1/chat/completions",
                body=json.dumps({"model": "model-b", "stream": True, "messages": []}),
                headers={"Authorization": f"Bearer {self.master_key}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            # Read first keepalive line, then close socket abruptly
            first_line = resp.readline()
            self.assertTrue(first_line.startswith(b": "))
            conn.close()

            deadline = time.monotonic() + 2.0
            while self.broker.status()["queued_turns"] > 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(self.broker.status()["queued_turns"], 0)


class ApiProxyRuntimeTestModeNoMasterKeyTests(unittest.TestCase):
    """Verify /api/runtime/* allows loopback without master key in test mode, but blocks Cloudflare headers."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        models_path = _write_models_json(
            self.tmpdir.name,
            models=[{"id": "m1", "engine": "external", "upstream_url": "http://127.0.0.1:9"}],
        )
        reg = RegistryStore(config_path=models_path)
        self.broker = ModelBroker(reg, snapshot_fn=_gpu_24gb)
        self.addCleanup(self.broker.shutdown)
        self.proxy = api_proxy.make_server("127.0.0.1", 0, {"upstream": "http://127.0.0.1:9"}, broker=self.broker)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.proxy.shutdown(), self.proxy.server_close()))

    def test_loopback_allowed_and_cloudflare_header_blocked(self):
        conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
        try:
            conn.request("GET", "/api/runtime/status")
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 200)

            conn.request("GET", "/api/runtime/status", headers={"Cf-Ray": "fake-ray"})
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 403)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
