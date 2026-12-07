"""Regression tests for bugs found while writing the docs for 0.1.0-beta.1."""
import ast
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

import hermetic  # noqa: F401
import shielctl
import setup_apply

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "catalog.json"), encoding="utf-8") as _f:
    CATALOG = json.load(_f)


class WindowsImports(unittest.TestCase):
    def test_imagegen_has_no_top_level_pty_import(self):
        """pty needs termios, which Windows lacks; server.py imports imagegen unconditionally."""
        with open(os.path.join(ROOT, "shiel", "image", "imagegen.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        top = [n.name for node in tree.body if isinstance(node, ast.Import) for n in node.names]
        self.assertNotIn("pty", top)


class Ping(unittest.TestCase):
    def test_http_error_means_running(self):
        err = urllib.error.HTTPError("http://x/api/config", 401, "Unauthorized", {}, None)
        opener = mock.Mock(open=mock.Mock(side_effect=err))
        with mock.patch.object(shielctl.urllib.request, "build_opener", return_value=opener):
            self.assertTrue(shielctl._ping("http://x/api/config"))

    def test_refused_means_stopped(self):
        opener = mock.Mock(open=mock.Mock(side_effect=urllib.error.URLError(ConnectionRefusedError())))
        with mock.patch.object(shielctl.urllib.request, "build_opener", return_value=opener):
            self.assertFalse(shielctl._ping("http://x/api/config"))

    def test_app_url_uses_configured_port(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(shielctl._app_url({"config_dir": td}), "http://127.0.0.1:8090")
            with open(os.path.join(td, "webui.json"), "w") as f:
                json.dump({"listen": "0.0.0.0", "port": 9001}, f)
            self.assertEqual(shielctl._app_url({"config_dir": td}), "http://127.0.0.1:9001")


class WizardConfig(unittest.TestCase):
    def write(self, choices, access_url="http://127.0.0.1:8090"):
        with tempfile.TemporaryDirectory() as td:
            paths = setup_apply.default_paths(app_dir=td, config_dir=os.path.join(td, "cfg"), home=td)
            job = setup_apply.InstallJob({"actions": []}, {}, CATALOG, paths=paths)
            params = {"choices": choices, "model_id": "m", "model_name": "M", "upstream": "http://127.0.0.1:8080",
                      "llama_run": None, "access_url": access_url, "has_images": False}
            try:
                job._do_write_config(0, params)
            except Exception:  # noqa: BLE001  (later parts of the step need a full plan; webui.json is written first)
                pass
            with open(os.path.join(paths["config_dir"], "webui.json"), encoding="utf-8") as f:
                return json.load(f)

    def test_tailscale_uses_builtin_signin(self):
        w = self.write({"access": "tailscale"}, "https://box.tail.ts.net")
        self.assertEqual(w["auth_mode"], "builtin")
        self.assertEqual(w["public_url"], "https://box.tail.ts.net")

    def test_local_stays_local(self):
        self.assertEqual(self.write({"access": "local"})["auth_mode"], "local")

    def test_tailscale_plan_never_invents_a_tailnet_name(self):
        with open(os.path.join(ROOT, "setup_plan.py"), encoding="utf-8") as f:
            self.assertNotIn(".tailnet.ts.net", f.read())


class Catalog(unittest.TestCase):
    def test_fallback_repos_are_the_same_model(self):
        for m in CATALOG["chat_models"]:
            stem = m["repo"].split("/")[-1].lower().replace("-gguf", "")
            for r in m.get("fallback_repos") or []:
                self.assertIn(stem, r.lower(), f"{m['id']}: fallback {r} is a different model")


if __name__ == "__main__":
    unittest.main()
