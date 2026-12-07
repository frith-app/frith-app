#!/usr/bin/env python3
"""Model-name proxy in front of llama-server, for coding agents (e.g. api.example.com).

Coding agents let you pick a model by name but can't add llama-server's per-request
"lora" field. This proxy maps model names to LoRA settings, for example
  qwen4-35b-a3b              -> the model with the adapter off
  qwen4-35b-a3b-unfiltered   -> the same model with the unfiltered adapter on
and lists the extra names on GET /v1/models. A request that sets "lora" itself keeps it.
This works on the OpenAI API (/v1/chat/completions, /v1/completions). llama-server's Anthropic
API (/v1/messages) ignores per-request adapters, so names that need one are refused there.
Everything else (paths, headers, streaming) passes through untouched.

Keys: a request with llama-server's own key (admins) goes through as it is, and llama-server
checks it. A request with an account key (shiel/accounts/api_keys.py, made in the web UI's Settings) has it
swapped for llama-server's key here, and may only reach the model endpoints.
Token counts of each reply are recorded for the web UI's admin dashboard (shiel/ops/telemetry.py):
source "api" for requests that came through Cloudflare (the public API), "code" for local
ones (Qwen Code on this Mac), under the account whose key was used.

Standard library only. Config: ~/.config/shiel/api-proxy.json (SHIEL_API_PROXY_CONFIG overrides)
  {"listen": "127.0.0.1", "port": 8081, "upstream": "http://127.0.0.1:8080",
   "api_key_path": "~/.config/shiel/api-key",   (optional) llama-server's key, for account keys
   "models": {
     "qwen4-35b-a3b": {"lora": [{"id": 0, "scale": 0.0}]},
     "qwen4-35b-a3b-unfiltered": {"model": "qwen4-35b-a3b", "lora": [{"id": 0, "scale": 1.0}]}}}
Adapter ids are the ones llama-server lists on GET /lora-adapters.
"""
import copy
import http.client
import json
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # runs with -I
from shiel.accounts import api_keys  # noqa: E402  (per-account keys)
import hostos  # noqa: E402  (config dir per OS)
from shiel.ops import telemetry  # noqa: E402  (token usage for the admin dashboard)

CONFIG_PATH = hostos.env("API_PROXY_CONFIG") or hostos.config_path("api-proxy.json")
MAX_BODY = 64 * 1024 * 1024  # images arrive inline as base64
# Hop-by-hop headers, and ones this proxy sets itself.
SKIP_REQUEST = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer",
                "upgrade", "expect", "host", "content-length"}
SKIP_RESPONSE = SKIP_REQUEST | {"server", "date"}


def load_config(path=CONFIG_PATH):
    cfg = {"listen": "127.0.0.1", "port": 8081, "upstream": "http://127.0.0.1:8080", "models": {},
           "api_key_path": hostos.config_path("api-key")}
    if os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    return cfg


def lora_mode(path):
    """How a request on this path can carry a LoRA setting.
    llama-server's Anthropic endpoint ignores a per-request "lora" (checked against build 12977:
    scales 0, 1 and 2 give identical replies), so a name that needs an adapter is refused there
    rather than quietly answered by the base model."""
    if path == "/v1/messages":
        return "refuse"
    if path.startswith("/v1/messages/"):  # count_tokens: no reply, adapters don't matter
        return "drop"
    return "send"


def rewrite_request(body, models, mode="send"):
    """(body to send upstream, error or None): a configured name becomes its real model plus its LoRA setting."""
    if not isinstance(body, dict) or not isinstance(body.get("model"), str):
        return body, None
    name = body["model"]
    entry = models.get(name)
    if not isinstance(entry, dict):
        return body, None
    out = dict(body)
    if entry.get("model"):
        out["model"] = entry["model"]
    lora = entry.get("lora")
    if lora is not None and "lora" not in body:
        if mode == "send":
            out["lora"] = lora
        elif mode == "refuse" and any(isinstance(a, dict) and a.get("scale") for a in lora):
            return body, (f"{name} needs a LoRA adapter, which this server can't apply on the Anthropic API "
                          f"(/v1/messages). Use the OpenAI API (/v1/chat/completions) for {name}, "
                          f"or {out['model']} here.")
    return out, None


