"""What differs between the operating systems Shiel runs on: macOS and Linux (x86-64).

Everything OS-specific goes through here, so the other modules don't test sys.platform themselves:
- CONFIG_DIR: config and secrets. $SHIEL_CONFIG_DIR, else $XDG_CONFIG_HOME/shiel on Linux, else
  ~/.config/shiel on macOS. An install from before the rename keeps its qwen4 folder (and its
  QWEN4_* variables, and its qwen4 service names) until it is moved: see env() and LEGACY.
- cache_dir(name): per-app cache folders (~/Library/Caches on macOS, $XDG_CACHE_HOME on Linux).
- restart_service(name): restarts a background service by name with launchctl (launchd agents) or
  systemctl --user (systemd user units). Returns False where there's no service manager to ask.
- tool_dirs(): extra folders to look in for command-line tools a service's PATH may lack.
- shell_argv(cmd), popen_group_kwargs(), terminate_process_tree(proc, force): run a shell command as
  its own process group/tree and stop the whole tree (zsh or sh -lc on macOS/POSIX; PowerShell or
  cmd.exe, CREATE_NEW_PROCESS_GROUP and taskkill /T on Windows). Tests patch IS_WINDOWS / IS_MAC.

Standard library only.
"""
import glob
import os
import re
import shutil
import subprocess
import sys

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
IS_WINDOWS = sys.platform == "win32"
HOME = os.path.expanduser("~")


def _xdg(var, default):
    """An XDG base dir: absolute paths only, as the spec says (a relative one is ignored)."""
    v = os.environ.get(var)
    return v if v and os.path.isabs(v) else os.path.join(HOME, default)


def env(name, default=None):
    """An environment override: SHIEL_<name>, else QWEN4_<name> (the name before the rename), else default."""
    return os.environ.get("SHIEL_" + name) or os.environ.get("QWEN4_" + name) or default


def config_dir():
    if env("CONFIG_DIR"):
        return os.path.expanduser(env("CONFIG_DIR"))
    base = _xdg("XDG_CONFIG_HOME", ".config") if IS_LINUX else os.path.join(HOME, ".config")
    new, old = os.path.join(base, "shiel"), os.path.join(base, "qwen4")
    return old if not os.path.isdir(new) and os.path.isdir(old) else new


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
    "code": {"launchd": "local.shiel.code", "systemd": "shiel-code"},
    "webui": {"launchd": "local.shiel.app", "systemd": "shiel-app"},
}
# The names from before the rename, used while only they are installed.
LEGACY = {
    "code": {"launchd": "local.qwen4.code", "systemd": "qwen4-code"},
    "webui": {"launchd": "local.qwen4.webui", "systemd": "qwen4-webui"},
}


def _installed(mgr, name):
    if mgr == "launchd":
        return os.path.exists(os.path.join(HOME, "Library", "LaunchAgents", name + ".plist"))
    return os.path.exists(os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "systemd", "user", name + ".service"))


def service_manager():
    if IS_MAC and shutil.which("launchctl"):
        return "launchd"
    if IS_LINUX and shutil.which("systemctl"):
        return "systemd"
    return None


def default_service(role):
    """The default service name for a role ("code", "webui") on this OS, or None."""
    mgr = service_manager() or ""
    name, old = SERVICE_NAMES.get(role, {}).get(mgr), LEGACY.get(role, {}).get(mgr)
    return old if old and not _installed(mgr, name) and _installed(mgr, old) else name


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


def _ver_key(path):
    """Numeric sort key for version folder names like v22.12.0."""
    return tuple(int(x) for x in re.findall(r"\d+", os.path.basename(os.path.dirname(path))))


def _nvm_bin(home):
    """nvm's default Node bin dir (~/.nvm/alias/default when it resolves), else the newest installed."""
    root = os.path.join(home, ".nvm")
    bins = [d for d in glob.glob(os.path.join(root, "versions", "node", "*", "bin")) if os.path.isdir(d)]
    if not bins:
        return None
    bins.sort(key=_ver_key, reverse=True)
    alias = os.path.join(root, "alias", "default")
    try:
        with open(alias) as f:
            want = f.read().strip()
        seen = set()
        while want and want not in seen:
            seen.add(want)
            nxt = os.path.join(root, "alias", want)
            if os.path.isfile(nxt):
                with open(nxt) as f:
                    want = f.read().strip()
            else:
                break
        if want and want not in ("node", "stable"):
            pref = want if want.startswith("v") else "v" + want
            for d in bins:
                ver = os.path.basename(os.path.dirname(d))
                if ver == pref or ver.startswith(pref + "."):
                    return d
    except OSError:
        pass
    return bins[0]


