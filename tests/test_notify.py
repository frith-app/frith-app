import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.ops import notify  # noqa: E402

from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def browser_keys():
    key = ec.generate_private_key(ec.SECP256R1())
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return key, b64(raw), b64(os.urandom(16))


def browser_decrypt(body, ua_key, auth):
    """What a browser does with an aes128gcm push body (RFC 8291 / 8188)."""
    salt, rs, idlen = body[:16], struct.unpack(">I", body[16:20])[0], body[20]
    as_raw = body[21:21 + idlen]
    ct = body[21 + idlen:]
    ua_raw = ua_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    secret = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_raw))
    hm = lambda k, m: hmac.new(k, m, hashlib.sha256).digest()  # noqa: E731
    ikm = hm(hm(unb64(auth), secret), b"WebPush: info\x00" + ua_raw + as_raw + b"\x01")
    prk = hm(salt, ikm)
    cek = hm(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = hm(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    assert rs == 4096
    plain = AESGCM(cek).decrypt(nonce, ct, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


class CryptoTest(unittest.TestCase):
    def test_encrypt_round_trip(self):
        ua, p256dh, auth = browser_keys()
        body = notify.encrypt(b'{"title":"hi"}', p256dh, auth)
        self.assertEqual(browser_decrypt(body, ua, auth), b'{"title":"hi"}')

    def test_rfc8291_example(self):
        """RFC 8291 section 5: same keys and salt give the same bytes."""
        as_priv = ec.derive_private_key(int.from_bytes(unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"),
                                        ec.SECP256R1())
        body = notify.encrypt(b"When I grow up, I want to be a watermelon",
                              "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                              "BTBZMqHH6r4Tts7J_aSIgg", salt=unb64("DGv6ra1nlYgDCS1FRnbzlw"), server_key=as_priv)
        self.assertEqual(b64(body), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6"
                                    "TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_vapid_jwt_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            key, pub = notify.load_vapid(os.path.join(d, "vapid.json"))
            key2, pub2 = notify.load_vapid(os.path.join(d, "vapid.json"))
            self.assertEqual(pub, pub2)                       # kept, not remade
            self.assertEqual(oct(os.stat(os.path.join(d, "vapid.json")).st_mode & 0o777), "0o600")
        tok = notify.vapid_jwt(key, "https://web.push.apple.com/abc", "https://chat.example.com")
        head, body, sig = tok.split(".")
        claims = json.loads(unb64(body))
        self.assertEqual(claims["aud"], "https://web.push.apple.com")
        self.assertEqual(claims["sub"], "https://chat.example.com")
        self.assertGreater(claims["exp"], time.time())
        raw = unb64(sig)
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        pubkey = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(pub))
        pubkey.verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))   # raises if wrong

    def test_push_hosts(self):
        self.assertTrue(notify.push_host_ok("https://web.push.apple.com/QAB"))
        self.assertTrue(notify.push_host_ok("https://fcm.googleapis.com/fcm/send/x"))
        self.assertTrue(notify.push_host_ok("https://updates.push.services.mozilla.com/wpush/v2/x"))
        self.assertFalse(notify.push_host_ok("http://fcm.googleapis.com/x"))
        self.assertFalse(notify.push_host_ok("https://127.0.0.1:8080/x"))
        self.assertFalse(notify.push_host_ok("https://evil.example/fcm.googleapis.com"))
        self.assertFalse(notify.push_host_ok("https://googleapis.com.evil.example/x"))


class NotifierTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.sent = []
        self.n = notify.Notifier(self.dir.name, vapid_path=os.path.join(self.dir.name, "v.json"),
                                 sender=lambda s, m: self.sent.append((s["endpoint"], m)) or 201)
        _, self.p256dh, self.auth = browser_keys()

    def tearDown(self):
        self.dir.cleanup()

    def sub(self, owner="a", ep="https://fcm.googleapis.com/fcm/send/1", prefs=None):
        return self.n.subscribe(owner, {"endpoint": ep, "keys": {"p256dh": self.p256dh, "auth": self.auth}},
                                "Phone", prefs, "https://chat.example.com")

    def drain(self):
        deadline = time.time() + 2
        while not self.n.q.empty() and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)

    def test_states_and_seen(self):
        self.n.update("a", "chat:1", "running", title="Hello", url="/#c=1")
        v, items = self.n.snapshot("a")
        self.assertEqual(items[0]["state"], "running")
        self.assertEqual(self.n.badge("a"), 0)
        self.n.update("a", "chat:1", "done", body="Hi there")
        self.assertEqual(self.n.badge("a"), 1)
        self.assertTrue(self.n.seen("a", "chat:1"))
        self.assertEqual(self.n.badge("a"), 0)
        self.assertEqual(self.n.snapshot("b")[1], [])       # other accounts see nothing

    def test_waiting_is_not_cleared_by_seen(self):
        self.n.update("a", "code:x", "waiting", title="Repo")
        self.assertFalse(self.n.seen("a", "code:x"))
        self.assertEqual(self.n.badge("a"), 1)

    def test_seen_all(self):
        self.n.update("a", "chat:1", "done", title="One")
        self.n.update("a", "chat:2", "error", title="Two")
        self.n.update("a", "image", "done", title="Images")
        self.n.update("a", "code:x", "waiting", title="Waiting")
        self.n.update("a", "code:y", "running", title="Running")
        self.assertEqual(self.n.badge("a"), 4)               # 3 finished unseen + 1 waiting
        self.assertEqual(self.n.seen_all("a"), 3)
        self.assertEqual(self.n.badge("a"), 1)               # only the waiting one is left
        self.assertEqual(self.n.seen_all("a"), 0)            # nothing left to mark
        self.assertEqual(self.n.seen_all("b"), 0)            # other accounts are untouched
        items = {it["key"]: it for it in self.n.snapshot("a")[1]}
        self.assertFalse(items["code:x"]["seen"])            # waiting stays until answered
        self.assertTrue(items["chat:1"]["seen"])
        self.assertNotIn("seen_at", items["code:x"])

    def test_push_respects_prefs_and_presence(self):
        self.sub(prefs={"waiting": True, "done": False})
        self.n.update("a", "chat:1", "done", title="T", body="b", push="done")
        self.n.update("a", "code:1", "waiting", title="R", body="ok?", push="waiting")
        self.drain()
        self.assertEqual([m["kind"] for _, m in self.sent], ["waiting"])
        self.assertEqual(self.sent[0][1]["url"], "/")
        self.n.present("a", "desk", True)
        self.n.update("a", "code:2", "waiting", title="R", push="waiting")
        self.drain()
        self.assertEqual(len(self.sent), 1)                 # in use: no push
        self.n.present("a", "desk", False)
        self.n.update("a", "code:3", "waiting", title="R", push="waiting")
        self.drain()
        self.assertEqual(len(self.sent), 2)

    def test_prefs_per_kind(self):
        self.sub(prefs={"waiting": False, "chat": True, "code": False, "image": True})
        self.n.update("a", "code:1", "waiting", title="R", push="waiting")
        self.n.update("a", "code:1", "done", title="R", push="done")
        self.n.update("a", "chat:1", "done", title="C", push="done")
        self.n.update("a", "image", "done", title="Image", push="done")
        self.drain()
        self.assertEqual(sorted(m["tag"] for _, m in self.sent), ["chat:1", "image"])

    def test_old_pages_done_pref(self):
        self.assertEqual(notify.push_prefs({"waiting": True, "done": False}),
                         {"waiting": True, "chat": False, "code": False, "image": False, "reminder": True})
        self.assertEqual(notify.push_prefs(None), {"waiting": True, "chat": True, "code": True, "image": True,
                                                   "reminder": True})
        old = {"waiting": True, "done": False}            # stored by an older page
        self.assertFalse(notify.wants(old, "done", "chat:1"))
        self.assertTrue(notify.wants(old, "waiting", "code:1"))
        self.assertTrue(notify.wants({"waiting": False, "done": True}, "done", "image"))

    def test_reminders_kind_and_presence(self):
        self.sub(prefs={"waiting": True, "done": False})   # an older page: reminders still on
        self.n.present("a", "laptop", True)
        self.n.push("a", "done", "Call Mum", "Call", "/", tag="chat:1")
        self.n.push("a", "done", "Call Mum", "Call", "/", tag="reminder:r_1")                  # in use: held
        self.n.push("a", "done", "Call Mum", "Call", "/", tag="reminder:r_2", presence=False)  # sent anyway
        self.drain()
        self.assertEqual([m["tag"] for _, m in self.sent], ["reminder:r_2"])
        self.assertFalse(notify.wants({"reminder": False}, "done", "reminder:r_1"))

    def test_gone_subscription_is_dropped(self):
        n = notify.Notifier(self.dir.name, vapid_path=os.path.join(self.dir.name, "v.json"), sender=lambda s, m: 410)
        n.subscribe("a", {"endpoint": "https://fcm.googleapis.com/x", "keys": {"p256dh": self.p256dh, "auth": self.auth}},
                    "Phone", None, None)
        n.push("a", "done", "t", "b", "/")
        deadline = time.time() + 2
        while n.devices("a") and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(n.devices("a"), 0)

    def test_rejects_bad_subscriptions(self):
        with self.assertRaises(ValueError):
            self.sub(ep="https://169.254.169.254/latest")
        with self.assertRaises(ValueError):
            self.n.subscribe("a", {"endpoint": "https://fcm.googleapis.com/x", "keys": {"p256dh": "AAAA", "auth": "BB"}},
                             "", None, None)

    def test_endpoint_moves_between_accounts(self):
        self.sub("a")
        self.sub("b")
        self.assertEqual(self.n.devices("a"), 0)
        self.assertEqual(self.n.devices("b"), 1)

    def test_finished_items_survive_restart(self):
        self.n.update("a", "chat:1", "running")
        self.n.update("a", "chat:2", "done", body="x")
        self.n.own_code("sid1", "a")
        time.sleep(1.3)    # saved after a second
        n2 = notify.Notifier(self.dir.name, vapid_path=os.path.join(self.dir.name, "v.json"), sender=lambda s, m: 201)
        keys = sorted(it["key"] for it in n2.snapshot("a")[1])
        self.assertEqual(keys, ["chat:2"])
        self.assertEqual(n2.code_owner("sid1"), "a")

    def test_wait_returns_on_change(self):
        v, _ = self.n.snapshot("a")
        import threading
        threading.Timer(0.1, lambda: self.n.update("a", "image", "running")).start()
        t = time.time()
        v2, items = self.n.wait("a", v, timeout=5)
        self.assertLess(time.time() - t, 2)
        self.assertGreater(v2, v)
        self.assertEqual(items[0]["key"], "image")


if __name__ == "__main__":
    unittest.main()
