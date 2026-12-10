"""Unit tests for LLM <-> Image Generation GPU lease & yield-and-batch coordination.

Run:  ./venv/bin/python -m unittest tests/test_imagegen_gpu_yield.py -v
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hermetic  # noqa: E402,F401  (first: scratch config dir)
from shiel.image import imagegen  # noqa: E402
from shiel.runtime import MemorySnapshot, ModelBroker, RegistryStore  # noqa: E402


class _FakeWorker:
    """Minimal thread-safe fake LLM worker for real ModelBroker tests."""

    def __init__(self, *, supports_checkpoint: bool = True) -> None:
        self._lock = threading.RLock()
        self.supports_checkpoint = supports_checkpoint
        self.loaded: dict[str, str] = {}
        self.sleeping: set[str] = set()
        self.events: list[tuple[str, str]] = []

    def load_model(self, spec, timeout_s: float = 120.0) -> str:
        with self._lock:
            url = f"http://127.0.0.1:18000/{spec.id}"
            self.loaded[spec.id] = url
            self.sleeping.discard(spec.id)
            self.events.append(("load", spec.id))
            return url

    def unload_model(self, model_id: str, timeout_s: float = 30.0) -> bool:
        with self._lock:
            self.loaded.pop(model_id, None)
            self.sleeping.discard(model_id)
            self.events.append(("unload", model_id))
            return True

    def sleep_model(self, model_id: str) -> bool:
        with self._lock:
            self.loaded.pop(model_id, None)
            if self.supports_checkpoint:
                self.sleeping.add(model_id)
                self.events.append(("sleep", model_id))
            else:
                self.events.append(("unload", model_id))
            return True

    def wake_model(self, model_id: str, spec=None, timeout_s: float = 120.0) -> str:
        with self._lock:
            if model_id in self.sleeping:
                self.sleeping.discard(model_id)
                url = f"http://127.0.0.1:18000/{model_id}"
                self.loaded[model_id] = url
                self.events.append(("wake", model_id))
                return url
        return self.load_model(spec, timeout_s=timeout_s)

    def health(self, model_id: str | None = None) -> bool:
        with self._lock:
            return bool(self.loaded) if model_id is None else model_id in self.loaded

    def endpoint_url(self, model_id: str) -> str | None:
        with self._lock:
            return self.loaded.get(model_id)

    def stop_all(self) -> None:
        with self._lock:
            self.loaded.clear()
            self.sleeping.clear()


def _write_registry(tmp_dir: str, models: list[dict], policy: dict | None = None) -> RegistryStore:
    cfg_path = os.path.join(tmp_dir, "models.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "models": models,
                "aliases": {},
                "policy": policy or {"min_residency_s": 0.0, "max_wait_s": 0.0, "max_batch_window_s": 0.0},
            },
            f,
        )
    return RegistryStore(config_path=cfg_path)


def _mac_64gb_snapshot(*, wired_gb: float = 2.0) -> MemorySnapshot:
    return MemorySnapshot(
        platform="mac",
        unified=True,
        total_ram_gb=64.0,
        used_ram_gb=12.0,
        avail_ram_gb=50.0,
        cached_gb=4.0,
        wired_gb=wired_gb,
        vram_total_gb=56.0,
        vram_used_gb=wired_gb,
        vram_free_gb=56.0 - wired_gb,
        metal_budget_gb=56.0,
        pressure="ok",
    )


def _gpu_24gb_snapshot(*, vram_used_gb: float = 0.5) -> MemorySnapshot:
    return MemorySnapshot(
        platform="linux",
        unified=False,
        total_ram_gb=64.0,
        used_ram_gb=8.0,
        avail_ram_gb=56.0,
        vram_total_gb=24.0,
        vram_used_gb=vram_used_gb,
        vram_free_gb=max(0.0, 24.0 - vram_used_gb),
        pressure="ok",
    )


def _fake_models():
    out = {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}
    # Simulate ComfyUI fallback for flux2/krea2 when needed in separate tests; default BUILTIN_MODELS has engine=mlx
    return out


def _sample_params(model="wai-illustrious-17"):
    return {
        "model": model,
        "prompt": "a scenic mountain lake",
        "negative": "",
        "width": 1024,
        "height": 1024,
        "steps": 4,
        "cfg": 6.0,
        "sampler": "euler_ancestral",
        "scheduler": "normal",
        "seed": 42,
        "quality_tags": False,
        "sfw": False,
        "loras": [],
    }


def _wait_all_done(svc: imagegen.Service, jobs: list[imagegen.RenderJob], timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with svc.cond:
            if all(j.status in ("done", "error", "cancelled") for j in jobs):
                return
            svc.cond.wait(timeout=0.05)
    raise AssertionError(f"Jobs did not finish within {timeout_s}s: {[(j.status, j.error) for j in jobs]}")


class TestModelPeakGb(unittest.TestCase):
    def test_defaults_and_overrides(self):
        with mock.patch.object(imagegen, "models", return_value={}):
            # Draw Things defaults
            self.assertEqual(imagegen.model_peak_gb("wai-illustrious-17", dt=True), 2.5)
            self.assertEqual(imagegen.model_peak_gb("wai", dt=True), 2.5)
            self.assertEqual(imagegen.model_peak_gb("sdxl", dt=True), 2.5)
            self.assertEqual(imagegen.model_peak_gb("krea2-turbo", dt=True), 2.0)
            self.assertEqual(imagegen.model_peak_gb("krea2", dt=True), 2.0)
            self.assertEqual(imagegen.model_peak_gb("flux2-klein-9b", dt=True), 10.0)
            self.assertEqual(imagegen.model_peak_gb("flux2", dt=True), 10.0)
            self.assertEqual(imagegen.model_peak_gb("sd1", dt=True), 1.5)
            self.assertEqual(imagegen.model_peak_gb("other-unknown", dt=True), 4.0)

            # MLX defaults (builtin flux2-klein-9b and krea2-turbo have engine="mlx")
            self.assertEqual(imagegen.model_peak_gb("flux2-klein-9b", dt=False), 10.0)
            self.assertEqual(imagegen.model_peak_gb("krea2-turbo", dt=False), 10.0)

            # ComfyUI defaults
            self.assertEqual(imagegen.model_peak_gb("wai-illustrious-17", dt=False), 8.5)
            self.assertEqual(imagegen.model_peak_gb("flux2", dt=False), 12.5)
            self.assertEqual(imagegen.model_peak_gb("krea2", dt=False), 14.0)
            self.assertEqual(imagegen.model_peak_gb("sdxl", dt=False), 8.5)
            self.assertEqual(imagegen.model_peak_gb("sd1", dt=False), 4.0)
            self.assertEqual(imagegen.model_peak_gb("other-unknown", dt=False), 8.5)

        custom = {
            "custom-mlx": {"kind": "sdxl", "engine": "mlx"},
            "custom-override": {"kind": "sdxl", "engine": "comfy", "peak_gb": 6.25, "dt_peak_gb": 1.75},
        }
        with mock.patch.object(imagegen, "models", return_value=custom):
            self.assertEqual(imagegen.model_peak_gb("custom-mlx", dt=False), 8.0)
            self.assertEqual(imagegen.model_peak_gb("custom-override", dt=False), 6.25)
            self.assertEqual(imagegen.model_peak_gb("custom-override", dt=True), 1.75)


class TestImageGenGpuYield(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patches = [
            mock.patch.object(imagegen, "models", return_value=_fake_models()),
            mock.patch.object(imagegen, "free_gb", return_value=100.0),
            mock.patch.object(imagegen, "sampler_options", return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS)),
            mock.patch.object(imagegen, "dt_loras_on", return_value=False),
            mock.patch.object(imagegen, "use_drawthings", return_value=False),
            mock.patch.object(imagegen, "free_engine"),
            mock.patch.dict(
                imagegen.CFG,
                {
                    "broker": "",
                    "yield_policy": "auto",
                    "gpu_batch_max_images": 4,
                    "gpu_batch_max_seconds": 180,
                    "reclaim_url": "",
                },
            ),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_coresident_drawthings_keeps_llm_loaded(self):
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-mac", "engine": "llama", "est_vram_gb": 30.0, "est_total_gb": 30.0}],
        )
        worker = _FakeWorker()
        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=lambda: _mac_64gb_snapshot(wired_gb=2.0))
        self.addCleanup(broker.shutdown)
        broker.load_model("qwen-mac")

        svc = imagegen.Service()
        svc.set_broker(broker)

        leases_seen = []
        orig_acquire = broker.acquire_gpu

        def spy_acquire(*args, **kwargs):
            lease = orig_acquire(*args, **kwargs)
            leases_seen.append(lease)
            return lease

        def fake_render(j):
            j.engine = "drawthings"
            j.image = {"id": j.id}

        with mock.patch.object(broker, "acquire_gpu", side_effect=spy_acquire), \
                mock.patch.object(imagegen, "use_drawthings", return_value=True), \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=2)
            _wait_all_done(svc, jobs)

        self.assertEqual([j.status for j in jobs], ["done", "done"])
        self.assertEqual(len(leases_seen), 1)
        self.assertFalse(leases_seen[0].exclusive)
        self.assertEqual(leases_seen[0].engine, "drawthings")
        self.assertIn("qwen-mac", worker.loaded)
        self.assertEqual(broker.status()["stats"]["gpu_yields"], 0)

    def test_unset_image_policy_defers_to_broker_never(self):
        # models.json says "never" and memory is tight: an image job must not evict the pinned LLM
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-mac", "engine": "llama", "est_vram_gb": 41.5, "est_total_gb": 41.5, "pinned": True}],
            policy={"min_residency_s": 0.0, "max_wait_s": 0.0, "max_batch_window_s": 0.0, "yield_policy": "never"},
        )
        worker = _FakeWorker()
        wired = {"gb": 2.0}
        broker = ModelBroker(reg, worker_factory=lambda _s: worker,
                             snapshot_fn=lambda: _mac_64gb_snapshot(wired_gb=wired["gb"]))
        self.addCleanup(broker.shutdown)
        broker.load_model("qwen-mac")
        wired["gb"] = 45.7   # now loaded: ~2 GB of Metal headroom left, so no image fits beside it

        svc = imagegen.Service()
        svc.set_broker(broker)
        policies = []
        orig_acquire = broker.acquire_gpu

        def spy_acquire(*args, **kwargs):
            policies.append(kwargs.get("yield_policy"))
            return orig_acquire(*args, **kwargs)

        def fake_render(j):
            j.image = {"id": j.id}

        with mock.patch.dict(imagegen.CFG, {"yield_policy": ""}), \
                mock.patch.object(broker, "acquire_gpu", side_effect=spy_acquire), \
                mock.patch.object(imagegen, "use_drawthings", return_value=True), \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=1)
            _wait_all_done(svc, jobs)

        self.assertEqual([j.status for j in jobs], ["done"])
        self.assertEqual(policies, [None])
        self.assertIn("qwen-mac", worker.loaded)
        self.assertEqual(broker.status()["stats"]["gpu_yields"], 0)

    def test_http_acquire_sends_yield_policy_only_when_set(self):
        bodies = []

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                bodies.append(json.loads(self.rfile.read(length) or b"{}"))
                raw = json.dumps({"lease_id": "l1", "exclusive": False}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, fmt, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        client = imagegen.BrokerGpuClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}",
                                          api_key_path=os.path.join(self.tmp.name, "none"))
        with mock.patch.dict(imagegen.CFG, {"yield_policy": ""}):
            client.acquire(2.5, "drawthings", timeout_s=5.0)
        with mock.patch.dict(imagegen.CFG, {"yield_policy": "Always"}):
            client.acquire(2.5, "drawthings", timeout_s=5.0)
        self.assertNotIn("yield_policy", bodies[0])
        self.assertEqual(bodies[1]["yield_policy"], "always")

    def test_contended_batching_single_lease_for_3_images_and_splits_at_max_2(self):
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-24g", "engine": "llama", "est_vram_gb": 18.0, "est_total_gb": 18.0}],
        )
        worker = _FakeWorker(supports_checkpoint=True)
        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=lambda: _gpu_24gb_snapshot())
        self.addCleanup(broker.shutdown)
        broker.load_model("qwen-24g")

        svc = imagegen.Service()
        svc.set_broker(broker)

        acquire_calls = []
        orig_acquire = broker.acquire_gpu

        def spy_acquire(*args, **kwargs):
            acquire_calls.append((args, kwargs))
            return orig_acquire(*args, **kwargs)

        def fake_render(j):
            svc.loaded, svc.loaded_model = True, j.params["model"]
            j.image = {"id": j.id}

        # Part A: 3 images with gpu_batch_max_images=4 -> 1 acquire_gpu call
        with mock.patch.object(broker, "acquire_gpu", side_effect=spy_acquire), \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs3 = svc.submit("u@example.com", _sample_params(), count=3)
            _wait_all_done(svc, jobs3)

        self.assertEqual([j.status for j in jobs3], ["done", "done", "done"])
        self.assertEqual(len(acquire_calls), 1)
        self.assertIn("qwen-24g", worker.sleeping)

        # Part B: 5 images with gpu_batch_max_images=2 -> 3 acquire_gpu calls (2 + 2 + 1)
        acquire_calls.clear()
        with mock.patch.dict(imagegen.CFG, {"gpu_batch_max_images": 2}), \
                mock.patch.object(broker, "acquire_gpu", side_effect=spy_acquire), \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs5 = svc.submit("u@example.com", _sample_params(), count=5)
            _wait_all_done(svc, jobs5)

        self.assertEqual([j.status for j in jobs5], ["done"] * 5)
        self.assertEqual(len(acquire_calls), 3)

    def test_batch_releases_after_max_seconds(self):
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-24g", "engine": "llama", "est_vram_gb": 18.0, "est_total_gb": 18.0}],
        )
        worker = _FakeWorker(supports_checkpoint=True)
        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=lambda: _gpu_24gb_snapshot())
        self.addCleanup(broker.shutdown)

        svc = imagegen.Service()
        svc.set_broker(broker)

        acquire_calls = []
        orig_acquire = broker.acquire_gpu

        def spy_acquire(*args, **kwargs):
            acquire_calls.append(args)
            return orig_acquire(*args, **kwargs)

        def fake_render(j):
            time.sleep(0.03)
            svc.loaded, svc.loaded_model = True, j.params["model"]
            j.image = {"id": j.id}

        with mock.patch.dict(imagegen.CFG, {"gpu_batch_max_images": 10, "gpu_batch_max_seconds": 0.01}), \
                mock.patch.object(broker, "acquire_gpu", side_effect=spy_acquire), \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=2)
            _wait_all_done(svc, jobs)

        self.assertEqual(len(acquire_calls), 2)

    def test_immediate_free_when_llm_is_waiting(self):
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-24g", "engine": "llama", "est_vram_gb": 18.0, "est_total_gb": 18.0}],
        )
        worker = _FakeWorker(supports_checkpoint=True)
        comfy_vram = {"loaded": False}

        def snap():
            return _gpu_24gb_snapshot(vram_used_gb=8.5 if comfy_vram["loaded"] else 0.5)

        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=snap)
        self.addCleanup(broker.shutdown)
        broker.load_model("qwen-24g")

        svc = imagegen.Service()
        svc.set_broker(broker)

        render_started = threading.Event()
        allow_render_finish = threading.Event()
        llm_acquired = threading.Event()

        def slow_render(j):
            svc.loaded, svc.loaded_model = True, j.params["model"]
            comfy_vram["loaded"] = True
            render_started.set()
            self.assertTrue(allow_render_finish.wait(timeout=5.0))
            j.image = {"id": j.id}

        def free_side_effect(mid):
            comfy_vram["loaded"] = False

        with mock.patch.object(imagegen, "free_engine", side_effect=free_side_effect) as m_free, \
                mock.patch.object(svc, "_render", side_effect=slow_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=1)
            self.assertTrue(render_started.wait(timeout=5.0))

            # Queue an LLM turn while ComfyUI is actively rendering
            def run_llm():
                with broker.acquire_turn("qwen-24g", timeout_s=5.0):
                    llm_acquired.set()

            t_llm = threading.Thread(target=run_llm)
            t_llm.start()
            time.sleep(0.05)
            self.assertFalse(llm_acquired.is_set())
            # Active render must not be interrupted prematurely
            self.assertFalse(svc.reclaim_now())
            m_free.assert_not_called()

            # Let render complete -> immediate free_engine + LLM unblocked in <1s
            allow_render_finish.set()
            _wait_all_done(svc, jobs)
            self.assertTrue(llm_acquired.wait(timeout=1.5))
            t_llm.join(timeout=2.0)

        m_free.assert_called_once_with("wai-illustrious-17")
        self.assertFalse(svc.loaded)
        self.assertIsNone(svc.loaded_model)

    def test_immediate_free_when_client_returns_llm_waiting_flag(self):
        # Covers HTTP control mode / client returning llm_waiting=True without calling reclaim_cb
        svc = imagegen.Service()
        mock_client = mock.MagicMock(spec=imagegen.BrokerGpuClient)
        mock_client.acquire.return_value = {"lease_id": "http-lease-1", "exclusive": True, "noop": False}
        mock_client.release.return_value = {"llm_waiting": True, "released": True}
        svc.set_broker(mock_client)

        def fake_render(j):
            svc.loaded, svc.loaded_model = True, j.params["model"]
            j.image = {"id": j.id}

        with mock.patch.object(imagegen, "free_engine") as m_free, \
                mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=1)
            _wait_all_done(svc, jobs)

        m_free.assert_called_once_with("wai-illustrious-17")
        self.assertFalse(svc.loaded)
        self.assertIsNone(svc.loaded_model)

    def test_reclaimable_idle_warmth_and_active_render_protection(self):
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-24g", "engine": "llama", "est_vram_gb": 18.0, "est_total_gb": 18.0}],
        )
        worker = _FakeWorker(supports_checkpoint=True)
        comfy_vram = {"loaded": False}

        def snap():
            return _gpu_24gb_snapshot(vram_used_gb=8.5 if comfy_vram["loaded"] else 0.5)

        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=snap)
        self.addCleanup(broker.shutdown)

        svc = imagegen.Service()
        svc.set_broker(broker)

        render_started = threading.Event()
        allow_render_finish = threading.Event()

        def controlled_render(j):
            svc.loaded, svc.loaded_model = True, j.params["model"]
            comfy_vram["loaded"] = True
            render_started.set()
            self.assertTrue(allow_render_finish.wait(timeout=5.0))
            j.image = {"id": j.id}

        def free_side_effect(mid):
            comfy_vram["loaded"] = False

        with mock.patch.object(imagegen, "free_engine", side_effect=free_side_effect) as m_free, \
                mock.patch.object(svc, "_render", side_effect=controlled_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=1)
            self.assertTrue(render_started.wait(timeout=5.0))

            # While actively rendering: reclaim_now() must return False and NOT call free_engine
            self.assertFalse(svc.reclaim_now())
            m_free.assert_not_called()

            # Complete render with NO LLM waiting -> stays warm!
            allow_render_finish.set()
            _wait_all_done(svc, jobs)
            m_free.assert_not_called()
            self.assertTrue(svc.loaded)
            self.assertEqual(svc.loaded_model, "wai-illustrious-17")
            self.assertEqual(broker.status()["reclaimable_gpu"], ["comfy"])

            # Now an LLM turn arrives -> reclaim_now() fires automatically and frees ComfyUI!
            with broker.acquire_turn("qwen-24g", timeout_s=5.0) as turn:
                self.assertEqual(turn.model_id, "qwen-24g")
                m_free.assert_called_once_with("wai-illustrious-17")
                self.assertFalse(svc.loaded)
                self.assertIsNone(svc.loaded_model)

    def test_graceful_http_fallback_when_unreachable(self):
        client = imagegen.BrokerGpuClient(base_url="http://127.0.0.1:1")
        lease = client.acquire(8.5, "comfy", timeout_s=1.0)
        self.assertEqual(lease, {"lease_id": None, "exclusive": False, "noop": True})
        rel = client.release(lease, still_resident=True)
        self.assertEqual(rel, {"llm_waiting": False, "released": True})

        # Full Service render with unreachable broker still succeeds cleanly
        svc = imagegen.Service()
        svc.set_broker(client)

        def fake_render(j):
            j.image = {"id": j.id}

        with mock.patch.object(svc, "_render", side_effect=fake_render):
            jobs = svc.submit("u@example.com", _sample_params(), count=1)
            _wait_all_done(svc, jobs)
        self.assertEqual(jobs[0].status, "done")

    def test_http_control_mode_and_warm_gating(self):
        seen_requests = []
        key_path = os.path.join(self.tmp.name, "api-key")
        with open(key_path, "w") as f:
            f.write("secret-master-key\n")

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                seen_requests.append((self.path, self.headers.get("Authorization"), body))
                if self.path == "/api/runtime/gpu/acquire":
                    resp = {"lease_id": "lease-http-42", "exclusive": True}
                elif self.path == "/api/runtime/gpu/release":
                    resp = {"llm_waiting": False, "released": True}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, fmt, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        client = imagegen.BrokerGpuClient(base_url=f"http://127.0.0.1:{port}", api_key_path=key_path)
        with mock.patch.dict(imagegen.CFG, {"reclaim_url": "http://127.0.0.1:9999/reclaim"}):
            lease = client.acquire(8.5, "comfy", requester="imagegen", timeout_s=10.0)
            self.assertEqual(lease["lease_id"], "lease-http-42")
            self.assertTrue(lease["exclusive"])
            self.assertFalse(lease["noop"])
            rel = client.release(lease, still_resident=True)
            self.assertEqual(rel, {"llm_waiting": False, "released": True})

        self.assertEqual(len(seen_requests), 2)
        self.assertEqual(seen_requests[0][0], "/api/runtime/gpu/acquire")
        self.assertEqual(seen_requests[0][1], "Bearer secret-master-key")
        self.assertEqual(seen_requests[1][0], "/api/runtime/gpu/release")
        self.assertEqual(seen_requests[1][2]["reclaim_url"], "http://127.0.0.1:9999/reclaim")

        # Verify warm() skips when broker has an active/tight LLM and yield_policy != "always"
        reg = _write_registry(
            self.tmp.name,
            models=[{"id": "qwen-24g", "engine": "llama", "est_vram_gb": 18.0, "est_total_gb": 18.0}],
        )
        worker = _FakeWorker()
        broker = ModelBroker(reg, worker_factory=lambda _s: worker, snapshot_fn=lambda: _gpu_24gb_snapshot(vram_used_gb=0.5))
        self.addCleanup(broker.shutdown)
        broker.load_model("qwen-24g")

        svc = imagegen.Service()
        svc.set_broker(broker)
        with mock.patch.dict(imagegen.CFG, {"warm": True, "yield_policy": "auto"}), \
                mock.patch.object(imagegen, "dt_ckpt", return_value=None), \
                mock.patch.object(imagegen.threading, "Thread") as m_thread:
            self.assertFalse(svc.warm("wai-illustrious-17"))
            m_thread.assert_not_called()

        with mock.patch.dict(imagegen.CFG, {"warm": True, "yield_policy": "always"}), \
                mock.patch.object(imagegen, "dt_ckpt", return_value=None), \
                mock.patch.object(imagegen.threading, "Thread") as m_thread:
            self.assertTrue(svc.warm("wai-illustrious-17"))
            m_thread.assert_called_once()


if __name__ == "__main__":
    unittest.main()
