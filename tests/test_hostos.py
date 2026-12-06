import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import hermetic  # noqa: F401  (first: a scratch config dir, never ~/.config/frith)
import hostos


class Done:
    def __init__(self, code=0):
        self.returncode = code


def on(os_name):
    """Patches hostos to act as macOS ("mac") or Linux ("linux")."""
    mac = os_name == "mac"
    return mock.patch.multiple(hostos, IS_MAC=mac, IS_LINUX=not mac)


class ConfigDir(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        p = mock.patch.object(hostos, "HOME", self.home)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ)
        e.start()
        self.addCleanup(e.stop)
        for k in ("FRITH_CONFIG_DIR", "QWEN4_CONFIG_DIR", "XDG_CONFIG_HOME"):
            os.environ.pop(k, None)

    def test_override_wins(self):
        os.environ.update({"FRITH_CONFIG_DIR": "/srv/f", "QWEN4_CONFIG_DIR": "/srv/q4", "XDG_CONFIG_HOME": "/x"})
        with on("linux"):
            self.assertEqual(hostos.config_dir(), "/srv/f")

    def test_old_override_still_works(self):
        os.environ["QWEN4_CONFIG_DIR"] = "/srv/q4"
        with on("linux"):
            self.assertEqual(hostos.config_dir(), "/srv/q4")

    def test_linux_follows_xdg(self):
        os.environ["XDG_CONFIG_HOME"] = "/x/cfg"
        with on("linux"):
            self.assertEqual(hostos.config_dir(), "/x/cfg/frith")

    def test_linux_ignores_relative_xdg(self):
        os.environ["XDG_CONFIG_HOME"] = "rel"
        with on("linux"):
            self.assertEqual(hostos.config_dir(), os.path.join(self.home, ".config", "frith"))

    def test_mac_keeps_dot_config(self):
        os.environ["XDG_CONFIG_HOME"] = "/x/cfg"
        with on("mac"):
            self.assertEqual(hostos.config_dir(), os.path.join(self.home, ".config", "frith"))

    def test_install_from_before_the_rename_keeps_its_folder(self):
        old = os.path.join(self.home, ".config", "qwen4")
        os.makedirs(old)
        with on("mac"):
            self.assertEqual(hostos.config_dir(), old)
            os.makedirs(os.path.join(self.home, ".config", "frith"))
            self.assertEqual(hostos.config_dir(), os.path.join(self.home, ".config", "frith"))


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
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        with on("mac"), self.which("launchctl"), mock.patch.object(hostos, "HOME", home):
            self.assertEqual(hostos.service_manager(), "launchd")
            self.assertEqual(hostos.default_service("code"), "local.frith.code")
            self.assertEqual(hostos.default_service("webui"), "local.frith.app")
            agents = os.path.join(home, "Library", "LaunchAgents")
            os.makedirs(agents)
            open(os.path.join(agents, "local.qwen4.code.plist"), "w").close()   # installed before the rename
            self.assertEqual(hostos.default_service("code"), "local.qwen4.code")
            open(os.path.join(agents, "local.frith.code.plist"), "w").close()
            self.assertEqual(hostos.default_service("code"), "local.frith.code")
        with on("linux"), self.which("systemctl"), mock.patch.object(hostos, "HOME", home), \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": os.path.join(home, "xdg")}):
            self.assertEqual(hostos.service_manager(), "systemd")
            self.assertEqual(hostos.default_service("code"), "frith-code")
            units = os.path.join(home, "xdg", "systemd", "user")
            os.makedirs(units)
            open(os.path.join(units, "qwen4-webui.service"), "w").close()
            self.assertEqual(hostos.default_service("webui"), "qwen4-webui")
        with on("linux"), self.which():
            self.assertIsNone(hostos.service_manager())
            self.assertIsNone(hostos.default_service("code"))

    def test_restart_systemd(self):
        calls = []
        run = lambda cmd, **kw: calls.append(cmd) or Done()
        with on("linux"), self.which("systemctl"):
            self.assertTrue(hostos.restart_service("frith-code", run=run))
            hostos.restart_service("frith-code.service", run=run)
        self.assertEqual(calls, [["systemctl", "--user", "restart", "frith-code.service"]] * 2)

    def test_restart_launchd(self):
        calls = []
        with on("mac"), self.which("launchctl"):
            hostos.restart_service("local.frith.code", run=lambda cmd, **kw: calls.append(cmd) or Done())
        self.assertEqual(calls, [["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/local.frith.code"]])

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


class SystemdUnits(unittest.TestCase):
    def test_execstart_uses_concrete_executable_path(self):
        """systemd forbids an environment variable as the first token of ExecStart=."""
        units_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", "systemd")
        found = 0
        for name in sorted(os.listdir(units_dir)):
            if not name.endswith(".service"):
                continue
            found += 1
            with open(os.path.join(units_dir, name)) as f:
                execs = [line.split("=", 1)[1].strip() for line in f if line.startswith("ExecStart=")]
            self.assertTrue(execs, f"{name} has no ExecStart=")
            for cmd in execs:
                exe = cmd.split()[0].lstrip("-@:+!")
                self.assertFalse(exe.startswith("$"), f"{name}: ExecStart cannot start with a variable ({exe})")
                self.assertTrue(exe.startswith(("/", "%h/")), f"{name}: ExecStart must be an absolute path ({exe})")
        self.assertGreater(found, 0)


if __name__ == "__main__":
    unittest.main()
