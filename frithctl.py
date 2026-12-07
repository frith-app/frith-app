#!/usr/bin/env python3
"""Simple everyday command-line launcher for Frith (`frith`).

Commands:
  frith           Open Frith in your browser (starts it if stopped, or runs Setup on first launch)
  frith start     Start Frith and any managed background services
  frith stop      Stop Frith services
  frith restart   Restart Frith services
  frith status    Show whether Frith and its model server are running
  frith open      Open Frith in your default browser
  frith setup     Open the interactive Setup Wizard to change models or add features
  frith doctor    Print detected hardware, installed tools, and config paths
  frith logs      Show recent Frith server logs

Standard library only.
"""
import argparse
import json
import os
import signal
import shutil
import subprocess
import sys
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
        names.append(("local.frith.server", "frith-server"))
    names.append(("local.frith.app", "frith-app"))
    if stack and stack.get("api"):
        names.append(("local.frith.apiproxy", "frith-apiproxy"))
    if stack and stack.get("code"):
        names.append(("local.frith.code", "frith-code"))
    return names


def cmd_start(paths, stack):
    if not stack and not os.path.isfile(os.path.join(paths["config_dir"], "webui.json")):
        print("Frith isn't set up yet. Opening the Setup Wizard…")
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
            print("Started Frith via launchd.")
            return 0
    elif mgr == "systemd":
        units = [f"{u}.service" for _, u in _service_names(stack)
                 if os.path.isfile(os.path.join(paths["systemd_user"], f"{u}.service"))]
        if units:
            subprocess.run(["systemctl", "--user", "start", *units], check=False)
            print("Started Frith via systemd.")
            return 0

    # Fallback: start detached processes directly
    py = setup_apply._python_bin(paths["app_dir"])
    os.makedirs(paths["logs_dir"], mode=0o700, exist_ok=True)   # the server log carries the one-time setup token
    env = {**os.environ, "FRITH_CONFIG_DIR": paths["config_dir"]}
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
    print("Started Frith in the background.")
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
    print("Stopped Frith.")
    return 0


def cmd_status(paths, stack):
    local = _app_url(paths)
    url = (stack or {}).get("access_url") or local
    upstream = (stack or {}).get("upstream") or "http://127.0.0.1:8080"
    app_ok = _ping(local + "/api/config")
    llm_ok = _ping(upstream.rstrip("/") + "/health") or _ping(upstream.rstrip("/") + "/v1/models")
    print(f"Frith web app : {'running' if app_ok else 'stopped'} ({url})")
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
        return subprocess.run(["journalctl", "--user", "-u", "frith-app", "-n", "60", "--no-pager"]).returncode
    print(f"No log file found yet at {logf}")
    return 1


def _version():
    try:
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "unknown"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="frith", description="Manage and launch Frith")
    ap.add_argument("--version", action="version", version=f"frith {_version()}")
    ap.add_argument("command", nargs="?", default="open",
                    choices=["open", "start", "stop", "restart", "status", "setup", "doctor", "logs"],
                    help="Action to run (default: open)")
    ap.add_argument("--listen", default="127.0.0.1", help="Bind address for `frith setup`")
    ap.add_argument("--port", type=int, default=8099, help="Port for `frith setup`")
    ap.add_argument("--no-open", action="store_true", help="Don't auto-open the browser for `frith setup`")
    ap.add_argument("--config-dir", default=None, help="Override config directory")
    args = ap.parse_args(argv)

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
