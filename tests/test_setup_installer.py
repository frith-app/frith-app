"""Unit and integration tests for Frith's one-click installer & setup wizard.

Covers hwprobe.py, setup_plan.py, setup_apply.py, setup_server.py, and frithctl.py.
Standard library only — runs hermetically with temporary directories and local mock HTTP servers.
"""
import hashlib
import http.client
import json
import os
import plistlib
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import hwprobe  # noqa: E402
import setup_apply  # noqa: E402
import setup_plan  # noqa: E402
import setup_server  # noqa: E402

CATALOG = hwprobe.load_catalog()


def _probe_mac_64():
    return {
        "name": "Apple M1 Max, 64 GB", "os": "macOS 26.1", "osKind": "mac", "arch": "arm64",
        "host": "macbook", "ip": "192.168.1.20", "disk": 400.0, "accel": "mac",
        "llamaTarget": "mac-arm64", "llama": {"build": "macOS arm64, Metal", "mb": 34},
        "torch": "PyTorch for Apple Silicon (MPS)", "svc": "launchd agent",
        "svcPath": "~/Library/LaunchAgents/local.frith.app.plist",
        "pools": [{"id": "main", "label": "Unified memory", "gb": 64.0, "sys": 8.0}],
        "has": {"ollama": True, "node": True, "tailscale": True},
        "details": {"drawthings_bin": ""}, "ollamaTags": [{"tag": "qwen3:30b-a3b", "gb": 18.6}],
        "tailscaleDns": "macbook.tailnet.ts.net",
        "defaults": {"model": "qwen4-35b-a3b", "ctx": 128, "parallel": 2, "images": ["wai", "flux2"], "comfy": "install"},
    }


def _probe_rtx_4090():
    return {
        "name": "NVIDIA RTX 4090, 64 GB RAM", "os": "Ubuntu 24.04", "osKind": "linux", "arch": "x64",
        "host": "desktop", "ip": "192.168.1.40", "disk": 1000.0, "accel": "cuda",
        "llamaTarget": "linux-cuda", "llama": {"build": "Linux x64, CUDA 12", "mb": 612},
        "torch": "PyTorch for CUDA 12.4", "svc": "systemd user unit",
        "svcPath": "~/.config/systemd/user/frith-app.service",
        "pools": [
            {"id": "vram", "label": "GPU memory", "gb": 24.0, "sys": 0.8},
            {"id": "ram", "label": "System RAM", "gb": 64.0, "sys": 6.0},
        ],
        "has": {"comfy": True, "docker": True}, "details": {}, "ollamaTags": [], "tailscaleDns": "",
        "defaults": {"model": "qwen4-35b-a3b", "ctx": 64, "parallel": 2, "images": ["wai", "flux2"], "comfy": "existing"},
    }


def _probe_cpu_8gb():
    return {
        "name": "Mini PC, 8 GB RAM", "os": "Debian 12", "osKind": "linux", "arch": "x64",
        "host": "minipc", "ip": "192.168.1.50", "disk": 80.0, "accel": "cpu",
        "llamaTarget": "linux-cpu", "llama": {"build": "Linux x64, CPU", "mb": 28},
        "torch": "PyTorch for CPU", "svc": "systemd user unit",
        "svcPath": "~/.config/systemd/user/frith-app.service",
        "pools": [{"id": "ram", "label": "System RAM", "gb": 8.0, "sys": 3.0}],
        "has": {}, "details": {}, "ollamaTags": [], "tailscaleDns": "",
        "defaults": {"model": "qwen3-4b", "ctx": 16, "parallel": 1, "images": [], "comfy": "install"},
    }


