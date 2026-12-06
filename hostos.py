"""What differs between the operating systems the web UI runs on: macOS and Linux (x86-64).

Everything OS-specific goes through here, so the other modules don't test sys.platform themselves:
- CONFIG_DIR: config and secrets. $QWEN4_CONFIG_DIR, else $XDG_CONFIG_HOME/qwen4 on Linux, else
  ~/.config/qwen4 (macOS has always used that path).
- cache_dir(name): per-app cache folders (~/Library/Caches on macOS, $XDG_CACHE_HOME on Linux).
- restart_service(name): restarts a background service by name with launchctl (launchd agents) or
  systemctl --user (systemd user units). Returns False where there's no service manager to ask.
- tool_dirs(): extra folders to look in for command-line tools a service's PATH may lack.

Standard library only.
"""
import os
import shutil
import subprocess
import sys

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
HOME = os.path.expanduser("~")


def _xdg(var, default):
    """An XDG base dir: absolute paths only, as the spec says (a relative one is ignored)."""
    v = os.environ.get(var)
    return v if v and os.path.isabs(v) else os.path.join(HOME, default)


def config_dir():
    if os.environ.get("QWEN4_CONFIG_DIR"):
        return os.path.expanduser(os.environ["QWEN4_CONFIG_DIR"])
    if IS_LINUX:
        return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "qwen4")
    return os.path.join(HOME, ".config", "qwen4")


CONFIG_DIR = config_dir()


def config_path(name):
    """A file in the config dir, e.g. config_path("webui.json")."""
    return os.path.join(CONFIG_DIR, name)


def cache_dir(name):
    """A cache folder for an app called name ("Qwen Code" on macOS; lower-cased with dashes on Linux)."""
    if IS_MAC:
        return os.path.join(HOME, "Library", "Caches", name)
    return os.path.join(_xdg("XDG_CACHE_HOME", ".cache"), name.lower().replace(" ", "-"))


# Service names the docs and deploy/ files use, per service manager.
SERVICE_NAMES = {
    "code": {"launchd": "local.qwen4.code", "systemd": "qwen4-code"},
    "webui": {"launchd": "local.qwen4.webui", "systemd": "qwen4-webui"},
}


def service_manager():
    if IS_MAC and shutil.which("launchctl"):
        return "launchd"
    if IS_LINUX and shutil.which("systemctl"):
        return "systemd"
    return None


def default_service(role):
    """The default service name for a role ("code", "webui") on this OS, or None."""
    return SERVICE_NAMES.get(role, {}).get(service_manager() or "")


def restart_service(name, run=subprocess.run):
    """Restarts the service called name. False when there's nothing to ask or the restart failed."""
    mgr = service_manager()
    if not name or not mgr:
        return False
    if mgr == "launchd":
        cmd = ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{name}"]
    else:
        cmd = ["systemctl", "--user", "restart", name if name.endswith(".service") else name + ".service"]
    try:
        return run(cmd, timeout=20, check=False, capture_output=True).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def tool_dirs():
    """Folders where tools such as git and gh live but a service's PATH may leave out, best first."""
    if IS_MAC:
        return ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    return ["/usr/local/bin", "/usr/bin", "/home/linuxbrew/.linuxbrew/bin", "/snap/bin",
            os.path.join(HOME, ".local", "bin")]


def tool_path():
    """A PATH for child processes: the tool dirs and the system dirs. On Linux also whatever the service
    was started with (snap, linuxbrew, pyenv shims); on macOS launchd's PATH adds nothing useful."""
    seen, out = set(), []
    inherited = [] if IS_MAC else os.environ.get("PATH", "").split(os.pathsep)
    for d in tool_dirs() + ["/bin", "/usr/sbin", "/sbin"] + inherited:
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return os.pathsep.join(out)


def host_kind():
    """What the page calls the machine: "mac" ("your Mac", "This Mac") or "server" ("this server")."""
    return "mac" if IS_MAC else "server"
