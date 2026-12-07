import unittest

import hermetic  # noqa: F401
import server


class LocalModeHosts(unittest.TestCase):
    """With no sign-in at all, only this computer's own browser may use the server."""

    def ok(self, headers, cfg=None):
        return server.local_request_ok(headers, cfg or {})

    def test_loopback_names_pass(self):
        for host in ("127.0.0.1:8090", "localhost", "LOCALHOST:8090", "[::1]:8090", "app.localhost:8090"):
            self.assertTrue(self.ok({"Host": host}), host)

    def test_foreign_host_refused(self):
        # a DNS-rebinding page reaches 127.0.0.1 with its own name in Host
        self.assertFalse(self.ok({"Host": "evil.example.com"}))
        self.assertFalse(self.ok({"Host": "192.168.1.20:8090"}))

    def test_proxy_headers_refused(self):
        # a tunnel or reverse proxy pointed at 127.0.0.1 without auth
        for hd in ("Cf-Connecting-Ip", "X-Forwarded-For", "X-Forwarded-Host", "Forwarded"):
            self.assertFalse(self.ok({"Host": "127.0.0.1:8090", hd: "1.2.3.4"}), hd)

    def test_opt_ins(self):
        self.assertTrue(self.ok({"Host": "mybox.lan:8090"}, {"allowed_hosts": ["mybox.lan"]}))
        self.assertTrue(self.ok({"Host": "evil.example.com", "X-Forwarded-For": "1.2.3.4"}, {"allow_open_admin": True}))


if __name__ == "__main__":
    unittest.main()
