#!/usr/bin/env python3
"""Localhost HTTP server for Frith's interactive Setup Wizard.

Standard library only (runs immediately after bootstrap, even before optional packages).
Listens on 127.0.0.1 by default, guards every API route with a one-time session token
transferred into an HttpOnly cookie, serves `static/setup.html` + assets, and streams
live installation progress over Server-Sent Events (`/api/setup/events`).
"""
import argparse
import hmac
import http.cookies
import json
import mimetypes
import os
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import hwprobe  # noqa: E402
import setup_apply  # noqa: E402
import setup_plan  # noqa: E402

STATIC_DIR = os.path.join(HERE, "static")
COOKIE_NAME = "frith_setup"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class SetupState:
    """Holds live probe results, catalog, active InstallJob, and auth token for one setup session."""

    def __init__(self, paths=None, catalog=None, probe_fn=None, token=None, job_factory=None):
        self.paths = paths or setup_apply.default_paths()
        self.catalog = catalog or hwprobe.load_catalog()
        self.probe_fn = probe_fn or (lambda: hwprobe.probe_machine(self.catalog))
        self.token = token or secrets.token_urlsafe(24)
        self.job_factory = job_factory or (lambda plan, probe: setup_apply.InstallJob(plan, probe, self.catalog, paths=self.paths))
        self.lock = threading.Lock()
        self.probe = self.probe_fn()
        self.job = None

    def recheck(self):
        p = self.probe_fn()
        with self.lock:
            self.probe = p
        return p

    def draft_path(self):
        return os.path.join(self.paths["config_dir"], "setup-draft.json")

    def load_draft(self):
        try:
            with open(self.draft_path(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save_draft(self, choices):
        os.makedirs(self.paths["config_dir"], exist_ok=True)
        tmp = self.draft_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(choices, f, indent=2)
        os.replace(tmp, self.draft_path())

    def state_payload(self):
        with self.lock:
            probe = self.probe
            job = self.job
        express = setup_plan.express_choices(probe, self.catalog, use_ollama=False)
        express_plan = setup_plan.build_plan(probe, express, self.catalog)
        express_ollama = None
        if probe.get("ollamaTags"):
            eo = setup_plan.express_choices(probe, self.catalog, use_ollama=True)
            express_ollama = {
                "choices": eo,
                "plan": setup_plan.build_plan(probe, eo, self.catalog),
            }
        return {
            "live": True,
            "probe": probe,
            "catalog": self.catalog,
            "express": {"choices": express, "plan": express_plan},
            "expressOllama": express_ollama,
            "draft": self.load_draft(),
            "install": job.snapshot() if job else None,
        }


def run_connectivity_test(kind, body, catalog):
    """Run one of the setup wizard's real Check / Test buttons."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    if kind == "server":
        url = str(body.get("url") or "").strip().rstrip("/")
        key = str(body.get("key") or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "message": "Address must start with http:// or https://."}
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            req = urllib.request.Request(url + "/v1/models", headers=headers)
            with opener.open(req, timeout=5) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            models = [m["id"] for m in (data.get("data") or []) if isinstance(m, dict) and isinstance(m.get("id"), str)]
            if models:
                shown = ", ".join(models[:3]) + ("…" if len(models) > 3 else "")
                return {"ok": True, "models": models, "message": f"Answered with {len(models)} model{'s' if len(models) != 1 else ''}: {shown}"}
            return {"ok": True, "models": [], "message": "Server answered on /v1/models."}
        except Exception as e:
            return {"ok": False, "message": f"Could not connect: {e}"}

    if kind == "cloudflare":
        domain = str(body.get("domain") or "").strip().removeprefix("https://").removeprefix("http://").strip("/")
        aud = str(body.get("aud") or "").strip()
        if not domain or "." not in domain:
            return {"ok": False, "message": "Enter your Cloudflare team domain (e.g. yourteam.cloudflareaccess.com)."}
        if len(aud) < 16:
            return {"ok": False, "message": "AUD tag looks too short."}
        try:
            req = urllib.request.Request(f"https://{domain}/cdn-cgi/access/certs", headers={"User-Agent": "Frith-Setup/1.0"})
            with urllib.request.urlopen(req, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if isinstance(data.get("keys"), list) and data["keys"]:
                return {"ok": True, "message": "Cloudflare Access keys verified for this team domain."}
            return {"ok": False, "message": "Cloudflare answered, but no signing keys were returned."}
        except Exception as e:
            return {"ok": False, "message": f"Could not reach Cloudflare Access: {e}"}

    if kind == "comfy_url":
        url = str(body.get("url") or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "message": "Address must start with http:// or https://."}
        try:
            with opener.open(url + "/system_stats", timeout=4) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            ver = (data.get("system") or {}).get("comfyui_version") or ""
            devs = data.get("devices") or []
            gpu = devs[0].get("name", "") if devs and isinstance(devs[0], dict) else ""
            parts = [p for p in (f"ComfyUI {ver}".strip(), gpu) if p]
            return {"ok": True, "message": ", ".join(parts) or "ComfyUI answered."}
        except Exception as e:
            return {"ok": False, "message": f"Could not reach ComfyUI: {e}"}

    if kind == "comfy_dir":
        raw = str(body.get("dir") or "").strip()
        path = os.path.expanduser(raw)
        if not os.path.isfile(os.path.join(path, "main.py")) or not os.path.isdir(os.path.join(path, "comfy")):
            return {"ok": False, "message": "Folder does not look like ComfyUI (missing main.py or comfy/)."}
        ckpts = []
        cdir = os.path.join(path, "models", "checkpoints")
        if os.path.isdir(cdir):
            ckpts = [f for f in os.listdir(cdir) if f.endswith((".safetensors", ".ckpt"))]
        has_venv = any(os.path.isfile(os.path.join(path, r)) for r in ("venv/bin/python", ".venv/bin/python", "venv/Scripts/python.exe"))
        bits = ["ComfyUI folder found"]
        if has_venv:
            bits.append("with its Python venv")
        bits.append(f"{len(ckpts)} checkpoint{'s' if len(ckpts) != 1 else ''}")
        return {"ok": True, "message": ", ".join(bits)}

    if kind == "dt_path":
        raw = str(body.get("path") or "").strip()
        path = os.path.expanduser(raw)
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            return {"ok": False, "message": "File not found or not executable."}
        try:
            p = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=4)
            ver = hwprobe.parse_drawthings_version(p.stdout + p.stderr)
            return {"ok": True, "version": ver, "message": f"draw-things-cli {ver or 'ready'}"}
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "message": f"Could not run draw-things-cli: {e}"}

    if kind == "hf_repo":
        repo = str(body.get("repo") or "").strip()
        token = str(body.get("token") or "").strip()
        if "/" not in repo:
            return {"ok": False, "message": "Enter a Hugging Face repo like owner/model-gguf."}
        try:
            info = setup_apply.list_hf_repo_quants(repo, catalog, token=token)
            if not info["quants"]:
                return {"ok": False, "message": "No GGUF files found in that repository."}
            return {"ok": True, **info, "message": f"Found {len(info['quants'])} quantization(s) in {info['repo']}"}
        except Exception as e:
            return {"ok": False, "message": f"Could not inspect repository: {e}"}

    return {"ok": False, "message": f"Unknown test kind: {kind}"}


def make_handler(state):
    class SetupHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass  # keep terminal clean for beginners

        def _send(self, status, body=b"", ctype="application/json", extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, obj, extra=None):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send(status, data, "application/json", {"Cache-Control": "no-store", **(extra or {})})

        def _read_json(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 2 * 1024 * 1024:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def _authed(self):
            hdr = self.headers.get("X-Setup-Token", "")
            if hdr and hmac.compare_digest(hdr, state.token):
                return True
            raw_cookie = self.headers.get("Cookie", "")
            if raw_cookie:
                c = http.cookies.SimpleCookie()
                try:
                    c.load(raw_cookie)
                except http.cookies.CookieError:
                    return False
                if COOKIE_NAME in c and hmac.compare_digest(c[COOKIE_NAME].value, state.token):
                    return True
            return False

        def _serve_static(self, rel):
            rel = rel.lstrip("/")
            full = os.path.realpath(os.path.join(STATIC_DIR, rel))
            root = os.path.realpath(STATIC_DIR)
            if not (full == root or full.startswith(root + os.sep)) or not os.path.isfile(full):
                self._send(404, b"Not found\n", "text/plain")
                return
            ctype, _ = mimetypes.guess_type(full)
            if full.endswith(".svg"):
                ctype = "image/svg+xml"
            elif full.endswith(".js"):
                ctype = "application/javascript; charset=utf-8"
            elif full.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            elif full.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            elif full.endswith(".woff2"):
                ctype = "font/woff2"
            with open(full, "rb") as f:
                data = f.read()
            self._send(200, data, ctype or "application/octet-stream", {"Cache-Control": "no-cache"})

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            qs = urllib.parse.parse_qs(u.query)

            # One-time token handoff into HttpOnly cookie
            if path in ("/", "/setup", "/setup.html"):
                tok = (qs.get("t") or [""])[0]
                if tok and hmac.compare_digest(tok, state.token):
                    self.send_response(302)
                    self.send_header("Location", "/setup")
                    self.send_header("Set-Cookie", f"{COOKIE_NAME}={state.token}; HttpOnly; SameSite=Lax; Path=/")
                    self.send_header("Content-Length", "0")
                    for k, v in SECURITY_HEADERS.items():
                        self.send_header(k, v)
                    self.end_headers()
                    return
                if not self._authed():
                    self._send(403, b"Open the Frith setup link shown in your terminal (it includes a one-time token).\n", "text/plain")
                    return
                self._serve_static("setup.html")
                return

            if path == "/api/setup/state":
                if not self._authed():
                    self._json(403, {"error": "Missing setup session token."})
                    return
                self._json(200, state.state_payload())
                return

            if path == "/api/setup/events":
                if not self._authed():
                    self._json(403, {"error": "Missing setup session token."})
                    return
                self._sse_events()
                return

            # Static assets needed by setup.html
            self._serve_static(path)

        def do_POST(self):
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            if not self._authed():
                self._json(403, {"error": "Missing setup session token."})
                return
            body = self._read_json()

            if path == "/api/setup/recheck":
                state.recheck()
                self._json(200, state.state_payload())
                return

            if path == "/api/setup/test":
                res = run_connectivity_test(str(body.get("kind") or ""), body, state.catalog)
                self._json(200, res)
                return

            if path == "/api/setup/plan":
                choices = body.get("choices") if isinstance(body.get("choices"), dict) else body
                with state.lock:
                    probe = state.probe
                err = setup_plan.validate_choices(probe, choices, state.catalog)
                plan = setup_plan.build_plan(probe, choices, state.catalog)
                self._json(200, {"plan": plan, "error": err})
                return

            if path == "/api/setup/draft":
                choices = body.get("choices") if isinstance(body.get("choices"), dict) else body
                state.save_draft(choices)
                self._json(200, {"ok": True})
                return

            if path == "/api/setup/install":
                choices = body.get("choices") if isinstance(body.get("choices"), dict) else body
                with state.lock:
                    probe = state.probe
                    if state.job and state.job.snapshot()["running"]:
                        self._json(409, {"error": "An install is already running.", "snapshot": state.job.snapshot()})
                        return
                err = setup_plan.validate_choices(probe, choices, state.catalog)
                if err:
                    self._json(400, {"error": err})
                    return
                plan = setup_plan.build_plan(probe, choices, state.catalog)
                if not plan["disk_ok"]:
                    self._json(400, {"error": "Not enough free disk space for this plan."})
                    return
                state.save_draft(choices)
                job = state.job_factory(plan, probe)
                with state.lock:
                    state.job = job
                job.start()
                self._json(200, {"ok": True, "snapshot": job.snapshot()})
                return

            if path == "/api/setup/retry":
                idx = int(body.get("index", 0))
                with state.lock:
                    job = state.job
                if not job:
                    self._json(404, {"error": "No install job to retry."})
                    return
                if not job.retry(idx):
                    self._json(409, {"error": "Could not retry right now.", "snapshot": job.snapshot()})
                    return
                self._json(200, {"ok": True, "snapshot": job.snapshot()})
                return

            if path == "/api/setup/shutdown":
                self._json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._json(404, {"error": "Unknown route."})

        def _sse_events(self):
            with state.lock:
                job = state.job
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache, no-transform")
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()

            if not job:
                self.wfile.write(b"data: {\"type\":\"idle\"}\n\n")
                self.wfile.flush()
                self.close_connection = True
                return

            q = job.subscribe()
            try:
                snap = job.snapshot()
                self.wfile.write(f"data: {json.dumps({'type': 'snapshot', 'snapshot': snap})}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        ev = q.get(timeout=15)
                        self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        if ev.get("type") == "snapshot" and not ev["snapshot"].get("running"):
                            break
                    except queue.Empty:
                        if not job.snapshot().get("running"):
                            break
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                pass
            finally:
                job.unsubscribe(q)
                self.close_connection = True

    return SetupHandler


class SetupServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_server(listen="127.0.0.1", port=8099, state=None):
    st = state or SetupState()
    handler = make_handler(st)
    try:
        srv = SetupServer((listen, port), handler)
    except OSError:
        srv = SetupServer((listen, 0), handler)
    return srv, st


def main(argv=None):
    ap = argparse.ArgumentParser(description="Frith interactive setup wizard")
    ap.add_argument("--listen", default="127.0.0.1", help="Bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8099, help="Port (default 8099, auto-fallback if busy)")
    ap.add_argument("--open", action="store_true", help="Open the setup wizard in your default browser")
    ap.add_argument("--json-ready", action="store_true", help="Print a single JSON ready line to stdout (for Tauri)")
    ap.add_argument("--config-dir", default=None, help="Override config directory")
    args = ap.parse_args(argv)

    paths = setup_apply.default_paths(config_dir=args.config_dir) if args.config_dir else None
    state = SetupState(paths=paths)
    srv, state = start_server(args.listen, args.port, state=state)
    actual_port = srv.server_address[1]
    host_display = "127.0.0.1" if args.listen in ("127.0.0.1", "0.0.0.0", "") else args.listen
    url = f"http://{host_display}:{actual_port}/setup?t={state.token}"

    if args.json_ready:
        print(json.dumps({"ready": True, "url": url, "port": actual_port, "token": state.token}), flush=True)
    else:
        print("", flush=True)
        print("  Frith Setup Wizard is ready.", flush=True)
        print(f"  Open: {url}", flush=True)
        if args.listen == "0.0.0.0":
            print(f"  (From another machine on your network: http://{state.probe.get('ip', 'THIS-IP')}:{actual_port}/setup?t={state.token})", flush=True)
        print("  Press Ctrl+C here when you're finished.", flush=True)
        print("", flush=True)

    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nSetup wizard closed.", flush=True)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
