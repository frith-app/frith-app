#!/usr/bin/env python3
"""Simple everyday command-line launcher for Shiel (`shiel`).

Commands:
  shiel           Open Shiel in your browser (starts it if stopped, or runs Setup on first launch)
  shiel start     Start Shiel and any managed background services
  shiel stop      Stop Shiel services
  shiel restart   Restart Shiel services
  shiel status    Show whether Shiel and its model server are running
  shiel open      Open Shiel in your default browser
  shiel setup     Open the interactive Setup Wizard to change models or add features
  shiel doctor    Print detected hardware, installed tools, and config paths
  shiel logs      Show recent Shiel server logs
  shiel update    Update to the newest release (--check only looks; --beta includes pre-releases;
                  --version vX.Y.Z picks one)
  shiel uninstall Remove Shiel from this computer (--dry-run lists what would go; --keep-config keeps
                  settings, accounts and keys; --yes skips the question)

Standard library only.
"""
import argparse
import json
import os
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import hostos  # noqa: E402
import hwprobe  # noqa: E402
import setup_apply  # noqa: E402
import setup_server  # noqa: E402
from shiel.ops import uninstaller  # noqa: E402
from shiel.ops import updater  # noqa: E402


def _load_stack(paths):
    p = os.path.join(paths["config_dir"], "stack.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _ping(url, timeout=1.5):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError:
        return True   # it answered (401/403 when sign-in is on): the server is running
    except (OSError, urllib.error.URLError):
        return False


def _app_url(paths):
    """The web app's local address, from webui.json's listen/port (default 127.0.0.1:8090)."""
    try:
        with open(os.path.join(paths["config_dir"], "webui.json")) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    host = str(cfg.get("listen") or "127.0.0.1")
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{int(cfg.get('port') or 8090)}"


def _service_names(stack):
    names = []
    if stack and stack.get("backend") == "managed":
        names.append(("local.shiel.server", "shiel-server"))
    names.append(("local.shiel.app", "shiel-app"))
    if stack and stack.get("api"):
        names.append(("local.shiel.apiproxy", "shiel-apiproxy"))
    if stack and stack.get("code"):
        names.append(("local.shiel.code", "shiel-code"))
    return names


def cmd_start(paths, stack):
    if not stack and not os.path.isfile(os.path.join(paths["config_dir"], "webui.json")):
        print("Shiel isn't set up yet. Opening the Setup Wizard…")
        return cmd_setup(paths)

    mgr = hostos.service_manager()
    if mgr == "launchd":
        uid = os.getuid()
        started = False
        for label, _ in _service_names(stack):
            plist = os.path.join(paths["launch_agents"], f"{label}.plist")
            if os.path.isfile(plist):
                subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", plist], capture_output=True, check=False)
                subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"], capture_output=True, check=False)
                started = True
        if started:
            print("Started Shiel via launchd.")
            return 0
    elif mgr == "systemd":
        units = [f"{u}.service" for _, u in _service_names(stack)
                 if os.path.isfile(os.path.join(paths["systemd_user"], f"{u}.service"))]
        if units:
            subprocess.run(["systemctl", "--user", "start", *units], check=False)
            print("Started Shiel via systemd.")
            return 0

    # Fallback: start detached processes directly
    py = setup_apply._python_bin(paths["app_dir"])
    os.makedirs(paths["logs_dir"], mode=0o700, exist_ok=True)   # the server log carries the one-time setup token
    env = {**os.environ, "SHIEL_CONFIG_DIR": paths["config_dir"]}
    pids = {}
    if stack and stack.get("backend") == "managed" and stack.get("model_path"):
        logf = os.path.join(paths["logs_dir"], "llama-server.log")
        with open(logf, "ab") as lf:
            kw = {"cwd": paths["app_dir"], "stdout": lf, "stderr": lf, "env": env}
            if sys.platform != "win32":
                kw["start_new_session"] = True
            pids["server"] = subprocess.Popen(setup_apply.llama_server_args(stack, paths), **kw).pid
    logf = os.path.join(paths["logs_dir"], "webui.log")
    with open(logf, "ab") as lf:
        kw = {"cwd": paths["app_dir"], "stdout": lf, "stderr": lf, "env": env}
        if sys.platform != "win32":
            kw["start_new_session"] = True
        pids["app"] = subprocess.Popen([py, "-I", os.path.join(paths["app_dir"], "server.py")], **kw).pid
    if stack and stack.get("api"):   # the model API proxy, when the wizard turned it on
        with open(os.path.join(paths["logs_dir"], "apiproxy.log"), "ab") as lf:
            kw = {"cwd": paths["app_dir"], "stdout": lf, "stderr": lf, "env": env}
            if sys.platform != "win32":
                kw["start_new_session"] = True
            pids["apiproxy"] = subprocess.Popen([py, "-I", os.path.join(paths["app_dir"], "api_proxy.py")], **kw).pid
    setup_apply._write_json(os.path.join(paths["config_dir"], "pids.json"), pids)
    print("Started Shiel in the background.")
    return 0


def cmd_stop(paths, stack):
    mgr = hostos.service_manager()
    if mgr == "launchd":
        uid = os.getuid()
        for label, _ in _service_names(stack):
            subprocess.run(["launchctl", "bootout", f"gui/{uid}/{label}"], capture_output=True, check=False)
    elif mgr == "systemd":
        units = [f"{u}.service" for _, u in _service_names(stack)]
        subprocess.run(["systemctl", "--user", "stop", *units], capture_output=True, check=False)

    pid_path = os.path.join(paths["config_dir"], "pids.json")
    pids = setup_apply._read_json(pid_path, {})
    for _, pid in pids.items():
        try:
            os.kill(int(pid), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    if os.path.isfile(pid_path):
        try:
            os.remove(pid_path)
        except OSError:
            pass
    print("Stopped Shiel.")
    return 0


def cmd_status(paths, stack):
    local = _app_url(paths)
    url = (stack or {}).get("access_url") or local
    upstream = (stack or {}).get("upstream") or "http://127.0.0.1:8080"
    app_ok = _ping(local + "/api/config")
    llm_ok = _ping(upstream.rstrip("/") + "/health") or _ping(upstream.rstrip("/") + "/v1/models")
    print(f"Shiel web app : {'running' if app_ok else 'stopped'} ({url})")
    print(f"Model server  : {'running' if llm_ok else 'stopped'} ({upstream})")
    if stack:
        print(f"Model         : {stack.get('model_name') or stack.get('model_id')}")
    print(f"Config folder : {paths['config_dir']}")
    return 0 if app_ok else 1


def cmd_open(paths, stack):
    if not stack and not os.path.isfile(os.path.join(paths["config_dir"], "webui.json")):
        return cmd_setup(paths)
    local = _app_url(paths)
    if not _ping(local + "/api/config"):
        cmd_start(paths, stack)
        for _ in range(15):
            if _ping(local + "/api/config"):
                break
            time.sleep(0.5)
    url = (stack or {}).get("access_url") or local
    print(f"Opening {url}")
    webbrowser.open(url)
    return 0


def cmd_setup(paths, listen="127.0.0.1", port=8099, open_browser=True):
    argv = ["--listen", listen, "--port", str(port), "--config-dir", paths["config_dir"]]
    if open_browser:
        argv.append("--open")
    setup_server.main(argv)
    return 0


def cmd_doctor(paths):
    probe = hwprobe.probe_machine()
    print(f"Machine : {probe['name']} ({probe['os']})")
    for k, v in probe["facts"]:
        print(f"  {k:<11}: {v}")
    print("\nDetected tools:")
    for item in probe["found"]:
        mark = "OK" if item.get("ok") else "--"
        print(f"  [{mark}] {item['t']} — {item['d']}")
    print(f"\nRecommended default model: {probe['defaults']['model']} (ctx {probe['defaults']['ctx']}K)")
    print(f"Config folder: {paths['config_dir']}")
    return 0


def cmd_logs(paths):
    logf = os.path.join(paths["logs_dir"], "webui.log")
    if os.path.isfile(logf):
        with open(logf, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-60:]
        print("".join(lines), end="")
        return 0
    if shutil.which("journalctl"):
        return subprocess.run(["journalctl", "--user", "-u", "shiel-app", "-n", "60", "--no-pager"]).returncode
    print(f"No log file found yet at {logf}")
    return 1


def _version():
    try:
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "unknown"


def _installed_version(app_dir):
    try:
        with open(os.path.join(app_dir, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "unknown"
    except OSError:
        return "unknown"


def _download(url, dest, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": updater.USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def cmd_update(paths, stack, args, fetch=updater.fetch_json, download=_download, run=subprocess.run):
    """Look up releases on GitHub and, unless --check, install the chosen one over this install."""
    app_dir = paths["app_dir"]
    current = _installed_version(app_dir)
    try:
        releases = updater.fetch_releases(fetch=fetch)
        if args.version:
            rel = updater.select_release(releases, current, version=args.version)
            if rel is None:   # older than the 20 newest: ask for that tag directly
                try:
                    one = fetch(f"{updater.API}/repos/{updater.REPO_OWNER}/{updater.REPO_NAME}/releases/tags/"
                                f"{updater.tag_for(args.version)}")
                    rel = updater.select_release([one], current, version=args.version)
                except urllib.error.HTTPError:
                    rel = None
        else:
            rel = updater.select_release(releases, current, beta=args.beta)
    except ValueError as e:
        print(f"Error: {e}")
        return 2
    except (OSError, urllib.error.URLError) as e:
        print(f"Couldn't reach GitHub to look for updates: {getattr(e, 'reason', None) or e}")
        return 1
    if rel is None:
        print(f"No release {args.version} found." if args.version else "No releases found.")
        return 1
    target = updater.version_of(rel)
    newer = updater.compare(target, current) > 0
    print(f"Installed: Shiel {current}")
    print(f"{'Requested' if args.version else 'Latest'}:    Shiel {target}"
          + (" (pre-release)" if updater.is_prerelease(target) else "") + (f"  {rel.get('html_url')}" if rel.get("html_url") else ""))
    if args.check:
        print("An update is available. Run `shiel update` to install it." if newer else "Shiel is up to date.")
        return 0
    if not args.version and not newer:
        print("Shiel is up to date.")
        return 0
    if args.version and updater.compare(target, current) == 0:
        print(f"Shiel {current} is already installed; reinstalling it.")
    elif not newer:
        print(f"Going back to an older release ({current} -> {target}).")

    windows = sys.platform == "win32"
    url = updater.installer_url(rel, windows=windows)
    tmp = tempfile.mkdtemp(prefix="shiel-update-")
    try:
        script = os.path.join(tmp, "install.ps1" if windows else "install.sh")
        print(f"Downloading the installer for {rel['tag_name']}…")
        try:
            download(url, script)
        except (OSError, urllib.error.URLError) as e:
            print(f"Couldn't download {url}: {getattr(e, 'reason', None) or e}")
            return 1
        was_set_up = bool(stack) or os.path.isfile(os.path.join(paths["config_dir"], "webui.json"))
        print("Stopping Shiel…")
        cmd_stop(paths, stack)
        env = {**os.environ, "SHIEL_REPO_BRANCH": rel["tag_name"], "SHIEL_APP_DIR": app_dir}
        # bootstrap-only: update the code, venv and `shiel` command without reopening the Setup Wizard
        rc = run(setup_apply.bootstrap_command(script, app_dir), env=env, check=False).returncode
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    new = _installed_version(app_dir)
    if rc != 0:
        print(f"The installer failed (exit {rc}); Shiel is still {new}.")
    if was_set_up:
        print("Starting Shiel…")
        py = setup_apply._python_bin(app_dir)
        ctl = os.path.join(app_dir, "shielctl.py")
        start = [py, "-I", ctl, "start"] + (["--config-dir", paths["config_dir"]] if args.config_dir else [])
        if not os.path.isfile(ctl) or run(start, check=False).returncode != 0:
            cmd_start(paths, stack)
    if rc != 0:
        return rc
    if new == current and updater.compare(target, current) != 0:
        print(f"Shiel is still {current}: the installer didn't change this folder (see its output above).")
        return 1
    print(f"Shiel {current} -> {new}")
    return 0


def cmd_uninstall(paths, stack, args, run=subprocess.run, ask=input, out=print):
    items, refused, kept = uninstaller.plan(paths, keep_config=args.keep_config, run=run)
    uninstaller.describe(items, refused, kept, out=out)
    if args.dry_run:
        out("Dry run: nothing was removed.")
        return 0
    if not items:
        return 0 if not refused else 1
    if not args.yes:
        try:
            answer = ask("Remove all of this? This can't be undone. [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            out("Nothing was removed.")
            return 1
    out("Stopping Shiel…")
    cmd_stop(paths, stack)
    failures = uninstaller.remove(items, paths, run=run, out=out)
    if failures:
        out(f"Finished with {failures} problem(s); see above.")
        return 1
    out("Shiel has been removed." + (f" Your settings are still in {paths['config_dir']}." if args.keep_config else ""))
    return 0


def _sub_main(argv):
    """`shiel update …` / `shiel uninstall …` have their own flags (update's --version names a release)."""
    cmd, rest = argv[0], argv[1:]
    ap = argparse.ArgumentParser(prog=f"shiel {cmd}")
    ap.add_argument("--config-dir", default=None, help="Override config directory")
    if cmd == "update":
        ap.description = "Update Shiel to the newest release on GitHub."
        ap.add_argument("--version", default=None, help="Install this release, e.g. v0.1.0 or v0.1.0-beta.3")
        ap.add_argument("--beta", action="store_true", help="Include pre-releases")
        ap.add_argument("--check", action="store_true", help="Only say whether an update is available")
    else:
        ap.description = "Remove Shiel from this computer."
        ap.add_argument("--keep-config", action="store_true", help="Keep settings, accounts, API keys and chats")
        ap.add_argument("--yes", "-y", action="store_true", help="Don't ask for confirmation")
        ap.add_argument("--dry-run", action="store_true", help="Only list what would be removed")
    args = ap.parse_args(rest)
    paths = setup_apply.default_paths(config_dir=args.config_dir)
    stack = _load_stack(paths)
    return sys.exit((cmd_update if cmd == "update" else cmd_uninstall)(paths, stack, args))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in ("update", "uninstall"):
        return _sub_main(argv)
    ap = argparse.ArgumentParser(prog="shiel", description="Manage and launch Shiel")
    ap.add_argument("--version", action="version", version=f"shiel {_version()}")
    ap.add_argument("command", nargs="?", default="open",
                    choices=["open", "start", "stop", "restart", "status", "setup", "doctor", "logs",
                             "update", "uninstall"],
                    help="Action to run (default: open)")
    ap.add_argument("--listen", default="127.0.0.1", help="Bind address for `shiel setup`")
    ap.add_argument("--port", type=int, default=8099, help="Port for `shiel setup`")
    ap.add_argument("--no-open", action="store_true", help="Don't auto-open the browser for `shiel setup`")
    ap.add_argument("--config-dir", default=None, help="Override config directory")
    args = ap.parse_args(argv)

    if args.command in ("update", "uninstall"):   # `shiel --config-dir X update`
        return _sub_main([args.command] + (["--config-dir", args.config_dir] if args.config_dir else []))

    paths = setup_apply.default_paths(config_dir=args.config_dir)
    stack = _load_stack(paths)

    if args.command == "open":
        return sys.exit(cmd_open(paths, stack))
    if args.command == "start":
        return sys.exit(cmd_start(paths, stack))
    if args.command == "stop":
        return sys.exit(cmd_stop(paths, stack))
    if args.command == "restart":
        cmd_stop(paths, stack)
        return sys.exit(cmd_start(paths, stack))
    if args.command == "status":
        return sys.exit(cmd_status(paths, stack))
    if args.command == "setup":
        return sys.exit(cmd_setup(paths, listen=args.listen, port=args.port, open_browser=not args.no_open))
    if args.command == "doctor":
        return sys.exit(cmd_doctor(paths))
    if args.command == "logs":
        return sys.exit(cmd_logs(paths))


if __name__ == "__main__":
    main()