class TestHwProbe(unittest.TestCase):
    def test_parsers(self):
        nv = hwprobe.parse_nvidia_smi("NVIDIA GeForce RTX 4090, 24564, 570.12\n")
        self.assertEqual(len(nv), 1)
        self.assertEqual(nv[0]["name"], "NVIDIA GeForce RTX 4090")
        self.assertAlmostEqual(nv[0]["vram_gb"], 24.0, delta=0.2)
        self.assertEqual(hwprobe.parse_cuda_version("| CUDA Version: 12.8 |"), "12.8")

        mac = hwprobe.parse_ioreg_gpu_info('+-o AGXAccelerator\n  "model" = "Apple M1 Max"\n  "gpu-core-count" = 32\n')
        self.assertEqual(mac["cores"], 32)
        self.assertEqual(mac["name"], "Apple M1 Max")

        tags = hwprobe.parse_ollama_tags({"models": [{"name": "qwen3:8b", "size": 5 * 1024 ** 3}]})
        self.assertEqual(tags, [{"tag": "qwen3:8b", "gb": 5.0}])

        self.assertTrue(hwprobe.parse_node_version("v22.12.0")["ok"])
        self.assertFalse(hwprobe.parse_node_version("v18.19.1")["ok"])

        ts = hwprobe.parse_tailscale_status({"BackendState": "Running", "Self": {"DNSName": "box.tail.ts.net."}})
        self.assertTrue(ts["logged_in"])
        self.assertEqual(ts["dns_name"], "box.tail.ts.net")

        self.assertAlmostEqual(hwprobe.parse_meminfo_total_gb("MemTotal:       33554432 kB\n"), 32.0, delta=0.1)
        wgpus = hwprobe.parse_windows_wmi_gpus('{"Name": "AMD Radeon RX 7900 XTX", "AdapterRAM": 25769803776}')
        self.assertEqual(wgpus[0]["vendor"], "amd")
        self.assertEqual(wgpus[0]["vram_gb"], 24.0)

    def test_recommend_defaults(self):
        d_mac = hwprobe.recommend_defaults({"accel": "mac", "pools": [{"id": "main", "gb": 64}], "has": {}})
        self.assertEqual(d_mac["model"], "qwen4-35b-a3b")
        d_cpu = hwprobe.recommend_defaults({"accel": "cpu", "pools": [{"id": "ram", "gb": 8}], "has": {}})
        self.assertEqual(d_cpu["model"], "qwen3-4b")
        self.assertEqual(d_cpu["images"], [])


class TestSetupPlan(unittest.TestCase):
    def test_allowed_urls(self):
        self.assertTrue(setup_plan.check_allowed_url("https://github.com/ggml-org/llama.cpp/releases", CATALOG))
        self.assertTrue(setup_plan.check_allowed_url("https://cdn-lfs-us-1.hf.co/file.gguf", CATALOG))
        self.assertFalse(setup_plan.check_allowed_url("http://github.com/file", CATALOG))
        self.assertFalse(setup_plan.check_allowed_url("https://evil-github.com/file", CATALOG))
        self.assertFalse(setup_plan.check_allowed_url("https://example.com/model.gguf", CATALOG))

    def test_express_mac_and_ollama_and_tiny_cpu(self):
        mac = _probe_mac_64()
        ex = setup_plan.express_choices(mac, CATALOG, use_ollama=False)
        self.assertEqual(setup_plan.validate_choices(mac, ex, CATALOG), "")
        plan = setup_plan.build_plan(mac, ex, CATALOG)
        kinds = [a["kind"] for a in plan["actions"]]
        self.assertIn("llama_download", kinds)
        self.assertIn("model_download", kinds)
        self.assertIn("write_config", kinds)
        self.assertIn("install_services", kinds)
        self.assertIn("health_check", kinds)
        self.assertTrue(plan["disk_ok"])

        ex_ol = setup_plan.express_choices(mac, CATALOG, use_ollama=True)
        plan_ol = setup_plan.build_plan(mac, ex_ol, CATALOG)
        self.assertEqual(plan_ol["total_gb"], 0.0)
        self.assertEqual(plan_ol["upstream"], "http://127.0.0.1:11434")

        tiny = _probe_cpu_8gb()
        ex_tiny = setup_plan.express_choices(tiny, CATALOG)
        self.assertEqual(ex_tiny["model"], "qwen3-4b")
        self.assertEqual(setup_plan.validate_choices(tiny, ex_tiny, CATALOG), "")

    def test_rtx_moe_offload_and_validation(self):
        rtx = _probe_rtx_4090()
        choices = setup_plan.express_choices(rtx, CATALOG)
        lay = setup_plan.fit_layout(rtx, choices, CATALOG)
        # 35B MoE overflows 24 GB VRAM into 64 GB RAM as expert offload
        self.assertIn(lay["mode"], ("ok", "offload"))

        bad_cf = {**choices, "access": "cloudflare", "cfDomain": "", "cfAud": ""}
        self.assertTrue(setup_plan.validate_choices(rtx, bad_cf, CATALOG))

        bad_img = {**choices, "wantImages": True, "images": ["flux2"], "licenses": [], "comfy": "existing"}
        self.assertIn("license", setup_plan.validate_choices(rtx, bad_img, CATALOG).lower())


