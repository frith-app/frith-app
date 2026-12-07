"""Tests for GET /api/api-key: the model API key shown on the settings page to allowlisted accounts.
Run:  venv/bin/python -m unittest discover tests"""
import http.client
import json
import os
import sys
import threading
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

ADMIN = "Owner@Example.com"


class ApiKeyEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        # api_users pinned closed: the live config may allow every account ("*") a key of its own.
        cfg = {**server.CFG, "api_public_url": "https://api.example.com", "api_key_viewers": ["owner@example.com"],
               "api_users": []}
        # never touch the real key file, whatever the endpoint decides
        keys = server.api_keys.KeyFile(os.path.join(_tempfile.mkdtemp(), "api-keys.json"))
        for p in (mock.patch.object(server, "CFG", cfg),
                  mock.patch.object(server, "API_KEYS", keys),
                  mock.patch.object(server, "read_api_key", return_value="sk-test-123"),
                  mock.patch.object(server, "list_api_models",
                                    return_value=["qwen4-35b-a3b", "qwen4-35b-a3b-unfiltered"])):
            p.start()
            self.addCleanup(p.stop)

    def get(self, email, path="/api/api-key", headers=None):
        with mock.patch.object(server.Handler, "_authorize", lambda self: (True, email)):
            c = http.client.HTTPConnection(*self.httpd.server_address)
            c.request("GET", path, headers=headers or {})
            r = c.getresponse()
            return r.status, r.getheader("Cache-Control"), json.loads(r.read() or b"null")

    def test_allowlisted_account_gets_key_url_and_model(self):
        st, cache, body = self.get(ADMIN)
        self.assertEqual(st, 200)
        self.assertEqual(cache, "no-store")
        self.assertEqual(body, {"url": "https://api.example.com", "key": "sk-test-123", "own": False, "created": None,
                                "model": "qwen4-35b-a3b",
                                "models": ["qwen4-35b-a3b", "qwen4-35b-a3b-unfiltered"]})

    def test_other_accounts_get_404(self):
        st, _, body = self.get("someone@else.com")
        self.assertEqual(st, 404)
        self.assertNotIn("sk-test-123", json.dumps(body))

    def test_no_account_gets_404(self):
        self.assertEqual(self.get(None)[0], 404)

    def test_cross_site_request_refused(self):
        self.assertEqual(self.get(ADMIN, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_allowlist_is_case_insensitive_and_closed_by_default(self):
        self.assertTrue(server.can_view_api_key(ADMIN))
        self.assertFalse(server.can_view_api_key("someone@else.com"))
        self.assertFalse(server.can_view_api_key(None))


if __name__ == "__main__":
    unittest.main()