def node_dirs(home=None, app_dir=None):
    """Existing user toolchain bin dirs (Shiel bundled Node.js, nvm, fnm, volta, mise, asdf, ~/.local/bin)
    that a service's PATH lacks, best first. Used for coding agents and stdio MCP servers (npx, uvx)."""
    h = home or HOME
    bundled = []
    app = app_dir or env("APP_DIR")
    if app:
        bundled.append(os.path.join(os.path.expanduser(app), "node", "bin"))
    bundled.append(os.path.join(h, ".local", "share", "shiel-app", "node", "bin"))
    cands = [
        *bundled,
        _nvm_bin(h),
        os.path.join(h, ".local", "share", "fnm", "aliases", "default", "bin"),
        os.path.join(h, ".volta", "bin"),
        os.path.join(h, ".local", "share", "mise", "shims"),
        os.path.join(h, ".asdf", "shims"),
        os.path.join(h, ".local", "bin"),
    ]
    seen, out = set(), []
    for d in cands:
        if d and os.path.isdir(d) and d not in seen:
            seen.add(d)
            out.append(d)
    return out


def bundled_runtime_lib_dirs(app_dir=None, extra_dirs=()):
    """Existing shared-library directories bundled by Shiel (CUDA cudart, ROCm pip wheels, engine libs).

    Returned in priority order for `LD_LIBRARY_PATH` on Linux so inference engines work without a
    system-wide CUDA Toolkit or `/opt/rocm` install.
    """
    app = os.path.expanduser(app_dir or env("APP_DIR") or os.path.join(HOME, ".local", "share", "shiel-app"))
    cands = [os.path.expanduser(d) for d in extra_dirs if d]
    cands.extend([
        os.path.join(app, "runtimes", "cuda", "lib"),
        os.path.join(app, "runtimes", "cuda"),
        os.path.join(app, "runtimes", "rocm", "lib"),
        os.path.join(app, "runtimes", "rocm"),
        os.path.join(app, "bin"),
    ])
    # Pip-bundled ROCm libraries (`rocm[libraries]` / `_rocm_sdk_libraries_*`) live under site-packages
    rocm_venv = os.path.join(app, "runtimes", "rocm")
    if os.path.isdir(rocm_venv):
        for pat in (
            os.path.join(rocm_venv, "lib", "python*", "site-packages", "_rocm_sdk_*", "lib"),
            os.path.join(rocm_venv, "lib", "python*", "site-packages", "_rocm_sdk_*", "lib64"),
            os.path.join(rocm_venv, "lib", "python*", "site-packages", "rocm_sdk*", "lib"),
        ):
            cands.extend(sorted(glob.glob(pat)))
    seen, out = set(), []
    for d in cands:
        if d and os.path.isdir(d) and d not in seen:
            seen.add(d)
            out.append(d)
    return out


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


def shell_argv(cmd):
    """argv that runs the shell command text cmd: /bin/zsh -lc on macOS (when present), /bin/sh -lc on other
    POSIX, PowerShell (pwsh, else powershell) on Windows, else cmd.exe."""
    if IS_WINDOWS:
        ps = shutil.which("pwsh") or shutil.which("powershell")
        if ps:
            return [ps, "-NoProfile", "-NonInteractive", "-Command", cmd]
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", cmd]
    if IS_MAC and os.path.exists("/bin/zsh"):
        return ["/bin/zsh", "-lc", cmd]
    return ["/bin/sh", "-lc", cmd]


def popen_group_kwargs():
    """subprocess.Popen keyword arguments that put the child in its own process group (so the whole tree can
    be stopped with terminate_process_tree)."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def terminate_process_tree(proc, force=False):
    """Stops proc and its children: killpg (SIGKILL when force, else SIGTERM) on POSIX, taskkill /T /F on
    Windows. Falls back to proc.kill()/terminate() on the process alone; never raises."""
    try:
        if IS_WINDOWS:
            r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                               check=False)
            if r.returncode == 0:
                return
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL if force else signal.SIGTERM)
            return
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill() if force else proc.terminate()
    except OSError:
        pass
