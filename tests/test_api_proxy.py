"""Tests for api_proxy.py: model names that pick LoRA settings, in front of a fake llama-server.
Run:  venv/bin/python -m unittest discover tests"""
import http.client
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/frith)
import api_proxy  # noqa: E402

MODELS = {
    "qwen4-35b-a3b": {"lora": [{"id": 0, "scale": 0.0}]},
    "qwen4-35b-a3b-unfiltered": {"model": "qwen4-35b-a3b", "lora": [{"id": 0, "scale": 1.0}]},
}
LISTING = {"models": [{"name": "qwen4-35b-a3b", "model": "qwen4-35b-a3b", "type": "model"}],
           "object": "list",
           "data": [{"id": "qwen4-35b-a3b", "object": "model", "owned_by": "llamacpp"}]}


class FakeLlama(BaseHTTPRequestHandler):
    """Requires 'Bearer k' or x-api-key 'k'; records what it was sent."""
    protocol_version = "HTTP/1.1"
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        if self.headers.get("Authorization") == "Bearer k" or self.headers.get("x-api-key") == "k":
            return True
        self._send(401, {"error": {"message": "Invalid API Key"}})
        return False

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        if not self._authed():
            return
        if self.path == "/v1/models":
            return self._send(200, LISTING)
        self._send(404, {"error": "nope"})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        FakeLlama.seen.append((self.path, json.loads(body)))
        if not self._authed():
            return
        if json.loads(body).get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for piece in (b'data: {"c":"a"}\n\n', b'data: {"c":"b"}\n\n', b"data: [DONE]\n\n"):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            return
        self._send(200, {"ok": True})


class ApiProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlama)
        threading.Thread(target=cls.up.serve_forever, daemon=True).start()
        cfg = {"upstream": "http://%s:%d" % cls.up.server_address, "models": MODELS}
        cls.proxy = api_proxy.make_server("127.0.0.1", 0, cfg)
        threading.Thread(target=cls.proxy.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.proxy, cls.up):
            s.shutdown()
            s.server_close()

    def setUp(self):
        FakeLlama.seen.clear()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
        h = {"Authorization": "Bearer k", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            return r.status, r.getheader("Content-Type"), r.read()
        finally:
            c.close()

    def sent(self):
        return FakeLlama.seen[-1][1]

    def test_alias_becomes_base_model_with_adapter_on(self):
        st, _, _ = self.call("POST", "/v1/chat/completions", {"model": "qwen4-35b-a3b-unfiltered", "messages": []})
        self.assertEqual(st, 200)
        self.assertEqual(self.sent()["model"], "qwen4-35b-a3b")
        self.assertEqual(self.sent()["lora"], [{"id": 0, "scale": 1.0}])

    def test_base_name_turns_adapter_off(self):
        self.call("POST", "/v1/chat/completions", {"model": "qwen4-35b-a3b", "messages": []})
        self.assertEqual(self.sent(), {"model": "qwen4-35b-a3b", "messages": [], "lora": [{"id": 0, "scale": 0.0}]})

    def test_anthropic_api_refuses_names_that_need_an_adapter(self):
        # llama-server's /v1/messages ignores a per-request "lora", so the reply would silently be the base model
        st, _, body = self.call("POST", "/v1/messages", {"model": "qwen4-35b-a3b-unfiltered", "max_tokens": 5, "messages": []},
                                headers={"Authorization": "", "x-api-key": "k"})
        self.assertEqual(st, 400)
        err = json.loads(body)
        self.assertEqual((err["type"], err["error"]["type"]), ("error", "invalid_request_error"))
        self.assertIn("/v1/chat/completions", err["error"]["message"])
        self.assertEqual(FakeLlama.seen, [])

    def test_anthropic_api_takes_base_name_without_lora_field(self):
        self.call("POST", "/v1/messages", {"model": "qwen4-35b-a3b", "max_tokens": 5, "messages": []},
                  headers={"Authorization": "", "x-api-key": "k"})
        self.assertEqual(self.sent(), {"model": "qwen4-35b-a3b", "max_tokens": 5, "messages": []})

    def test_anthropic_token_count_maps_name(self):
        self.call("POST", "/v1/messages/count_tokens", {"model": "qwen4-35b-a3b-unfiltered", "messages": []},
                  headers={"Authorization": "", "x-api-key": "k"})
        self.assertEqual(self.sent(), {"model": "qwen4-35b-a3b", "messages": []})

    def test_request_that_sets_lora_itself_keeps_it(self):
        mine = [{"id": 0, "scale": 0.4}]
        self.call("POST", "/v1/chat/completions", {"model": "qwen4-35b-a3b-unfiltered", "lora": mine, "messages": []})
        self.assertEqual(self.sent()["lora"], mine)

    def test_unknown_model_passes_through_untouched(self):
        self.call("POST", "/v1/chat/completions", {"model": "something-else", "messages": []})
        self.assertEqual(self.sent(), {"model": "something-else", "messages": []})

    def test_models_listing_includes_aliases(self):
        st, _, body = self.call("GET", "/v1/models")
        listing = json.loads(body)
        self.assertEqual(st, 200)
        self.assertEqual([m["id"] for m in listing["data"]], ["qwen4-35b-a3b", "qwen4-35b-a3b-unfiltered"])
        self.assertEqual([m["name"] for m in listing["models"]], ["qwen4-35b-a3b", "qwen4-35b-a3b-unfiltered"])

    def test_missing_key_is_still_refused_by_llama_server(self):
        st, _, body = self.call("GET", "/v1/models", headers={"Authorization": ""})
        self.assertEqual(st, 401)
        self.assertNotIn(b"unfiltered", body)
        st, _, _ = self.call("POST", "/v1/chat/completions", {"model": "qwen4-35b-a3b-unfiltered"}, headers={"Authorization": ""})
        self.assertEqual(st, 401)

    def test_streaming_passes_through(self):
        st, ctype, body = self.call("POST", "/v1/chat/completions", {"model": "qwen4-35b-a3b-unfiltered", "stream": True})
        self.assertEqual((st, ctype), (200, "text/event-stream"))
        self.assertEqual(body, b'data: {"c":"a"}\n\ndata: {"c":"b"}\n\ndata: [DONE]\n\n')

    def test_health_needs_no_key(self):
        self.assertEqual(self.call("GET", "/health", headers={"Authorization": ""})[0], 200)

    def test_upstream_down_is_502(self):
        dead = api_proxy.make_server("127.0.0.1", 0, {"upstream": "http://127.0.0.1:9", "models": MODELS})
        threading.Thread(target=dead.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection(*dead.server_address, timeout=10)
            c.request("GET", "/v1/models")
            self.assertEqual(c.getresponse().status, 502)
            c.close()
        finally:
            dead.shutdown()
            dead.server_close()


if __name__ == "__main__":
    unittest.main()
