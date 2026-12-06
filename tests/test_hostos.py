import os
import subprocess
import unittest
from unittest import mock

import hermetic  # noqa: F401  (first: a scratch config dir, never ~/.config/qwen4)
import hostos


class Done:
    def __init__(self, code=0):
        self.returncode = code


def on(os_name):
    """Patches hostos to act as macOS ("mac") or Linux ("linux")."""
    mac = os_name == "mac"
    return mock.patch.multiple(hostos, IS_MAC=mac, IS_LINUX=not mac)


class ConfigDir(unittest.TestCase):
    def test_override_wins(self):
        with on("linux"), mock.patch.dict(os.environ, {"QWEN4_CONFIG_DIR": "/srv/q4", "XDG_CONFIG_HOME": "/x"}):
            self.assertEqual(hostos.config_dir(), "/srv/q4")

    def test_linux_follows_xdg(self):
        with on("linux"), mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/cfg"}, clear=False):
            os.environ.pop("QWEN4_CONFIG_DIR", None)
            self.assertEqual(hostos.config_dir(), "/x/cfg/qwen4")

    def test_linux_ignores_relative_xdg(self):
        with on("linux"), mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "rel"}):
            os.environ.pop("QWEN4_CONFIG_DIR", None)
            self.assertEqual(hostos.config_dir(), os.path.join(hostos.HOME, ".config", "qwen4"))

    def test_mac_keeps_dot_config(self):
        with on("mac"), mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/cfg"}):
            os.environ.pop("QWEN4_CONFIG_DIR", None)
            self.assertEqual(hostos.config_dir(), os.path.join(hostos.HOME, ".config", "qwen4"))


class CacheDir(unittest.TestCase):
    def test_mac(self):
        with on("mac"):
            self.assertEqual(hostos.cache_dir("Qwen Code"), os.path.join(hostos.HOME, "Library/Caches/Qwen Code"))

    def test_linux(self):
        with on("linux"), mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/c"}):
            self.assertEqual(hostos.cache_dir("Qwen Code"), "/c/qwen-code")


class Services(unittest.TestCase):
    def which(self, *have):
        return mock.patch.object(hostos.shutil, "which", lambda n: f"/bin/{n}" if n in have else None)

    def test_manager_and_default_names(self):
        with on("mac"), self.which("launchctl"):
            self.assertEqual(hostos.service_manager(), "launchd")
            self.assertEqual(hostos.default_service("code"), "local.qwen4.code")
        with on("linux"), self.which("systemctl"):
            self.assertEqual(hostos.service_manager(), "systemd")
            self.assertEqual(hostos.default_service("code"), "qwen4-code")
        with on("linux"), self.which():
            self.assertIsNone(hostos.service_manager())
            self.assertIsNone(hostos.default_service("code"))

    def test_restart_systemd(self):
        calls = []
        run = lambda cmd, **kw: calls.append(cmd) or Done()
        with on("linux"), self.which("systemctl"):
            self.assertTrue(hostos.restart_service("qwen4-code", run=run))
            hostos.restart_service("qwen4-code.service", run=run)
        self.assertEqual(calls, [["systemctl", "--user", "restart", "qwen4-code.service"]] * 2)

    def test_restart_launchd(self):
        calls = []
        with on("mac"), self.which("launchctl"):
            hostos.restart_service("local.qwen4.code", run=lambda cmd, **kw: calls.append(cmd) or Done())
        self.assertEqual(calls, [["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/local.qwen4.code"]])

    def test_restart_failures_are_false(self):
        def boom(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 20)
        with on("linux"), self.which("systemctl"):
            self.assertFalse(hostos.restart_service("x", run=boom))
            self.assertFalse(hostos.restart_service("x", run=lambda c, **k: Done(1)))
            self.assertFalse(hostos.restart_service(None, run=lambda c, **k: Done()))
        with on("linux"), self.which():
            self.assertFalse(hostos.restart_service("x", run=lambda c, **k: Done()))


class ToolPath(unittest.TestCase):
    def test_mac_path_is_fixed(self):
        with on("mac"), mock.patch.dict(os.environ, {"PATH": "/weird"}):
            self.assertEqual(hostos.tool_path(), "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")

    def test_linux_keeps_service_path_after_system_dirs(self):
        with on("linux"), mock.patch.dict(os.environ, {"PATH": "/usr/bin:/opt/node/bin"}):
            parts = hostos.tool_path().split(":")
        self.assertEqual(parts[:2], ["/usr/local/bin", "/usr/bin"])
        self.assertIn("/snap/bin", parts)
        self.assertEqual(parts[-1], "/opt/node/bin")
        self.assertEqual(len(parts), len(set(parts)))


class CodeModels(unittest.TestCase):
    def test_follow_model_id(self):
        import codemode
        self.assertEqual(codemode.code_models({}), {"normal": "qwen4-35b-a3b", "unfiltered": "qwen4-35b-a3b-unfiltered"})
        self.assertEqual(codemode.code_models({"model_id": "llama"}), {"normal": "llama", "unfiltered": "llama-unfiltered"})
        self.assertEqual(codemode.code_models({"model_id": "llama", "code_models": {"unfiltered": "x"}}),
                         {"normal": "llama", "unfiltered": "x"})


if __name__ == "__main__":
    unittest.main()