def caller_key(headers):
    """The key a request carries: a bearer token, or x-api-key (Anthropic API)."""
    auth = headers.get("Authorization") or ""
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return (headers.get("x-api-key") or "").strip() or None


def read_master_key(path):
    with open(os.path.expanduser(path)) as f:
        return f.readline().strip()


def add_aliases(listing, models):
    """Adds the configured names to llama-server's /v1/models reply ("data" for OpenAI clients,
    "models" for llama-server's own), each a copy of the model it stands for."""
    if not isinstance(listing, dict):
        return listing
    for key, name_field in (("data", "id"), ("models", "name")):
        items = listing.get(key)
        if not isinstance(items, list):
            continue
        known = {i.get(name_field) for i in items if isinstance(i, dict)}
        for name, entry in models.items():
            target = (entry or {}).get("model")
            base = next((i for i in items if isinstance(i, dict) and i.get(name_field) == target), None)
            if name in known or base is None:
                continue
            alias = copy.deepcopy(base)
            alias[name_field] = name
            if key == "models":
                alias["model"] = name
            items.append(alias)
    return listing


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "shiel-api-proxy"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass  # the client (cloudflared) dropped an idle keep-alive connection

    def do_GET(self):
        self._proxy()

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET

    def _error(self, status, message, anthropic=False, kind="invalid_request_error"):
        err = ({"type": "error", "error": {"type": kind, "message": message}} if anthropic
               else {"error": {"message": message, "code": status}})
        data = json.dumps(err).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _proxy(self):
        cfg = self.server.cfg
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error(400, "Bad Content-Length.")
        if length < 0 or length > MAX_BODY:
            return self._error(413, "Request too large.")
        body = self.rfile.read(length) if length else b""
        path = urllib.parse.urlsplit(self.path).path
        anthropic = path.startswith("/v1/messages")
        self._meter = None
        self._account = None
        keys = getattr(self.server, "keys", None)
        key = caller_key(self.headers)
        if keys and key and key.startswith(api_keys.PREFIX):
            self._account = keys.lookup(key)
            if not self._account:
                return self._error(401, "This API key isn't valid any more. Copy the current one from "
                                        "Settings → Coding agents.", anthropic=anthropic, kind="authentication_error")
            if not api_keys.account_route(self.command, path):
                return self._error(403, "This API key can only reach the model endpoints.",
                                   anthropic=anthropic, kind="permission_error")
            try:
                master = read_master_key(cfg["api_key_path"])
            except OSError:
                return self._error(502, "The model server's key is missing on the host.", anthropic=anthropic)
        if self.command == "POST" and getattr(self.server, "tele", None) and path.startswith("/v1/"):
            self._meter = {"t0": time.time(), "model": None, "path": path, "tokens": None}
        if body and self.command == "POST":
            try:
                doc = json.loads(body)
            except ValueError:
                doc = None
            if self._meter and isinstance(doc, dict) and isinstance(doc.get("model"), str):
                self._meter["model"] = doc["model"][:100]
            new, err = rewrite_request(doc, cfg["models"], lora_mode(path))
            if err:
                return self._error(400, err, anthropic=anthropic)
            if new is not doc:
                body = json.dumps(new, ensure_ascii=False).encode()

        headers = {k: v for k, v in self.headers.items() if k.lower() not in SKIP_REQUEST}
        if self._account:
            headers = {k: v for k, v in headers.items() if k.lower() not in ("authorization", "x-api-key")}
            headers["Authorization"] = f"Bearer {master}"
        if body or self.command in ("POST", "PUT", "PATCH"):
            headers["Content-Length"] = str(len(body))
        up = urllib.parse.urlsplit(cfg["upstream"])
        conn = http.client.HTTPConnection(up.hostname, up.port or 80, timeout=10)
        try:
            conn.connect()
            conn.sock.settimeout(None)  # replies can take minutes; the client hanging up ends them
            conn.request(self.command, self.path, body=body or None, headers=headers)
            resp = conn.getresponse()
        except OSError as e:
            conn.close()
            return self._error(502, f"The model server isn't answering ({e.__class__.__name__}).")
        try:
            if self.command == "GET" and path == "/v1/models" and resp.status == 200:
                data = resp.read()
                try:
                    data = json.dumps(add_aliases(json.loads(data), cfg["models"])).encode()
                except ValueError:
                    pass
                self._start(resp, length=len(data))
                self.wfile.write(data)
            else:
                self._relay(resp)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # closing upstream below makes llama-server stop the reply
        finally:
            conn.close()
            self._record_usage()

    # -- token usage
    def _watch(self, chunk, done=False):
        """Feeds the reply through, keeping the token counts it reports (a JSON reply, or SSE lines)."""
        m = self._meter
        if not m:
            return
        if m.get("json") is not None:           # a whole JSON reply: parse it at the end
            if len(m["json"]) < 8 * 2**20:
                m["json"] += chunk
            if done:
                try:
                    self._keep(telemetry.tokens_from(json.loads(m["json"])))
                except ValueError:
                    pass
            return
        buf = m.get("buf", b"") + chunk
        lines = buf.split(b"\n")
        m["buf"] = b"" if done else lines.pop()[-65536:]
        for line in lines:
            if line.startswith(b"data:") and (b'"timings"' in line or b'"usage"' in line):
                try:
                    self._keep(telemetry.tokens_from(json.loads(line[5:])))
                except ValueError:
                    pass

    def _keep(self, tok):
        if not tok:
            return
        old = self._meter["tokens"]
        if old and not tok[0] and old[0]:   # Anthropic streams: input tokens first, output at the end
            tok = (old[0], old[1], tok[2])
        self._meter["tokens"] = tok

    def _record_usage(self):
        m = getattr(self, "_meter", None)
        if not m or not m["tokens"]:
            return
        via_cloudflare = bool(self.headers.get("Cf-Ray") or self.headers.get("Cf-Connecting-Ip"))
        self.server.tele.usage(self._account, "api" if via_cloudflare else "code", m["model"], *m["tokens"],
                               ms=(time.time() - m["t0"]) * 1000, ref=m["path"])

    def _start(self, resp, length=None, chunked=False):
        self.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            if k.lower() not in SKIP_RESPONSE:
                self.send_header(k, v)
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
        elif length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _relay(self, resp):
        no_body = self.command == "HEAD" or resp.status in (204, 304) or 100 <= resp.status < 200
        cl = resp.getheader("Content-Length")
        if no_body:
            self._start(resp, length=cl)
            return
        if self._meter is not None and resp.status != 200:
            self._meter = None
        if self._meter is not None and "json" in (resp.getheader("Content-Type") or ""):
            self._meter["json"] = b""
        if cl is not None:
            self._start(resp, length=cl)
            while chunk := resp.read1(65536):
                self.wfile.write(chunk)
                self._watch(chunk)
            self._watch(b"", done=True)
            return
        self._start(resp, chunked=True)  # streamed replies: pass each piece on as it arrives
        while chunk := resp.read1(65536):
            self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.flush()
            self._watch(chunk)
        self._watch(b"", done=True)
        self.wfile.write(b"0\r\n\r\n")


def make_server(host, port, cfg):
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    httpd.cfg = {"models": {}, **cfg}
    httpd.tele = None   # main() turns token recording on
    httpd.keys = None   # main() turns account keys on
    return httpd


def main():
    cfg = load_config()
    key_path = os.path.expanduser(cfg["api_key_path"])
    try:
        read_master_key(key_path)
    except OSError:
        d = os.path.dirname(key_path) or "~/.config/shiel"
        sys.exit(f"Missing llama-server API key at {key_path}. "
                 f"Create one with: mkdir -p {d} && openssl rand -hex 32 > {key_path} && chmod 600 {key_path}")
    httpd = make_server(cfg["listen"], cfg["port"], cfg)
    httpd.tele = telemetry.get(cfg.get("telemetry_db"))
    httpd.keys = api_keys.KeyFile(os.path.expanduser(cfg["keys_path"]) if cfg.get("keys_path") else api_keys.PATH)
    print(f"shiel-api-proxy on http://{cfg['listen']}:{cfg['port']} -> {cfg['upstream']} "
          f"[{', '.join(cfg['models']) or 'no model names'}]", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
