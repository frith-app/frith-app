"""Saving the Civitai API key from Settings.  Run:  venv/bin/python -m unittest discover tests"""
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402

KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def answer(status, body=b"{}"):
    """A stand-in for urlopen that answers Civitai's /me with this status."""
    def fake(req, timeout=None):
        assert req.full_url.endswith("/me")
        assert req.get_header("Authorization") == "Bearer " + KEY
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(b""))
        return io.BytesIO(body)
    return fake


class CivitaiKey(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "qwen4", "civitai-api-key")
        self.patch = mock.patch.object(imagegen, "CIVITAI_KEY_PATH", self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_no_key(self):
        self.assertEqual(imagegen.civitai_key_status(), {"set": False, "hint": None})

    def test_saves_a_key_civitai_accepts(self):
        with mock.patch("urllib.request.urlopen", answer(200, json.dumps({"username": "tiger"}).encode())):
            st = imagegen.save_civitai_key("  " + KEY + "\n")
        self.assertEqual(st, {"set": True, "hint": KEY[-4:], "user": "tiger", "checked": True})
        with open(self.path) as f:
            self.assertEqual(f.read().strip(), KEY)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)  # only this Mac user can read it
        self.assertEqual(imagegen._civitai_key(), KEY)

    def test_refuses_a_key_civitai_rejects(self):
        with mock.patch("urllib.request.urlopen", answer(401)):
            with self.assertRaises(imagegen.ImageError):
                imagegen.save_civitai_key(KEY)
        self.assertFalse(os.path.exists(self.path))

    def test_saves_unchecked_when_civitai_is_unreachable(self):
        def down(req, timeout=None):
            raise urllib.error.URLError("offline")
        with mock.patch("urllib.request.urlopen", down):
            st = imagegen.save_civitai_key(KEY)
        self.assertEqual((st["set"], st["checked"]), (True, False))

    def test_refuses_things_that_are_not_keys(self):
        for bad in ("", "short", "has spaces in the middle of it ok", "x" * 300, "abc/def/ghi/jkl/mno/pqr"):
            with self.assertRaises(imagegen.ImageError):
                imagegen.save_civitai_key(bad)

    def test_remove(self):
        with mock.patch("urllib.request.urlopen", answer(200)):
            imagegen.save_civitai_key(KEY)
        imagegen.delete_civitai_key()
        imagegen.delete_civitai_key()  # twice is fine
        self.assertEqual(imagegen.civitai_key_status()["set"], False)


if __name__ == "__main__":
    unittest.main()
