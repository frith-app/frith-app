"""Tests for built-in authentication, GitHub/Discord SSO, initial setup, and Admin user management.
Run:  venv/bin/python -m unittest discover -s tests"""
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401
from shiel.accounts import api_keys  # noqa: E402
from shiel.accounts import auth  # noqa: E402
from shiel.code import codemode  # noqa: E402
import server  # noqa: E402
from shiel.ops import telemetry  # noqa: E402


class FakeResponse:
    def __init__(self, obj, status=200):
        self._data = json.dumps(obj).encode("utf-8")
        self.status = status

    def read(self, n=-1):
        return self._data if n < 0 else self._data[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    """Stub urllib opener for GitHub and Discord OAuth2 exchanges."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def open(self, req, timeout=15):
        url = req.full_url
        body = req.data.decode("utf-8") if req.data else None
        self.calls.append((url, body, dict(req.header_items())))
        val = self.routes[url]
        if callable(val):
            val = val(url, body, req)
        return FakeResponse(val)


def _extract_cookies(resp):
    jar = {}
    for hdr in resp.headers.get_all("Set-Cookie") or []:
        part = hdr.split(";", 1)[0]
        if "=" in part:
            k, v = part.split("=", 1)
            if v == "":
                jar.pop(k.strip(), None)
            else:
                jar[k.strip()] = v.strip()
    return jar


def _cookie_header(jar):
    return "; ".join(f"{k}={v}" for k, v in jar.items())


class AuthUnitTests(unittest.TestCase):
    def test_auth_mode_resolution(self):
        self.assertEqual(auth.auth_mode({}), "local")
        self.assertEqual(auth.auth_mode({"require_access": True}), "cloudflare")
        self.assertEqual(auth.auth_mode({"cf_team_domain": "t.cloudflareaccess.com", "cf_aud": "aud"}), "cloudflare")
        self.assertEqual(auth.auth_mode({"auth_mode": "builtin", "require_access": True}), "builtin")
        self.assertEqual(auth.auth_mode({"auth_mode": "cloudflare"}), "cloudflare")
        self.assertEqual(auth.auth_mode({"auth_mode": "local", "require_access": True}), "local")
        with self.assertRaises(ValueError):
            auth.auth_mode({"auth_mode": "bogus"})

    def test_password_hash_and_verify(self):
        with self.assertRaises(ValueError):
            auth.hash_password("short")
        h = auth.hash_password("correct-horse-battery")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(auth.verify_password("correct-horse-battery", h))
        self.assertFalse(auth.verify_password("wrong-password-123", h))
        self.assertFalse(auth.verify_password("anything-at-all", None))

    def test_safe_next_blocks_open_redirects(self):
        self.assertEqual(auth.safe_next("/#c=123"), "/#c=123")
        self.assertEqual(auth.safe_next("/admin"), "/admin")
        self.assertEqual(auth.safe_next("//evil.com"), "/")
        self.assertEqual(auth.safe_next("https://evil.com"), "/")
        self.assertEqual(auth.safe_next("/\\evil.com"), "/")
        self.assertEqual(auth.safe_next("/ok\r\nSet-Cookie: x=1"), "/")

    def test_rate_limiter(self):
        rl = auth.RateLimiter()
        t = 1000.0
        for _ in range(3):
            ok, _ = rl.check("k", 3, 60, now=t)
            self.assertTrue(ok)
            rl.record("k", 60, now=t)
        ok, retry = rl.check("k", 3, 60, now=t + 5)
        self.assertFalse(ok)
        self.assertGreater(retry, 0)
        ok, _ = rl.check("k", 3, 60, now=t + 61)
        self.assertTrue(ok)
        rl.reset("k")

    def test_store_guards_and_identities(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        st = auth.AuthStore(tmp, {})
        admin = st.create_user("boss@example.com", password="password1234", is_admin=True)
        # Cannot self-disable or remove last admin
        with self.assertRaises(ValueError):
            st.update_user(admin["id"], {"disabled": True}, actor_id=admin["id"])
        with self.assertRaises(ValueError):
            st.update_user(admin["id"], {"is_admin": False}, actor_id=admin["id"])
        with self.assertRaises(ValueError):
            st.update_user(admin["id"], {"is_admin": False})
        with self.assertRaises(ValueError):
            st.delete_user(admin["id"])
        # SSO-only user cannot unlink their sole sign-in method
        sso_u = st.create_user("sso@example.com", password=None)
        st.link_identity(sso_u["id"], "github", "gh-123", "sso@example.com", "ssouser")
        with self.assertRaises(ValueError):
            st.unlink_identity(sso_u["id"], "github")
        # Once a password is set, unlinking succeeds
        st.set_password(sso_u["id"], "newpassword123")
        st.unlink_identity(sso_u["id"], "github")
        self.assertEqual(st.user_identities(sso_u["id"]), [])


class BuiltinAuthServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.tele = telemetry.Telemetry(os.path.join(self.tmp, "telemetry.db"))
        self.cfg = {
            **server.CFG,
            "auth_mode": "builtin",
            "require_access": False,
            "trusted_proxies": ["127.0.0.1", "::1"],
            "admins": [],
            "code_users": [],
            "api_users": [],
            "api_key_viewers": [],
            "public_url": "",
        }
        self.disabled_emails = []
        self.opener = FakeOpener({})
        self.auth_ctl = auth.AuthController(
            self.tmp, self.cfg, tele=self.tele,
            on_disable=lambda e: self.disabled_emails.append(e),
            opener=self.opener,
            setup_token_path=os.path.join(self.tmp, "setup-token"),
        )
        patches = [
            mock.patch.object(server, "CFG", self.cfg),
            mock.patch.object(server, "AUTH_MODE", "builtin"),
            mock.patch.object(server, "AUTH", self.auth_ctl),
            mock.patch.object(server, "VERIFIER", None),
            mock.patch.object(server, "TELE", self.tele),
            mock.patch.object(server, "upstream_json", side_effect=OSError("no upstream in test")),
            mock.patch.object(telemetry, "_admin_check", self.auth_ctl.store.role_is_admin),
            mock.patch.object(codemode, "_allowed_check", self.auth_ctl.store.role_can_code),
            mock.patch.object(api_keys, "_allowed_check", self.auth_ctl.store.role_can_api),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def req(self, method, path, body=None, cookies=None, headers=None):
        hdrs = {"Sec-Fetch-Site": "same-origin", **(headers or {})}
        if cookies:
            hdrs["Cookie"] = _cookie_header(cookies)
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        c = http.client.HTTPConnection(*self.httpd.server_address, timeout=10)
        try:
            c.request(method, path, body=payload, headers=hdrs)
            r = c.getresponse()
            raw = r.read()
            ctype = r.getheader("Content-Type") or ""
            data = json.loads(raw) if "json" in ctype and raw else raw
            return r.status, r.headers, data, _extract_cookies(r)
        finally:
            c.close()

    def _complete_setup(self, email="admin@example.com", password="adminpassword123", access_mode="whitelist",
                        whitelist=None):
        st, _, data, cookies = self.req("POST", "/api/auth/setup", {
            "email": email, "name": "Admin", "password": password,
            "access_mode": access_mode, "whitelist": whitelist or [],
        })
        self.assertEqual(st, 200, data)
        return cookies

    def test_initial_setup_local_and_remote_token_guard(self):
        # Unauthenticated redirects to /auth/setup while 0 users exist
        st, hdrs, _, _ = self.req("GET", "/")
        self.assertEqual(st, 302)
        self.assertEqual(hdrs.get("Location"), "/auth/setup")

        # API returns 401 with needs_setup
        st, _, data, _ = self.req("GET", "/api/config")
        self.assertEqual(st, 401)
        self.assertTrue(data["needs_setup"])

        # Public assets are served, login.html directly is 404
        self.assertEqual(self.req("GET", "/shiel.css")[0], 200)
        self.assertEqual(self.req("GET", "/login.js")[0], 200)
        self.assertEqual(self.req("GET", "/touch.js")[0], 200)
        self.assertEqual(self.req("GET", "/login.html")[0], 302)  # not in PUBLIC_STATIC

        # Remote setup (via proxy header) requires setup_token
        st, _, data, _ = self.req("POST", "/api/auth/setup", {
            "email": "admin@example.com", "password": "adminpassword123", "access_mode": "whitelist",
            "setup_token": "wrong-token",
        }, headers={"Cf-Connecting-Ip": "203.0.113.5"})
        self.assertEqual(st, 403)

        tok = self.auth_ctl.setup_token()
        self.assertTrue(tok)
        st, hdrs, data, cookies = self.req("POST", "/api/auth/setup", {
            "email": "admin@example.com", "name": "Boss", "password": "adminpassword123",
            "access_mode": "whitelist", "setup_token": tok, "whitelist": ["friend@example.com"],
        }, headers={"Cf-Connecting-Ip": "203.0.113.5", "X-Forwarded-Proto": "https"})
        self.assertEqual(st, 200, data)
        set_cookie = hdrs.get("Set-Cookie") or ""
        self.assertIn("__Host-shiel_session=", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        self.assertIn("SameSite=Lax", set_cookie)
        self.assertFalse(self.auth_ctl.needs_setup())
        self.assertIsNone(self.auth_ctl.setup_token())

        # Second setup attempt rejected
        st, _, _, _ = self.req("POST", "/api/auth/setup", {
            "email": "other@example.com", "password": "adminpassword123",
        })
        self.assertEqual(st, 409)

        # Authenticated /api/config works and reports builtin mode + admin
        st, _, cfg, _ = self.req("GET", "/api/config", cookies=cookies, headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(st, 200)
        self.assertEqual(cfg["auth_mode"], "builtin")
        self.assertEqual(cfg["user"], "admin@example.com")
        self.assertTrue(cfg["admin"])

    def test_whitelist_vs_open_registration_and_login_flow(self):
        admin_cookies = self._complete_setup(access_mode="whitelist", whitelist=["vip@example.com"])

        # Stranger blocked in whitelist mode
        st, _, _, _ = self.req("POST", "/api/auth/register", {
            "email": "stranger@example.com", "password": "password1234",
        })
        self.assertEqual(st, 403)

        # Whitelisted email can register with password
        st, _, data, vip_cookies = self.req("POST", "/api/auth/register", {
            "email": "vip@example.com", "name": "VIP", "password": "vippassword123",
        })
        self.assertEqual(st, 200, data)
        st, _, cfg, _ = self.req("GET", "/api/config", cookies=vip_cookies)
        self.assertEqual(st, 200)
        self.assertEqual(cfg["user"], "vip@example.com")
        self.assertFalse(cfg["admin"])

        # Non-admin gets 404 on admin auth endpoints
        self.assertEqual(self.req("GET", "/api/auth/admin/overview", cookies=vip_cookies)[0], 404)

        # Switch to open access via Admin API
        st, _, _, _ = self.req("PUT", "/api/auth/admin/config", {"access_mode": "open"}, cookies=admin_cookies)
        self.assertEqual(st, 200)

        # Now stranger can register
        st, _, _, stranger_cookies = self.req("POST", "/api/auth/register", {
            "email": "stranger@example.com", "password": "strangerpass12",
        })
        self.assertEqual(st, 200)

        # Logout revokes session
        st, _, _, _ = self.req("POST", "/api/auth/logout", {}, cookies=stranger_cookies)
        self.assertEqual(st, 200)
        self.assertEqual(self.req("GET", "/api/config", cookies=stranger_cookies)[0], 401)

        # Bad password fails, then rate limits after 8 failures
        for _ in range(8):
            st, _, _, _ = self.req("POST", "/api/auth/login", {"email": "stranger@example.com", "password": "wrongpassword"})
            self.assertEqual(st, 401)
        st, _, _, _ = self.req("POST", "/api/auth/login", {"email": "stranger@example.com", "password": "strangerpass12"})
        self.assertEqual(st, 429)

    def test_invites_password_reset_and_admin_user_management(self):
        admin_cookies = self._complete_setup(access_mode="whitelist")

        # Create locked invite with Code & API permissions
        st, _, inv, _ = self.req("POST", "/api/auth/admin/invites", {
            "email": "alice@example.com", "can_code": True, "can_api": True, "expires_days": 3,
        }, cookies=admin_cookies)
        self.assertEqual(st, 201)
        token = inv["url"].rsplit("/", 1)[-1]

        # Inspect invite publicly
        st, _, info, _ = self.req("GET", f"/api/auth/invite/{token}")
        self.assertEqual(st, 200)
        self.assertEqual(info["email"], "alice@example.com")
        self.assertEqual(info["purpose"], "invite")

        # Wrong email rejected
        st, _, _, _ = self.req("POST", f"/api/auth/invite/{token}", {
            "email": "bob@example.com", "password": "alicepassword1",
        })
        self.assertEqual(st, 400)

        # Accept invite
        st, _, data, alice_cookies = self.req("POST", f"/api/auth/invite/{token}", {
            "email": "alice@example.com", "name": "Alice", "password": "alicepassword1",
        })
        self.assertEqual(st, 200, data)
        alice_id = data["user"]["id"]

        # Invite cannot be reused
        self.assertEqual(self.req("GET", f"/api/auth/invite/{token}")[0], 404)

        # Live roles reflected on /api/config
        st, _, cfg, _ = self.req("GET", "/api/config", cookies=alice_cookies)
        self.assertTrue(cfg["code"])
        self.assertTrue(cfg["api_access"])
        self.assertFalse(cfg["admin"])

        # Admin generates password reset link
        st, _, rst, _ = self.req("POST", f"/api/auth/admin/users/{alice_id}/reset-link", {}, cookies=admin_cookies)
        self.assertEqual(st, 201)
        rtoken = rst["url"].rsplit("/", 1)[-1]
        st, _, _, alice_new_cookies = self.req("POST", f"/api/auth/invite/{rtoken}", {"password": "brandnewpassword1"})
        self.assertEqual(st, 200)
        # Old session was revoked on password reset
        self.assertEqual(self.req("GET", "/api/config", cookies=alice_cookies)[0], 401)
        self.assertEqual(self.req("GET", "/api/config", cookies=alice_new_cookies)[0], 200)

        # Admin disables Alice -> revokes session & calls on_disable
        st, _, _, _ = self.req("PUT", f"/api/auth/admin/users/{alice_id}", {"disabled": True}, cookies=admin_cookies)
        self.assertEqual(st, 200)
        self.assertIn("alice@example.com", self.disabled_emails)
        self.assertEqual(self.req("GET", "/api/config", cookies=alice_new_cookies)[0], 401)

    def test_direct_user_creation_role_promotion_and_cfg_demotion(self):
        self.cfg["admins"] = ["bob@example.com"]
        admin_cookies = self._complete_setup(email="admin@example.com", access_mode="whitelist")

        # Password required when no SSO provider is enabled
        st, _, _, _ = self.req("POST", "/api/auth/admin/users", {
            "email": "bob@example.com", "name": "Bob",
        }, cookies=admin_cookies)
        self.assertEqual(st, 400)

        # Create Bob directly with password & can_api
        st, _, bob, _ = self.req("POST", "/api/auth/admin/users", {
            "email": "bob@example.com", "name": "Bob", "password": "bobpassword123",
            "is_admin": False, "can_code": True, "can_api": True,
        }, cookies=admin_cookies)
        self.assertEqual(st, 201, bob)
        bob_id = bob["id"]
        # Seeded admin from cfg["admins"]
        self.assertTrue(bob["is_admin"])

        # Duplicate rejected with 409
        st, _, _, _ = self.req("POST", "/api/auth/admin/users", {
            "email": "bob@example.com", "password": "bobpassword123",
        }, cookies=admin_cookies)
        self.assertEqual(st, 409)

        # Bob signs in and can access admin overview
        st, _, _, bob_cookies = self.req("POST", "/api/auth/login", {
            "email": "bob@example.com", "password": "bobpassword123",
        })
        self.assertEqual(st, 200)
        self.assertEqual(self.req("GET", "/api/auth/admin/overview", cookies=bob_cookies)[0], 200)

        # Demoting Bob in auth.db revokes admin even though cfg["admins"] still lists him
        st, _, updated, _ = self.req("PUT", f"/api/auth/admin/users/{bob_id}", {
            "is_admin": False, "name": "Robert",
        }, cookies=admin_cookies)
        self.assertEqual(st, 200, updated)
        self.assertFalse(updated["is_admin"])
        self.assertEqual(updated["name"], "Robert")
        self.assertEqual(self.req("GET", "/api/auth/admin/overview", cookies=bob_cookies)[0], 404)

        # Re-promoting Bob restores admin access immediately
        st, _, updated, _ = self.req("PUT", f"/api/auth/admin/users/{bob_id}", {
            "is_admin": True,
        }, cookies=admin_cookies)
        self.assertEqual(st, 200, updated)
        self.assertTrue(updated["is_admin"])
        self.assertEqual(self.req("GET", "/api/auth/admin/overview", cookies=bob_cookies)[0], 200)

        # Removing can_api immediately triggers API key revocation hook
        self.disabled_emails.clear()
        st, _, _, _ = self.req("PUT", f"/api/auth/admin/users/{bob_id}", {"can_api": False}, cookies=admin_cookies)
        self.assertEqual(st, 200)
        self.assertIn("bob@example.com", self.disabled_emails)

        # When SSO is active, creating a passwordless SSO user succeeds
        st, _, _, _ = self.req("PUT", "/api/auth/admin/config", {
            "sso": {"github": {"enabled": True, "client_id": "cid", "client_secret": "csec"}},
        }, cookies=admin_cookies)
        self.assertEqual(st, 200)
        st, _, sso_user, _ = self.req("POST", "/api/auth/admin/users", {
            "email": "sso-user@example.com", "is_admin": True,
        }, cookies=admin_cookies)
        self.assertEqual(st, 201, sso_user)
        self.assertFalse(sso_user["has_password"])
        self.assertTrue(sso_user["is_admin"])

    def test_github_and_discord_sso_login_invite_and_linking(self):
        admin_cookies = self._complete_setup(email="owner@example.com", access_mode="whitelist")

        # Enable GitHub & Discord via Admin API
        st, _, _, _ = self.req("PUT", "/api/auth/admin/config", {
            "sso": {
                "github": {"enabled": True, "client_id": "gh-cid", "client_secret": "gh-sec"},
                "discord": {"enabled": True, "client_id": "dc-cid", "client_secret": "dc-sec"},
            },
        }, cookies=admin_cookies)
        self.assertEqual(st, 200)

        # Overview never leaks client_secret
        st, _, ov, _ = self.req("GET", "/api/auth/admin/overview", cookies=admin_cookies)
        self.assertEqual(st, 200)
        self.assertNotIn("gh-sec", json.dumps(ov))
        self.assertTrue(ov["config"]["sso"]["github"]["active"])
        self.assertTrue(ov["config"]["sso"]["discord"]["active"])

        # Configure mocked GitHub responses for owner@example.com
        self.opener.routes.update({
            "https://github.com/login/oauth/access_token": {"access_token": "gh-tok"},
            "https://api.github.com/user": {"id": 42, "login": "ownergh", "name": "Owner"},
            "https://api.github.com/user/emails": [
                {"email": "unverified@example.com", "primary": False, "verified": False},
                {"email": "owner@example.com", "primary": True, "verified": True},
            ],
        })

        # 1. Start GitHub SSO login
        st, hdrs, _, state_cookies = self.req("GET", "/auth/sso/github?next=/%23code")
        self.assertEqual(st, 302)
        loc = urllib.parse.urlsplit(hdrs["Location"])
        q = urllib.parse.parse_qs(loc.query)
        self.assertEqual(loc.hostname, "github.com")
        self.assertIn("code_challenge", q)
        state = q["state"][0]

        # Callback without state cookie fails (login-CSRF protection)
        st, hdrs, _, _ = self.req("GET", f"/auth/sso/github/callback?code=abc&state={state}")
        self.assertEqual(st, 302)
        self.assertIn("/login?error=", hdrs["Location"])

        # Re-start and complete with matching state cookie -> auto-links existing owner@example.com
        st, hdrs, _, state_cookies = self.req("GET", "/auth/sso/github?next=/%23code")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(hdrs["Location"]).query)["state"][0]
        st, hdrs, _, sso_cookies = self.req("GET", f"/auth/sso/github/callback?code=abc&state={state}", cookies=state_cookies)
        self.assertEqual(st, 302)
        self.assertEqual(hdrs["Location"], "/#code")
        st, _, me, _ = self.req("GET", "/api/auth/me", cookies=sso_cookies)
        self.assertEqual(st, 200)
        self.assertEqual([i["provider"] for i in me["identities"]], ["github"])

        # 2. Discord SSO for unknown user blocked in whitelist mode
        self.opener.routes.update({
            "https://discord.com/api/oauth2/token": {"access_token": "dc-tok"},
            "https://discord.com/api/v10/users/@me": {
                "id": "999001", "username": "newfriend", "global_name": "New Friend",
                "email": "friend@example.com", "verified": True,
            },
        })
        st, hdrs, _, dc_state_cookies = self.req("GET", "/auth/sso/discord")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(hdrs["Location"]).query)["state"][0]
        st, hdrs, _, _ = self.req("GET", f"/auth/sso/discord/callback?code=xyz&state={state}", cookies=dc_state_cookies)
        self.assertEqual(st, 302)
        self.assertIn("/login?error=", hdrs["Location"])

        # 3. Discord SSO with an invite link provisions the account cleanly
        st, _, inv, _ = self.req("POST", "/api/auth/admin/invites", {"can_code": True}, cookies=admin_cookies)
        inv_tok = inv["url"].rsplit("/", 1)[-1]
        st, hdrs, _, dc_state_cookies = self.req("GET", f"/auth/sso/discord?invite={inv_tok}")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(hdrs["Location"]).query)["state"][0]
        st, hdrs, _, friend_cookies = self.req("GET", f"/auth/sso/discord/callback?code=xyz&state={state}", cookies=dc_state_cookies)
        self.assertEqual(st, 302)
        self.assertEqual(hdrs["Location"], "/")
        st, _, cfg, _ = self.req("GET", "/api/config", cookies=friend_cookies)
        self.assertEqual(cfg["user"], "friend@example.com")
        self.assertTrue(cfg["code"])

        # Friend (SSO-only) can set a password and then unlink Discord
        st, _, _, _ = self.req("DELETE", "/api/auth/identities/discord", cookies=friend_cookies)
        self.assertEqual(st, 400)  # blocked: sole sign-in method
        st, _, _, _ = self.req("POST", "/api/auth/password", {"new_password": "friendpassword1"}, cookies=friend_cookies)
        self.assertEqual(st, 200)
        st, _, _, _ = self.req("DELETE", "/api/auth/identities/discord", cookies=friend_cookies)
        self.assertEqual(st, 200)

        # 4. Unverified Discord email rejected
        self.opener.routes["https://discord.com/api/v10/users/@me"] = {
            "id": "999002", "username": "unver", "email": "unver@example.com", "verified": False,
        }
        self.req("PUT", "/api/auth/admin/config", {"access_mode": "open"}, cookies=admin_cookies)
        st, hdrs, _, dc_state_cookies = self.req("GET", "/auth/sso/discord")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(hdrs["Location"]).query)["state"][0]
        st, hdrs, _, _ = self.req("GET", f"/auth/sso/discord/callback?code=xyz&state={state}", cookies=dc_state_cookies)
        self.assertEqual(st, 302)
        self.assertIn("verified", urllib.parse.unquote_plus(hdrs["Location"]))

    def test_builtin_mode_ignores_cloudflare_jwt_header(self):
        self._complete_setup()
        st, _, _, _ = self.req("GET", "/api/config", headers={"Cf-Access-Jwt-Assertion": "fake.jwt.token"})
        self.assertEqual(st, 401)

    def test_cloudflare_backup_mode_still_enforces_verifier(self):
        fake_verifier = mock.Mock()
        fake_verifier.verify.return_value = None
        with mock.patch.object(server, "AUTH_MODE", "cloudflare"), \
             mock.patch.object(server, "AUTH", None), \
             mock.patch.object(server, "VERIFIER", fake_verifier):
            st, _, _, _ = self.req("GET", "/api/config")
            self.assertEqual(st, 403)
            fake_verifier.verify.return_value = {"email": "cf@example.com", "sub": "s1", "iat": int(time.time())}
            st, _, data, _ = self.req("GET", "/api/config", headers={"Cf-Access-Jwt-Assertion": "valid"})
            self.assertEqual(st, 200)
            self.assertEqual(data["auth_mode"], "cloudflare")
            self.assertEqual(data["user"], "cf@example.com")


if __name__ == "__main__":
    unittest.main()
