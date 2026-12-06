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


class NodeDirs(unittest.TestCase):
    def test_nvm_default_alias_and_other_managers(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        for rel in (".nvm/versions/node/v18.20.0/bin", ".nvm/versions/node/v20.18.0/bin",
                    ".nvm/versions/node/v22.12.0/bin", ".local/share/fnm/aliases/default/bin",
                    ".volta/bin", ".local/share/mise/shims", ".asdf/shims", ".local/bin"):
            os.makedirs(os.path.join(home, rel))
        # Without default alias, newest nvm version wins (v22.12.0)
        dirs = hostos.node_dirs(home)
        self.assertEqual(dirs[0], os.path.join(home, ".nvm/versions/node/v22.12.0/bin"))
        self.assertIn(os.path.join(home, ".local/share/fnm/aliases/default/bin"), dirs)
        self.assertIn(os.path.join(home, ".volta/bin"), dirs)
        self.assertIn(os.path.join(home, ".local/share/mise/shims"), dirs)
        self.assertIn(os.path.join(home, ".asdf/shims"), dirs)
        self.assertIn(os.path.join(home, ".local/bin"), dirs)
        # With ~/.nvm/alias/default -> 20, v20.18.0 wins over v22.12.0
        os.makedirs(os.path.join(home, ".nvm", "alias"))
        with open(os.path.join(home, ".nvm", "alias", "default"), "w") as f:
            f.write("20\n")
        self.assertEqual(hostos.node_dirs(home)[0], os.path.join(home, ".nvm/versions/node/v20.18.0/bin"))

    def test_acp_and_mcp_include_fnm_node_on_path(self):
        import io
        import code_acp
        import mcp_client
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        fnm_bin = os.path.join(home, ".local", "share", "fnm", "aliases", "default", "bin")
        os.makedirs(fnm_bin)
        open(os.path.join(fnm_bin, "node"), "w").close()
        os.chmod(os.path.join(fnm_bin, "node"), 0o755)
        with mock.patch.object(hostos, "HOME", home):
            acp_path = code_acp._path_for({"id": "qwen-acp"}, "/usr/bin/true")
            self.assertIn(fnm_bin, acp_path.split(os.pathsep))
            seen_env = {}

            class FakeProc:
                stdin = mock.Mock()
                stdout = io.BytesIO(b"")
                stderr = io.BytesIO(b"")

            def fake_popen(argv, **kw):
                seen_env.update(kw.get("env") or {})
                return FakeProc()

            with mock.patch.object(mcp_client.subprocess, "Popen", side_effect=fake_popen):
                mcp_client.StdioTransport("npx", ["-y", "demo"])
            self.assertIn(fnm_bin, seen_env["PATH"].split(os.pathsep))


class ServerSafety(unittest.TestCase):
    def test_listen_safety_refuses_open_admin(self):
        import server
        self.assertIsNone(server.check_listen_safety({"listen": "127.0.0.1"}, "local"))
        self.assertIsNone(server.check_listen_safety({"listen": "::1"}, "local"))
        self.assertIsNone(server.check_listen_safety({"listen": "localhost"}, "local"))
        err = server.check_listen_safety({"listen": "0.0.0.0"}, "local")
        self.assertIsNotNone(err)
        self.assertIn("allow_open_admin", err)
        self.assertIsNone(server.check_listen_safety({"listen": "0.0.0.0", "allow_open_admin": True}, "local"))
        self.assertIsNone(server.check_listen_safety({"listen": "0.0.0.0"}, "cloudflare"))
        self.assertIsNone(server.check_listen_safety({"listen": "0.0.0.0"}, "builtin"))

    def test_missing_api_key_exits_cleanly_without_traceback(self):
        import sys
        cfg = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cfg, True)
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FRITH_", "QWEN4_"))}
        env["FRITH_CONFIG_DIR"] = cfg
        r = subprocess.run([sys.executable, os.path.join(repo, "server.py")],
                           env=env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Missing llama-server API key", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_open_listen_without_auth_exits_nonzero(self):
        import json
        import sys
        cfg = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cfg, True)
        with open(os.path.join(cfg, "api-key"), "w") as f:
            f.write("test-key\n")
        with open(os.path.join(cfg, "webui.json"), "w") as f:
            json.dump({"listen": "0.0.0.0"}, f)
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FRITH_", "QWEN4_"))}
        env["FRITH_CONFIG_DIR"] = cfg
        r = subprocess.run([sys.executable, os.path.join(repo, "server.py")],
                           env=env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Refusing to listen", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