class TestSetupApply(unittest.TestCase):
    def test_gguf_and_release_matching(self):
        assets = [
            {"name": "llama-b7311-bin-ubuntu-x64.tar.gz", "browser_download_url": "https://github.com/a"},
            {"name": "llama-b7311-bin-macos-arm64.tar.gz", "browser_download_url": "https://github.com/b"},
        ]
        m = setup_apply.match_release_asset(assets, CATALOG["llama_cpp"]["targets"]["mac-arm64"]["patterns"])
        self.assertEqual(m["name"], "llama-b7311-bin-macos-arm64.tar.gz")

        tree = [
            {"type": "file", "path": "model-Q4_K_M-00001-of-00002.gguf", "lfs": {"size": 100, "oid": "a" * 64}},
            {"type": "file", "path": "model-Q4_K_M-00002-of-00002.gguf", "lfs": {"size": 200, "oid": "b" * 64}},
            {"type": "file", "path": "mmproj-F16.gguf", "lfs": {"size": 50, "oid": "c" * 64}},
        ]
        shards = setup_apply.select_gguf_files(tree, "Q4_K_M")
        self.assertEqual(len(shards), 2)
        self.assertEqual(shards[0]["sha256"], "a" * 64)
        mm = setup_apply.select_mmproj_file(tree)
        self.assertEqual(mm["path"], "mmproj-F16.gguf")

    def test_download_resume_and_sha256(self):
        payload = b"0123456789abcdef" * 4096
        expected = hashlib.sha256(payload).hexdigest()

        class RangeHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    start = int(rng.split("=")[1].split("-")[0])
                    part = payload[start:]
                    self.send_response(206)
                    self.send_header("Content-Length", str(len(part)))
                    self.end_headers()
                    self.wfile.write(part)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        srv = HTTPServer(("127.0.0.1", 0), RangeHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/model.gguf"
            with tempfile.TemporaryDirectory() as td:
                dest = os.path.join(td, "model.gguf")
                # Pre-seed partial file to test HTTP 206 resume
                with open(dest + ".part", "wb") as f:
                    f.write(payload[:1000])
                setup_apply.download_file(url, dest, expected_sha256=expected, catalog=None)
                with open(dest, "rb") as f:
                    self.assertEqual(f.read(), payload)

                # Bad checksum fails and removes .part
                dest2 = os.path.join(td, "bad.gguf")
                with self.assertRaises(RuntimeError):
                    setup_apply.download_file(url, dest2, expected_sha256="0" * 64, catalog=None)
                self.assertFalse(os.path.exists(dest2))
                self.assertFalse(os.path.exists(dest2 + ".part"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_extract_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            zpath = os.path.join(td, "evil.zip")
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("../../outside.txt", "nope")
            with self.assertRaises(RuntimeError):
                setup_apply.extract_archive(zpath, os.path.join(td, "out"))

    def test_service_templates(self):
        xml = setup_apply.render_launchd_plist("local.frith.app", ["/usr/bin/python3", "server.py"], "/tmp/w.log", "/app", {"FRITH_CONFIG_DIR": "/cfg"})
        parsed = plistlib.loads(xml)
        self.assertEqual(parsed["Label"], "local.frith.app")
        self.assertEqual(parsed["EnvironmentVariables"]["FRITH_CONFIG_DIR"], "/cfg")

        unit = setup_apply.render_systemd_unit("Frith", "/app/venv/bin/python /app/server.py", "/app", env={"FRITH_CONFIG_DIR": "/cfg"})
        self.assertIn('Environment="FRITH_CONFIG_DIR=/cfg"', unit)
        self.assertIn("ExecStart=/app/venv/bin/python /app/server.py", unit)

    def test_install_job_writes_config_and_retries(self):
        probe = _probe_mac_64()
        choices = setup_plan.express_choices(probe, CATALOG, use_ollama=True)
        choices["autostart"] = False
        plan = setup_plan.build_plan(probe, choices, CATALOG)
        # Keep only api_key + write_config + failing-then-passing step for fast hermetic test
        with tempfile.TemporaryDirectory() as td:
            paths = setup_apply.default_paths(app_dir=td, config_dir=os.path.join(td, "cfg"), home=td)
            test_plan = {
                **plan,
                "actions": [
                    {"id": "key", "kind": "api_key", "what": "Create key", "detail": "", "gb": 0.0, "params": {"mode": "generate"}},
                    {"id": "save", "kind": "write_config", "what": "Save config", "detail": "", "gb": 0.0,
                     "params": next(a["params"] for a in plan["actions"] if a["kind"] == "write_config")},
                    {"id": "flaky", "kind": "noop", "what": "Flaky step", "detail": "", "gb": 0.0, "params": {}},
                ],
            }
            calls = {"n": 0}
            job = setup_apply.InstallJob(test_plan, probe, CATALOG, paths=paths)
            orig_exec = job._execute

            def wrapped_exec(idx, item):
                if item["id"] == "flaky" and calls["n"] == 0:
                    calls["n"] += 1
                    raise RuntimeError("temporary network blip")
                return orig_exec(idx, item)

            job._execute = wrapped_exec
            q = job.subscribe()
            job.start()
            for _ in range(50):
                if not job.snapshot()["running"]:
                    break
                time.sleep(0.05)
            snap = job.snapshot()
            self.assertTrue(snap["failed"])
            self.assertEqual(snap["items"][2]["state"], "fail")

            # Config & secret key were written properly
            key_file = os.path.join(paths["config_dir"], "api-key")
            self.assertTrue(os.path.isfile(key_file))
            with open(os.path.join(paths["config_dir"], "webui.json"), encoding="utf-8") as f:
                webui = json.load(f)
            self.assertEqual(webui["upstream"], "http://127.0.0.1:11434")
            with open(os.path.join(paths["config_dir"], "stack.json"), encoding="utf-8") as f:
                stack = json.load(f)
            self.assertEqual(stack["backend"], "ollama")

            # Retry step 2 succeeds
            self.assertTrue(job.retry(2))
            for _ in range(50):
                if not job.snapshot()["running"]:
                    break
                time.sleep(0.05)
            self.assertTrue(job.snapshot()["done"])
            job.unsubscribe(q)


class TestSetupServer(unittest.TestCase):
    def test_auth_state_plan_and_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            paths = setup_apply.default_paths(app_dir=ROOT, config_dir=os.path.join(td, "cfg"), home=td)
            state = setup_server.SetupState(paths=paths, catalog=CATALOG, probe_fn=_probe_mac_64, token="secret-tok-123")
            srv, _ = setup_server.start_server("127.0.0.1", 0, state=state)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Unauthenticated rejected
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/setup/state")
                self.assertEqual(conn.getresponse().status, 403)
                conn.close()

                # 2. One-time ?t= sets HttpOnly cookie & redirects to /setup
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/setup?t=secret-tok-123")
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 302)
                self.assertIn("frith_setup=secret-tok-123", r.getheader("Set-Cookie") or "")
                self.assertIn("HttpOnly", r.getheader("Set-Cookie") or "")
                conn.close()

                # 3. X-Setup-Token header accesses /api/setup/state (used by Tauri gateway)
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/setup/state", headers={"X-Setup-Token": "secret-tok-123"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["live"])
                self.assertEqual(data["probe"]["accel"], "mac")
                self.assertIn("express", data)
                self.assertIsNotNone(data["expressOllama"])

                # 4. comfy_dir connectivity test
                comfy = os.path.join(td, "ComfyUI")
                os.makedirs(os.path.join(comfy, "comfy"))
                open(os.path.join(comfy, "main.py"), "w").close()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/setup/test",
                    data=json.dumps({"kind": "comfy_dir", "dir": comfy}).encode(),
                    headers={"X-Setup-Token": "secret-tok-123", "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    tres = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(tres["ok"])

                # 5. Shutdown endpoint
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/setup/shutdown",
                    data=b"{}",
                    headers={"X-Setup-Token": "secret-tok-123", "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                t.join(timeout=3)
            finally:
                srv.server_close()

    def test_json_ready_cli_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.Popen(
                [sys.executable, "-I", os.path.join(ROOT, "setup_server.py"), "--port", "0", "--json-ready", "--config-dir", td],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                line = proc.stdout.readline().strip()
                info = json.loads(line)
                self.assertTrue(info["ready"])
                self.assertGreater(info["port"], 0)
                self.assertTrue(info["token"])
                req = urllib.request.Request(
                    f"http://127.0.0.1:{info['port']}/api/setup/shutdown",
                    data=b"{}",
                    headers={"X-Setup-Token": info["token"], "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
